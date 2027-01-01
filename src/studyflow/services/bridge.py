"""Versioned JSON-lines local IPC for the packaged Tauri sidecar.

Only the Xuexitong platform is served here. The operation names are the contract with
src-tauri/src/lib.rs: its allow-list is fail-closed, so an operation that is not
listed below is also rejected on the Rust side, and an operation listed here but
missing there never reaches this process.

Errors have fixed public codes. Private credentials, raw upstream payloads and
identifiers never appear in logs or error output.
"""
from __future__ import annotations

import atexit
import json
import re
import sys
import threading
from contextlib import redirect_stdout
from typing import Any
from urllib.parse import urlsplit

from studyflow.core import paths as core_paths
from studyflow.platforms.xuexitong.adapter import XuexitongAdapter
from studyflow.platforms.xuexitong import credentials as xuexitong_credentials
from studyflow.platforms.xuexitong import settings as xuexitong_settings
from studyflow.platforms.xuexitong.browser import ai as xuexitong_ai
from studyflow.platforms.xuexitong.browser import cdp as browser_cdp
from studyflow.platforms.xuexitong.browser import engine as automation_engine
from studyflow.platforms.xuexitong.browser import launcher as browser_launcher
from studyflow.platforms.xuexitong.browser import course_cleanup
from studyflow.platforms.xuexitong.browser import paper as quiz_paper
from studyflow.platforms.xuexitong.browser import progress as xuexitong_progress
from studyflow.platforms.xuexitong.browser import quiz_action
from studyflow.services import consent as consent_store
from studyflow.services import update_manager
from studyflow.services import xuexitong_login
from studyflow.services import xuexitong_heartbeat_bridge

MAX_LINE = 600000
ADAPTERS = {"xuexitong": XuexitongAdapter()}

#: A course key is the composite "courseId:classId:cpi" triple, never free text.
COURSE_KEY = re.compile(r"[0-9]{1,24}:[0-9]{1,24}:[0-9]{1,24}")
CHAPTER_ID = re.compile(r"[0-9]{1,24}")
RUN_ID = re.compile(r"[0-9a-fA-F]{1,64}")

#: Only Chaoxing hosts may be opened in the user's browser by request.
ALLOWED_HOSTS = ("chaoxing.com",)

_ENGINE: automation_engine.AutomationEngine | None = None
_ENGINE_ACCOUNT = ""
_ENGINE_LOCK = threading.Lock()


def _shutdown() -> None:
    if _ENGINE is not None:
        try:
            _ENGINE.stop()
        except Exception:  # noqa: BLE001 - shutdown must never raise
            pass


atexit.register(_shutdown)


def _safe_host(url: str) -> str:
    """Return "" when the URL may be opened, else a stable error code."""
    if not isinstance(url, str) or not 0 < len(url) <= 2048:
        return "INVALID_REQUEST"
    if any(char in url for char in ("\r", "\n", "\x00")):
        return "INVALID_REQUEST"
    try:
        parts = urlsplit(url)
    except ValueError:
        return "INVALID_REQUEST"
    if parts.scheme != "https" or not parts.hostname:
        return "INVALID_REQUEST"
    if parts.username or parts.password:
        return "INVALID_REQUEST"
    host = parts.hostname.lower()
    if not any(host == allowed or host.endswith("." + allowed) for allowed in ALLOWED_HOSTS):
        return "INVALID_REQUEST"
    return ""


def _account_fingerprint() -> str:
    """Progress must never resume another account's chapters; "" means unknown."""
    try:
        cookie = xuexitong_credentials.load()
    except Exception:  # noqa: BLE001 - a missing store is not an error here
        return ""
    return xuexitong_progress.account_fingerprint(cookie) if cookie else ""


def _engine() -> automation_engine.AutomationEngine:
    """One engine per account; a live run is never swapped out from under itself."""
    global _ENGINE, _ENGINE_ACCOUNT
    account = _account_fingerprint() or "local"
    with _ENGINE_LOCK:
        live = _ENGINE is not None and _ENGINE.state in (
            automation_engine.STATE_RUNNING, automation_engine.STATE_PAUSED,
            automation_engine.STATE_STOPPING)
        if _ENGINE is None or (account != _ENGINE_ACCOUNT and not live):
            _ENGINE = automation_engine.AutomationEngine(account=account)
            _ENGINE_ACCOUNT = account
        return _ENGINE


