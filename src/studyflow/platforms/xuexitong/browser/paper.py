"""Write a scanned chapter quiz to disk as a Markdown paper (with its pictures).

Why this exists
===============
The on-screen glyphs of a 章节测验 are font-substituted: the DOM holds one set
of characters and the pixels another. The engine reverses that mapping first
(see cxsecret.py); when reading the font fails, a screenshot transcript is the
fallback. Either way the paper is written as a Markdown file next to the
installed program - one heading per question, the real stem and options, and
the original pictures downloaded beside it. The file is what the user asked
for: "抓取到 markdown 文件里，然后 ai 查看".
"""
from __future__ import annotations

import base64
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Mapping, Sequence

#: Keep the paper folder small and easy to find: StudyFlow题目/<course>/<chapter>/.
PAPER_DIR_NAME = "StudyFlow题目"

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) StudyFlow"
_MAX_IMAGE_BYTES = 8 * 1024 * 1024
_IMG_EXTS = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif",
             "image/webp": ".webp", "image/bmp": ".bmp"}
_CACHE_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}


def cache_root(base_dir: Path) -> Path:
    """The temporary paper folder under the installed program."""
    return Path(base_dir) / PAPER_DIR_NAME


def _cache_files(root: Path) -> list[Path]:
    """Every regular file under *root*, without following symlinked directories."""
    if not root.is_dir() or root.is_symlink():
        return []
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(dirpath)
        dirnames[:] = [name for name in dirnames if not (base / name).is_symlink()]
        for name in filenames:
            item = base / name
            if item.is_symlink():
                continue
            try:
                if item.is_file():
                    files.append(item)
            except OSError:
                continue
    return files


def cache_status(base_dir: Path) -> dict[str, Any]:
    """Path, file count and byte size of the temporary paper cache."""
    root = cache_root(base_dir)
    files = _cache_files(root)
    total = 0
    markdown = 0
    images = 0
    for item in files:
        try:
            total += item.stat().st_size
        except OSError:
            pass
        suffix = item.suffix.lower()
        if suffix == ".md":
            markdown += 1
        elif suffix in _CACHE_IMAGE_SUFFIXES:
            images += 1
    return {
        "path": str(root),
        "exists": root.is_dir() and not root.is_symlink(),
        "symlink": root.is_symlink(),
        "files": len(files),
        "bytes": total,
        "markdown": markdown,
        "images": images,
    }


def clear_cache(base_dir: Path) -> dict[str, Any]:
    """Delete every temporary paper file; keep the empty cache folder."""
    root = cache_root(base_dir)
    if root.is_symlink():
        raise ValueError("cache root is a symlink")
    removed = 0
    total = 0
    failed = 0
    for item in _cache_files(root):
        try:
            size = item.stat().st_size
        except OSError:
            size = 0
        try:
            item.unlink()
        except OSError:
            failed += 1
            continue
        removed += 1
        total += size
    if root.is_dir():
        for dirpath, _dirnames, _filenames in os.walk(root, topdown=False, followlinks=False):
            folder = Path(dirpath)
            if folder == root:
                continue
            try:
                folder.rmdir()
            except OSError:
                pass
    return {
        "path": str(root),
        "removed_files": removed,
        "removed_bytes": total,
        "failed": failed,
    }


def _safe(name: str, fallback: str = "paper") -> str:
    text = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", str(name or "")).strip(" ._")
    return (text or fallback)[:80]


def _ext_for(url: str, content_type: str) -> str:
    low = (content_type or "").split(";")[0].strip().lower()
    if low in _IMG_EXTS:
        return _IMG_EXTS[low]
    path = urllib.parse.urlparse(url).path.lower()
    for ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
        if path.endswith(ext):
            return ".jpg" if ext == ".jpeg" else ext
    return ".png"


