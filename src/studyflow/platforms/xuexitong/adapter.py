"""Real Xuexitong course, chapter and video task discovery.

The adapter returns no preview courses. Authentication stays in Windows
Credential Manager; video tokens are kept inside the packaged Python process.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import re
import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit

import requests
from bs4 import BeautifulSoup

from studyflow.core.models import Course, Platform
from studyflow.core.platform_api import ConnectionInfo
from studyflow.core.text import clean_course_title, clean_display_text
from . import credentials
from .taskparse import (CATALOG_KINDS, extract_marg_payload, iter_attachments,
                        iter_media_cards, normalize_card_fields)

COURSES_URL = "https://mooc2-ans.chaoxing.com/mooc2-ans/visit/courselistdata"
CHAPTERS_URL = "https://mooc2-ans.chaoxing.com/mooc2-ans/mycourse/studentcourse"
CARDS_URL = "https://mooc1.chaoxing.com/mooc-ans/knowledge/cards"
STATUS_URL = "https://mooc1.chaoxing.com/ananas/status/"
COURSE_ROOT_CACHE_TTL = 5 * 60
COURSE_FOLDER_MAX_WORKERS = 6


@dataclass(frozen=True)
class VideoTask:
    course_key: str
    chapter_id: str
    chapter: str
    title: str
    clazz_id: str
    course_id: str
    cpi: str
    job_id: str
    object_id: str
    other_info: str
    duration: int
    initial_seconds: int
    dtoken: str
    rt: float
    face_enc: str = ""
    att_duration_enc: str = ""
    dtype: str = "Video"


def _session(cookies: dict[str, str] | None = None) -> requests.Session:
    cookies = credentials.load() if cookies is None else cookies
    if not cookies:
        raise RuntimeError("XUEXITONG_SESSION_MISSING")
    session = requests.Session()
    session.cookies.update(cookies)
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
        "Accept": "text/html,application/json,*/*",
        "Referer": "https://mooc2-ans.chaoxing.com/mooc2-ans/visit/interaction",
    })
    return session


def _checked(response: requests.Response) -> str:
    if response.status_code != 200 or response.is_redirect:
        raise RuntimeError("XUEXITONG_RESPONSE_UNAVAILABLE")
    body = response.text
    # An HTML login page must never be mistaken for an authenticated empty course list.
    if "passport2.chaoxing.com" in body or "login.chaoxing.com" in body:
        raise RuntimeError("XUEXITONG_SESSION_EXPIRED")
    return body


def _course_ids(course_key: str) -> tuple[str, str, str]:
    if not isinstance(course_key, str) or not re.fullmatch(r"[0-9]{1,24}:[0-9]{1,24}:[0-9]{1,24}", course_key):
        raise ValueError("INVALID_XUEXITONG_COURSE")
    return tuple(course_key.split(":"))


# Match the CSP and IPC cover contract; do not upgrade arbitrary HTTP origins.
_COVER_HTTP_HOST = "p.ananas.chaoxing.com"
_COVER_AUTHORITY = re.compile(
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.?(?::[0-9]+)?", re.ASCII | re.IGNORECASE,
)
_COVER_MARKERS = ".course-cover, .course-img, .course-image, .cover, .Mcon1img"
_COVER_BACKGROUND_URL = re.compile(
    r"""(?:^|;)\s*background(?:-image)?\s*:\s*url\(\s*(?:"([^"]+)"|'([^']+)'|([^'"\s()]+))\s*\)""",
    re.IGNORECASE,
)


def _absolute_image(value: str) -> str:
    """Return a displayable HTTPS image URL, or empty for unsupported inputs."""
    url = value.strip(" ")
    if url.startswith("//"):
        url = "https:" + url
    if not url.lower().startswith(("https://", "http://")) or re.search(
        r"[\s\x00-\x1f\x7f\x85\ufeff\ud800-\udfff<>\"'\\]|%(?![a-fA-F0-9]{2})", url
    ):
        return ""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return ""
    if not _COVER_AUTHORITY.fullmatch(parts.netloc) or not parts.path.lstrip("/") or port == 0:
        return ""
    if parts.scheme == "http":
        if parts.hostname != _COVER_HTTP_HOST or port not in (None, 80):
            return ""
        url = parts._replace(scheme="https", netloc=_COVER_HTTP_HOST).geturl()
    else:
        url = "https://" + url[len("https://"):]
    # The frontend IPC accepts at most 500 UTF-16 units after the scheme.
    return url if len(url[len("https://"):].encode("utf-16-le")) <= 1000 else ""


def _cover_background(node: Any) -> str:
    for match in _COVER_BACKGROUND_URL.finditer(str(node.get("style") or "")):
        url = _absolute_image(next(group for group in match.groups() if group is not None))
        if url:
            return url
    return ""


def _embedded_marg(text: str) -> dict[str, Any] | None:
    """Decode a JSON object assigned to mArg without truncating nested braces.

    Delegates to the shared parser so chapter cards and video tasks use the
    exact same extraction rules (see taskparse.py).
    """
    return extract_marg_payload(text)


class XuexitongAdapter:
    def __init__(self) -> None:
        self._course_cache_lock = threading.RLock()
        self._course_root_cache: tuple[str, float, str] | None = None
        self._course_root_inflight: dict[str, concurrent.futures.Future[str]] = {}

    @staticmethod
    def _session_key(cookies: dict[str, str] | None) -> str | None:
        if not cookies:
            return None
        material = json.dumps(sorted(cookies.items()), ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    @classmethod
    def _session_snapshot(cls) -> tuple[dict[str, str], str]:
        cookies = credentials.load()
        if not cookies:
            raise RuntimeError("XUEXITONG_SESSION_MISSING")
        session_key = cls._session_key(cookies)
        assert session_key is not None
        return cookies, session_key

    def _drop_course_cache(self, session_key: str | None = None) -> None:
        with self._course_cache_lock:
            if self._course_root_cache is None or session_key is None or self._course_root_cache[0] == session_key:
                self._course_root_cache = None

    def connection_info(self) -> ConnectionInfo:
        try:
            stored = credentials.load()
        except credentials.SessionStorageError:
            return ConnectionInfo(Platform.XUEXITONG, False, "本机登录凭据存储异常，请检查用户权限")
        if stored is None:
            return ConnectionInfo(Platform.XUEXITONG, False, "未导入学习通登录会话")
        try:
            # This remains a live session check. A successful root response is
            # handed to the immediately following courses.list call instead of
            # being fetched a second time.
            self._course_html(force=True, snapshot=self._session_snapshot())
            return ConnectionInfo(Platform.XUEXITONG, True, "学习通课程接口已响应")
        except Exception:
            return ConnectionInfo(Platform.XUEXITONG, False, "会话失效或课程接口不可用")

    def _course_html(self, *, force: bool = False,
                     snapshot: tuple[dict[str, str], str] | None = None) -> str:
        cookies, session_key = snapshot or self._session_snapshot()
        now = time.monotonic()
        with self._course_cache_lock:
            cached = self._course_root_cache
            if force and cached and cached[0] == session_key:
                # A manual/status-forced read must not leave an older result
                # visible to a concurrent normal read while it is in flight.
                self._course_root_cache = None
                cached = None
            if not force and cached and cached[0] == session_key and now - cached[1] < COURSE_ROOT_CACHE_TTL:
                return cached[2]
            # A forced read bypasses the completed cache, but still joins an
            # already-running read for the same account instead of duplicating it.
            pending = self._course_root_inflight.get(session_key)
            if pending is None:
                pending = concurrent.futures.Future()
                self._course_root_inflight[session_key] = pending
                owner = True
            else:
                owner = False
        if not owner:
            return pending.result()
        try:
            with _session(cookies) as session:
                response = session.post(COURSES_URL, data={
                    "courseType": 1, "courseFolderId": 0, "query": "", "superstarClass": 0,
                }, timeout=(5, 12), allow_redirects=False)
                html = _checked(response)
            with self._course_cache_lock:
                self._course_root_cache = (session_key, time.monotonic(), html)
                self._course_root_inflight.pop(session_key, None)
                pending.set_result(html)
            return html
        except BaseException as error:
            with self._course_cache_lock:
                self._course_root_inflight.pop(session_key, None)
                # Do not let a failed forced read resurrect same-session data.
                # A newer cache for another account must remain untouched.
                if self._course_root_cache and self._course_root_cache[0] == session_key:
                    self._course_root_cache = None
                pending.set_exception(error)
            raise

    @staticmethod
    def _cover_url(item: Any) -> str:
        """Read cover markup before considering unlabelled course-link images."""
        def image_url(node: Any) -> str:
            for attr in ("data-src", "data-original", "src", "imagedata"):
                url = _absolute_image(str(node.get(attr) or ""))
                if url:
                    return url
            return ""

        for cover in item.select(_COVER_MARKERS):
            images = [cover] if cover.name == "img" else cover.select("img")
            for image in images:
                url = image_url(image)
                if url:
                    return url
            for node in [cover, *cover.select("[style]")]:
                url = _cover_background(node)
                if url:
                    return url

        url = _cover_background(item)
        if url:
            return url
        # Older/minimal cards may use no cover class. Consider the course entry link,
        # not arbitrary images elsewhere in the card (e.g. teacher avatars or badges).
        for link in item.select("a[href]"):
            if not re.search(r"(?:[?&])cpi=[0-9]+(?:&|$)", link["href"]):
                continue
            images = link.select("img")
            if len(images) == 1:
                url = image_url(images[0])
                if url:
                    return url
            url = _cover_background(link)
            if url:
                return url
        return ""

    @classmethod
    def _parse_courses(cls, html: str, seen: set[str]) -> list[Course]:
        """Parse only server-returned courses; deduplicate across folders."""
        soup = BeautifulSoup(html, "html.parser")
        courses: list[Course] = []
        for item in soup.select("div.course"):
            if item.select_one("a.not-open-tip,div.not-open-tip"):
                continue
            course_id = item.select_one("input.courseId")
            clazz_id = item.select_one("input.clazzId")
            course_name = item.select_one("span.course-name")
            link = item.select_one("a[href]")
            if not all((course_id, clazz_id, course_name, link)):
                continue
            cpi_match = re.search(r"(?:[?&])cpi=([0-9]+)(?:&|$)", link.get("href", ""))
            if not cpi_match:
                continue
            cid = course_id.get("value", "")
            clazz = clazz_id.get("value", "")
            cpi = cpi_match.group(1)
            key = f"{cid}:{clazz}:{cpi}"
            try:
                _course_ids(key)
            except ValueError:
                continue
            title = clean_course_title(course_name.get("title") or course_name.get_text(strip=True), 200)
            if not title or key in seen:
                continue
            seen.add(key)
            courses.append(Course(platform=Platform.XUEXITONG, course_id=key, title=title,
                                  cover_url=cls._cover_url(item)))
        return courses

    def list_courses(self, *, force: bool = False) -> list[Course]:
        """Include course-folder contents, not only the default root listing.

        A failed folder read is reported as an error instead of presenting an
        incomplete root-only list as a successful full course synchronization.
        """
        try:
            root_snapshot = self._session_snapshot()
        except RuntimeError as error:
            # Offline parser tests may inject _course_html and _session without
            # installing credentials. Production reads always have a snapshot.
            if str(error) != "XUEXITONG_SESSION_MISSING":
                raise
            root_snapshot = None
        if root_snapshot is None:
            folder_cookies, root_session_key = None, None
            html = self._course_html(force=True) if force else self._course_html()
        else:
            # One captured account snapshot is used for the root page and all
            # folder requests. The final key check only detects a later switch.
            folder_cookies, root_session_key = root_snapshot
            html = self._course_html(force=force, snapshot=root_snapshot)
        seen: set[str] = set()
        courses = self._parse_courses(html, seen)
        soup = BeautifulSoup(html, "html.parser")
        folder_ids: list[str] = []
        for item in soup.select("ul.file-list > li[fileid]"):
            folder_id = str(item.get("fileid", "")).strip()
            if (folder_id.isascii() and folder_id.isdecimal()
                    and 1 <= len(folder_id) <= 24 and folder_id not in folder_ids):
                folder_ids.append(folder_id)
        if len(folder_ids) > 50:
            raise RuntimeError("XUEXITONG_TOO_MANY_FOLDERS")
        if folder_ids:
            def read_folder(folder_id: str) -> list[Course]:
                # requests.Session is not shared between worker threads. Each
                # request uses the same captured account snapshot instead.
                session_factory = _session if folder_cookies is None else lambda: _session(folder_cookies)
                with session_factory() as session:
                    response = session.post(
                        COURSES_URL,
                        data={"courseType": 1, "courseFolderId": folder_id,
                              "query": "", "superstarClass": 0},
                        timeout=(5, 12), allow_redirects=False,
                    )
                    return self._parse_courses(_checked(response), set())

            workers = min(COURSE_FOLDER_MAX_WORKERS, len(folder_ids))
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
                folder_results = list(executor.map(read_folder, folder_ids))
            # Preserve server folder order while deduplicating in one thread.
            for folder_courses in folder_results:
                for course in folder_courses:
                    if course.course_id in seen:
                        continue
                    seen.add(course.course_id)
                    courses.append(course)
        # A credential switch during folder reads must never return mixed data.
        current_session_key = self._session_key(credentials.load()) if root_session_key is not None else None
        if root_session_key is not None and current_session_key != root_session_key:
            self._drop_course_cache(root_session_key)
            raise RuntimeError("XUEXITONG_SESSION_CHANGED")
        return courses

    @staticmethod
    def _chapter_catalog(course_key: str, session: requests.Session) -> BeautifulSoup:
        course_id, clazz_id, cpi = _course_ids(course_key)
        response = session.get(CHAPTERS_URL, params={
            "courseid": course_id, "clazzid": clazz_id, "cpi": cpi, "ut": "s",
        }, timeout=(5, 14), allow_redirects=False)
        return BeautifulSoup(_checked(response), "html.parser")

    @staticmethod
    def _parse_chapters(soup: BeautifulSoup) -> list[dict[str, Any]]:
        result = []
        seen = set()

        def add(item: Any, unit: str) -> None:
            node = item.select_one("div[id^=cur]")
            title_node = item.select_one("a.clicktitle")
            chapter_id = (node.get("id") or "")[3:] if node else ""
            if not chapter_id.isdigit() or chapter_id in seen:
                return
            seen.add(chapter_id)
            status = item.get_text(" ", strip=True)
            result.append({
                "id": chapter_id, "title": clean_display_text(
                    title_node.get_text(" ", strip=True) if title_node else f"章节 {len(result) + 1}", 180),
                "completed": "已完成" in status, "locked": "解锁" in status and "未解锁" in status,
                "unit": unit,
            })

        units = soup.select("div.chapter_unit")
        if units:
            for unit in units:
                heading = unit.select_one(".chapter_item .clicktitle")
                if heading is not None and heading.find_parent("li") is not None:
                    heading = None
                unit_title = clean_display_text(heading.get_text(" ", strip=True), 80) if heading else ""
                for item in unit.select("li"):
                    add(item, unit_title)
            return result
        for item in soup.select("div.chapter_unit li"):
            add(item, "")
        return result

    def list_chapters(self, course_key: str, *, session: requests.Session | None = None) -> list[dict[str, Any]]:
        _course_ids(course_key)
        if session is not None:
            return self._parse_chapters(self._chapter_catalog(course_key, session))
        with _session() as owned:
            return self._parse_chapters(self._chapter_catalog(course_key, owned))

    def list_chapter_tasks(self, course_key: str, chapter_id: str) -> list[dict[str, Any]]:
        """Read one real chapter's task cards without requesting media tokens.

        This is a bounded, course-scoped metadata operation. It neither
        starts playback nor sends learning-progress reports.
        """
        _course_ids(course_key)
        if not isinstance(chapter_id, str) or not re.fullmatch(r"[0-9]{1,24}", chapter_id):
            raise ValueError("INVALID_XUEXITONG_CHAPTER")
        with _session() as session:
            chapters = self.list_chapters(course_key, session=session)
            target = next((item for item in chapters if item["id"] == chapter_id), None)
            if target is None:
                raise LookupError("XUEXITONG_CHAPTER_NOT_FOUND")
            if target["locked"]:
                return []
            return self._read_chapter_tasks(course_key, chapter_id, session)

    @staticmethod
    def _read_chapter_tasks(course_key: str, chapter_id: str, session: requests.Session,
                            *, confirmed_pending_only: bool = False) -> list[dict[str, Any]]:
        course_id, clazz_id, cpi = _course_ids(course_key)
        result: list[dict[str, Any]] = []
        seen: set[str] = set()
        for card_num in range(7):
            response = session.get(
                CARDS_URL,
                params={
                    "clazzid": clazz_id, "courseid": course_id, "knowledgeid": chapter_id,
                    "ut": "s", "cpi": cpi, "v": "2025-0424-1038-3",
                    "mooc2": 1, "num": card_num,
                },
                timeout=(5, 12), allow_redirects=False,
            )
            if response.status_code != 200 or response.is_redirect:
                raise RuntimeError("XUEXITONG_CARDS_UNAVAILABLE")
            data = _embedded_marg(_checked(response))
            if not data:
                continue
            # Shared decoder also handles mArg.defaults / mArg.data cards.
            for index, card in enumerate(iter_attachments(data)):
                normalized = normalize_card_fields(card)
                kind = normalized["type"]
                if kind not in CATALOG_KINDS:
                    continue
                prop = card.get("property")
                if not isinstance(prop, dict):
                    prop = {}
                if confirmed_pending_only and (normalized["completed"] is not False
                        or card.get("job") is False or not (normalized["job_id"] or prop.get("_jobid"))):
                    continue
                # Preserve large server IDs as strings; never convert them to JS numbers.
                identifier = (normalized["job_id"] or
                              str(prop.get("_jobid") or prop.get("mid") or
                                  normalized["object_id"] or f"{card_num}-{index}"))[:160]
                key = kind + ":" + identifier
                if key in seen:
                    continue
                seen.add(key)
                result.append({
                    "id": key,
                    "type": kind,
                    "title": normalized["title"],
                    "chapter_id": chapter_id,
                    "completed": normalized["completed"],
                })
        return result

    @staticmethod
    def _official_pending(soup: BeautifulSoup) -> int | None:
        # A labelled course-wide ratio includes task types a card scan may miss.
        for section in soup.select("div.chapter_unit"):
            section.decompose()
        values = {tuple(map(int, match)) for match in re.findall(
            r"(?:已完成\s*任务点|任务点进度)\s*[:：]?\s*([0-9]{1,6})\s*[/／]\s*([0-9]{1,6})(?![0-9])",
            soup.get_text(" ", strip=True),
        )}
        if len(values) != 1:
            return None
        done, total = values.pop()
        return total - done if done <= total else None

    def pending_tasks(self, course_key: str, *, chapter_limit: int = 3) -> dict[str, Any]:
        """Read the published course count or a bounded observed lower bound."""
        _course_ids(course_key)
        limit = max(1, min(int(chapter_limit), 8))
        with _session() as session:
            catalog = self._chapter_catalog(course_key, session)
            unfinished = [item for item in self._parse_chapters(catalog)
                          if not item["completed"] and not item["locked"]]
            official = self._official_pending(catalog)
            if official is not None:
                return {"pending": official, "tasks": [], "checked_chapters": 0,
                        "pending_chapters": None, "truncated": False, "errors": 0,
                        "source": "course_counter"}
            tasks: list[dict[str, Any]] = []
            checked = errors = pending = 0
            for chapter in unfinished[:limit]:
                try:
                    found = self._read_chapter_tasks(course_key, chapter["id"], session,
                                                         confirmed_pending_only=True)
                except requests.RequestException:
                    errors += 1
                    break
                except (RuntimeError, LookupError) as exc:
                    errors += 1
                    if str(exc) == "XUEXITONG_SESSION_EXPIRED":
                        break
                    continue
                checked += 1
                pending += len(found)
                tasks.extend({**task, "chapter_title": chapter["title"]}
                             for task in found[:max(0, 20 - len(tasks))])
        return {"pending": pending, "tasks": tasks, "checked_chapters": checked,
                "pending_chapters": len(unfinished), "truncated": True, "errors": errors,
                "source": "chapter_scan"}

    def list_video_tasks(self, course_key: str) -> list[VideoTask]:
        course_id, clazz_id, cpi = _course_ids(course_key)
        session = _session()
        try:
            chapters = self.list_chapters(course_key, session=session)
            fid = session.cookies.get("fid", "1024")
            results: list[VideoTask] = []
            seen_media: set[tuple[str, str, str]] = set()
            for chapter in chapters:
                if chapter["completed"] or chapter["locked"]:
                    continue
                for card_num in range(7):
                    response = session.get(CARDS_URL, params={
                        "clazzid": clazz_id, "courseid": course_id, "knowledgeid": chapter["id"],
                        "ut": "s", "cpi": cpi, "v": "2025-0424-1038-3", "mooc2": 1, "num": card_num,
                    }, timeout=(5, 12), allow_redirects=False)
                    if response.status_code != 200 or response.is_redirect:
                        raise RuntimeError("XUEXITONG_CARDS_UNAVAILABLE")
                    # 与 list_chapter_tasks 共用平衡括号解析器，避免浅正则
                    # 在嵌套 JSON / 字符串内 '}' 处截断导致真实任务被漏掉。
                    payload = extract_marg_payload(response.text)
                    if not payload:
                        continue
                    for card in iter_media_cards(payload):
                        # 视频 / 音频共用 /ananas/status 取 dtoken 与 duration；
                        # dtype 随任务卡下传，发包时按目标自身类型选择 headers。
                        dtype = "Audio" if card["type"] == "audio" else "Video"
                        object_id = card["object_id"]
                        job_id = card["job_id"]
                        identity = (chapter["id"], object_id, job_id)
                        if identity in seen_media:
                            continue
                        video_response = session.get(STATUS_URL + quote(object_id, safe=""),
                            params={"k": fid, "flag": "normal"}, timeout=(5, 12), allow_redirects=False)
                        if video_response.status_code != 200 or video_response.is_redirect:
                            continue
                        try:
                            info = video_response.json()
                        except ValueError:
                            continue
                        if info.get("status") != "success":
                            continue
                        dtoken = info.get("dtoken")
                        duration = info.get("duration")
                        if not isinstance(dtoken, str) or not isinstance(duration, (int, float)) or duration <= 0:
                            continue
                        results.append(VideoTask(
                            course_key=course_key, chapter_id=chapter["id"], chapter=chapter["title"],
                            title=card["title"] or chapter["title"],
                            clazz_id=clazz_id, course_id=course_id, cpi=cpi,
                            job_id=job_id, object_id=object_id,
                            other_info=card["other_info"],
                            duration=int(duration),
                            initial_seconds=min(int(duration), card["play_time_ms"] // 1000),
                            dtoken=dtoken, rt=card["rt"],
                            face_enc=card["face_enc"],
                            att_duration_enc=card["att_duration_enc"],
                            dtype=dtype,
                        ))
                        # Same resource can appear in several card pages. Queue each
                        # course/chapter/object/job identity only once.
                        seen_media.add(identity)
            return results
        finally:
            session.close()