def _browser_payload(status: dict[str, Any] | None = None) -> dict[str, Any]:
    data = status if isinstance(status, dict) else browser_launcher.status(browser_cdp.DEFAULT_PORT)
    return {
        "running": bool(data.get("running")),
        "port": int(data.get("port") or browser_cdp.DEFAULT_PORT),
        "url": data.get("url") or None,
        "browser": data.get("browser") or None,
        "profile_dir": str(data.get("profile_dir") or ""),
        "installed": bool(data.get("installed", True)),
        "message": str(data.get("message") or ""),
    }


def _course_payload(course):
    payload = {
        "platform": course.platform.value, "course_id": course.course_id, "title": course.title,
        "progress_percent": course.progress_percent, "course_type": course.course_type,
        "stale": course.stale, "progress_evidence": course.progress_evidence,
        "verified_at": course.verified_at, "cover_url": course.cover_url,
    }
    # Optional marker is exposed only when provided by a verified account adapter.
    if course.session_marker is not None:
        payload["session_marker"] = course.session_marker
    if course.progress_metric is not None:
        payload["progress_metric"] = course.progress_metric
    return payload


def _ok(request_id: Any, data: Any) -> dict[str, Any]:
    return {"id": request_id, "ok": True, "data": data}


def _fail(request_id: Any, code: str) -> dict[str, Any]:
    return {"id": request_id, "ok": False, "error": code}


def _automation_start(engine: automation_engine.AutomationEngine, request: dict[str, Any]) -> dict[str, Any]:
    course_id = request.get("course_id")
    chapter_id = request.get("chapter_id")
    course_title = request.get("course_title")
    if not isinstance(course_id, str) or not COURSE_KEY.fullmatch(course_id):
        return {"error": "INVALID_REQUEST"}
    if chapter_id is not None and (not isinstance(chapter_id, str)
                                   or not CHAPTER_ID.fullmatch(chapter_id)):
        return {"error": "INVALID_REQUEST"}
    if course_title is not None and (not isinstance(course_title, str) or len(course_title) > 200):
        return {"error": "INVALID_REQUEST"}
    options = request.get("options")
    if options is not None and not isinstance(options, dict):
        return {"error": "INVALID_REQUEST"}
    try:
        return {"data": engine.start({"course_id": course_id, "course_title": course_title or "",
                                      "chapter_id": chapter_id or "",
                                      "options": options or {}})}
    except automation_engine.EngineError as exc:
        return {"error": exc.code}
    except Exception:  # Never expose implementation detail or break JSONL on start.
        return {"error": automation_engine.ERROR_AUTOMATION_FAILED}