def _decode_data_image(url: str) -> tuple[bytes, str]:
    """Decode a `data:image/...` URL into bytes plus its media type."""
    head, separator, body = str(url or "").partition(",")
    if not separator or not head.lower().startswith("data:image/"):
        return b"", ""
    mime = head[5:].split(";")[0].strip().lower() or "image/png"
    try:
        if ";base64" in head.lower():
            data = base64.b64decode(body, validate=False)
        else:
            data = urllib.parse.unquote_to_bytes(body)
    except (ValueError, TypeError):
        return b"", ""
    if not data or len(data) > _MAX_IMAGE_BYTES:
        return b"", ""
    return bytes(data), mime


def _write_image(url: str, dest: Path,
                 headers: Mapping[str, str] | None = None) -> Path | None:
    """Save one image beside the paper; return the final path when written."""
    if url.startswith("data:image/"):
        data, mime = _decode_data_image(url)
        if not data:
            return None
        final = dest.with_suffix(_ext_for("", mime))
        try:
            final.write_bytes(data)
        except OSError:
            return None
        return final
    if not url.startswith(("http://", "https://")):
        return None
    try:
        request_headers = {"User-Agent": _UA}
        request_headers.update(dict(headers or {}))
        req = urllib.request.Request(url, headers=request_headers)
        with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310 - fixed scheme
            ctype = resp.headers.get("Content-Type", "")
            data = resp.read(_MAX_IMAGE_BYTES + 1)
        if not data or len(data) > _MAX_IMAGE_BYTES:
            return None
        final = dest.with_suffix(_ext_for(url, ctype))
        final.write_bytes(data)
        return final
    except (urllib.error.URLError, OSError, ValueError):
        return None


def _download(url: str, dest: Path) -> bool:
    """Compatibility wrapper: True when the image was written."""
    return _write_image(url, dest) is not None


