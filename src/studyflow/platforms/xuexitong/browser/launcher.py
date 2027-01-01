"""Start and stop the local Chromium-family browser for automation.

The browser is a normal installation of Edge or Chrome started with a loopback
remote-debugging port and a StudyFlow-owned profile directory, so the user's own
browsing profile is never touched. Only loopback ports are used.
"""
from __future__ import annotations

import atexit
import http.client
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import Any
from urllib.parse import urlsplit

from studyflow.platforms.xuexitong import credentials
from studyflow.platforms.xuexitong.browser import cdp, session_handoff
from studyflow.platforms.xuexitong.browser.process_compat import spawn_browser

from studyflow.core import paths as app_paths

ERROR_NO_BROWSER = "BROWSER_NOT_INSTALLED"
ERROR_LAUNCH_FAILED = "BROWSER_LAUNCH_FAILED"
_STATE_NAME = "xuexitong-browser.json"

_CANDIDATES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "msedge",
        (
            r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
            r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
            r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe",
        ),
    ),
    (
        "chrome",
        (
            r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
            r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
            r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
        ),
    ),
)

def _extra_launch_args() -> tuple[str, ...]:
    """Optional extra switches for diagnosing/repairing a renderer start."""
    raw = os.environ.get("STUDYFLOW_BROWSER_EXTRA_ARGS", "")
    return tuple(part for part in raw.split() if part)


def runtime_launch_args() -> tuple[str, ...]:
    """Switches the automation browser needs at run time.

    A PyInstaller-frozen worker keeps its own code-signing / integrity policy in
    place for child processes, which makes the installed Edge start but never
    finish its renderer commit - the page stays on about:blank and every CDP
    evaluation times out. Running the automation browser without its own process
    sandbox (still a normal browser in a StudyFlow-owned profile on loopback)
    restores the renderer. A source checkout does not need this and keeps the
    default sandbox, so the relaxation is limited to the frozen build.
    """
    if getattr(sys, "frozen", False):
        return ("--no-sandbox",)
    return ()


_LAUNCH_ARGS: tuple[str, ...] = (
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-blink-features=AutomationControlled",
    "--autoplay-policy=no-user-gesture-required",
    "--disable-background-timer-throttling",
    "--disable-backgrounding-occluded-windows",
    "--disable-renderer-backgrounding",
    "--disable-features=CalculateNativeWinOcclusion",
    "--disable-session-crashed-bubble",
    "--window-size=1280,920",
)


def _base_dir() -> Path:
    return app_paths.data_root()


def profile_dir() -> Path:
    return _base_dir() / "xuexitong-browser-profile"


def _state_path() -> Path:
    return _base_dir() / _STATE_NAME


def find_browser() -> tuple[str, str] | None:
    """Return (kind, executable) for the first installed browser."""
    for kind, patterns in _CANDIDATES:
        for pattern in patterns:
            candidate = Path(os.path.expandvars(pattern))
            if candidate.is_file():
                return kind, str(candidate)
    return None