def dispatch(request: dict[str, Any]) -> dict[str, Any]:
    request_id = request.get("id")
    if not isinstance(request_id, str) or not 0 < len(request_id) <= 128:
        return {"id": None, "ok": False, "error": "INVALID_REQUEST"}
    if request.get("version") != 1:
        return _fail(request_id, "UNSUPPORTED_VERSION")
    operation = request.get("operation")

    if operation in ("updates.settings.get", "updates.settings.save", "updates.check",
                     "updates.download", "updates.changelog", "updates.latest", "updates.sources"):
        try:
            if operation == "updates.latest":
                data = update_manager.latest()
            elif operation == "updates.sources":
                data = update_manager.sources()
            elif operation == "updates.settings.get":
                data = update_manager.preferences()
            elif operation == "updates.settings.save":
                data = update_manager.save_preferences(request.get("settings"))
            elif operation == "updates.check":
                data = update_manager.check(request.get("current_version"))
            elif operation == "updates.changelog":
                data = update_manager.changelog(request.get("current_version"),
                                                request.get("previous_version"),
                                                request.get("history"))
            else:
                data = update_manager.download(request.get("current_version"),
                                               request.get("release_version"))
            return _ok(request_id, data)
        except update_manager.updater.UpdateError as exc:
            return _fail(request_id, exc.code)
        except ValueError:
            return _fail(request_id, "INVALID_UPDATE_SETTINGS")
        except OSError:
            return _fail(request_id, "UPDATE_STORAGE_FAILED")
        except Exception:
            return _fail(request_id, "UPDATE_FAILED")

    if operation in ("studyflow.consent.status", "studyflow.consent.accept"):
        try:
            data = consent_store.status() if operation.endswith("status") else consent_store.accept()
            return _ok(request_id, data)
        except OSError:
            return _fail(request_id, "CONSENT_STORAGE_FAILED")
        except Exception:
            return _fail(request_id, "CONSENT_UNAVAILABLE")

    if operation in ("questionbank.providers", "questionbank.tokens.list",
                     "questionbank.tokens.add", "questionbank.tokens.select",
                     "questionbank.tokens.remove", "questionbank.tokens.import",
                     "questionbank.tokens.rotation", "questionbank.tokens.check",
                     "questionbank.query"):
        from studyflow.services import question_bank as bank
        try:
            if operation in ("questionbank.providers", "questionbank.tokens.list"):
                data = bank.list_tokens()
            elif operation == "questionbank.tokens.add":
                data = bank.add_token(request.get("provider_id"),
                                      request.get("label"), request.get("token"))
            elif operation == "questionbank.tokens.import":
                data = bank.import_tokens(request.get("provider_id"), request.get("lines"))
            elif operation == "questionbank.tokens.rotation":
                data = bank.set_rotation(request.get("provider_id"), request.get("mode"))
            elif operation == "questionbank.tokens.check":
                data = bank.check_token(request.get("token_id"), request.get("include_quota", False))
            elif operation == "questionbank.tokens.select":
                data = bank.select_token(request.get("token_id"))
            elif operation == "questionbank.query":
                data = bank.query_question(request.get("provider_id"),
                                           request.get("question"), request.get("token_id"))
            else:
                data = bank.remove_token(request.get("token_id"))
            return _ok(request_id, data)
        except bank.QuestionBankError as exc:
            return _fail(request_id, exc.code)
        except Exception:
            # No question content, upstream request URL or token in errors.
            return _fail(request_id, "QUESTIONBANK_UNAVAILABLE")

    if operation == "ping":
        return _ok(request_id, {"version": 1, "service": "studyflow"})

    if operation == "platform.status":
        try:
            info = ADAPTERS["xuexitong"].connection_info()
            data = [{"platform": "xuexitong", "connected": bool(info.connected),
                     "message": info.message}]
        except Exception:
            data = [{"platform": "xuexitong", "connected": False, "message": "平台状态检测失败"}]
        return _ok(request_id, data)

    if operation == "courses.list":
        platform = request.get("platform")
        if not isinstance(platform, str) or platform not in ADAPTERS:
            return _fail(request_id, "UNKNOWN_PLATFORM")
        try:
            courses = ADAPTERS[platform].list_courses(force=request.get("refresh") is True)
        except Exception:
            return _fail(request_id, "PLATFORM_NOT_READY")
        return _ok(request_id, [_course_payload(course) for course in courses])

    if operation in ("xuexitong.chapters.list", "xuexitong.chapter.tasks",
                    "xuexitong.course.pending"):
        course_key = request.get("course_id")
        if not isinstance(course_key, str) or not COURSE_KEY.fullmatch(course_key):
            return _fail(request_id, "INVALID_REQUEST")
        try:
            if operation == "xuexitong.chapters.list":
                return _ok(request_id, ADAPTERS["xuexitong"].list_chapters(course_key))
            if operation == "xuexitong.course.pending":
                return _ok(request_id, ADAPTERS["xuexitong"].pending_tasks(course_key))
            chapter_id = request.get("chapter_id")
            if not isinstance(chapter_id, str) or not CHAPTER_ID.fullmatch(chapter_id):
                return _fail(request_id, "INVALID_REQUEST")
            return _ok(request_id, ADAPTERS["xuexitong"].list_chapter_tasks(course_key, chapter_id))
        except ValueError:
            return _fail(request_id, "INVALID_REQUEST")
        except Exception:
            return _fail(request_id, "PLATFORM_NOT_READY")

    if operation == "xuexitong.settings.get":
        try:
            return _ok(request_id, xuexitong_settings.read())
        except Exception:
            return _fail(request_id, "XUEXITONG_SETTINGS_UNAVAILABLE")
    if operation == "xuexitong.settings.save":
        try:
            return _ok(request_id, xuexitong_settings.save(request.get("settings")))
        except ValueError:
            return _fail(request_id, "INVALID_XUEXITONG_SETTINGS")
        except Exception:
            return _fail(request_id, "XUEXITONG_SETTINGS_UNAVAILABLE")

    if operation in ("xuexitong.cache.get", "xuexitong.cache.clear"):
        try:
            base = core_paths.install_root()
            data = (quiz_paper.cache_status(base) if operation.endswith(".get")
                    else quiz_paper.clear_cache(base))
            return _ok(request_id, data)
        except Exception:
            return _fail(request_id, "XUEXITONG_CACHE_UNAVAILABLE")

    if operation == "xuexitong.cleanup.status":
        course_key = request.get("course_id")
        if not isinstance(course_key, str) or not COURSE_KEY.fullmatch(course_key):
            return _fail(request_id, "INVALID_REQUEST")
        return _ok(request_id, course_cleanup.status(course_key))

    if operation in ("xuexitong.session.configure", "xuexitong.session.clear"):
        xuexitong_login.cancel_pending_qr()
        # A new login must not inherit the previous account's in-flight work.
        if not xuexitong_heartbeat_bridge.reset_for_credentials_change():
            return _fail(request_id, "XUEXITONG_TASK_STOP_TIMEOUT")
        if operation == "xuexitong.session.clear":
            try:
                xuexitong_credentials.clear()
                xuexitong_login.session_handoff.clear()
                return _ok(request_id, {"cleared": True})
            except Exception:
                return _fail(request_id, "XUEXITONG_CREDENTIAL_STORAGE_FAILED")
        try:
            xuexitong_credentials.save(request.get("cookie"))
            xuexitong_login.session_handoff.clear()
            return _ok(request_id, {"saved": True})
        except ValueError:
            return _fail(request_id, "INVALID_XUEXITONG_COOKIE")
        except Exception:
            return _fail(request_id, "XUEXITONG_CREDENTIAL_STORAGE_FAILED")

    # The native shell sends this privately after checking its owned official
    # WebView. It is deliberately absent from the JS-callable IPC allowlist.
    if operation == "xuexitong.session.native.accept":
        try:
            return _ok(request_id, xuexitong_login.accept_native_session(request.get("cookies"), view=request.get("view")))
        except xuexitong_login.browser_login.LoginError as error:
            return _fail(request_id, error.code)
        except Exception:
            return _fail(request_id, "XUEXITONG_CREDENTIAL_STORAGE_FAILED")

    if operation == "xuexitong.session.login":
        try:
            return _ok(request_id, xuexitong_login.sign_in(
                request.get("phone"),
                request.get("password"),
                remember=request.get("remember") is True,
                force=request.get("force") is True,
            ))
        except xuexitong_login.browser_login.LoginError as error:
            return _fail(request_id, error.code)
        except browser_cdp.CDPError as error:
            return _fail(request_id, error.code)
        except ValueError:
            return _fail(request_id, "INVALID_XUEXITONG_LOGIN")
        except Exception:
            return _fail(request_id, "XUEXITONG_LOGIN_FAILED")

    if operation == "xuexitong.session.login.saved":
        try:
            return _ok(request_id, xuexitong_login.sign_in_saved())
        except xuexitong_login.browser_login.LoginError as error:
            return _fail(request_id, error.code)
        except browser_cdp.CDPError as error:
            return _fail(request_id, error.code)
        except Exception:
            return _fail(request_id, "XUEXITONG_LOGIN_FAILED")

    if operation == "xuexitong.session.account":
        try:
            return _ok(request_id, xuexitong_login.account_payload())
        except Exception:
            return _fail(request_id, "XUEXITONG_CREDENTIAL_STORAGE_FAILED")

    if operation == "xuexitong.session.profile":
        try:
            return _ok(request_id, xuexitong_login.profile_payload(
                refresh=request.get("refresh") is True,
            ))
        except xuexitong_login.browser_login.LoginError as error:
            return _fail(request_id, error.code)
        except browser_cdp.CDPError as error:
            return _fail(request_id, error.code)
        except Exception:
            return _fail(request_id, "XUEXITONG_CREDENTIAL_STORAGE_FAILED")

    if operation == "xuexitong.session.qr.start":
        try:
            return _ok(request_id, xuexitong_login.qr_start())
        except browser_cdp.CDPError as error:
            return _fail(request_id, error.code)
        except Exception:
            return _fail(request_id, "XUEXITONG_QR_UNAVAILABLE")

    if operation in ("xuexitong.session.qr.poll", "xuexitong.session.qr.cancel"):
        attempt_id = request.get("attempt_id")
        if not xuexitong_login.valid_attempt_id(attempt_id):
            return _fail(request_id, "INVALID_REQUEST")
        try:
            if operation.endswith(".cancel"):
                return _ok(request_id, xuexitong_login.qr_cancel(attempt_id))
            return _ok(request_id, xuexitong_login.qr_poll(attempt_id))
        except xuexitong_login.browser_login.LoginError as error:
            return _fail(request_id, error.code)
        except browser_cdp.CDPError as error:
            return _fail(request_id, error.code)
        except Exception:
            return _fail(request_id, "XUEXITONG_QR_UNAVAILABLE")

    # Private worker shutdown operation, not accepted from the desktop UI.
    if operation == "xuexitong.session.qr.shutdown":
        xuexitong_login.cancel_pending_qr()
        _shutdown()
        browser_launcher.close_temporary()
        return _ok(request_id, {"closed": True})

    if operation == "xuexitong.quiz.answer":
        return _quiz_answer_operation(request, request_id)

    heartbeat = xuexitong_heartbeat_bridge.dispatch(operation, request)
    if heartbeat is not None:
        if heartbeat.get("ok") is True:
            return _ok(request_id, heartbeat)
        return _fail(request_id, str(heartbeat.get("error") or "XUEXITONG_INTERNAL_ERROR"))

    if operation.startswith("xuexitong.browser."):
        return _browser_operation(operation, request, request_id)
    if operation.startswith("xuexitong.automation."):
        return _automation_operation(operation, request, request_id)
    if operation in ("xuexitong.ai.settings.get", "xuexitong.ai.settings.save",
                     "xuexitong.ai.models.list", "xuexitong.ai.test"):
        return _ai_settings_operation(operation, request, request_id)

    return _fail(request_id, "UNKNOWN_OPERATION")