def write_paper(
    *,
    base_dir: Path,
    questions: Sequence[Any],
    course: str = "",
    course_id: str = "",
    chapter: str = "",
    mode: str = "",
    answers: dict[int, str] | None = None,
    shots: Mapping[int, bytes] | None = None,
    headers: Mapping[str, str] | None = None,
    transcripts: Mapping[int, str] | None = None,
) -> Path | None:
    """Write *questions* to a Markdown file under *base_dir*; return its path.

    *answers* optionally maps question index -> the option letter(s) that were
    applied, so the paper records what StudyFlow chose (empty = left blank).
    *shots* maps question index -> the JPEG the answer channel looked at, kept
    beside the paper because font-substituted questions have no `<img>` at all.
    *headers* carries the signed-in browser's Cookie/Referer so the platform's
    image host serves the original pictures instead of an anti-hotlink stub.
    *transcripts* maps question index -> text read back from the card screenshot.
    It is only used when the font decoder could not recover the real text.
    Returns None when there is nothing worth writing.
    """
    if not questions:
        return None
    folder = Path(base_dir) / PAPER_DIR_NAME
    if course_id:
        # Course-owned papers use an immutable course-ID token and a manifest.
        # Title-only legacy folders remain unowned and are never auto-recycled.
        from . import course_cleanup
        folder = course_cleanup.managed_course_root(Path(base_dir), course_id)
        if not folder.exists():
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except OSError:
                return None
            if not course_cleanup.write_manifest(folder, course_id):
                return None
    elif course:
        folder = folder / _safe(course)
    if course_id and course:
        folder = folder / _safe(course)
    if chapter:
        folder = folder / _safe(chapter)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None

    stamp = time.strftime("%Y%m%d-%H%M%S")
    md_path = folder / ("题目-" + stamp + ".md")
    lines: list[str] = []
    answers = answers or {}
    shots = shots or {}
    transcripts = transcripts or {}
    lines.append("# 题目抓取 " + (course or "") + " " + (chapter or ""))
    lines.append("")
    lines.append("- 抓取时间：" + time.strftime("%Y-%m-%d %H:%M:%S"))
    if mode:
        lines.append("- 作答模式：" + mode)
    lines.append("- 题目数：" + str(len(questions)))
    lines.append("")

    for q in questions:
        index = int(getattr(q, "index", 0) or 0)
        kind = str(getattr(q, "kind", "unknown"))
        kind_cn = {"single": "单选", "multi": "多选", "judge": "判断",
                   "fill": "填空", "unknown": "未知"}.get(kind, kind)
        lines.append("## 第 %d 题（%s）" % (index, kind_cn))
        stem = str(getattr(q, "raw_stem", "") or getattr(q, "stem", "") or "").strip()
        encrypted = bool(getattr(q, "encrypted", False))
        decoded = bool(getattr(q, "decoded", False))
        card = shots.get(index)
        if card and not (decoded and stem):
            card_path = folder / ("q%d-card.jpg" % index)
            try:
                card_path.write_bytes(bytes(card))
            except OSError:
                card_path = None
            if card_path is not None:
                lines.append("")
                lines.append("![题目截图](%s)" % card_path.name)
        transcript = str(transcripts.get(index, "") or "").strip()
        if decoded and stem:
            lines.append("")
            lines.extend(stem.splitlines())
        elif encrypted and transcript:
            lines.append("")
            lines.append("_（以下文字由题目截图逐字转写）_")
            lines.append("")
            lines.extend(transcript.splitlines())
        elif encrypted:
            lines.append("")
            lines.append("_（本题为字体替换/图片题，请以随附图片为准）_")
            if stem:
                # The literal DOM text is kept as a reference line only: its glyphs are
                # re-encoded, so it must never be read as the question itself.
                lines.append("")
                lines.append("> 原文字形（勿直接阅读，会被字体替换）：" + stem)
        elif stem:
            lines.append("")
            lines.append(stem)
        # stem pictures
        opt_urls = set(getattr(q, "option_images", ()) or ())
        shown = 0
        for url in getattr(q, "images", ()) or ():
            if url in opt_urls:
                continue
            shown += 1
            dest = folder / ("q%d-stem-%d" % (index, shown))
            saved = _write_image(url, dest, headers)
            if saved is not None:
                lines.append("")
                lines.append("![题干图%d](%s)" % (shown, saved.name))
            else:
                lines.append("")
                lines.append("(题干图片：%s)" % url)
        # options
        opts = list(getattr(q, "options", ()) or ())
        opt_imgs = list(getattr(q, "option_images", ()) or ())
        lines.append("")
        if encrypted and transcript and not decoded:
            # The screenshot transcript is authoritative for both the stem and
            # the option text. Keep the original option pictures as separate
            # assets, but do not append the substituted DOM glyphs underneath.
            for pos, (letter, _text) in enumerate(opts):
                if pos >= len(opt_imgs) or not opt_imgs[pos]:
                    continue
                dest = folder / ("q%d-opt%s" % (index, letter))
                saved = _write_image(opt_imgs[pos], dest, headers)
                if saved is not None:
                    lines.append("- %s 原图：![%s](%s)" % (letter, letter, saved.name))
                else:
                    lines.append("- %s 原图：%s" % (letter, opt_imgs[pos]))
        else:
            for pos, (letter, text) in enumerate(opts):
                body = str(text or "").strip()
                if body.upper() == str(letter).upper():
                    body = ""
                line = ("- %s. %s" % (letter, body)) if body else ("- %s." % letter)
                if pos < len(opt_imgs) and opt_imgs[pos]:
                    dest = folder / ("q%d-opt%s" % (index, letter))
                    saved = _write_image(opt_imgs[pos], dest, headers)
                    if saved is not None:
                        line += " ![%s](%s)" % (letter, saved.name)
                    else:
                        line += " (图:%s)" % opt_imgs[pos]
                lines.append(line)
        chosen = answers.get(index)
        if chosen:
            lines.append("")
            lines.append("> StudyFlow 选择：**%s**" % chosen)
        lines.append("")

    try:
        md_path.write_text("\n".join(lines), encoding="utf-8")
    except OSError:
        return None
    return md_path
