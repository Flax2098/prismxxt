"""Automation engine: drives one Xuexitong course, chapter by chapter.

WHY an explicit state machine instead of "run everything in one call": the Tauri
sidecar is a long-lived JSONL process, and the UI polls a status document while the
work is happening. The browser work therefore runs on a worker thread that only ever
publishes a snapshot, so a slow video never blocks the JSONL pipe, and Pause/Stop act
on the shared :class:~`.control.TaskControl` - including in the middle of a wait.

Design rules (each one learned from the reference project's failure modes):

* Never guess progress. A chapter counts as done only when the page says so
  (:meth:`.chaoxing.XuexitongPage.is_chapter_finished`); the catalog counters are
  not consulted at all (see :mod:`.jobpoint`).
* Never silently skip. Every task point that is not finished ends up in one of
  four buckets - completed, left to the user, unsupported, or the run's error - and
  the counters in :meth:`AutomationEngine.status` add up to the number of task
  points seen.
* Never fake a platform. Nothing here posts to Chaoxing's APIs; the work happens in
  the user's own logged-in browser window through DevTools.
"""
from __future__ import annotations

import threading
import time
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any

from studyflow.core import paths as app_paths
from studyflow.core.text import clean_course_title

from . import blocker, cdp, document, launcher, video
from . import course_cleanup
from . import progress as progress_store
from .ai import (
    AIClient,
    AIError,
    ERROR_AI_DISABLED,
    ERROR_AI_KEY_REQUIRED,
    ERROR_AI_UNAVAILABLE,
    load_settings,
)
from .chaoxing import (
    KIND_AUDIO,
    KIND_DOCUMENT,
    KIND_EXTERNAL,
    KIND_PRACTICE,
    KIND_QUIZ,
    KIND_UNKNOWN,
    KIND_VIDEO,
    XuexitongPage,
    XuexitongPageError,
)
from .control import TaskAborted, TaskControl
from .jobpoint import chapter_completion, unfinished_task_points
from .quiz import MODE_ASSIST, MODE_AUTO, answer_chapter_quiz
from .video_quiz import handle_popup_quiz

# Probing for an in-video quiz overlay costs a short grace window, so probe
# every few playback ticks instead of on every one.
POPUP_EVERY_TICKS = 5

__all__ = [
    "ERROR_AUTOMATION_FAILED",
    "ERROR_ALREADY_RUNNING",
    "ERROR_BROWSER_UNAVAILABLE",
    "ERROR_NO_COURSE",
    "ERROR_NOT_LOGGED_IN",
    "ERROR_RUN_ID_MISMATCH",
    "STATE_DONE",
    "STATE_ERROR",
    "STATE_IDLE",
    "STATE_PAUSED",
    "STATE_RUNNING",
    "STATE_STOPPING",
    "AutomationEngine",
    "EngineError",
]

# --- public error codes ---------------------------------------------------
ERROR_BROWSER_UNAVAILABLE = cdp.ERROR_UNAVAILABLE
ERROR_NOT_LOGGED_IN = "XUEXITONG_NOT_LOGGED_IN"
ERROR_NO_COURSE = "XUEXITONG_NO_COURSE"
ERROR_ALREADY_RUNNING = "XUEXITONG_AUTOMATION_RUNNING"
ERROR_AUTOMATION_FAILED = "XUEXITONG_AUTOMATION_FAILED"
ERROR_RUN_ID_MISMATCH = "XUEXITONG_RUN_ID_MISMATCH"

# --- run states -----------------------------------------------------------
STATE_IDLE = "idle"
STATE_RUNNING = "running"
STATE_PAUSED = "paused"
STATE_STOPPING = "stopping"
STATE_DONE = "done"
STATE_ERROR = "error"

#: Where a freshly launched browser lands. The course itself is opened from the page
#: layer (进入课程 -> 章节), so any logged-in Chaoxing page is a valid starting point.
START_URL = "https://i.chaoxing.com/"

#: How long :meth:`.launcher.launch` plus the follow-up attach may take before the run
#: is declared unreachable. A cold Chromium start measured ~6s on this machine.
ATTACH_SECONDS = 45.0

#: Log ring size. The UI shows the tail; keeping 400 entries is enough for one course.
LOG_LIMIT = 400

QUIZ_MODE_OFF = "off"
QUIZ_MODES = (QUIZ_MODE_OFF, MODE_ASSIST, MODE_AUTO)
# 浏览器自动化只处理非媒体任务：视频与音频固定交给本地心跳引擎。
TASK_MODE_ALL = "all"
TASK_MODE_DOCUMENT = "document"
TASK_MODE_QUIZ = "quiz"
TASK_MODES = (
    TASK_MODE_ALL,
    TASK_MODE_DOCUMENT,
    TASK_MODE_QUIZ,
)

#: Video tick interval used only for the "still alive" bookkeeping in status.
TICK_SECONDS = 2.0

#: Per-media progress ring size. One course rarely has more than a few dozen
#: video/audio task points; keeping the newest entries bounded keeps status small.
MEDIA_LIMIT = 60

#: Per-chapter progress rows. One course can carry a few hundred catalog rows;
#: the UI shows running chapters first and the newest ones stay bounded.
CHAPTER_LIMIT = 120


