"""Small text normalizers shared by platform adapters."""
from __future__ import annotations

import html
import re
from typing import Any

_HTML_TAG = re.compile(r"<[^>]{1,512}>", re.IGNORECASE)
_LEADING_TAG_FRAGMENT = re.compile(
    r"^(?:(?:/?(?:font|span|strong|em|b|i|div|p)\b[^>]{0,512}>)+\s*)+",
    re.IGNORECASE,
)
_LEADING_STYLE_FRAGMENT = re.compile(
    r"^(?:font\s+color\s*=\s*[\"']?[A-Za-z0-9_-]+[\"']?\s*[>:]\s*)+",
    re.IGNORECASE,
)
_LEADING_COURSE_LABEL = re.compile(
    r"^(?:course(?:[_\s-]*name)?|课程(?:名称|名))\s*[:：=]\s*",
    re.IGNORECASE,
)


def clean_display_text(value: Any, limit: int = 200) -> str:
    """Return readable display text without markup leaked by course pages."""
    text = html.unescape(str(value or ""))
    text = _HTML_TAG.sub("", text)
    # Some course pages return a malformed opening tag without the leading
    # angle bracket. Remove only known markup fragments at the beginning so
    # legitimate English course titles remain intact.
    text = _LEADING_TAG_FRAGMENT.sub("", text)
    text = _LEADING_STYLE_FRAGMENT.sub("", text)
    return " ".join(text.split())[:limit]


def clean_course_title(value: Any, limit: int = 200) -> str:
    """Normalize a course title while retaining ordinary English names."""
    text = clean_display_text(value, limit)
    text = _LEADING_COURSE_LABEL.sub("", text).strip()
    return text[:limit]
