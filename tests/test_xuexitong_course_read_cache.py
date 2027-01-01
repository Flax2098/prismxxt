"""Offline course-read cache and folder fan-out tests.

All platform responses here are local HTML fixtures. No account or network is
used, and request counters make the duplicate-root reduction explicit.
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from studyflow.platforms.xuexitong import adapter, credentials


class Response:
    is_redirect = False

    def __init__(self, body: str, status_code: int = 200) -> None:
        self.text = body
        self.status_code = status_code


def card(course_id: int, clazz_id: int, cpi: int, title: str) -> str:
    return (
        '<div class="course">'
        f'<input class="courseId" value="{course_id}">'
        f'<input class="clazzId" value="{clazz_id}">'
        f'<span class="course-name" title="{title}"></span>'
        f'<a href="/course?cpi={cpi}">进入</a></div>'
    )


class CourseListSession:
    def __init__(self, root: str, folders: dict[str, str], counters: dict[str, int],
                 lock: threading.Lock, delay: float = 0.0, fail_root: bool = False) -> None:
        self.root = root
        self.folders = folders
        self.counters = counters
        self.lock = lock
        self.delay = delay
        self.fail_root = fail_root

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def post(self, url, *, data, **_kwargs):
        assert url == adapter.COURSES_URL
        folder = str(data["courseFolderId"])
        with self.lock:
            key = "root" if folder == "0" else "folder"
            self.counters[key] = self.counters.get(key, 0) + 1
            started = self.counters.get("_root_started")
            if folder == "0" and isinstance(started, threading.Event):
                started.set()
            if folder != "0":
                active = self.counters.get("active", 0) + 1
                self.counters["active"] = active
                self.counters["max_active"] = max(self.counters.get("max_active", 0), active)
        if self.delay:
            time.sleep(self.delay)
        release = self.counters.get("_root_release")
        if folder == "0" and isinstance(release, threading.Event):
            release.wait(timeout=5)
        try:
            if folder == "0":
                return Response(self.root, 500 if self.fail_root else 200)
            return Response(self.folders[folder])
        finally:
            if folder != "0":
                with self.lock:
                    self.counters["active"] -= 1


def make_client(monkeypatch, *, delay: float = 0.0, fail_root_once: bool = False):
    root = card(1, 2, 3, "根课程") + '<ul class="file-list"><li fileid="10"></li><li fileid="20"></li></ul>'
    folders = {"10": card(4, 5, 6, "文件夹一"), "20": card(7, 8, 9, "文件夹二")}
    counters: dict[str, object] = {
        "_root_started": threading.Event(),
        "_root_release": None,
    }
    lock = threading.Lock()
    failures = {"remaining": 1 if fail_root_once else 0}

    def factory(_cookies=None):
        fail = failures["remaining"] > 0 or int(counters.get("_fail_next", 0)) > 0
        if fail:
            if failures["remaining"] > 0:
                failures["remaining"] -= 1
            else:
                counters["_fail_next"] = int(counters.get("_fail_next", 0)) - 1
        account = str(_cookies.get("_uid", "offline")) if _cookies else "offline"
        account_root = root.replace("根课程", "根课程-" + account)
        return CourseListSession(account_root, folders, counters, lock, delay=delay, fail_root=fail)

    monkeypatch.setattr(credentials, "load", lambda: {"_uid": "offline-account", "fid": "1"})
    monkeypatch.setattr(adapter, "_session", factory)
    return adapter.XuexitongAdapter(), counters


def test_status_then_sync_reuses_root_and_fans_out_folders(monkeypatch):
    client, counters = make_client(monkeypatch, delay=0.08)

    assert client.connection_info().connected is True
    courses = client.list_courses()

    assert [item.course_id for item in courses] == ["1:2:3", "4:5:6", "7:8:9"]
    # Before the change this sequence made 2 root + 2 folder requests.
    assert counters["root"] == 1
    assert counters["folder"] == 2
    assert counters["max_active"] >= 2


def test_concurrent_root_reads_join_and_ttl_expiry_refetches(monkeypatch):
    client, counters = make_client(monkeypatch, delay=0.08)
    clock = [100.0]
    monkeypatch.setattr(adapter.time, "monotonic", lambda: clock[0])

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _n: client._course_html(force=True), (1, 2)))
    assert replies[0] == replies[1]
    assert counters["root"] == 1

    clock[0] += adapter.COURSE_ROOT_CACHE_TTL - 1
    client._course_html()
    assert counters["root"] == 1
    clock[0] += 2
    client._course_html()
    assert counters["root"] == 2


def test_failed_root_is_not_cached_and_manual_refresh_bypasses_cache(monkeypatch):
    client, counters = make_client(monkeypatch, fail_root_once=True)

    with pytest.raises(RuntimeError, match="XUEXITONG_RESPONSE_UNAVAILABLE"):
        client._course_html(force=True)
    assert counters["root"] == 1
    assert client.connection_info().connected is True
    assert counters["root"] == 2

    # A normal read reuses the verified root; an explicit refresh fetches it.
    client.list_courses()
    assert counters["root"] == 2
    client.list_courses(force=True)
    assert counters["root"] == 3


def test_success_then_failed_force_invalidates_old_same_session_html(monkeypatch):
    client, counters = make_client(monkeypatch)
    first = client._course_html(force=True)
    assert "根课程-offline-account" in first

    counters["_fail_next"] = 1
    with pytest.raises(RuntimeError, match="XUEXITONG_RESPONSE_UNAVAILABLE"):
        client._course_html(force=True)
    assert counters["root"] == 2

    # The old HTML must not be returned. A normal read has to issue a new root request.
    refreshed = client._course_html()
    assert counters["root"] == 3
    assert "根课程-offline-account" in refreshed


def test_failed_force_in_flight_blocks_normal_read_from_old_cache(monkeypatch):
    client, counters = make_client(monkeypatch, delay=0.05)
    client._course_html(force=True)
    counters["_fail_next"] = 1
    counters["_root_started"].clear()
    counters["_root_release"] = threading.Event()

    with ThreadPoolExecutor(max_workers=2) as pool:
        forced = pool.submit(client._course_html, force=True)
        assert counters["_root_started"].wait(timeout=2)
        normal = pool.submit(client._course_html)
        counters["_root_release"].set()
        with pytest.raises(RuntimeError, match="XUEXITONG_RESPONSE_UNAVAILABLE"):
            forced.result(timeout=2)
        with pytest.raises(RuntimeError, match="XUEXITONG_RESPONSE_UNAVAILABLE"):
            normal.result(timeout=2)
    assert counters["root"] == 2


def test_failed_force_for_old_account_does_not_clear_new_account_cache(monkeypatch):
    client, counters = make_client(monkeypatch)
    current = {"cookies": {"_uid": "A", "fid": "1"}}
    monkeypatch.setattr(credentials, "load", lambda: current["cookies"])
    client._course_html(force=True)
    current["cookies"] = {"_uid": "B", "fid": "2"}
    client._course_html(force=True)
    assert counters["root"] == 2

    counters["_fail_next"] = 1
    current["cookies"] = {"_uid": "A", "fid": "1"}
    with pytest.raises(RuntimeError, match="XUEXITONG_RESPONSE_UNAVAILABLE"):
        client._course_html(force=True)
    current["cookies"] = {"_uid": "B", "fid": "2"}
    cached_b = client._course_html()
    assert "根课程-B" in cached_b
    assert counters["root"] == 3


def test_list_courses_rejects_root_then_credential_switch_without_mixing(monkeypatch):
    client, counters = make_client(monkeypatch)
    snapshots = iter([
        {"_uid": "A", "fid": "1"},
        {"_uid": "B", "fid": "2"},
    ])
    monkeypatch.setattr(credentials, "load", lambda: next(snapshots))

    with pytest.raises(RuntimeError, match="XUEXITONG_SESSION_CHANGED"):
        client.list_courses()
    # The root was fetched with A and all folder requests used that same A copy,
    # but the final key check rejected the result and removed A's cache.
    assert counters["root"] == 1
    assert counters["folder"] == 2

    current = {"cookies": {"_uid": "B", "fid": "2"}}
    monkeypatch.setattr(credentials, "load", lambda: current["cookies"])
    html_b = client._course_html()
    assert "根课程-B" in html_b
    assert counters["root"] == 2