def _quiz_answer_operation(request: dict[str, Any], request_id: Any) -> dict[str, Any]:
    """One-shot answer of the open page; never a run, never navigation."""
    mode = request.get("mode", quiz_action.MODE_ASSIST)
    if mode not in quiz_action.MODES:
        return _fail(request_id, "INVALID_REQUEST")
    try:
        # The button reads the paper first; only a page it cannot read is handed to the
        # vision agent, so the cheap exact path always gets the first try.
        return _ok(request_id, quiz_action.answer_or_operate(mode=mode))
    except quiz_action.QuizActionError as error:
        return _fail(request_id, error.code)
    except xuexitong_ai.AIError as error:
        return _fail(request_id, str(error))
    except browser_cdp.CDPError as error:
        return _fail(request_id, error.code)
    except Exception:
        return _fail(request_id, "XUEXITONG_QUIZ_UNAVAILABLE")


def _browser_operation(operation: str, request: dict[str, Any], request_id: Any) -> dict[str, Any]:
    try:
        if operation == "xuexitong.browser.status":
            return _ok(request_id, _browser_payload())
        if operation == "xuexitong.browser.launch":
            url = request.get("url")
            if url is not None:
                invalid = _safe_host(url)
                if invalid:
                    return _fail(request_id, invalid)
                target = url
            else:
                target = automation_engine.START_URL
            return _ok(request_id, _browser_payload(browser_launcher.launch(target)))
        if operation == "xuexitong.browser.open":
            url = request.get("url")
            invalid = _safe_host(url)
            if invalid:
                return _fail(request_id, invalid)
            result = browser_launcher.open_url(url)
            return _ok(request_id, {"opened": bool(result.get("opened"))})
        if operation == "xuexitong.browser.close":
            browser_launcher.close()
            return _ok(request_id, {"closed": True})
        if operation == "xuexitong.browser.login_check":
            return _ok(request_id, {"logged_in": browser_launcher.login_state()})
    except browser_cdp.CDPError as exc:
        return _fail(request_id, getattr(exc, "code", "BROWSER_UNAVAILABLE"))
    except Exception:
        return _fail(request_id, "BROWSER_UNAVAILABLE")
    return _fail(request_id, "UNKNOWN_OPERATION")


