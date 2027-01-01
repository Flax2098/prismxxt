"""Safe, course-scoped recycling for StudyFlow-generated quiz papers.

Only paper folders created with a matching course manifest are eligible. The
operation moves the folder into a managed recycle directory on the same volume,
so it can be recovered manually and never permanently deletes user files.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

from studyflow.core import paths as app_paths
from . import paper

MANIFEST_NAME = ".studyflow-course.json"
TRASH_DIR_NAME = "StudyFlow回收站"
COURSES_DIR_NAME = "courses"
_COURSE_KEY = re.compile(r"^[0-9]{1,24}:[0-9]{1,24}:[0-9]{1,24}$")
_STATE_NAME = "xuexitong-cleanup-state-v1.json"


def course_token(course_id: str) -> str:
    value = str(course_id or "").strip()
    if not _COURSE_KEY.fullmatch(value):
        raise ValueError("INVALID_XUEXITONG_COURSE")
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


def managed_course_root(base_dir: Path, course_id: str) -> Path:
    return paper.cache_root(base_dir) / COURSES_DIR_NAME / ("course-" + course_token(course_id))


def write_manifest(folder: Path, course_id: str) -> bool:
    """Create the ownership marker before any generated attachment is written."""
    try:
        token = course_token(course_id)
        target = folder / MANIFEST_NAME
        if target.exists() or target.is_symlink():
            return False
        target.write_text(json.dumps({
            "version": 1, "platform": "xuexitong", "course_id": course_id,
            "course_token": token,
        }, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        return True
    except (OSError, ValueError):
        return False


def _tree_files(root: Path) -> list[Path]:
    if not root.is_dir() or root.is_symlink():
        return []
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(dirpath)
        if any((base / name).is_symlink() for name in dirnames + filenames):
            return []
        for name in filenames:
            item = base / name
            if item.is_file():
                files.append(item)
    return files


def _manifest_matches(root: Path, course_id: str) -> bool:
    manifest = root / MANIFEST_NAME
    if manifest.is_symlink() or not manifest.is_file():
        return False
    try:
        value = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (isinstance(value, dict) and value.get("version") == 1
            and value.get("platform") == "xuexitong"
            and value.get("course_id") == course_id
            and value.get("course_token") == course_token(course_id))


def _state_path() -> Path:
    return app_paths.data_root() / _STATE_NAME


def record(result: dict[str, Any]) -> None:
    """Persist a small non-sensitive status record for the UI."""
    course_id = str(result.get("course_id") or "")
    if not course_id:
        return
    path = _state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload: dict[str, Any] = {}
        if path.is_file() and not path.is_symlink() and path.stat().st_size <= 256 * 1024:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                payload = loaded
        payload[course_id] = {key: value for key, value in result.items()
                              if key in {"course_id", "state", "files", "bytes", "reason",
                                         "recycle_path", "at", "idempotent"}}
        tmp = path.with_name("." + path.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)
    except (OSError, ValueError, TypeError):
        return


def status(course_id: str) -> dict[str, Any]:
    try:
        course_token(course_id)
    except ValueError:
        return {"course_id": str(course_id or ""), "state": "unknown", "reason": "课程 ID 无效"}
    path = _state_path()
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 256 * 1024:
            raise OSError
        payload = json.loads(path.read_text(encoding="utf-8"))
        item = payload.get(course_id) if isinstance(payload, dict) else None
        if isinstance(item, dict):
            return dict(item)
    except (OSError, ValueError, TypeError):
        pass
    return {"course_id": course_id, "state": "none", "reason": "尚未触发课程完成清理"}


def recycle_course(base_dir: Path, course_id: str, *, reason: str = "course_completed") -> dict[str, Any]:
    """Move a manifest-owned course folder to the managed recycle directory."""
    now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    try:
        root = managed_course_root(base_dir, course_id)
    except ValueError:
        result = {"course_id": str(course_id or ""), "state": "skipped", "files": 0,
                  "bytes": 0, "reason": "课程 ID 无效", "at": now}
        record(result)
        return result
    if root.is_symlink():
        result = {"course_id": course_id, "state": "skipped", "files": 0, "bytes": 0,
                  "reason": "课程目录是符号链接，已跳过", "at": now}
        record(result)
        return result
    if not root.exists():
        # Repeated completion events are harmless. A prior recycle is reported as
        # idempotent when its manifest is found in the managed trash.
        trash = paper.cache_root(base_dir) / TRASH_DIR_NAME
        if trash.is_dir() and not trash.is_symlink():
            for candidate in trash.iterdir():
                if candidate.is_dir() and _manifest_matches(candidate, course_id):
                    result = {"course_id": course_id, "state": "recycled", "files": 0,
                              "bytes": 0, "reason": "已在回收站，无需重复处理",
                              "recycle_path": str(candidate), "at": now, "idempotent": True}
                    record(result)
                    return result
        result = {"course_id": course_id, "state": "skipped", "files": 0, "bytes": 0,
                  "reason": "未找到带有课程归属标记的生成文件", "at": now}
        record(result)
        return result
    files = _tree_files(root)
    if not files or not _manifest_matches(root, course_id):
        result = {"course_id": course_id, "state": "skipped", "files": 0, "bytes": 0,
                  "reason": "归属标记缺失或目录包含链接，已跳过", "at": now}
        record(result)
        return result
    total = 0
    for item in files:
        try:
            total += item.stat().st_size
        except OSError:
            pass
    trash = paper.cache_root(base_dir) / TRASH_DIR_NAME
    try:
        if trash.is_symlink():
            raise OSError("recycle directory is a symlink")
        trash.mkdir(parents=True, exist_ok=True)
        destination = trash / (time.strftime("%Y%m%d-%H%M%S") + "-course-" + course_token(course_id))
        suffix = 0
        while destination.exists():
            suffix += 1
            destination = trash / (time.strftime("%Y%m%d-%H%M%S") + "-course-" + course_token(course_id) + "-" + str(suffix))
        shutil.move(str(root), str(destination))
    except (OSError, shutil.Error) as exc:
        result = {"course_id": course_id, "state": "failed", "files": len(files), "bytes": total,
                  "reason": "移入回收站失败：" + type(exc).__name__, "at": now}
        record(result)
        return result
    result = {"course_id": course_id, "state": "recycled", "files": len(files), "bytes": total,
              "reason": "课程已完成，生成文件已移入回收站", "recycle_path": str(destination), "at": now}
    record(result)
    return result