class EngineError(Exception):
    """A run-stopping condition with a stable public code."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.message = message or code


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class AutomationEngine:
    """One run at a time, driven by the JSONL bridge."""

    def __init__(self, port: int = cdp.DEFAULT_PORT, *, account: str = "local") -> None:
        self._port = int(port)
        self._account = str(account or "local")
        self._lock = threading.RLock()
        self._control = TaskControl()
        # Keep the engine directly usable in offline tests and by callers that
        # only exercise the attach lifecycle. A normal run replaces this with
        # the validated payload options in ``start``.
        self._options: dict[str, Any] = {}
        self._thread: threading.Thread | None = None
        self._logs: deque[dict[str, Any]] = deque(maxlen=LOG_LIMIT)
        # Answering one paper from two tabs at once overwrites answers, so quizzes
        # take this lock even when their chapters run in parallel tabs.
        self._quiz_lock = threading.Lock()
        self._reset_run(None)

    # --- state bookkeeping ------------------------------------------------
    def _reset_run(self, run_id: str | None) -> None:
        self._run_id = run_id
        self._state = STATE_IDLE
        self._course_id = ""
        self._task_mode = ""
        self._chapter_id = ""
        self._course_title = ""
        self._chapter_title = ""
        self._task_index = 0
        self._task_total = 0
        self._task_kind = ""
        self._task_progress = 0
        self._current_url = ""
        self._started_at = ""
        self._finished_at = ""
        self._message = ""
        self._error = ""
        self._cleanup = {"state": "none", "files": 0, "bytes": 0,
                         "reason": "课程完成后自动处理软件生成文件"}
        self._media: dict[str, dict[str, Any]] = {}
        self._chapter_rows: dict[str, dict[str, Any]] = {}
        self._catalog_rows: list[dict[str, Any]] = []
        self._concurrency = 1
        self._stats = {"chapters_done": 0, "tasks_done": 0, "quizzes_done": 0, "skipped": 0}
        self._progress_lock = threading.RLock()

    def _update(self, **values: Any) -> None:
        with self._lock:
            for key, value in values.items():
                setattr(self, "_" + key, value)

    def _bump(self, key: str, amount: int = 1) -> None:
        with self._lock:
            self._stats[key] = int(self._stats.get(key, 0)) + amount

    def _set_message(self, message: str) -> None:
        with self._lock:
            self._message = str(message)[:200]

    def _log(self, level: str, message: str) -> None:
        with self._lock:
            self._logs.append({"at": _now(), "level": str(level)[:8], "message": str(message)[:200]})

    def _media_begin(self, media_id: str, *, chapter_id: str, chapter_title: str,
                     label: str, kind: str, index: int, total: int) -> None:
        """Open (or restart) the status row for one video/audio task point."""
        with self._lock:
            entry = self._media.get(media_id)
            if entry is None:
                if len(self._media) >= MEDIA_LIMIT:
                    # Never evict a row that is still receiving progress; drop an
                    # already-settled one first.
                    victim = next((key for key, item in self._media.items()
                                   if str(item.get("state") or "") != "running"), None)
                    self._media.pop(victim if victim is not None else next(iter(self._media)),
                                    None)
                entry = {"id": media_id}
                self._media[media_id] = entry
            entry.update({
                "chapter_id": str(chapter_id),
                "chapter": str(chapter_title)[:120],
                "label": str(label or "")[:120],
                "kind": str(kind),
                "index": int(index),
                "total": int(total),
                "progress": 0,
                "state": "running",
            })

    def _media_progress(self, media_id: str, percent: Any) -> None:
        if not media_id:
            return
        try:
            value = max(0, min(100, int(float(percent))))
        except (TypeError, ValueError):
            return
        with self._lock:
            entry = self._media.get(media_id)
            if entry is None:
                return
            entry["progress"] = value

    def _media_settle(self, media_id: str, outcome: str) -> None:
        if not media_id:
            return
        with self._lock:
            entry = self._media.get(media_id)
            if entry is None:
                return
            if outcome == "completed":
                entry["progress"] = 100
                entry["state"] = "done"
            elif outcome == "left":
                entry["state"] = "left"
            elif outcome in ("skipped", "unsupported"):
                entry["state"] = "skipped"
            else:
                entry["state"] = "done"

    # --- per-chapter rows -------------------------------------------------
    def _chapter_begin(self, chapter: dict[str, Any], *, state: str = "running") -> str:
        """Create (or restart) the status row for one catalog chapter."""
        chapter_id = str(chapter.get("id") or "")
        if not chapter_id:
            return ""
        with self._lock:
            entry = self._chapter_rows.get(chapter_id)
            if entry is None:
                if len(self._chapter_rows) >= CHAPTER_LIMIT:
                    self._chapter_rows.pop(next(iter(self._chapter_rows)), None)
                entry = {"id": chapter_id}
                self._chapter_rows[chapter_id] = entry
            entry.update({
                "title": str(chapter.get("title") or "")[:120],
                "index": int(chapter.get("index") or len(self._chapter_rows)),
                "state": state,
                "message": "",
                "task_index": 0,
                "task_total": 0,
                "task_kind": "",
                "progress": 0,
                "media_total": 0,
                "media_done": 0,
                "started_at": _now() if state == "running" else "",
                "finished_at": "",
            })
        return chapter_id

    def _chapter_update(self, chapter_id: str, **values: Any) -> None:
        """Update one chapter row and refresh the aggregate task fields."""
        if not chapter_id:
            return
        with self._lock:
            entry = self._chapter_rows.get(chapter_id)
            if entry is None:
                # Standalone callers (tests, single-chapter runs) may update a row
                # that was never registered; create it rather than losing progress.
                entry = {
                    "id": chapter_id, "title": "", "index": len(self._chapter_rows) + 1,
                    "state": "running", "message": "", "task_index": 0,
                    "task_total": 0, "task_kind": "", "progress": 0,
                    "media_total": 0, "media_done": 0,
                    "started_at": _now(), "finished_at": "",
                }
                self._chapter_rows[chapter_id] = entry
            entry.update(values)
            if values.get("state") in ("done", "skipped", "error") and not entry.get("finished_at"):
                entry["finished_at"] = _now()
            self._refresh_task_totals_locked()

    def _refresh_task_totals_locked(self) -> None:
        """Mirror the running chapters into the legacy single-task fields."""
        active = [item for item in self._chapter_rows.values()
                  if str(item.get("state") or "") == "running"]
        if not active:
            return
        self._task_progress = int(round(
            sum(int(item.get("progress") or 0) for item in active) / len(active)))
        if len(active) == 1:
            item = active[0]
            self._chapter_title = str(item.get("title") or "")
            self._task_index = int(item.get("task_index") or 0)
            self._task_total = int(item.get("task_total") or 0)
            self._task_kind = str(item.get("task_kind") or "")
            return
        self._chapter_title = "并行处理 %d 个章节" % len(active)
        self._task_index = sum(int(item.get("task_index") or 0) for item in active)
        self._task_total = sum(int(item.get("task_total") or 0) for item in active)
        self._task_kind = ""

    # --- public control surface ------------------------------------------
    def start(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Start one run; refuses a second concurrent run rather than queueing it."""
        with self._lock:
            if self._state in (STATE_RUNNING, STATE_PAUSED, STATE_STOPPING):
                raise EngineError(ERROR_ALREADY_RUNNING, "已有任务在运行")
            course_id = str(payload.get("course_id") or "").strip()
            chapter_id = str(payload.get("chapter_id") or "").strip()
            course_title = clean_course_title(payload.get("course_title") or "")
            if not course_id:
                raise EngineError(ERROR_NO_COURSE, "请先选择课程")
            options = payload.get("options") if isinstance(payload.get("options"), dict) else {}
            options = self._normalise_options(options)
            if options["task_mode"] == TASK_MODE_QUIZ:
                self._preflight_quiz(options["quiz_mode"])
            run_id = uuid.uuid4().hex
            control = TaskControl()
            # The worker waits for this lock before reading run state. If it
            # cannot be started, the previous status and logs stay intact.
            try:
                thread = threading.Thread(target=self._run, name="xuexitong-automation", daemon=True)
                thread.start()
            except (RuntimeError, OSError):
                raise EngineError(ERROR_AUTOMATION_FAILED) from None
            self._options = options
            self._reset_run(run_id)
            self._task_mode = options["task_mode"]
            self._course_id = course_id
            self._course_title = course_title
            self._chapter_id = chapter_id
            self._state = STATE_RUNNING
            self._started_at = _now()
            self._message = "任务已启动"
            self._control = control
            self._logs.clear()
            self._log("info", "任务已启动")
            self._thread = thread
        return {"run_id": run_id}

    @staticmethod
    def _preflight_quiz(mode: str) -> None:
        """Check local configuration only, before arming a quiz-only run."""
        if mode not in (MODE_ASSIST, MODE_AUTO):
            raise EngineError(ERROR_AI_DISABLED)
        try:
            settings = load_settings()
        except (AIError, OSError):
            raise EngineError(ERROR_AI_UNAVAILABLE) from None
        if not settings.enabled:
            raise EngineError(ERROR_AI_DISABLED)
        provider = settings.active
        if provider is None or not provider.base_url or not (settings.model or provider.default_model()):
            raise EngineError(ERROR_AI_UNAVAILABLE)
        if not provider.api_key:
            raise EngineError(ERROR_AI_KEY_REQUIRED)

    @staticmethod
    def _normalise_options(raw: dict[str, Any]) -> dict[str, Any]:
        try:
            speed = float(raw.get("playback_speed", 1.0))
        except (TypeError, ValueError):
            speed = 1.0
        speed = min(4.0, max(1.0, speed))
        mode = str(raw.get("quiz_mode") or QUIZ_MODE_OFF)
        if mode not in QUIZ_MODES:
            mode = QUIZ_MODE_OFF
        task_mode = str(raw.get("task_mode") or TASK_MODE_ALL)
        if task_mode not in TASK_MODES:
            task_mode = TASK_MODE_ALL
        try:
            concurrency = int(raw.get("concurrency", 2))
        except (TypeError, ValueError):
            concurrency = 2
        concurrency = min(4, max(1, concurrency))
        # 只有「只做习题」模式锁单标签；「全部任务」允许多章节并行，其中的测验与
        # 练习由 _quiz_lock 串行作答，避免同一张试卷被两个标签同时覆盖。
        if task_mode == TASK_MODE_QUIZ:
            # 习题依赖同一份登录态和同一张试卷页，多开标签会被平台当成异常
            # 登录（「登录过于频繁」），所以只做习题时强制单标签串行。
            concurrency = 1
        windowless = bool(raw.get("windowless", False))
        if task_mode in (TASK_MODE_ALL, TASK_MODE_QUIZ):
            # 习题必须看到真实页面（提交确认框、题型渲染），不做无窗口运行。
            windowless = False
        return {
            "playback_speed": speed,
            "auto_video": bool(raw.get("auto_video", True)),
            "auto_document": bool(raw.get("auto_document", True)),
            "quiz_mode": mode,
            "task_mode": task_mode,
            "concurrency": concurrency,
            "windowless": windowless,
            "skip_completed": bool(raw.get("skip_completed", True)),
            "verify_after_run": bool(raw.get("verify_after_run", True)),
        }

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    def status(self) -> dict[str, Any]:
        with self._lock:
            media_order = {"running": 0, "left": 1, "done": 2, "skipped": 3}
            media = sorted(
                self._media.values(),
                key=lambda item: media_order.get(str(item.get("state") or ""), 4),
            )
            by_chapter: dict[str, list[dict[str, Any]]] = {}
            for item in self._media.values():
                by_chapter.setdefault(str(item.get("chapter_id") or ""), []).append(item)
            chapter_order = {"running": 0, "pending": 1, "done": 2, "skipped": 3, "error": 4}
            chapters: list[dict[str, Any]] = []
            for row in self._chapter_rows.values():
                entry = dict(row)
                mine = by_chapter.get(str(row.get("id") or ""), [])
                entry["media_total"] = len(mine)
                entry["media_done"] = len([item for item in mine
                                           if str(item.get("state") or "") == "done"])
                chapters.append(entry)
            chapters.sort(key=lambda item: (chapter_order.get(str(item.get("state") or ""), 5),
                                            int(item.get("index") or 0)))
            return {
                "run_id": self._run_id,
                "state": self._state,
                "course_id": self._course_id,
                "task_mode": self._task_mode,
                "course_title": self._course_title,
                "chapter_title": self._chapter_title,
                "task_index": self._task_index,
                "task_total": self._task_total,
                "task_kind": self._task_kind,
                "task_progress": self._task_progress,
                "media": [dict(item) for item in media],
                "chapters": chapters,
                "concurrency": int(self._concurrency or 1),
                "current_url": self._current_url,
                "started_at": self._started_at,
                "finished_at": self._finished_at,
                "message": self._message,
                "error": self._error,
                "cleanup": dict(self._cleanup),
                "stats": dict(self._stats),
            }

    def _check_run_id(self, run_id: str | None) -> None:
        # Call under _lock together with the state transition. None is for
        # in-process callers such as sidecar shutdown, not renderer controls.
        if run_id is not None and run_id != self._run_id:
            raise EngineError(ERROR_RUN_ID_MISMATCH)

    def pause(self, run_id: str | None = None) -> str:
        with self._lock:
            self._check_run_id(run_id)
            if self._state != STATE_RUNNING:
                return self._state
            self._control.pause()
            self._state = STATE_PAUSED
            self._message = "已暂停"
            self._log("info", "任务已暂停")
            return self._state

    def resume(self, run_id: str | None = None) -> str:
        with self._lock:
            self._check_run_id(run_id)
            if self._state != STATE_PAUSED:
                return self._state
            self._control.resume()
            self._state = STATE_RUNNING
            self._message = "已继续"
            self._log("info", "任务已继续")
            return self._state

    def stop(self, run_id: str | None = None) -> str:
        with self._lock:
            self._check_run_id(run_id)
            if self._state in (STATE_IDLE, STATE_DONE, STATE_ERROR):
                return self._state
            self._control.stop()
            self._state = STATE_STOPPING
            self._message = "正在停止…"
            self._log("info", "正在停止任务")
            return self._state

    def logs(self, limit: int = 30) -> dict[str, Any]:
        with self._lock:
            entries = list(self._logs)[-max(1, min(int(limit or 30), 500)):]
            return {"run_id": self._run_id, "entries": entries}

    # --- worker ------------------------------------------------------------
    def _run(self) -> None:
        with self._lock:
            control = self._control
        connection = None
        try:
            self._set_message("正在连接本机浏览器…")
            page, connection = self._attach(control)
            control.wait_while_paused()
            site = XuexitongPage(page, control=control)
            logged_in = site.is_logged_in()
            control.wait_while_paused()
            if not logged_in:
                # The automation profile is a throwaway one. If StudyFlow already
                # holds a saved sign-in from the user's own window or a scan, copy
                # it into this isolated profile and reload before giving up.
                try:
                    seeded = launcher.seed_session(self._port)
                except cdp.CDPError:
                    seeded = False
                if seeded:
                    self._log("info", "已把保存的登录状态载入自动化浏览器")
                    control.wait_while_paused()
                    try:
                        page.navigate(START_URL)
                    except cdp.CDPError:
                        pass
                    for _ in range(int(max(1, ATTACH_SECONDS // 2))):
                        control.wait_while_paused()
                        if cdp.is_renderer_ready(page.connection, timeout=1):
                            break
                        control.sleep(0.5)
                    site = XuexitongPage(page, control=control)
                    logged_in = site.is_logged_in()
                    control.wait_while_paused()
            if not logged_in:
                raise EngineError(
                    ERROR_NOT_LOGGED_IN,
                    "自动化浏览器还没有登录学习通：请先在「浏览器连接」里启动浏览器并完成登录，"
                    "或关闭「无窗口刷课」后再开始")
            self._log("info", "浏览器已连接，登录状态正常")
            self._drive(site, control)
            self._handle_course_completion(site)
            with self._lock:
                self._state = STATE_DONE
                self._finished_at = _now()
                self._message = "任务已完成"
                self._log("info", "任务已完成")
        except TaskAborted:
            with self._lock:
                self._state = STATE_DONE
                self._finished_at = _now()
                self._message = "任务已停止"
                self._log("warn", "任务被用户停止")
        except EngineError as exc:
            self._fail(exc.code, exc.message)
        except XuexitongPageError as exc:
            self._fail(exc.code, str(exc.detail or exc.code))
        except Exception as exc:  # noqa: BLE001 - any unexpected failure must be visible
            self._fail(ERROR_AUTOMATION_FAILED, type(exc).__name__)
        finally:
            if connection is not None:
                try:
                    connection.close()
                except Exception:  # noqa: BLE001
                    pass

    def _handle_course_completion(self, site: XuexitongPage) -> None:
        """Recycle generated files only after every catalog row is server-confirmed."""
        try:
            rows = site.chapter_nodes()
        except Exception:  # noqa: BLE001 - an unknown catalog is never completion
            rows = []
        if not rows or any(row.get("unfinished") is not False for row in rows):
            result = {"state": "skipped", "files": 0, "bytes": 0,
                      "reason": "课程完成状态未被平台逐章确认"}
            with self._lock:
                self._cleanup = result
            self._log("info", "未触发自动清理：课程完成状态未被平台逐章确认")
            return
        result = course_cleanup.recycle_course(app_paths.install_root(), self._course_id)
        with self._lock:
            self._cleanup = dict(result)
        if result.get("state") == "recycled":
            self._log("info", "课程完成，已将 %s 个生成文件移入回收站" % result.get("files", 0))
        else:
            self._log("warn", "课程完成清理已跳过：" + str(result.get("reason") or "未知原因"))

    def _fail(self, code: str, message: str) -> None:
        with self._lock:
            self._state = STATE_ERROR
            self._error = str(code)
            self._finished_at = _now()
            self._message = str(message)[:200] or str(code)
            self._log("error", str(message) or str(code))

    def _attach(self, control: TaskControl) -> tuple[cdp.Page, cdp.Connection]:
        """Prepare an owned learning session before selecting its page."""
        control.throw_if_stopped()
        try:
            if bool(self._options.get("windowless")):
                target_id = launcher.prepare_automation(START_URL, self._port, headless=True)
            else:
                target_id = launcher.prepare_automation(START_URL, self._port)
        except cdp.CDPError as exc:
            control.throw_if_stopped()
            raise EngineError(exc.code, "浏览器窗口未就绪") from None
        connection_error: str | None = None
        deadline = time.monotonic() + ATTACH_SECONDS
        while time.monotonic() < deadline:
            control.wait_while_paused()
            target = None
            try:
                targets = launcher.automation_targets(self._port)
                target = next((t for t in targets
                               if (target_id is None or t.target_id == target_id)
                               and self._is_learning_page(t.url)), None)
            except cdp.CDPError as exc:
                connection_error = exc.code
            if target is not None:
                control.wait_while_paused()
                connection = None
                attached = False
                try:
                    budget = max(0.05, min(2.0, deadline - time.monotonic()))
                    connection = cdp.Connection(target.websocket_url, timeout=budget)
                    if cdp.is_renderer_ready(connection, timeout=budget):
                        control.throw_if_stopped()
                        page = cdp.Page(connection)
                        control.throw_if_stopped()
                        attached = True
                        return page, connection
                    connection_error = cdp.ERROR_TIMEOUT
                except cdp.CDPError as exc:
                    connection_error = exc.code
                finally:
                    if connection is not None and not attached:
                        connection.close()
            control.sleep(0.5)
        if connection_error:
            raise EngineError(connection_error, "学习通页面未能及时响应")
        raise EngineError(ERROR_BROWSER_UNAVAILABLE, "未检测到学序浏览器中的学习通页面")

    _is_learning_page = staticmethod(launcher.is_learning_page)

    def _drive(self, site: XuexitongPage, control: TaskControl) -> None:
        options = self._options
        self._set_message("正在打开课程…")
        # The attach step may already have left the browser on a course study page
        # (the chapter learning page). Re-running open_course would navigate the
        # fanyav3 shell again and lose the study entry; skip straight ahead when the
        # catalog is already rendered.
        already_open = False
        try:
            already_open = bool(site.chapter_nodes())
        except XuexitongPageError:
            already_open = False
        # Always load the course landing page first so the chapter catalog is visible;
        # opening a chapter directly replaces the catalog frame with the learning page.
        if not already_open:
            site.open_course(self._course_id, None)
        title = self._course_title
        try:
            page_title = site.course_title()
            if not title:
                title = page_title
        except XuexitongPageError:
            pass
        self._update(course_title=title)
        self._log("info", "已进入课程：" + (title or self._course_id))

        chapters = self._chapters(site)
        self._catalog_rows = [dict(item) for item in chapters]
        if not chapters:
            raise EngineError(ERROR_NO_COURSE, "课程中没有可读章节")
        store = progress_store.ProgressStore(self._account)
        progress = store.load(self._course_id)
        selected = [c for c in chapters if not self._chapter_id or c["id"] == self._chapter_id]
        if options.get("skip_completed", True) and not self._chapter_id:
            # 平台目录自己标成「已完成」的章节不再打开：本地进度存档可能落后
            # 于服务器（换机器、清缓存后），只看本地会把这些章节重新做一遍。
            confirmed = [c for c in selected if c.get("unfinished") is not False]
            dropped = len(selected) - len(confirmed)
            if dropped:
                self._log("info", "跳过平台已完成的章节：%d 个" % dropped)
            selected = confirmed
        self._log("info", "共 %d 个章节待处理" % len(selected))

        for chapter in selected:
            self._chapter_begin(chapter, state="pending")
        workers = max(1, min(int(options.get("concurrency") or 1), len(selected) or 1))
        if workers <= 1:
            for chapter in selected:
                self._process_chapter(site, control, chapter, options, store, progress)
            return

        self._log("info", "章节并发：%d 个浏览器标签页" % workers)
        self._set_message("正在并发处理 %d 个章节…" % len(selected))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="xuexitong-chapter") as pool:
            futures = {
                pool.submit(self._process_chapter_in_tab, control, chapter,
                            options, store, progress): chapter
                for chapter in selected
            }
            try:
                for future in as_completed(futures):
                    chapter = futures[future]
                    try:
                        future.result()
                    except TaskAborted:
                        raise
                    except XuexitongPageError as exc:
                        self._log("warn", "章节失败 %s：%s" %
                                  (str(chapter.get("title") or ""), exc.code))
                    except EngineError as exc:
                        self._log("warn", "章节失败 %s：%s %s" %
                                  (str(chapter.get("title") or ""), exc.code, exc.message))
                    except Exception as exc:  # noqa: BLE001 - one chapter must not kill the run
                        self._log("warn", "章节失败 %s：%s" %
                                  (str(chapter.get("title") or ""), type(exc).__name__))
            except TaskAborted:
                for pending in futures:
                    pending.cancel()
                raise

    def _process_chapter_in_tab(self, control: TaskControl, chapter: dict,
                                options: dict[str, Any], store: Any,
                                progress: Any) -> None:
        """Run one chapter in its own tab so chapters can actually overlap."""
        control.throw_if_stopped()
        target_id = ""
        connection = None
        try:
            target_id = launcher.open_tab(START_URL, self._port) or ""
            if not target_id:
                raise EngineError(ERROR_BROWSER_UNAVAILABLE, "无法打开新的自动化标签页")
            connection = self._attach_worker_tab(control, target_id)
            page = cdp.Page(connection)
            site = XuexitongPage(page, control=control)
            site.prime_catalog(self._course_id, self._catalog_rows)
            try:
                self._process_chapter(site, control, chapter, options, store, progress)
            except TaskAborted:
                raise
            except Exception:
                self._chapter_update(str(chapter.get("id") or ""), state="error",
                                     message="章节执行失败")
                raise
        finally:
            if connection is not None:
                try:
                    connection.close()
                except Exception:  # noqa: BLE001
                    pass
            if target_id:
                launcher.close_tab(target_id, self._port)

    def _attach_worker_tab(self, control: TaskControl, target_id: str) -> cdp.Connection:
        """Wait for a freshly created worker tab, then prove its renderer is ready.

        ``Target.createTarget`` returns before the tab shows up in
        ``Target.getTargets`` and before its first document commits. The old code
        looked once and reported "标签页未就绪", which killed most parallel
        chapters; polling here is what makes real concurrency work.
        """
        deadline = time.monotonic() + ATTACH_SECONDS
        last_error = cdp.ERROR_UNAVAILABLE
        while time.monotonic() < deadline:
            control.wait_while_paused()
            control.throw_if_stopped()
            target = None
            try:
                target = next((item for item in launcher.automation_targets(self._port)
                               if item.target_id == target_id), None)
            except cdp.CDPError as exc:
                last_error = exc.code
            if target is not None:
                connection = None
                try:
                    budget = max(0.05, min(5.0, deadline - time.monotonic()))
                    connection = cdp.Connection(target.websocket_url, timeout=budget)
                    if cdp.is_renderer_ready(connection, timeout=min(2.0, budget)):
                        control.throw_if_stopped()
                        return connection
                    last_error = cdp.ERROR_TIMEOUT
                except cdp.CDPError as exc:
                    last_error = exc.code
                if connection is not None:
                    try:
                        connection.close()
                    except Exception:  # noqa: BLE001 - closing a dead socket is best effort
                        pass
            control.sleep(0.3)
        raise EngineError(last_error, "自动化标签页未就绪")

    def _process_chapter(self, site: XuexitongPage, control: TaskControl,
                         chapter: dict, options: dict[str, Any], store: Any,
                         progress: Any) -> None:
        control.throw_if_stopped()
        chapter_id = str(chapter.get("id") or "")
        chapter_title = str(chapter.get("title") or "")
        task_mode = str(options.get("task_mode") or TASK_MODE_ALL)
        quiz_only = task_mode == TASK_MODE_QUIZ
        # 本地存档只用于记录，不能代替平台判断。旧存档可能来自一次只做了一半的
        # 运行，若据此跳过，像「2.2 校园常见的火灾隐患」这种仍有待完成任务点的
        # 章节会被永久漏掉。真正已完成由目录标记和打开后的章节状态确认。
        if options.get("skip_completed", True) and chapter.get("unfinished") is False:
            self._bump("skipped")
            self._chapter_update(chapter_id, state="skipped", message="平台标记已完成")
            self._log("info", "跳过平台已完成章节：" + chapter_title)
            return
        self._chapter_update(chapter_id, state="running", task_index=0, task_total=0,
                             progress=0, task_kind="", message="")
        self._log("info", "正在处理章节：" + chapter_title)
        site.open_course(self._course_id, chapter_id)
        if site.is_chapter_finished():
            self._complete(store, progress, chapter_id, chapter_title)
            return
        points = unfinished_task_points(site)
        if not points and not site.task_view_ready():
            self._log("warn", "章节任务列表未渲染，正在重试：" + chapter_title)
            if site.reload_chapter():
                points = unfinished_task_points(site)
        # 浏览器自动化只处理它负责的任务类型：视频/音频在这里就被剔除，
        # 既不打开也不计入「未完成」，避免两套引擎重复执行同一任务点。
        points = [point for point in points
                  if self._task_wanted(point.kind, task_mode)]
        self._chapter_update(chapter_id, task_total=len(points))
        if not points:
            self._chapter_update(chapter_id, state="skipped", message="本章没有待做任务点")
            if not site.task_view_ready():
                self._log("warn", "章节任务列表仍未渲染，已跳过：" + chapter_title)
            if quiz_only:
                self._log("info", "本章没有待做习题：" + chapter_title)
            else:
                self._log("info", "本章没有符合任务类型的待做任务点：" + chapter_title)
            return
        for position, point in enumerate(points, start=1):
            control.throw_if_stopped()
            control.wait_while_paused()
            media_id = ""
            if point.kind in (KIND_VIDEO, KIND_AUDIO):
                media_id = "%s:%s" % (
                    chapter_id, point.uid or point.tab_index or position
                )
                self._media_begin(
                    media_id,
                    chapter_id=chapter_id,
                    chapter_title=chapter_title,
                    label=point.label,
                    kind=point.kind,
                    index=position,
                    total=len(points),
                )
            self._chapter_update(chapter_id, task_index=position,
                                 task_kind=point.kind, progress=0)
            self._current_url = self._url(site)
            outcome = self._run_point(site, control, point, options,
                                      media_id=media_id, chapter_id=chapter_id)
            if media_id:
                self._media_settle(media_id, outcome)
        if site.is_chapter_finished():
            self._complete(store, progress, chapter_id, chapter_title)
        elif quiz_only:
            self._chapter_update(chapter_id, state="done", progress=100,
                                 message="本章习题已处理")
            # 习题模式下视频/文档本来就被用户排除，再报「章节未全部完成」
            # 只会让人以为答题失败。
            self._log("info", "本章习题已处理（其它任务点按设置未参与）：" + chapter_title)
        else:
            finished, total = chapter_completion(site)
            self._chapter_update(chapter_id, state="done", progress=100,
                                 message="已处理 %d/%d 个任务点" % (finished, total))
            self._log("warn", "章节未全部完成（%d/%d）：%s" % (finished, total, chapter_title))

    def _chapters(self, site: XuexitongPage) -> list[dict]:
        try:
            nodes = site.chapter_nodes()
        except XuexitongPageError:
            return []
        chapters: list[dict] = []
        for node in nodes:
            chapter_id = str(node.get("chapter_id") or node.get("id") or "").strip()
            if not chapter_id:
                continue
            chapters.append(dict(node, id=chapter_id))
        return chapters

    def _complete(self, store: Any, progress: Any, chapter_id: str, chapter_title: str) -> None:
        with self._progress_lock:
            progress.mark_completed(chapter_id)
            try:
                store.save(progress)
            except OSError:
                self._log("warn", "进度存档写入失败")
        self._bump("chapters_done")
        self._chapter_update(chapter_id, state="done", progress=100, message="章节已完成")
        self._log("info", "章节已完成：" + chapter_title)

    def _url(self, site: XuexitongPage) -> str:
        try:
            return str(site._url() or "")  # noqa: SLF001 - the engine owns the session
        except Exception:  # noqa: BLE001
            return ""

    # --- one task point ----------------------------------------------------
    @staticmethod
    def _task_wanted(kind: str, task_mode: str) -> bool:
        """按用户选的任务类型过滤；媒体任务永远不进入浏览器自动化。"""
        if task_mode == TASK_MODE_QUIZ:
            return kind in (KIND_QUIZ, KIND_PRACTICE)
        if task_mode == TASK_MODE_DOCUMENT:
            return kind == KIND_DOCUMENT
        return kind not in (KIND_VIDEO, KIND_AUDIO)

    def _run_point(self, site: XuexitongPage, control: TaskControl, point: Any,
                   options: dict[str, Any], *, media_id: str = "",
                   chapter_id: str = "") -> str:
        kind = point.kind
        label = str(point.label or "")
        task_mode = str(options.get("task_mode") or TASK_MODE_ALL)
        if not self._task_wanted(kind, task_mode):
            self._bump("skipped")
            return "skipped"
        try:
            blocker.dismiss_blockers(site._page)  # noqa: SLF001
        except Exception:  # noqa: BLE001
            pass
        # 习题页在 _do_quiz 里、拿到全局锁之后再打开：两个标签同时打开同一张
        # 试卷会被平台当成重复作答，页面也会互相覆盖答案。
        if point.tab_index and kind not in (KIND_QUIZ, KIND_PRACTICE):
            try:
                site.open_task_tab(point.tab_index)
            except XuexitongPageError:
                self._bump("skipped")
                return "skipped"
        try:
            if kind in (KIND_VIDEO, KIND_AUDIO):
                return self._do_video(site, control, options, label, media_id,
                                      chapter_id=chapter_id)
            if kind == KIND_DOCUMENT:
                return self._do_document(site, control, options, label,
                                         chapter_id=chapter_id)
            if kind in (KIND_QUIZ, KIND_PRACTICE):
                return self._do_quiz(site, control, options, label,
                                     chapter_id=chapter_id, tab_index=point.tab_index)
        except TaskAborted:
            raise
        except XuexitongPageError as exc:
            self._log("warn", "任务点失败 %s：%s" % (label, exc.code))
            self._bump("skipped")
            return "unsupported"
        except video.VideoError as exc:
            self._log("warn", "视频任务点失败 %s：%s" % (label, exc.code))
            self._bump("skipped")
            return "unsupported"
        self._bump("skipped")
        if kind == KIND_EXTERNAL:
            self._log("info", "外部链接任务点留待手动完成：" + label)
        elif kind == KIND_UNKNOWN:
            self._log("info", "无法识别的任务点留待手动完成：" + label)
        return "skipped"

    def _do_video(self, site: XuexitongPage, control: TaskControl, options: dict[str, Any],
                  label: str, media_id: str = "", *, chapter_id: str = "") -> str:
        if not options["auto_video"]:
            self._bump("skipped")
            return "skipped"
        page = site._page  # noqa: SLF001
        self._log("info", "开始播放：" + label)
        scanner = self._popup_scanner(page, control, options)
        ticks = [0]

        def on_tick(snapshot: dict) -> None:
            current = snapshot.get("position")
            duration = snapshot.get("duration")
            if isinstance(current, (int, float)) and isinstance(duration, (int, float)) and duration:
                percent = int(min(100.0, max(0.0, current / duration * 100.0)))
                self._chapter_update(chapter_id, progress=percent)
                self._media_progress(media_id, percent)
            ticks[0] += 1
            if scanner is None or ticks[0] % POPUP_EVERY_TICKS:
                return
            popup_page, popup_control, client, mode = scanner
            try:
                result = handle_popup_quiz(popup_page, popup_control, client, mode=mode)
            except TaskAborted:
                raise
            except Exception:  # noqa: BLE001 - a popup must never abort playback
                return
            if result.get("handled"):
                self._log("info", "视频弹题已作答（%s）" % (result.get("reason") or "handled"))

        outcome = video.play_to_end(
            page, control,
            speed=float(options["playback_speed"]),
            on_tick=on_tick,
        )
        if outcome == "completed":
            self._bump("tasks_done")
            self._chapter_update(chapter_id, progress=100)
            self._log("info", "视频已完成：" + label)
        elif outcome == "left":
            self._log("warn", "页面已切换到其它章节：" + label)
        else:
            self._bump("skipped")
        return outcome

    def _popup_scanner(self, page: Any, control: TaskControl,
                       options: dict[str, Any]) -> Any:
        mode = options["quiz_mode"]
        if mode == QUIZ_MODE_OFF:
            return None
        settings = load_settings()
        if not settings.usable:
            return None
        return (page, control, AIClient(settings), mode)

    def _do_document(self, site: XuexitongPage, control: TaskControl, options: dict[str, Any],
                     label: str, *, chapter_id: str = "") -> str:
        if not options["auto_document"]:
            self._bump("skipped")
            return "skipped"
        self._log("info", "开始阅读文档：" + label)
        outcome = document.handle_document(  # noqa: SLF001
            site._page, control,
            on_progress=lambda percent: self._on_document_progress(percent, chapter_id))
        if outcome == "scrolled":
            self._bump("tasks_done")
            self._chapter_update(chapter_id, progress=100)
            self._log("info", "文档已读完：" + label)
        elif outcome == "left":
            self._log("warn", "页面已切换到其它章节：" + label)
        else:
            self._bump("skipped")
        return outcome

    def _on_document_progress(self, percent: int, chapter_id: str = "") -> None:
        if chapter_id:
            self._chapter_update(chapter_id, progress=int(percent))
        else:
            self._update(task_progress=int(percent))

    def _course_name(self) -> str:
        try:
            return str(getattr(self, "_course_title", "") or "")
        except Exception:
            return ""

    def _do_quiz(self, site: XuexitongPage, control: TaskControl, options: dict[str, Any],
                 label: str, *, chapter_id: str = "", tab_index: int = 0) -> str:
        mode = options["quiz_mode"]
        if mode == QUIZ_MODE_OFF:
            self._log("info", "测验/练习任务点未启用自动作答：" + label)
            self._bump("skipped")
            return "skipped"
        settings = load_settings()
        if not settings.usable:
            self._log("warn", "尚未配置 AI 通道，测验/练习留待手动完成：" + label)
            self._bump("skipped")
            return "skipped"
        client = AIClient(settings)
        self._log("info", "正在作答：" + label)
        with self._quiz_lock:
            if tab_index:
                try:
                    site.open_task_tab(int(tab_index))
                except XuexitongPageError as exc:
                    self._log("warn", "习题任务点无法打开（%s）：%s" % (exc.code, label))
                    self._bump("skipped")
                    return "skipped"
            result = answer_chapter_quiz(  # noqa: SLF001
                site._page, control, client, mode=mode,
                course=self._course_name(), course_id=self._course_id, chapter=label)
        paper = str(result.get("paper") or "")
        if paper:
            self._log("info", "题目已抓取为 Markdown：" + paper)
        status = str(result.get("status") or "")
        if status in ("answered", "submitted"):
            self._bump("tasks_done")
            self._bump("quizzes_done")
            self._chapter_update(chapter_id, progress=100)
            reason = str(result.get("reason") or "")
            if reason == "save_unavailable":
                self._log("warn", "答案已填写，但未找到「暂时保存」按钮，请手动保存：" + label)
            else:
                self._log("info", "测验/练习已作答（%s）：%s" % (reason or status, label))
            return "answered"
        reason = str(result.get("reason") or "")
        self._log("warn", "测验/练习未作答（%s）：%s" % (reason or status or "unsupported", label))
        self._bump("skipped")
        return "skipped"