def _automation_operation(operation: str, request: dict[str, Any],
                          request_id: Any) -> dict[str, Any]:
    try:
        engine = _engine()
    except Exception:
        return _fail(request_id, automation_engine.ERROR_AUTOMATION_FAILED)
    if operation == "xuexitong.automation.start":
        started = _automation_start(engine, request)
        if "error" in started:
            return _fail(request_id, started["error"])
        return _ok(request_id, started["data"])
    if operation == "xuexitong.automation.status":
        return _ok(request_id, engine.status())
    if operation in ("xuexitong.automation.pause", "xuexitong.automation.resume",
                     "xuexitong.automation.stop"):
        run_id = request.get("run_id")
        if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id) or "graceful" in request:
            return _fail(request_id, "XUEXITONG_RUN_ID_REQUIRED")
        try:
            if operation.endswith("pause"):
                state = engine.pause(run_id)
            elif operation.endswith("resume"):
                state = engine.resume(run_id)
            else:
                state = engine.stop(run_id)
        except automation_engine.EngineError as exc:
            return _fail(request_id, exc.code)
        return _ok(request_id, {"state": state})
    if operation == "xuexitong.automation.logs":
        limit = request.get("limit", 30)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            return _fail(request_id, "INVALID_REQUEST")
        return _ok(request_id, engine.logs(limit))
    return _fail(request_id, "UNKNOWN_OPERATION")


