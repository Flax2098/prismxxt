"""Isolated tests for course-owned paper recycling."""
from __future__ import annotations

import json
from pathlib import Path

from studyflow.platforms.xuexitong.browser import course_cleanup
from studyflow.platforms.xuexitong.browser import paper


COURSE_A = "101:202:303"
COURSE_B = "404:505:606"


def _owned(base: Path, course_id: str, name: str = "题目.md") -> Path:
    root = course_cleanup.managed_course_root(base, course_id)
    root.mkdir(parents=True, exist_ok=True)
    assert course_cleanup.write_manifest(root, course_id)
    file = root / "课程" / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("generated", encoding="utf-8")
    return file


def test_recycle_moves_only_matching_course_and_is_recoverable(tmp_path, monkeypatch):
    monkeypatch.setattr(course_cleanup.app_paths, "data_root", lambda: tmp_path / "data")
    first = _owned(tmp_path, COURSE_A)
    second = _owned(tmp_path, COURSE_B)
    user_file = tmp_path / paper.PAPER_DIR_NAME / "用户自选.txt"
    user_file.parent.mkdir(parents=True, exist_ok=True)
    user_file.write_text("keep", encoding="utf-8")

    result = course_cleanup.recycle_course(tmp_path, COURSE_A)

    assert result["state"] == "recycled"
    assert result["files"] == 2  # manifest plus generated paper
    assert not first.exists()
    assert second.exists()
    assert user_file.read_text(encoding="utf-8") == "keep"
    recycled = Path(result["recycle_path"])
    assert (recycled / "课程" / "题目.md").read_text(encoding="utf-8") == "generated"
    assert course_cleanup.status(COURSE_A)["state"] == "recycled"


def test_repeated_completion_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(course_cleanup.app_paths, "data_root", lambda: tmp_path / "data")
    _owned(tmp_path, COURSE_A)
    first = course_cleanup.recycle_course(tmp_path, COURSE_A)
    second = course_cleanup.recycle_course(tmp_path, COURSE_A)
    assert first["state"] == second["state"] == "recycled"
    assert second["idempotent"] is True
    assert second["recycle_path"] == first["recycle_path"]


def test_missing_manifest_is_skipped_without_touching_files(tmp_path, monkeypatch):
    monkeypatch.setattr(course_cleanup.app_paths, "data_root", lambda: tmp_path / "data")
    root = course_cleanup.managed_course_root(tmp_path, COURSE_A)
    root.mkdir(parents=True)
    generated = root / "题目.md"
    generated.write_text("ambiguous", encoding="utf-8")

    result = course_cleanup.recycle_course(tmp_path, COURSE_A)

    assert result["state"] == "skipped"
    assert generated.exists()
    assert "归属标记" in result["reason"]


def test_corrupt_state_file_does_not_break_status(tmp_path, monkeypatch):
    monkeypatch.setattr(course_cleanup.app_paths, "data_root", lambda: tmp_path / "data")
    state = tmp_path / "data" / "xuexitong-cleanup-state-v1.json"
    state.parent.mkdir(parents=True)
    state.write_text("not-json", encoding="utf-8")
    assert course_cleanup.status(COURSE_A)["state"] == "none"


def test_engine_requires_every_server_catalog_row_before_recycling(monkeypatch):
    from studyflow.platforms.xuexitong.browser import engine

    class Site:
        def chapter_nodes(self):
            return [{"chapter_id": "1", "unfinished": False},
                    {"chapter_id": "2", "unfinished": None}]

    called = []
    monkeypatch.setattr(course_cleanup, "recycle_course", lambda *args, **kwargs: called.append(args) or {})
    instance = engine.AutomationEngine()
    instance._course_id = COURSE_A
    instance._handle_course_completion(Site())
    assert called == []
    assert instance.status()["cleanup"]["state"] == "skipped"