def _read_state() -> dict[str, Any]:
    path = _state_path()
    try:
        if path.is_symlink() or path.stat().st_size > 4096:
            return {}
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _write_state(payload: dict[str, Any]) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / ("." + _STATE_NAME + "." + uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("x", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _clear_state() -> None:
    _state_path().unlink(missing_ok=True)


def status(port: int = cdp.DEFAULT_PORT) -> dict[str, Any]:
    """Report only a browser this worker started and can still verify."""
    cdp.endpoint(port)
    with _LOCK:
        browser = _owned_browser(port)
        running = browser is not None and _verified_websocket(browser.port, browser.process) == browser.websocket
        state = _read_state() if running else {}
        found = find_browser()
        return {
            "running": running,
            "port": browser.port if running else port,
            "url": state.get("url") if isinstance(state.get("url"), str) else None,
            "browser": state.get("browser") if isinstance(state.get("browser"), str) else None,
            "profile_dir": str(browser.temporary_profile) if running else None,
            "installed": found[1] if found else None,
            "message": "学序浏览器已连接" if running else (
                "学序未启动浏览器" if found else "未检测到 Edge 或 Chrome"
            ),
        }


@dataclass
class _LearningBrowser:
    process: subprocess.Popen
    websocket: str
    temporary_profile: Path | None
    binding: str | None
    port: int
    headless: bool = False


_LOCK = RLock()
_OWNED: dict[int, _LearningBrowser] = {}


def _owned_browser(port: int) -> _LearningBrowser | None:
    return _OWNED.get(port) or next((browser for browser in _OWNED.values() if browser.port == port), None)


def automation_targets(port: int = cdp.DEFAULT_PORT) -> list[cdp.Target]:
    """List page targets through the verified browser socket, not a foreign HTTP listener."""
    cdp.endpoint(port)
    with _LOCK:
        browser = _owned_browser(port)
        if browser is None or _verified_websocket(browser.port, browser.process) != browser.websocket:
            return []
        actual = browser.port
        with cdp.Connection(browser.websocket, timeout=2) as conn:
            if not _listener_is_child(actual, browser.process):
                return []
            items = conn.call("Target.getTargets", timeout=2).get("targetInfos")
        if not isinstance(items, list) or not _listener_is_child(actual, browser.process):
            return []
        targets = []
        for item in items:
            if not isinstance(item, dict) or item.get("type") != "page":
                continue
            target_id = item.get("targetId")
            if not isinstance(target_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", target_id):
                continue
            targets.append(cdp.Target(target_id, str(item.get("url") or ""), str(item.get("title") or ""),
                                      "page", f"ws://127.0.0.1:{actual}/devtools/page/{target_id}"))
        return targets


def open_tab(url: str = "about:blank", port: int = cdp.DEFAULT_PORT) -> str | None:
    """Create an independent page target in the owned automation browser.

    Chapter workers each need their own tab: one tab cannot display two chapters
    or two task-point tabs at the same time. The id is returned so the caller can
    close the tab even when its websocket connection failed to attach.

    The tab is created in the background: a foreground target would raise the
    browser window on every chapter and pull focus away from whatever the user is
    doing.
    """
    cdp.endpoint(port)
    with _LOCK:
        browser = _owned_browser(port)
        if browser is None or _verified_websocket(browser.port, browser.process) != browser.websocket:
            return None
        with cdp.Connection(browser.websocket, timeout=5) as conn:
            if not _listener_is_child(browser.port, browser.process):
                return None
            result = conn.call("Target.createTarget",
                               {"url": url or "about:blank", "background": True}, timeout=5)
    target_id = result.get("targetId") if isinstance(result, dict) else None
    return target_id if isinstance(target_id, str) and target_id else None


def close_tab(target_id: str, port: int = cdp.DEFAULT_PORT) -> bool:
    """Close one worker tab; never closes the main course tab by accident."""
    if not isinstance(target_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", target_id):
        return False
    cdp.endpoint(port)
    with _LOCK:
        browser = _owned_browser(port)
        if browser is None:
            return False
        try:
            with cdp.Connection(browser.websocket, timeout=3) as conn:
                conn.call("Target.closeTarget", {"targetId": target_id}, timeout=3)
            return True
        except cdp.CDPError:
            return False


def _listener_is_child(port: int, process: subprocess.Popen) -> bool:
    """Prove the IPv4 loopback listener belongs to our original live child."""
    if os.name != "nt" or process.poll() is not None:
        return False
    import ctypes
    from ctypes import wintypes

    try:
        table = ctypes.WinDLL("iphlpapi").GetExtendedTcpTable
        table.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL,
                          wintypes.ULONG, ctypes.c_int, wintypes.ULONG]
        table.restype = wintypes.DWORD
        size = wintypes.DWORD(0)
        buffer = None
        for _ in range(3):
            # TCP_TABLE_OWNER_PID_LISTENER = 3, MIB_TCP_STATE_LISTEN = 2.
            result = table(buffer, ctypes.byref(size), False, socket.AF_INET, 3, 0)
            if result == 0 and buffer is not None:
                raw = buffer.raw
                (count,) = struct.unpack_from("=I", raw)
                if count > (len(raw) - 4) // 24:
                    return False
                owners = set()
                for state, address, local_port, _, _, pid in struct.iter_unpack("=6I", raw[4:4 + count * 24]):
                    host = socket.inet_ntoa(struct.pack("=I", address))
                    if state == 2 and host == "127.0.0.1" and socket.ntohs(local_port & 0xFFFF) == port:
                        owners.add(pid)
                return owners == {process.pid} and process.poll() is None
            if result != 122 or not 4 <= size.value <= 16 * 1024 * 1024:
                return False
            buffer = ctypes.create_string_buffer(size.value)
    except (AttributeError, OSError, ValueError, struct.error):
        pass
    return False


def _verified_websocket(port: int, child: subprocess.Popen) -> str | None:
    if not _listener_is_child(port, child):
        return None
    # Direct HTTP to loopback only: no proxy, redirect, or untrusted WS host.
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=0.5)
    try:
        connection.request("GET", "/json/version", headers={"Accept": "application/json"})
        with connection.getresponse() as response:
            if response.status != 200:
                return None
            value = json.loads(response.read(65536))
        websocket = value.get("webSocketDebuggerUrl") if isinstance(value, dict) else None
        pattern = (rf"ws://127\.0\.0\.1:{port}/devtools/browser/"
                   r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
        if isinstance(websocket, str) and re.fullmatch(pattern, websocket) and _listener_is_child(port, child):
            return websocket
    except (OSError, http.client.HTTPException, ValueError):
        pass
    finally:
        connection.close()
    return None


def _drop_profile(path: Path | None) -> None:
    if path is None:
        return
    for attempt in range(5):
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            if attempt < 4:
                time.sleep(0.1)  # Chromium subprocesses briefly hold files on exit.


def _stop(browser: _LearningBrowser) -> bool:
    process = browser.process
    port = browser.port
    if _verified_websocket(port, process) == browser.websocket:
        try:
            with cdp.Connection(browser.websocket, timeout=1) as conn:
                if _listener_is_child(port, process):
                    conn.call("Browser.close", timeout=1)
        except cdp.CDPError:
            pass  # The browser may disconnect before sending the acknowledgement.
        try:
            process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            pass
    if process.poll() is None:
        try:
            process.terminate()  # Only ever use the original Popen, not a persisted PID.
            process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            return False
    for key, owned in list(_OWNED.items()):
        if owned is browser:
            del _OWNED[key]
    _drop_profile(browser.temporary_profile)
    return True


def seed_session(port: int = cdp.DEFAULT_PORT) -> bool:
    """Copy the saved StudyFlow sign-in into the owned profile when it lacks one.

    The automation browser uses a throwaway profile, so a user who signed in
    through StudyFlow's own window (or completed a scan) can still find the course
    page redirecting to the login form. This reads the primary session's cookie
    scope from that owned profile and applies it in memory, then returns True when
    a usable sign-in snapshot was seeded. It never writes the handoff file and
    never touches a browser StudyFlow does not own.
    """
    with _LOCK:
        browser = _owned_browser(port)
        if browser is None:
            return False
    try:
        with cdp.Connection(browser.websocket, timeout=5) as conn:
            if not _listener_is_child(browser.port, browser.process):
                return False
            return session_handoff.seed_into(conn)
    except cdp.CDPError:
        return False


def login_state(port: int = cdp.DEFAULT_PORT) -> bool | None:
    """Whether the owned automation browser shows a signed-in Chaoxing page.

    None when no owned browser/page is readable, so callers can tell "not running"
    from "running but logged out" instead of guessing.
    """
    try:
        targets = automation_targets(port)
    except cdp.CDPError:
        return None
    if not targets:
        return None
    from studyflow.platforms.xuexitong.browser import chaoxing
    for target in targets:
        if not is_learning_page(target.url):
            continue
        connection = None
        try:
            connection = cdp.Connection(target.websocket_url, timeout=5)
            if not cdp.is_renderer_ready(connection, timeout=2):
                continue
            return bool(chaoxing.XuexitongPage(cdp.Page(connection)).is_logged_in())
        except cdp.CDPError:
            continue
        finally:
            if connection is not None:
                try:
                    connection.close()
                except Exception:  # noqa: BLE001
                    pass
    return None


@atexit.register
def close_temporary() -> None:
    # All profiles created by this worker are temporary.
    with _LOCK:
        for browser in list(_OWNED.values()):
            if browser.temporary_profile is not None:
                if _stop(browser):
                    try:
                        _clear_state()
                    except OSError:
                        pass


#: Browser-created pages that are never the learning page. These are the
#: start-up new tab, welcome/first-run screens and extension surfaces the
#: installed Edge/Chrome may show before the automation tab exists.
_DISPOSABLE_PAGE_PREFIXES = (
    "edge://newtab", "edge://welcome", "edge://firstrun", "edge://ntp", "edge://signin",
    "chrome://newtab", "chrome://welcome", "chrome://intro", "chrome://signin",
    "chrome-search://", "chrome-extension://", "edge-extension://", "extension://",
)


def _disposable_page(url: str) -> bool:
    value = (url or "").strip().lower()
    return bool(value) and value.startswith(_DISPOSABLE_PAGE_PREFIXES)


def _navigate(conn: cdp.Connection, url: str, *, discard_initial_blank: bool,
              target_infos: list[dict[str, Any]] | None = None) -> str | None:
    if not url or url == "about:blank":
        return None
    targets = target_infos
    if targets is None:
        targets = conn.call("Target.getTargets", timeout=5).get("targetInfos") or []
    stale: list[str] = []
    for item in targets:
        if not isinstance(item, dict) or item.get("type") != "page":
            continue
        target_id = item.get("targetId")
        if not isinstance(target_id, str) or not target_id:
            continue
        # A freshly launched browser has no user pages, so every page target
        # that exists before ours is start-up chrome: about:blank, the Edge
        # new-tab page, a welcome screen or an extension surface. Close them
        # once our course tab is created instead of leaving the new tab on
        # screen. On reuse, only close explicit internal pages; worker tabs
        # parked on about:blank must survive.
        if discard_initial_blank or _disposable_page(str(item.get("url") or "")):
            stale.append(target_id)
    target_id = conn.call("Target.createTarget", {"url": url}, timeout=5).get("targetId")
    if not isinstance(target_id, str) or not target_id:
        raise cdp.CDPError(ERROR_LAUNCH_FAILED)
    for stale_id in stale:
        if stale_id == target_id:
            continue
        try:
            conn.call("Target.closeTarget", {"targetId": stale_id}, timeout=2)
        except cdp.CDPError:
            pass
    return target_id


def _quiet_window(conn: cdp.Connection, target_id: str | None) -> None:
    """Hide the automation window so starting a run does not pop up on screen.

    The renderer keeps working while the window is minimized because the launch
    flags disable background/occlusion throttling. Failures are ignored: a
    visible window is a cosmetic problem, never a reason to abort a launch.
    """
    if not isinstance(target_id, str) or not target_id:
        return
    try:
        info = conn.call("Browser.getWindowForTarget", {"targetId": target_id}, timeout=3)
        window_id = info.get("windowId") if isinstance(info, dict) else None
        if not isinstance(window_id, int) or isinstance(window_id, bool):
            return
        conn.call("Browser.setWindowBounds",
                  {"windowId": window_id, "bounds": {"windowState": "minimized"}},
                  timeout=3)
    except cdp.CDPError:
        return


def _start(url: str, port: int, snapshot: session_handoff.Snapshot | None,
           headless: bool = False) -> str | None:
    found = find_browser()
    if found is None:
        raise cdp.CDPError(ERROR_NO_BROWSER)
    kind, executable = found
    temporary = None
    child = None
    browser = None
    committed = False
    try:
        # A fresh profile avoids taking over an older or orphaned browser.
        from studyflow.platforms.xuexitong.browser.login_browser import _read_endpoint

        root = _base_dir().resolve()
        root.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix="learning-browser-", dir=root))
        directory = temporary
        child = spawn_browser(
            [executable, "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0",
             f"--user-data-dir={directory}", *_LAUNCH_ARGS, *runtime_launch_args(),
             *("--headless=new",) * int(bool(headless)),
             *_extra_launch_args(), "about:blank"],
            close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        deadline = time.monotonic() + 25.0
        while time.monotonic() < deadline and child.poll() is None:
            endpoint = _read_endpoint(directory)
            if endpoint:
                actual_port, expected_websocket = endpoint
                if _verified_websocket(actual_port, child) == expected_websocket:
                    browser = _LearningBrowser(child, expected_websocket, temporary,
                                               snapshot.binding if snapshot else None, actual_port,
                                               headless)
                    break
            time.sleep(0.15)
        if browser is None:
            raise cdp.CDPError(ERROR_LAUNCH_FAILED)
        with cdp.Connection(browser.websocket, timeout=5) as conn:
            if not _listener_is_child(browser.port, child):
                raise cdp.CDPError(ERROR_LAUNCH_FAILED)
            if snapshot is not None and not session_handoff.apply(conn, snapshot):
                raise cdp.CDPError(ERROR_LAUNCH_FAILED)
            target_id = _navigate(conn, url, discard_initial_blank=True)
        _write_state({"pid": child.pid, "port": browser.port, "browser": executable, "kind": kind,
                      "url": url or "about:blank", "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
        _OWNED[port] = browser
        committed = True
        return target_id
    except (OSError, cdp.CDPError):
        # Never expose a CDP method's diagnostic or secret input to the bridge.
        raise cdp.CDPError(ERROR_LAUNCH_FAILED) from None
    finally:
        if not committed:
            if browser is not None:
                _stop(browser)
            else:
                if child is not None and child.poll() is None:
                    try:
                        child.terminate()
                        child.wait(timeout=2)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                if child is None or child.poll() is not None:
                    _drop_profile(temporary)


def is_learning_page(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        return parsed.scheme == "https" and (host == "chaoxing.com" or host.endswith(".chaoxing.com"))
    except ValueError:
        return False


def _prepare(url: str, port: int, *, navigate_existing: bool,
             headless: bool = False) -> str | None:
    cdp.endpoint(port)  # validates the port
    with _LOCK:
        browser = _owned_browser(port)
        if browser is not None and _verified_websocket(browser.port, browser.process) != browser.websocket:
            if not _stop(browser):
                raise cdp.CDPError(ERROR_LAUNCH_FAILED)
            browser = None
        if browser is not None and browser.headless != bool(headless):
            # A headed window cannot turn into a headless one (and the other way
            # round); restart so the run really is windowless when asked.
            if not _stop(browser):
                raise cdp.CDPError(ERROR_LAUNCH_FAILED)
            browser = None
        snapshot = session_handoff.load()
        binding = snapshot.binding if snapshot else None
        if browser is not None and browser.binding != binding:
            if not _stop(browser):
                raise cdp.CDPError(ERROR_LAUNCH_FAILED)
            browser = None
        if browser is None:
            return _start(url, port, snapshot, headless)
        if url and url != "about:blank":
            with cdp.Connection(browser.websocket, timeout=5) as conn:
                if not _listener_is_child(browser.port, browser.process):
                    raise cdp.CDPError(ERROR_LAUNCH_FAILED)
                if not navigate_existing:
                    # A working CDP listener is not proof that a learning tab
                    # is still open. Only recover a missing tab in our own
                    # verified browser; never touch an external listener.
                    targets = conn.call("Target.getTargets", timeout=5).get("targetInfos")
                    if not isinstance(targets, list):
                        raise cdp.CDPError(cdp.ERROR_CALL_FAILED)
                    learning = [item for item in targets
                                if isinstance(item, dict) and item.get("type") == "page"
                                and isinstance(item.get("url"), str)
                                and is_learning_page(item["url"])]
                    if learning:
                        return None
                    if not _listener_is_child(browser.port, browser.process):
                        raise cdp.CDPError(ERROR_LAUNCH_FAILED)
                target_id = _navigate(conn, url, discard_initial_blank=False,
                                      target_infos=targets)
            state = _read_state()
            state["url"] = url
            _write_state(state)
            return target_id
        return None


def launch(url: str = "about:blank", port: int = cdp.DEFAULT_PORT) -> dict[str, Any]:
    """Explicitly open the visible learning browser and report its public status."""
    _prepare(url, port, navigate_existing=True)
    return status(port)


def prepare_automation(url: str, port: int = cdp.DEFAULT_PORT, *,
                       headless: bool = False) -> str | None:
    """Prepare the visible browser before an automation run navigates to a course."""
    return _prepare(url, port, navigate_existing=False, headless=headless)


def open_url(url: str, port: int = cdp.DEFAULT_PORT) -> dict[str, Any]:
    """Open a page in the running automation browser (launching it if needed)."""
    if not isinstance(url, str) or not url.startswith("https://"):
        raise cdp.CDPError(cdp.ERROR_INVALID_PORT, "invalid url")
    target = _prepare(url, port, navigate_existing=True)
    return {"opened": target is not None, "url": url}


def close(port: int = cdp.DEFAULT_PORT) -> dict[str, Any]:
    """Close the automation browser if this app started it."""
    cdp.endpoint(port)
    with _LOCK:
        browser = _owned_browser(port)
        closed = browser is not None and _stop(browser)
        if closed:
            _clear_state()
        return {"closed": closed}