def _ai_payload(settings: Any) -> dict[str, Any]:
    """Contract payload; the UI reads has_key, the client reports has_api_key."""
    payload = dict(settings.as_payload())
    payload["has_key"] = bool(payload.get("has_api_key"))
    return payload


def _ai_settings_operation(operation: str, request: dict[str, Any],
                           request_id: Any) -> dict[str, Any]:
    try:
        if operation == "xuexitong.ai.settings.get":
            return _ok(request_id, _ai_payload(xuexitong_ai.load_settings()))
        if operation == "xuexitong.ai.models.list":
            provider = request.get("provider")
            if not isinstance(provider, dict):
                return _fail(request_id, "INVALID_REQUEST")
            return _ok(request_id, {"models": xuexitong_ai.discover_models(provider)})
        if operation == "xuexitong.ai.test":
            provider = request.get("provider")
            if not isinstance(provider, dict):
                return _fail(request_id, "INVALID_REQUEST")
            return _ok(request_id, xuexitong_ai.test_connection(provider))
        settings = request.get("settings")
        if not isinstance(settings, dict):
            return _fail(request_id, "INVALID_REQUEST")
        return _ok(request_id, _ai_payload(xuexitong_ai.save_settings(settings)))
    except (ValueError, TypeError):
        return _fail(request_id, "INVALID_XUEXITONG_AI_SETTINGS")
    except xuexitong_ai.AIError as exc:
        return _fail(request_id, exc.code)
    except Exception:
        return _fail(request_id, "XUEXITONG_AI_UNAVAILABLE")


def main(protocol_output=None) -> int:
    # stdout is a machine-readable JSONL channel. Business modules may still
    # print diagnostics, but those must never be mixed into the protocol.
    output = protocol_output if protocol_output is not None else sys.stdout
    for raw in sys.stdin.buffer:
        try:
            if len(raw) > MAX_LINE:
                raise ValueError("oversized")
            req = json.loads(raw)
            if not isinstance(req, dict):
                raise ValueError("invalid")
            with redirect_stdout(sys.stderr):
                result = dispatch(req)
        except (ValueError, UnicodeDecodeError, TypeError):
            result = {"id": None, "ok": False, "error": "INVALID_REQUEST"}
        output.write(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n")
        output.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
