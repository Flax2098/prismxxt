"""Page operations for the Xuexitong (Chaoxing) study pages.

WHY this layer exists: the platform renders the course catalog and every chapter task
point asynchronously inside same-origin iframes, and it publishes no API that answers
"is this chapter finished". The only trustworthy evidence is what a person sees - the
catalog rows, the `ul.prev_ul` task-point tabs, and the platform's own
`ans-job-finished` marker. This module reads exactly those, so the engine never has
to trust a number the page reports about itself.

Two measured facts from the reference project (`ref/coursehelper/AGENTS.md`) shape
every method below:

* The course home is a Vue page (`mooc1.chaoxing.com/course-ans-vue/...`) where
  `[onclick*="toOld"]` and `input.knowledgeJobCount` are both absent. The catalog
  only materialises after clicking 进入课程 and then 章节; navigating straight to the
  `mycourse/stu` url does not load the catalog frame at all.
* The aggregate counters are worthless. `window.getJobCount()` returns 0,
  `input[name="jobUnfinishCount"]` no longer exists on the study page,
  `input.knowledgeJobCount` holds the *completed* count (not the total), and the
  「已完成任务点 x/y」 banner counts the whole course. Nothing here reads a counter to
  decide progress: every answer is measured from the catalog rows, the tab list, or the
  `ans-job-finished` marker.

`Page` from :mod:`.cdp` cannot enumerate frames (it only exposes the main frame's
`Runtime.evaluate`), so the snippets below walk same-origin `contentDocument`
chains from the top document inside a single evaluate - exactly how the platform's own
`checkJob()` walks `$("#iframe").contents()`. A cross-origin frame stays
invisible, and an invisible frame is reported as "unknown" rather than guessed.

All waiting goes through :class:`.control.TaskControl` so Pause/Stop is honoured
within a slice instead of after a whole page settle.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from studyflow.core.text import clean_course_title, clean_display_text
from . import session_handoff
from .control import TaskAborted, TaskControl

__all__ = [
    "ERROR_PAGE_UNREACHABLE",
    "ERROR_NOT_LOGGED_IN",
    "ERROR_CHAPTER_NOT_FOUND",
    "ERROR_NO_TASK_POINTS",
    "KIND_VIDEO",
    "KIND_AUDIO",
    "KIND_DOCUMENT",
    "KIND_QUIZ",
    "KIND_PRACTICE",
    "KIND_EXTERNAL",
    "KIND_UNKNOWN",
    "XuexitongPageError",
    "XuexitongPage",
    "chapter_id_of",
    "kind_of_job_url",
    "kind_of_label",
]

# --- public error codes ---------------------------------------------------
# Short, stable codes: the orchestrator branches on them, the UI shows them.
ERROR_PAGE_UNREACHABLE = "XUEXITONG_PAGE_UNREACHABLE"
ERROR_NOT_LOGGED_IN = "XUEXITONG_NOT_LOGGED_IN"
ERROR_CHAPTER_NOT_FOUND = "XUEXITONG_CHAPTER_NOT_FOUND"
ERROR_NO_TASK_POINTS = "XUEXITONG_NO_TASK_POINTS"

# --- task-point kinds -----------------------------------------------------
KIND_VIDEO = "video"
KIND_AUDIO = "audio"
KIND_DOCUMENT = "document"
KIND_QUIZ = "quiz"
# 练习 (随堂练习 / 章节练习) is a task type of its own. The platform serves it through the
# same work module as a 章节测验, so the two are answered the same way - but a task list
# that calls a 练习 a 测验 is simply wrong about what the user has to do.
KIND_PRACTICE = "practice"
KIND_EXTERNAL = "external"
KIND_UNKNOWN = "unknown"

# The study page the catalog frame lives in (measured: after 进入课程 the top document is
# mooc2-ans/.../mycourse/stu and it embeds mycourse/studentcourse).
_STUDY_URL_RE = r"mooc2-ans\.chaoxing\.com/mooc2-ans(-vue/fanyav3)?/(stu|studentcourse|mycourse)"

# Any top document that is already a course study page (the chapter learning page
# lives on mooc1/mooc1-1 .../mycourse/studentstudy) counts as "already in the course".
_STUDY_URL_RE_TOP = r"(mooc2-ans\.chaoxing\.com/mooc2-ans(-vue/fanyav3)?/(stu|studentcourse|mycourse)|mooc1(-1)?\.chaoxing\.com/mycourse/studentstudy)"

# 进入课程 on the Vue detail page leads to the real study page. Same shape the platform's
# own course-list links use (ref chaoxing.ts buildCourseUrl).
_STUDY_URL_TEMPLATE = (
    "https://mooc1-1.chaoxing.com/mooc-ans/visit/stucoursemiddle"
    "?courseid={course}&clazzid={clazz}&vc=1&cpi={cpi}&ismooc2=1&v=2"
)

# The catalog is server-rendered and can be read without the study shell. The browser
# already holds the sign-in cookies, so fetching it from the page is a same-session
# read: no credentials leave the tab and no extra login is involved. This is the same
# endpoint the desktop adapter uses for the course workspace's chapter list.
_CATALOG_URL = (
    "https://mooc2-ans.chaoxing.com/mooc2-ans/mycourse/studentcourse"
    "?courseid={course}&clazzid={clazz}&cpi={cpi}&ut=s"
)
# There is deliberately no chapter-url template here. `studentstudy` carries a
# page-generated `enc`; a url assembled from ids alone answers 404 or
# "enc校验失败". Chapters are only opened by reusing an already-working
# studentstudy url (same enc) or by letting the platform's own toOld() navigate.

# The repo's xuexitong Course.course_id is the composite key "cid:clazzid:cpi"
# (adapter.py builds and validates it with this very pattern).
_COURSE_KEY_RE = re.compile(r"[0-9]{1,24}:[0-9]{1,24}:[0-9]{1,24}\Z")

# First-party routes whose identity cookies prove a signed-in Chaoxing session.
BASE_COOKIE_URLS = (
    "https://i.chaoxing.com/",
    "https://i.chaoxing.com/base",
    "https://mooc1.chaoxing.com/visit/courses",
    "https://mooc1-1.chaoxing.com/mooc-ans/visit/stucoursemiddle",
)
_CHAPTER_ID_RE = re.compile(r"[0-9]{1,24}\Z")
_CHAPTER_ID_IN_URL_RE = re.compile(r"[?&]chapterId=([^&#]+)")

# ref chaoxing.ts chapterIdOf: toOld(courseId, chapterId, clazzId, ...) - the SECOND
# argument. Matching the whole onclick loosely is fatal: the first argument is the same
# courseId on every row, so every row would read as chapter 1.
_ONCLICK_CHAPTER_RE = re.compile(r"toOld\s*\(\s*[^,]+,\s*([^,]+?)\s*,")

# ref jobpoint.ts: the order matters. Video module urls also contain "modules/", so
# video has to be tested before document.
_VIDEO_URL_RE = re.compile(r"ananas/modules/video|modules/video/|insertvideo", re.I)
_DOC_URL_RE = re.compile(
    r"ananas/modules/(pdf|doc|document|office|ppt)"
    r"|modules/(pdf|doc|document|office|ppt)/"
    r"|insertdoc"
    r"|\.pdf(\?|$)",
    re.I,
)
_QUIZ_URL_RE = re.compile(
    r"selectWorkQuestion|work/work|VideoQuestion|ExamWork"
    r"|/(work|exam)/(start|answer|question|doHomeWork)",
    re.I,
)
# The reference has no audio kind (its JobKind is video/document/quiz/unknown), but the
# platform plays audio task points through the same ananas module scheme and the Python
# engine already reports Audio heartbeats, so the kind is recognised here.
_AUDIO_URL_RE = re.compile(r"ananas/modules/audio|modules/audio/|insertaudio|\.mp3(\?|$)", re.I)

# DOM fallbacks for a task point whose iframe has not committed a url yet (a lazy-loaded
# quiz iframe is literally absent until its tab is opened - AGENTS.md 事实4).
_DOM_VIDEO_SELECTOR = "video"
_DOM_AUDIO_SELECTOR = "audio"
_DOM_DOC_SELECTOR = ".docContent, .ans-insertimg"
_DOM_WORK_SELECTOR = "a[href*='/work/'], a[href*='/exam/']"

# --- JS helpers -----------------------------------------------------------
_JS_COMMON = r"""
var sfDocs = function () {
  var out = [document];
  for (var i = 0; i < out.length && i < 24; i++) {
    var frames = [];
    try { frames = out[i].querySelectorAll('iframe'); } catch (e) { frames = []; }
    for (var j = 0; j < frames.length; j++) {
      var cd = null;
      try { cd = frames[j].contentDocument; } catch (e) { cd = null; }
      if (cd && cd.documentElement && out.indexOf(cd) < 0) { out.push(cd); }
    }
  }
  return out;
};
var sfUrl = function (el) {
  try {
    var w = el.contentWindow;
    if (w && w.location && w.location.href && String(w.location.href) !== 'about:blank') {
      return String(w.location.href);
    }
  } catch (e) {}
  return String((el.getAttribute && el.getAttribute('src')) || '');
};
var sfAbs = function (u) {
  try { return new URL(String(u || ''), document.baseURI).href; } catch (e) { return String(u || ''); }
};
var sfText = function (el) {
  var t = '';
  try { t = el.innerText || el.textContent || ''; } catch (e) { t = ''; }
  return String(t).replace(/\s+/g, ' ').trim();
};
var sfDocsHref = function (docs, needle) {
  for (var i = 0; i < docs.length; i++) {
    var href = '';
    try { href = String(docs[i].location.href || ''); } catch (e) { href = ''; }
    if (!needle) { if (href) { return href; } continue; }
    if (href.indexOf(needle) >= 0) { return href; }
  }
  return '';
};
var sfClickText = function (wanted) {
  var docs = sfDocs();
  for (var i = 0; i < docs.length; i++) {
    var nodes = [];
    try { nodes = docs[i].querySelectorAll('a,button,li,span,div,strong,p'); } catch (e) { nodes = []; }
    for (var k = 0; k < nodes.length; k++) {
      var el = nodes[k];
      if (sfText(el) !== wanted) { continue; }
      // Prefer the actionable anchor/button over its text span: the Vue shell binds the
      // navigation handler to the <a data-url=...>, and clicking the inner span only
      // flips pageHeader without loading the studentcourse frame.
      var tag = String(el.tagName || '').toUpperCase();
      var inner = false;
      for (var c = 0; c < el.children.length; c++) {
        if (sfText(el.children[c]) === wanted) { inner = true; break; }
      }
      if (inner && tag !== 'A' && tag !== 'BUTTON') { continue; }
      try { el.scrollIntoView({ block: 'center' }); } catch (e) {}
      try { el.click(); return true; } catch (e) { return false; }
    }
  }
  return false;
};
"""

# The cards probe is shared by "is the cards frame there / which num is displayed".
_JS_CARDS_SCAN = r"""
var docs = sfDocs(), hasCards = false, num = null;
var cardsHref = sfDocsHref(docs, 'knowledge/cards');
if (cardsHref) {
  hasCards = true;
  var numMatch = /[?&]num=(-?\d+)/.exec(cardsHref);
  if (numMatch) { num = Number(numMatch[1]); }
}
"""


def _js(body: str) -> str:
    """Compose one self-contained IIFE out of the shared helpers and *body*."""
    return "(function () {\n" + _JS_COMMON + body + "\n})()"


def _js_str(value: str) -> str:
    """JSON string literal that keeps CJK readable inside the expression."""
    return json.dumps(str(value), ensure_ascii=False)


_JS_LOGIN_STATE = r"""
// @sf-login-state
var body = document.body ? String(document.body.innerText || '') : '';
return {
  href: String(location.href || ''),
  phone: !!document.querySelector('#phone'),
  pwd: !!document.querySelector('#pwd'),
  marker: !!document.querySelector(
    '#nav_schedule, #nav_course, .nav_content, [class*="nav_content"], #mySpace'),
  mooc2: String(location.href || '').indexOf('mooc2-ans.chaoxing.com') >= 0,
  bodyLength: body.length
};
"""

_JS_ENTER_COURSE = (
    r"""
// @sf-enter-course
var top = String(location.href || '');
var docs = sfDocs();
var hasCatalog = false;
for (var i = 0; i < docs.length; i++) {
  var frameHref = '';
  try { frameHref = String(docs[i].location.href || ''); } catch (e) { frameHref = ''; }
  if (frameHref.indexOf('studentcourse') >= 0) { hasCatalog = true; }
}
if (hasCatalog || new RegExp("""
    + _js_str(_STUDY_URL_RE_TOP)
    + r""").test(top)) {
  return { study: true, clicked: false };
}
return { study: false, clicked: sfClickText("""
    + _js_str("进入课程")
    + r""") };
"""
)

_JS_STUDY_READY = (
    r"""
// @sf-study-ready
var top = String(location.href || '');
var docs = sfDocs();
var hasCatalog = false;
for (var i = 0; i < docs.length; i++) {
  var frameHref = '';
  try { frameHref = String(docs[i].location.href || ''); } catch (e) { frameHref = ''; }
  if (frameHref.indexOf('studentcourse') >= 0) { hasCatalog = true; }
}
return hasCatalog || new RegExp("""
    + _js_str(_STUDY_URL_RE)
    + r""").test(top);
"""
)

_JS_CLICK_TEXT_TEMPLATE = r"""
// @sf-click-text
return sfClickText(%s);
"""

_JS_CHAPTER_LIST = r"""
// @sf-chapter-list
var docs = sfDocs();
for (var i = 0; i < docs.length; i++) {
  var nodes = [];
  try { nodes = docs[i].querySelectorAll('[class*="chapter_item"]'); } catch (e) { nodes = []; }
  if (!nodes.length) { continue; }
  var out = [];
  for (var k = 0; k < nodes.length; k++) {
    var el = nodes[k];
    var html = String(el.outerHTML || '');
    var text = sfText(el);
    var label = el.querySelector('a.clicktitle') || el.querySelector('.clicktitle');
    var titleText = label ? sfText(label) : text;
    var pending = el.querySelector('.catalog_points_yi');
    var pendingRaw = pending ? String(pending.textContent || '').replace(/\s+/g, '') : '';
    var pendingKnown = !!pending && /^-?\d+$/.test(pendingRaw);
    var level = 0;
    var up = el.parentElement;
    while (up) {
      if (String(up.className || '').indexOf('chapter_item') >= 0) { level += 1; }
      up = up.parentElement;
    }
    out.push({
      onclick: String(el.getAttribute('onclick') || ''),
      title: titleText.slice(0, 60),
      markedDone: html.indexOf('icon_yiwanc') >= 0
        || text.indexOf('已完成') >= 0
        || /completed|finished|done/.test(String(el.className || '')),
      pendingKnown: pendingKnown,
      pending: pendingKnown ? Number(pendingRaw) : null,
      level: level
    });
  }
  return out;
}
return [];
"""

_JS_CHAPTER_COUNT = r"""
// @sf-chapter-count
var docs = sfDocs(), total = 0;
for (var i = 0; i < docs.length; i++) {
  var nodes = [];
  try { nodes = docs[i].querySelectorAll('[class*="chapter_item"]'); } catch (e) { nodes = []; }
  for (var k = 0; k < nodes.length; k++) {
    var oc = String(nodes[k].getAttribute('onclick') || '');
    if (/toOld\s*\(\s*[^,]+,\s*[^,]+?\s*,/.test(oc)) { total += 1; }
  }
}
return total;
"""

_CATALOG_FETCH_TEMPLATE = r"""
// @sf-fetch-catalog
(async function () {
  try {
    var response = await fetch(%s, { credentials: 'include', cache: 'no-store' });
    return {
      ok: !!response.ok,
      status: Number(response.status || 0),
      url: String(response.url || ''),
      text: await response.text()
    };
  } catch (error) {
    return { ok: false, status: 0, url: '', text: '',
             error: String((error && error.message) || error) };
  }
})()
"""

_JS_OPEN_CHAPTER = r"""
// @sf-open-chapter
var wanted = %s;
var docs = sfDocs();
for (var i = 0; i < docs.length; i++) {
  var nodes = [];
  try { nodes = docs[i].querySelectorAll('[onclick]'); } catch (e) { nodes = []; }
  for (var k = 0; k < nodes.length; k++) {
    var oc = String(nodes[k].getAttribute('onclick') || '');
    var m = /toOld\s*\(\s*[^,]+,\s*([^,]+?)\s*,/.exec(oc);
    if (!m) { continue; }
    var cid = m[1].replace(/^['"]|['"]$/g, '').trim();
    if (cid !== wanted) { continue; }
    try { nodes[k].scrollIntoView({ block: 'center' }); } catch (e) {}
    try { nodes[k].click(); return true; } catch (e) { return false; }
  }
}
return false;
"""

_JS_ON_CHAPTER = r"""
// @sf-on-chapter
var href = String(location.href || '');
return href.indexOf('chapterId=' + %s) >= 0;
"""

#: The catalog's toOld(courseId, chapterId, clazzId, 0) is the only public way to
#: turn a chapter id into a signed studentstudy url: it reads the page-scoped enc,
#: cpi and domain from its own scope. Calling it is equivalent to clicking the row
#: and still works when the catalog rows themselves are not rendered.
_JS_CALL_TO_OLD = r"""
// @sf-to-old
var args = [%s, %s, %s, 0];
var docs = sfDocs();
var ordered = [];
for (var i = 0; i < docs.length; i++) {
  var href = '';
  try { href = String(docs[i].location.href || ''); } catch (e) { href = ''; }
  if (href.indexOf('studentcourse') >= 0) { ordered.push(docs[i]); }
}
for (var i = 0; i < docs.length; i++) {
  if (ordered.indexOf(docs[i]) < 0) { ordered.push(docs[i]); }
}
for (var i = 0; i < ordered.length; i++) {
  var w = null;
  try { w = ordered[i].defaultView; } catch (e) { w = null; }
  if (!w) { continue; }
  try {
    if (typeof w.toOld === 'function') {
      w.toOld.apply(w, args);
      return true;
    }
  } catch (e) {}
}
return false;
"""

#: A committed url is not proof the chapter exists: the platform keeps `chapterId` in
#: the address bar while serving its 404 shell (`document.title` is literally "404").
#: Probing this before any task-point wait turns a multi-minute stall into a retry.
_JS_ERROR_PAGE = r"""
// @sf-error-page
var title = '';
try { title = String(document.title || ''); } catch (e) {}
if (/404|not\s*found/i.test(title)) { return true; }
var text = '';
try { text = String((document.body && document.body.innerText) || ''); } catch (e) {}
text = text.replace(/\s+/g, ' ').slice(0, 600);
if (/enc校验失败|enc\s*校验失败/i.test(text)) { return true; }
if (/页面不存在|页面未找到|您访问的页面不存在|访问的页面不存在|找不到(该|此)?页面|页面走丢了/.test(text)) {
  return true;
}
return /\b404\b/.test(text) && /(not\s*found|不存在|错误)/i.test(text);
"""

_JS_CARDS_STATE = (
    "// @sf-cards-state\n" + _JS_CARDS_SCAN + "\nreturn { hasCards: hasCards, num: num };\n"
)

_JS_CARDS_NUM = "// @sf-cards-num\n" + _JS_CARDS_SCAN + "\nreturn hasCards && num === %s;\n"

_JS_TASK_TABS = r"""
// @sf-task-tabs
var docs = sfDocs();
for (var i = 0; i < docs.length; i++) {
  var ul = null;
  try { ul = docs[i].querySelector('ul.prev_ul'); } catch (e) { ul = null; }
  if (!ul) { continue; }
  var lis = ul.querySelectorAll('li');
  var out = [];
  for (var k = 0; k < lis.length; k++) {
    var li = lis[k];
    var oc = String(li.getAttribute('onclick') || '');
    var m = /changeDisplayContent\(\s*(\d+)\s*,\s*(\d+)/.exec(oc);
    var cls = String(li.className || '');
    out.push({
      index: m ? Number(m[1]) : (k + 1),
      label: sfText(li).slice(0, 80),
      active: cls.indexOf('active') >= 0,
      markedDone: String(li.innerHTML || '').indexOf('icon_yiwanc') >= 0
        || cls.indexOf('ans-job-finished') >= 0,
      onclick: oc
    });
  }
  return out;
}
return [];
"""

#: The chapter shell commits its url before the task row is in the DOM, and the
#: cards probe returns an object (always truthy), so readiness needs its own probe.
#: Without this the engine measured an empty task list and reported every chapter as
#: "no pending task points".
_JS_TASK_READY = r"""
// @sf-task-ready
var docs = sfDocs();
for (var i = 0; i < docs.length; i++) {
  var tabs = 0;
  try { tabs = docs[i].querySelectorAll('ul.prev_ul li').length; } catch (e) { tabs = 0; }
  if (tabs > 0) { return true; }
  var cards = 0;
  try { cards = docs[i].querySelectorAll('.ans-attach-ct .ans-job-icon').length; } catch (e) { cards = 0; }
  if (cards > 0) { return true; }
}
return false;
"""

_JS_OPEN_TAB = r"""
// @sf-open-tab
var wanted = Number(%s);
var docs = sfDocs();
for (var i = 0; i < docs.length; i++) {
  var lis = [];
  try {
    var ul = docs[i].querySelector('ul.prev_ul');
    if (ul) { lis = ul.querySelectorAll('li'); }
  } catch (e) { lis = []; }
  for (var k = 0; k < lis.length; k++) {
    var li = lis[k];
    var oc = String(li.getAttribute('onclick') || '');
    var m = /changeDisplayContent\(\s*(\d+)\s*,\s*(\d+)/.exec(oc);
    var idx = m ? Number(m[1]) : (k + 1);
    if (idx !== wanted) { continue; }
    try { li.scrollIntoView({ block: 'center' }); } catch (e) {}
    // The reference measured that calling the platform's own changeDisplayContent is
    // more reliable than a synthetic click: it rewrites the cards iframe src and the
    // active tab in one step. A click can be swallowed by an overlay, and on the live
    // quiz pages it often left the cards frame on the previous num=.
    var call = /changeDisplayContent\s*\(([^)]*)\)/.exec(oc);
    if (call) {
      var win = docs[i].defaultView;
      var owners = [win, win && win.top, window];
      for (var o = 0; o < owners.length; o++) {
        var owner = owners[o];
        if (!owner || typeof owner.changeDisplayContent !== 'function') { continue; }
        var raw = call[1].split(',');
        var argv = [];
        for (var a = 0; a < raw.length; a++) {
          var token = String(raw[a] || '').replace(/^\s+|\s+$/g, '');
          if ((token.charAt(0) === "'" && token.charAt(token.length - 1) === "'")
              || (token.charAt(0) === '"' && token.charAt(token.length - 1) === '"')) {
            token = token.slice(1, -1);
          } else if (/^-?\d+(\.\d+)?$/.test(token)) {
            token = Number(token);
          }
          argv.push(token);
        }
        while (argv.length < 7) { argv.push(''); }
        try {
          owner.changeDisplayContent.apply(owner, argv);
          return true;
        } catch (e) {}
      }
    }
    // Fallback for shells whose onclick is not a changeDisplayContent call or whose
    // function lives somewhere unreachable from this frame.
    try {
      li.click();
      return true;
    } catch (e) {}
    return false;
  }
}
return false;
"""

_JS_CLICK_TAB = r"""
// @sf-click-tab
var wanted = Number(%s);
var docs = sfDocs();
for (var i = 0; i < docs.length; i++) {
  var lis = [];
  try {
    var ul = docs[i].querySelector('ul.prev_ul');
    if (ul) { lis = ul.querySelectorAll('li'); }
  } catch (e) { lis = []; }
  for (var k = 0; k < lis.length; k++) {
    var li = lis[k];
    var oc = String(li.getAttribute('onclick') || '');
    var m = /changeDisplayContent\(\s*(\d+)\s*,\s*(\d+)/.exec(oc);
    var idx = m ? Number(m[1]) : (k + 1);
    if (idx !== wanted) { continue; }
    try { li.scrollIntoView({ block: 'center' }); } catch (e) {}
    try { li.click(); return true; } catch (e) { return false; }
  }
}
return false;
"""

_JS_TAB_ACTIVE = r"""
// @sf-tab-active
var wanted = Number(%s);
var docs = sfDocs();
for (var i = 0; i < docs.length; i++) {
  var lis = [];
  try {
    var ul = docs[i].querySelector('ul.prev_ul');
    if (ul) { lis = ul.querySelectorAll('li'); }
  } catch (e) { lis = []; }
  for (var k = 0; k < lis.length; k++) {
    var oc = String(lis[k].getAttribute('onclick') || '');
    var m = /changeDisplayContent\(\s*(\d+)\s*,\s*(\d+)/.exec(oc);
    var idx = m ? Number(m[1]) : (k + 1);
    if (idx !== wanted) { continue; }
    var li = lis[k];
    if (String(li.className || '').indexOf('active') >= 0) { return true; }
    try {
      if (li.querySelector('.active,[class*="active"]')) { return true; }
    } catch (e) {}
    return false;
  }
}
return false;
"""

_JS_JOB_POINTS = (
    r"""
// @sf-job-points
var docs = sfDocs(), out = [];
for (var i = 0; i < docs.length; i++) {
  var cards = [];
  try { cards = docs[i].querySelectorAll('.ans-attach-ct'); } catch (e) { cards = []; }
  for (var k = 0; k < cards.length; k++) {
    var card = cards[k];
    // Only icon-carrying cards are task points; the discussion block (insertbbs) also
    // uses .ans-attach-ct and must not be counted (AGENTS.md 事实4).
    if (!card.querySelector('.ans-job-icon')) { continue; }
    var done = false;
    var node = card;
    for (var d = 0; d < 5 && node; d++) {
      if (String(node.className || '').indexOf('ans-job-finished') >= 0) { done = true; }
      node = node.parentElement;
    }
    var iframe = card.querySelector('iframe');
    if (iframe && String(iframe.getAttribute('data-ch-finished') || '') === '1') { done = true; }
    var inview = false;
    try {
      var rect = card.getBoundingClientRect();
      var win = docs[i].defaultView || window;
      inview = rect.height > 0 && rect.bottom > 0 && rect.top < win.innerHeight;
    } catch (e) {}
    out.push({
      order: out.length,
      done: done,
      url: iframe ? sfUrl(iframe) : '',
      video: !!card.querySelector("""
    + _js_str(_DOM_VIDEO_SELECTOR)
    + r"""),
      audio: !!card.querySelector("""
    + _js_str(_DOM_AUDIO_SELECTOR)
    + r"""),
      document: !!card.querySelector("""
    + _js_str(_DOM_DOC_SELECTOR)
    + r"""),
      work: !!card.querySelector("""
    + _js_str(_DOM_WORK_SELECTOR)
    + r"""),
      inView: inview,
      label: sfText(card).slice(0, 60)
    });
  }
}
return out;
"""
)

_JS_PAGE_DONE = r"""
// @sf-page-done
var docs = sfDocs(), found = false, all = true;
for (var i = 0; i < docs.length; i++) {
  var cards = [];
  try { cards = docs[i].querySelectorAll('.ans-attach-ct'); } catch (e) { cards = []; }
  for (var k = 0; k < cards.length; k++) {
    if (!cards[k].querySelector('.ans-job-icon')) { continue; }
    found = true;
    if (String(cards[k].className || '').indexOf('ans-job-finished') < 0) { all = false; }
  }
}
return found ? all : null;
"""

_JS_WORK_LINK = r"""
// @sf-work-link
var docs = sfDocs();
for (var i = 0; i < docs.length; i++) {
  var links = [];
  try { links = docs[i].querySelectorAll('a[href]'); } catch (e) { links = []; }
  for (var k = 0; k < links.length; k++) {
    var href = String(links[k].getAttribute('href') || '');
    if (href.indexOf('javascript:') === 0) { continue; }
    if (!/selectWorkQuestion|doHomeWork|\/work\/|\/exam\/|workId=/i.test(href)) { continue; }
    return sfAbs(href);
  }
}
return '';
"""

_JS_TITLE = r"""
// @sf-title
return String(document.title || '');
"""

class XuexitongPageError(Exception):
    """A page operation failed.

    Messages stay short and never carry urls, cookies or page bodies: they end up in the
    service log and in the UI.
    """

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


# --- pure helpers ---------------------------------------------------------
def _clean(value: Any, limit: int = 200) -> str:
    return clean_display_text(value, limit)


def _int_or(value: Any, fallback: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def catalog_nodes_from_html(html_text: str) -> list[dict[str, Any]]:
    """Read chapter rows from the server-rendered catalog.

    Fallback for the study shell: the platform can serve a page whose 章节 tab never
    renders the catalog, while the catalog HTML itself is still available. Row shape
    matches :meth:`XuexitongPage.chapter_nodes` so callers cannot tell the difference.
    """
    if not isinstance(html_text, str) or not html_text:
        return []
    soup = BeautifulSoup(html_text, "html.parser")
    nodes: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in soup.select("div.chapter_unit li"):
        holder = item.select_one("div[id^=cur]")
        if holder is None:
            continue
        raw_id = str(holder.get("id") or "")
        chapter_id = raw_id[3:] if raw_id.startswith("cur") else ""
        if not _CHAPTER_ID_RE.match(chapter_id) or chapter_id in seen:
            continue
        seen.add(chapter_id)
        title_node = item.select_one("a.clicktitle")
        title = _clean(
            title_node.get_text(" ", strip=True) if title_node is not None else "", 60
        )
        status = item.get_text(" ", strip=True)
        if "已完成" in status:
            unfinished: bool | None = False
        elif "待完成" in status:
            unfinished = True
        else:
            unfinished = None
        nodes.append(
            {
                "chapter_id": chapter_id,
                "title": title,
                "index": len(nodes) + 1,
                "unfinished": unfinished,
                "level": 0,
            }
        )
    return nodes


def _digest(value: str) -> str:
    return hashlib.sha1(str(value or "").encode("utf-8")).hexdigest()[:10]


def _course_key(course_id: str) -> tuple[str, str, str]:
    """Split the repo's composite course key (`cid:clazzid:cpi`)."""
    key = str(course_id or "").strip()
    if not _COURSE_KEY_RE.match(key):
        # A malformed key is a caller bug, not a page condition: no platform error code.
        raise ValueError("Xuexitong course_id must be formatted as cid:clazzid:cpi")
    course, clazz, cpi = key.split(":")
    return course, clazz, cpi


def chapter_id_of(onclick: str) -> str:
    """Return the chapter id encoded in a catalog row's `onclick`.

    ref chaoxing.ts chapterIdOf: the id is the second argument of
    `toOld(courseId, chapterId, clazzId, ...)`. Never search the raw onclick for an
    id-looking substring - the first argument is the course id and is identical on every
    row, so a loose match reports every chapter as the first one.
    """
    match = _ONCLICK_CHAPTER_RE.search(str(onclick or ""))
    if not match:
        return ""
    return match.group(1).strip().strip("'\"")


def _is_external_url(url: str) -> bool:
    """True for content hosted outside Chaoxing (外部链接 task points)."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https"):
        return False
    host = (parts.hostname or "").lower()
    if not host:
        return False
    return not (host == "chaoxing.com" or host.endswith(".chaoxing.com"))


def kind_of_job_url(url: str) -> str:
    """Classify a task-point url (ref jobpoint.ts kindOfJobUrl)."""
    value = str(url or "").strip()
    if not value or value.startswith(("about:", "data:", "blob:")):
        return KIND_UNKNOWN
    if _VIDEO_URL_RE.search(value):
        return KIND_VIDEO
    if _AUDIO_URL_RE.search(value):
        return KIND_AUDIO
    if _DOC_URL_RE.search(value):
        return KIND_DOCUMENT
    if _QUIZ_URL_RE.search(value):
        return KIND_QUIZ
    if _is_external_url(value):
        return KIND_EXTERNAL
    return KIND_UNKNOWN


# Label text is the weakest signal and is only consulted when the structural evidence
# (iframe url, DOM node type) has nothing to say. Whole-page text matching is never used:
# the studentstudy sidebar carries 作业/待完成, which is what once turned video chapters
# into quizzes in the reference (quiz.ts NON_QUIZ_FRAME_URL).
_LABEL_KINDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("视频", "观看", "video"), KIND_VIDEO),
    (("音频", "听力", "语音", "audio"), KIND_AUDIO),
    (("文档", "阅读", "资料", "ppt", "pdf", "doc"), KIND_DOCUMENT),
    # 练习 comes before 测验: 随堂练习 also contains 练习 and the first matching row wins.
    (("练习",), KIND_PRACTICE),
    (("测验", "作业", "考试", "测试", "答题", "quiz", "学习检测", "检测"), KIND_QUIZ),
    (("外链", "链接", "网页", "外部"), KIND_EXTERNAL),
)


def kind_of_label(label: str) -> str:
    """Classify a task-point label, or "unknown" when it says nothing usable."""
    text = _clean(label, 120).lower()
    if not text:
        return KIND_UNKNOWN
    for needles, kind in _LABEL_KINDS:
        if any(needle in text for needle in needles):
            return kind
    return KIND_UNKNOWN


def _unfinished_flag(item: dict) -> bool | None:
    """Tri-state "does this catalog row still have work".

    The reference computed `markedDone || (jobCount > 0 && pendingCount === 0)`. The
    `jobCount` guard is dropped here: `input.knowledgeJobCount` is the *completed*
    count, not a total (AGENTS.md 事实3), so requiring it silently mislabels a chapter
    whose only task point is a quiz. The pending counter is authoritative when the row
    renders one, and "nothing said" stays None instead of guessing.
    """
    if item.get("pendingKnown"):
        return _int_or(item.get("pending"), 0) > 0
    if item.get("markedDone"):
        return False
    return None


def _quiz_url_of(points: list[dict]) -> str | None:
    for point in points:
        url = str(point.get("url") or "")
        if url and _QUIZ_URL_RE.search(url):
            return url
    return None


class XuexitongPage:
    """One open browser tab pointed at a Xuexitong study page."""

    # Measured settles from the reference (ms -> s). They exist because the platform
    # renders the catalog, the task tabs and the completion markers asynchronously; the
    # tests set them to 0.
    COURSE_SETTLE = 5.0
    STUDY_SETTLE = 2.5
    CATALOG_SETTLE = 5.0
    CHAPTER_SETTLE = 3.0
    TAB_SETTLE = 1.2

    OPEN_TIMEOUT = 25.0
    TAB_TIMEOUT = 15.0
    POLL_INTERVAL = 0.4

    def __init__(self, page: Any, *, control: TaskControl | None = None) -> None:
        self._page = page
        # A shared control keeps Pause/Stop responsive; a private one keeps this object
        # usable on its own (tests, ad-hoc probing).
        self._control = control if control is not None else TaskControl()
        # The catalog is read from the study shell when it renders, and from the
        # server-rendered endpoint when it does not. Caching the fallback by course keeps
        # a multi-chapter run from re-fetching it for every chapter.
        self._course_id = ""
        self._catalog_cache: dict[str, list[dict]] = {}
        # Only a chapter url that has actually rendered its task row may be trusted for
        # the next chapter. A cold tab must go through the course shell first: the bare
        # studentstudy url can commit while its inner frame stays blank, which used to
        # leave every parallel tab parked on that url.
        self._direct_ok = False
        # Last studentstudy url known to render this session. Its `enc` is page-scoped,
        # so a later chapter is opened by swapping only the chapterId in this url.
        self._studentstudy_url = ""
        # The catalog page itself has no <title>; keep the course name seen on the
        # shell so the run still reports something meaningful.
        self._course_title = ""
        # True only when this page's own study shell failed to render rows and the
        # catalog had to be fetched from the server. A catalog shared through
        # ``prime_catalog`` does not prove anything about this tab, so it must not
        # trigger the direct-url shortcut.
        self._catalog_via_http = False
        # Ported from the reference's per-session doneTabs set: the platform only marks the
        # task point that is currently displayed, so a tab observed complete has to be
        # remembered by the engine or it reads as unfinished forever.
        self._done_tabs: set[tuple[str, int]] = set()

    # --- transport ------------------------------------------------------
    def _eval(self, expression: str, *, timeout: float = 30.0) -> Any:
        self._control.throw_if_stopped()
        try:
            return self._page.evaluate(expression, timeout=timeout)
        except TaskAborted:
            raise
        except XuexitongPageError:
            raise
        except Exception as exc:  # noqa: BLE001 - any transport failure is "unreachable"
            raise XuexitongPageError(ERROR_PAGE_UNREACHABLE, "page evaluate failed") from exc

    def _wait(self, expression: str, *, timeout: float | None = None) -> bool:
        """Poll *expression* until truthy; Pause/Stop stay responsive."""
        self._control.wait_while_paused()
        deadline = time.monotonic() + float(self.OPEN_TIMEOUT if timeout is None else timeout)
        while True:
            self._control.throw_if_stopped()
            value: Any = None
            try:
                value = self._page.evaluate(expression)
            except TaskAborted:
                raise
            except Exception:  # noqa: BLE001 - a transient navigation failure is not fatal
                value = None
            if value:
                return True
            if time.monotonic() >= deadline:
                return False
            self._control.sleep(self.POLL_INTERVAL)

    def _url(self) -> str:
        try:
            return str(self._page.url() or "")
        except TaskAborted:
            raise
        except Exception:  # noqa: BLE001
            return ""

    def _is_error_page(self) -> bool:
        """Whether the committed document is the platform's 404/error shell.

        The address bar can still carry the chapter id on these pages, so neither the
        url nor a successful navigation proves the route worked. Any transport failure
        is reported as "not an error page" and left to the normal readiness waits.
        """
        try:
            return bool(self._eval(_js(_JS_ERROR_PAGE), timeout=min(self.OPEN_TIMEOUT, 5.0)))
        except TaskAborted:
            raise
        except XuexitongPageError:
            return False

    # --- login ----------------------------------------------------------
    def is_logged_in(self) -> bool:
        """True when the current document is a logged-in Chaoxing page.

        ref chaoxing.ts alreadyLoggedIn: a passport2 / /login redirect means the session
        is gone; otherwise the space navigation marker is proof, and a page with real text
        on it is accepted as a last resort. The login form itself (#phone / #pwd) is the
        strongest negative signal, so a half-rendered page is never mistaken for a session.
        """
        state = self._eval(_js(_JS_LOGIN_STATE))
        if not isinstance(state, dict):
            return False
        href = str(state.get("href") or "")
        if "passport2" in href or "/login" in href:
            return False
        if state.get("phone") or state.get("pwd"):
            return False
        if state.get("marker") or state.get("mooc2"):
            return True
        return _int_or(state.get("bodyLength"), 0) > 40

    def cookie_identity(self) -> bool:
        """Whether this profile carries a Chaoxing identity cookie anywhere.

        Used only to explain a failed course load: a page that is neither the
        login form nor a signed-in page but has an identity cookie is a redirect
        or interstitial, not a plain "please log in". Never used to grant access.
        """
        try:
            data = self._page.connection.call(
                "Network.getCookies", {"urls": list(BASE_COOKIE_URLS)}, timeout=5
            )
        except Exception:  # noqa: BLE001 - purely diagnostic
            return False
        cookies = data.get("cookies") if isinstance(data, dict) else None
        if not isinstance(cookies, list):
            return False
        return any(
            isinstance(item, dict) and item.get("name") in ("_uid", "UID")
            and str(item.get("value") or "")
            for item in cookies
        )

    def _reseed(self) -> bool:
        """Copy the saved StudyFlow sign-in into this profile and reload once.

        The learning browser runs an isolated throwaway profile. If the user signed
        in only through StudyFlow's own saved session, this profile may have no
        cookies even though the main session is still valid. This seeds it from the
        saved header and refreshes. It never writes to disk and never affects a
        browser StudyFlow does not own; any failure is a plain False.
        """
        try:
            if not session_handoff.seed_into(self._page.connection):
                return False
        except Exception:  # noqa: BLE001 - seeding is best effort, never fatal
            return False
        if not self._wait("document.readyState === 'complete'"):
            return False
        self._control.sleep(self.STUDY_SETTLE)
        return True

    # --- course ---------------------------------------------------------
    def open_course(self, course_id: str, chapter_id: str | None = None) -> None:
        """Open a course, and optionally one of its chapters.

        The chapter catalog is its own server-rendered page (studentcourse), so the
        browser opens that directly instead of landing on the 任务 tab first. The old
        进入课程 then 章节 path stays as a fallback for shells that refuse the direct
        catalog url.
        """
        course, clazz, cpi = _course_key(course_id)
        if self._course_id and self._course_id != str(course_id).strip():
            self._direct_ok = False
            self._catalog_via_http = False
            self._studentstudy_url = ""
        if not self._course_title and "/mycourse/studentstudy" not in self._url():
            try:
                self._course_title = _clean(self._eval(_js(_JS_TITLE)))
            except XuexitongPageError:
                self._course_title = ""
        self._course_id = str(course_id).strip()
        # A previous fallback already told us this shell cannot render the catalog;
        # reusing a signed chapter route skips the landing-page dance. When that route
        # does not expose its task row, fall through to the full flow instead of
        # trusting a half-loaded studentstudy page.
        if chapter_id and (
            self._catalog_via_http or self._direct_ok or self._studentstudy_url
        ):
            if self._open_chapter_direct(str(chapter_id)):
                return
        catalog_url = _CATALOG_URL.format(course=course, clazz=clazz, cpi=cpi)
        self._navigate_signed_in(catalog_url)
        self._control.sleep(self.CATALOG_SETTLE)
        if self._dom_chapter_nodes() or self._frame_chapter_nodes():
            if chapter_id:
                self.open_chapter(chapter_id)
            return
        # Some shells only accept the signed study entry; fall back to the full
        # detail → 进入课程 → 章节 sequence.
        url = _STUDY_URL_TEMPLATE.format(course=course, clazz=clazz, cpi=cpi)
        self._navigate_signed_in(url)
        self._control.sleep(self.COURSE_SETTLE)
        self._enter_course()
        self._open_catalog()
        if chapter_id:
            self.open_chapter(chapter_id)

    def _navigate_signed_in(self, url: str) -> None:
        """Navigate, re-seed the isolated profile once, then prove the session."""
        try:
            self._page.navigate(url, timeout=60.0)
        except TaskAborted:
            raise
        except Exception as exc:  # noqa: BLE001
            raise XuexitongPageError(ERROR_PAGE_UNREACHABLE, "course page did not load") from exc
        if not self.is_logged_in():
            # The isolated learning profile can lose its sign-in even though StudyFlow
            # still holds the user's saved session. Re-seed from that saved session
            # and retry once before reporting a login problem.
            if self._reseed():
                try:
                    self._page.navigate(url, timeout=60.0)
                except TaskAborted:
                    raise
                except Exception as exc:  # noqa: BLE001
                    raise XuexitongPageError(
                        ERROR_PAGE_UNREACHABLE, "course page did not load"
                    ) from exc
        if not self.is_logged_in():
            # Distinguish a real session loss from a transient redirect/interstitial
            # that a short re-wait can pass: the identity cookie is present but the
            # page never settled on either the login form or a signed-in course.
            if self.cookie_identity() and self._wait(_js(_JS_LOGIN_STATE)):
                pass
            if not self.is_logged_in():
                if self.cookie_identity():
                    raise XuexitongPageError(
                        ERROR_NOT_LOGGED_IN,
                        "the course page kept redirecting although the session cookie is "
                        "present (network is reachable, so this is a verify/interstitial "
                        "page, not a login form)",
                    )
                raise XuexitongPageError(
                    ERROR_NOT_LOGGED_IN, "the course page redirected to the login"
                )

    def _enter_course(self) -> None:
        state = self._eval(_js(_JS_ENTER_COURSE))
        if not isinstance(state, dict):
            state = {}
        if state.get("study"):
            return
        if not state.get("clicked"):
            raise XuexitongPageError(
                ERROR_PAGE_UNREACHABLE, "course page offered no study entry"
            )
        if not self._wait(_js(_JS_STUDY_READY)):
            raise XuexitongPageError(ERROR_PAGE_UNREACHABLE, "study page did not open")
        self._control.sleep(self.STUDY_SETTLE)

    def _open_catalog(self) -> None:
        # ``chapter_nodes`` also returns a catalog cached from another tab, and that
        # cache says nothing about whether *this* tab's 章节 panel is open. Probe the
        # live DOM here so a parallel tab does not click into a collapsed sidebar.
        if self._dom_chapter_nodes():
            return
        if self._frame_chapter_nodes():
            return
        # Returning to a course leaves the catalog collapsed, so 章节 is clicked again; a
        # missing click target is only fatal when the catalog really stays empty.
        self._click_text("章节")
        # The 泛雅 shell loads the catalog into a document.domain-relaxed frame, so the
        # top document's probe cannot see it; read the frame directly.
        if self._wait_frame_chapters(min(self.OPEN_TIMEOUT, 12.0)):
            self._control.sleep(self.CATALOG_SETTLE)
            return
        if self._wait(_js(_JS_CHAPTER_COUNT), timeout=min(self.OPEN_TIMEOUT, 8.0)):
            self._control.sleep(self.CATALOG_SETTLE)
            return
        # The tab can exist without its rows ever materialising (new shell, lazy frame,
        # or a click handler that ignores synthetic events). The catalog endpoint is the
        # authoritative same-session source, so use it rather than failing the run.
        rows = self._catalog_from_http()
        if rows:
            self._catalog_cache[self._course_id] = rows
            self._catalog_via_http = True
            return
        raise XuexitongPageError(ERROR_PAGE_UNREACHABLE, "chapter catalog did not load")

    def _catalog_from_http(self) -> list[dict]:
        """Fetch the server-rendered catalog inside the page's own session."""
        try:
            course, clazz, cpi = _course_key(self._course_id)
        except ValueError:
            return []
        url = _CATALOG_URL.format(course=course, clazz=clazz, cpi=cpi)
        try:
            payload = self._eval(_CATALOG_FETCH_TEMPLATE % _js_str(url))
        except XuexitongPageError:
            return []
        if not isinstance(payload, dict):
            return []
        text = payload.get("text")
        if not isinstance(text, str) or not text:
            return []
        final_url = str(payload.get("url") or "")
        if "passport2" in final_url or "/login" in final_url:
            raise XuexitongPageError(
                ERROR_NOT_LOGGED_IN, "catalog request redirected to the login"
            )
        return catalog_nodes_from_html(text)

    def _click_text(self, text: str) -> bool:
        """Click the innermost element whose whole text is *text*.

        The reference used Playwright's `text=` selector (substring, smallest element
        wins). The match here is exact on purpose: the study page also carries a
        「章节测验」 task tab, and a substring match on 章节 would open the quiz tab instead
        of the catalog toggle.
        """
        body = _JS_CLICK_TEXT_TEMPLATE % _js_str(text)
        return bool(self._eval(_js(body)))

    def course_title(self) -> str:
        """The course name as the browser shows it.

        The reference never read a title off the study page - it carried the name over
        from the course list. No stable heading selector is known there, so the document
        title is returned verbatim instead of an invented selector.
        """
        title = clean_course_title(self._eval(_js(_JS_TITLE)))
        if title:
            self._course_title = title
        return title or self._course_title

    # --- catalog --------------------------------------------------------
    def _dom_chapter_nodes(self) -> list[dict]:
        """Catalog rows that are actually rendered in this page's DOM."""
        return self._nodes_from_raw(self._eval(_js(_JS_CHAPTER_LIST)))

    def _nodes_from_raw(self, raw: Any) -> list[dict]:
        """Normalise chapter_item probes into chapter rows."""
        nodes: list[dict] = []
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            chapter_id = chapter_id_of(str(item.get("onclick") or ""))
            if not chapter_id:
                # A chapter_item without toOld is a section header, not a chapter.
                continue
            nodes.append(
                {
                    "chapter_id": chapter_id,
                    "title": _clean(item.get("title"), 60),
                    "index": len(nodes) + 1,
                    "unfinished": _unfinished_flag(item),
                    "level": _int_or(item.get("level"), 0),
                }
            )
        return nodes

    def _frame_chapter_nodes(self) -> list[dict]:
        """Catalog rows read inside the studentcourse frame itself.

        The platform relaxes document.domain on that frame, so the top document sees
        it as cross-origin and ``_JS_CHAPTER_LIST`` cannot reach it. A frame-scoped
        evaluate still shares the frame's DOM and exposes the rows.
        """
        if not hasattr(self._page, "evaluate_in_frame"):
            return []
        try:
            raw = self._page.evaluate_in_frame(
                "studentcourse",
                _js(_JS_CHAPTER_LIST),
                timeout=min(self.OPEN_TIMEOUT, 10.0),
            )
        except TaskAborted:
            raise
        except Exception:  # noqa: BLE001 - missing/slow frame is a normal miss
            return []
        return self._nodes_from_raw(raw)

    def _wait_frame_chapters(self, timeout: float) -> bool:
        deadline = time.monotonic() + max(0.1, timeout)
        while True:
            self._control.throw_if_stopped()
            if self._frame_chapter_nodes():
                return True
            if time.monotonic() >= deadline:
                return False
            self._control.sleep(self.POLL_INTERVAL)

    def _open_chapter_in_frame(self, chapter_id: str) -> bool:
        """Click a catalog row inside the studentcourse frame's own world."""
        if not hasattr(self._page, "evaluate_in_frame"):
            return False
        try:
            return bool(
                self._page.evaluate_in_frame(
                    "studentcourse",
                    _js(_JS_OPEN_CHAPTER % _js_str(chapter_id)),
                    timeout=15.0,
                )
            )
        except TaskAborted:
            raise
        except Exception:  # noqa: BLE001 - treated as "row was not clicked"
            return False

    def chapter_nodes(self) -> list[dict]:
        """The catalog rows, in page order.

        "unfinished" is tri-state: True when the row still reports pending task points,
        False when the platform marks it done (icon / 已完成 / a zero pending counter), and
        None when the page says nothing either way. "index" is 1-based over the chapter
        rows, matching the reference's own course numbering.
        """
        nodes = self._dom_chapter_nodes()
        if nodes:
            return nodes
        nodes = self._frame_chapter_nodes()
        if nodes:
            return nodes
        cached = self._catalog_cache.get(self._course_id)
        return [dict(node) for node in cached] if cached else []

    def prime_catalog(self, course_id: str, rows: list[dict]) -> None:
        """Share an already-read catalog with this page.

        Parallel chapter tabs each start on a blank page. Handing them the catalog
        keeps ``open_course`` from re-reading it; the chapter itself is still opened
        through a click or the platform's toOld(), never a hand-built url (which
        would lack the page-scoped enc).
        """
        course = str(course_id or "").strip()
        if not course or not rows:
            return
        self._course_id = course
        self._catalog_cache[course] = [dict(row) for row in rows]

    def open_chapter(self, chapter_id: str) -> None:
        """Open one catalog chapter and wait until its cards frame is there."""
        wanted = str(chapter_id or "").strip()
        if not _CHAPTER_ID_RE.match(wanted):
            raise XuexitongPageError(ERROR_CHAPTER_NOT_FOUND, "chapter id is not a platform id")
        if (self._current_chapter_id() == wanted and self._cards_state().get("hasCards")
                and self.task_view_ready()):
            self._remember_studentstudy()
            self._direct_ok = True
            return
        opened = bool(self._eval(_js(_JS_OPEN_CHAPTER % _js_str(wanted))))
        if not opened:
            # The catalog collapses after a chapter visit; expand it and retry once.
            self._click_text("章节")
            # The sidebar is lazily rendered: give it the same budget as _open_catalog
            # instead of a fixed 1s that is too short on the Vue shell.
            if not self._wait_frame_chapters(min(self.OPEN_TIMEOUT, 10.0)):
                self._wait(_js(_JS_CHAPTER_COUNT), timeout=min(self.OPEN_TIMEOUT, 6.0))
            self._control.sleep(min(self.CATALOG_SETTLE, 2.0))
            opened = bool(self._eval(_js(_JS_OPEN_CHAPTER % _js_str(wanted))))
        if not opened:
            opened = self._open_chapter_in_frame(wanted)
        if not opened:
            if self._open_chapter_direct(wanted):
                return
            raise XuexitongPageError(ERROR_CHAPTER_NOT_FOUND, "chapter is not in the catalog")
        # ref clickChapter: 3000ms after the click before anything is read.
        self._control.sleep(self.CHAPTER_SETTLE)
        if not self._wait(_js(_JS_ON_CHAPTER % _js_str(wanted))):
            # A main-world click can report success while hitting a decorative span.
            # Retry the real row inside the catalog frame before giving up.
            if self._open_chapter_in_frame(wanted):
                self._control.sleep(self.CHAPTER_SETTLE)
            if not self._wait(_js(_JS_ON_CHAPTER % _js_str(wanted))):
                if self._open_chapter_direct(wanted):
                    return
                raise XuexitongPageError(ERROR_PAGE_UNREACHABLE, "chapter page did not open")
        if self._is_error_page():
            if self._open_chapter_direct(wanted):
                return
            raise XuexitongPageError(ERROR_PAGE_UNREACHABLE, "chapter page returned an error")
        self._remember_studentstudy()
        self._direct_ok = True
        if not self._wait(_js(_JS_TASK_READY), timeout=self.TAB_TIMEOUT):
            # The click can land while the cards frame is still blank. The direct
            # route is a second chance to get the task row on screen.
            self._open_chapter_direct(wanted)

    def _remember_studentstudy(self) -> None:
        """Keep the last studentstudy url that carries a usable page-scoped enc."""
        url = self._url()
        if (
            url
            and "/mycourse/studentstudy" in url
            and "enc=" in url
            and _CHAPTER_ID_IN_URL_RE.search(url)
        ):
            self._studentstudy_url = url

    def _derived_chapter_url(self, chapter_id: str) -> str:
        """Swap chapterId inside a known-good studentstudy url, keeping its enc.

        Measured in the reference: once a studentstudy page is open, replacing the
        chapterId is enough; the page-scoped enc stays valid for sibling chapters.
        """
        base = ""
        for url in (self._url(), self._studentstudy_url):
            if (
                url
                and "/mycourse/studentstudy" in url
                and "enc=" in url
                and _CHAPTER_ID_IN_URL_RE.search(url)
            ):
                base = url
                break
        if not base:
            return ""
        return re.sub(
            r"([?&]chapterId=)[^&#]*",
            lambda match: match.group(1) + chapter_id,
            base,
            count=1,
        )

    def _call_platform_to_old(self, course: str, chapter: str, clazz: str) -> bool:
        """Let the catalog's own toOld() build the signed url instead of guessing it."""
        expression = _JS_CALL_TO_OLD % (
            _js_str(course),
            _js_str(chapter),
            _js_str(clazz),
        )
        try:
            return bool(self._eval(_js(expression), timeout=10.0))
        except XuexitongPageError:
            return False

    def _settle_chapter(self, wanted: str) -> bool:
        """Wait for a genuinely usable chapter: right url, no error shell, task row."""
        if self._is_error_page():
            return False
        if not self._wait(
            _js(_JS_ON_CHAPTER % _js_str(wanted)), timeout=min(self.OPEN_TIMEOUT, 15.0)
        ):
            return False
        if self._is_error_page():
            return False
        if not self._wait(_js(_JS_TASK_READY), timeout=self.TAB_TIMEOUT):
            self._click_text("章节")
            if self._wait(_js(_JS_TASK_READY), timeout=min(self.TAB_TIMEOUT, 8.0)):
                return True
            return self.reload_chapter()
        return True

    def _open_chapter_direct(self, chapter_id: str) -> bool:
        """Open a chapter without ever assembling a studentstudy url from ids.

        The platform signs studentstudy with a page-scoped `enc`; an url built from
        course/chapter ids answers 404 or "enc校验失败". Only two platform-owned
        routes are attempted: swap chapterId in an already-working studentstudy url
        (keeps its enc), or call the catalog's own toOld().
        """
        wanted = str(chapter_id or "").strip()
        if not _CHAPTER_ID_RE.match(wanted):
            raise XuexitongPageError(ERROR_CHAPTER_NOT_FOUND, "chapter id is not a platform id")
        if not self._course_id:
            return False
        course, clazz, _cpi = _course_key(self._course_id)
        derived = self._derived_chapter_url(wanted)
        if derived:
            try:
                self._page.navigate(derived, timeout=60.0)
            except TaskAborted:
                raise
            except Exception:  # noqa: BLE001 - fall through to the platform route
                derived = ""
            if derived:
                self._control.sleep(self.CHAPTER_SETTLE)
                if self._settle_chapter(wanted):
                    self._direct_ok = True
                    self._remember_studentstudy()
                    return True
                # The remembered enc may have expired; never replay it blindly.
                self._studentstudy_url = ""
        if self._call_platform_to_old(course, wanted, clazz):
            self._control.sleep(self.CHAPTER_SETTLE)
            if self._settle_chapter(wanted):
                self._direct_ok = True
                self._remember_studentstudy()
                return True
        self._restore_course_shell()
        return False

    def _restore_course_shell(self) -> None:
        """Leave the browser on the course page after a failed direct chapter url.

        Without this the tab stays on a bare ``mycourse/studentstudy`` address that
        looks like a broken redirect to the user and never exposes the catalog.
        """
        try:
            course, clazz, cpi = _course_key(self._course_id)
        except ValueError:
            return
        url = _STUDY_URL_TEMPLATE.format(course=course, clazz=clazz, cpi=cpi)
        try:
            self._page.navigate(url, timeout=60.0)
        except TaskAborted:
            raise
        except Exception:  # noqa: BLE001 - restoring is best effort
            return
        self._wait("document.readyState === 'complete'", timeout=min(self.OPEN_TIMEOUT, 12.0))
        self._control.sleep(self.STUDY_SETTLE)

    def task_view_ready(self) -> bool:
        """Whether the open chapter has rendered its task row / task cards."""
        try:
            return bool(self._eval(_js(_JS_TASK_READY)))
        except XuexitongPageError:
            return False

    def reload_chapter(self) -> bool:
        """Reload the open chapter once and wait for its task row again.

        A chapter whose url committed but whose task row never rendered used to be
        reported as "no pending task points". Re-entering the same page is the
        cheapest recovery and keeps the caller from skipping real work.
        """
        wanted = self._current_chapter_id()
        url = self._url()
        if not wanted or not url:
            return False
        try:
            self._page.navigate(url, timeout=60.0)
        except TaskAborted:
            raise
        except Exception:  # noqa: BLE001 - the caller turns False into a skip
            return False
        self._control.sleep(self.CHAPTER_SETTLE)
        if not self._wait(_js(_JS_ON_CHAPTER % _js_str(wanted))):
            return False
        # The page was already loaded once; give the retry a shorter budget so a
        # genuinely empty chapter does not stall the whole run.
        return self._wait(_js(_JS_TASK_READY), timeout=min(self.TAB_TIMEOUT, 6.0))

    def chapter_title(self) -> str:
        """Title of the chapter currently open, taken from its catalog row."""
        current = self._current_chapter_id()
        if not current:
            return ""
        for node in self.chapter_nodes():
            if node["chapter_id"] == current:
                return str(node["title"])
        return ""

    def _current_chapter_id(self) -> str:
        """Chapter id from the TOP-LEVEL url only.

        ref readCurrentChapterId: while the engine walks back to the course the embedded
        frames still point at the previous chapter, and the catalog highlight class names
        differ between page versions, so neither can be trusted.
        """
        match = _CHAPTER_ID_IN_URL_RE.search(self._url())
        return match.group(1).strip() if match else ""

    def _cards_state(self) -> dict:
        state = self._eval(_js(_JS_CARDS_STATE))
        return state if isinstance(state, dict) else {}

    # --- task points ----------------------------------------------------
    def _read_tabs_raw(self) -> list[dict]:
        raw = self._eval(_js(_JS_TASK_TABS))
        tabs: list[dict] = []
        for pos, item in enumerate(raw if isinstance(raw, list) else [], start=1):
            if not isinstance(item, dict):
                continue
            tabs.append(
                {
                    "index": _int_or(item.get("index"), pos),
                    "label": _clean(item.get("label"), 80),
                    "active": bool(item.get("active")),
                    "markedDone": bool(item.get("markedDone")),
                    "onclick": str(item.get("onclick") or ""),
                }
            )
        return tabs

    def task_tabs(self) -> list[dict]:
        """The chapter's task points as `ul.prev_ul` tabs, in page order.

        "done" is only ever True on evidence: the platform's own marker on the tab, a tab
        this object watched complete earlier in the session, or - for the tab that is
        displayed right now - every `.ans-job-icon` card carrying `ans-job-finished`
        (the platform's own checkJob criterion). A tab that was never opened reports False,
        because nothing proves it.
        """
        chapter = self._current_chapter_id()
        active_done: bool | None = None
        tabs: list[dict] = []
        for item in self._read_tabs_raw():
            done = item["markedDone"] or (chapter, item["index"]) in self._done_tabs
            if not done and item["active"]:
                if active_done is None:
                    active_done = self._current_page_done()
                done = active_done is True
            labelled = kind_of_label(item["label"])
            if labelled in (KIND_QUIZ, KIND_PRACTICE):
                # A quiz/practice point's own label (「2学习检测」「章节测验」「随堂练习」…) is
                # authoritative. The cards frame keeps the previously-viewed document card in
                # view after a quiz tab is clicked open, so _active_page_kind() reports
                # "document" for it; and a lazy quiz iframe is still about:blank, so structure
                # reports nothing at all. Trust the label in both cases, active or not.
                kind = labelled
            else:
                kind = self._active_page_kind() if item["active"] else KIND_UNKNOWN
                if kind == KIND_UNKNOWN:
                    kind = labelled
                if kind == KIND_UNKNOWN and item["active"]:
                    # Lazy quiz cards stay about:blank until the tab is clicked; the tab's
                    # own label (e.g. 「2学习检测」) is the only structural evidence left.
                    kind = self._kind_of_point(
                        {"url": "", "label": item["label"], "video": False, "audio": False,
                         "document": False, "work": True})
            tabs.append(
                {
                    "index": item["index"],
                    "label": item["label"],
                    "kind": kind,
                    "done": bool(done),
                }
            )
        return tabs

    def open_task_tab(self, index: int) -> None:
        """Display task point *index* (1-based, the changeDisplayContent counter)."""
        wanted = _int_or(index, 0)
        raw = self._read_tabs_raw()
        target = next((item for item in raw if item["index"] == wanted), None)
        if target is None:
            raise XuexitongPageError(ERROR_NO_TASK_POINTS, "task point is not on this page")
        chapter = self._current_chapter_id()
        active = next((item for item in raw if item["active"]), None)
        if active is not None and active["index"] != target["index"]:
            # Remember the tab we are leaving, the way the reference's doneTabs did.
            if self._current_page_done() is True:
                self._done_tabs.add((chapter, active["index"]))
        opened = bool(self._eval(_js(_JS_OPEN_TAB % _js_str(str(target["index"])))))
        if not opened:
            raise XuexitongPageError(ERROR_NO_TASK_POINTS, "task point could not be displayed")
        # The cards frame rewrites its num= only after the page's own tab handler runs, and
        # the completion marker renders a moment later; reading immediately would report a
        # finished quiz as unfinished and re-enter an already submitted work page. If the
        # platform function did not move the cards frame, retry with a real click before
        # deciding the switch failed.
        if not self._wait(_js(_JS_CARDS_NUM % _js_str(str(wanted - 1))), timeout=self.TAB_TIMEOUT):
            self._eval(_js(_JS_CLICK_TAB % _js_str(str(wanted))))
            if not self._wait(_js(_JS_CARDS_NUM % _js_str(str(wanted - 1))),
                              timeout=self.TAB_TIMEOUT):
                # Some shells switch the tab highlight without a num= on the cards
                # frame. Accept that evidence, but never continue on a tab that did
                # not switch at all: the quiz scanner would only inspect the previous
                # page and report no_questions.
                if not self._wait(_js(_JS_TAB_ACTIVE % _js_str(str(wanted))),
                                  timeout=self.TAB_TIMEOUT):
                    raise XuexitongPageError(
                        ERROR_NO_TASK_POINTS, "task point did not become active")
        self._control.sleep(self.TAB_SETTLE)
        if self._current_page_done() is True:
            self._done_tabs.add((chapter, target["index"]))

    def _job_points(self) -> list[dict]:
        raw = self._eval(_js(_JS_JOB_POINTS))
        points: list[dict] = []
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            points.append(
                {
                    "order": _int_or(item.get("order"), len(points)),
                    "done": bool(item.get("done")),
                    "url": str(item.get("url") or ""),
                    "video": bool(item.get("video")),
                    "audio": bool(item.get("audio")),
                    "document": bool(item.get("document")),
                    "work": bool(item.get("work")),
                    "inView": bool(item.get("inView")),
                    "label": _clean(item.get("label"), 60),
                }
            )
        return points

    def _current_page_done(self) -> bool | None:
        """Whether every task point on the displayed cards page is finished.

        This is the platform's own checkJob() criterion, used instead of the
        iframe-ancestor chain because that chain breaks on some card structures (a card
        whose container is `ans-attach-ct ans-job-finished` was measured reporting
        unfinished). None means no task point is measurable at all.
        """
        value = self._eval(_js(_JS_PAGE_DONE))
        if value is None:
            return None
        return bool(value)

    def _kind_of_point(self, point: dict, fallback_label: str = "") -> str:
        # 随堂练习 is served through the same work/selectWorkQuestion module as a 章节测验,
        # so the iframe url cannot separate them; the tab label can, and it is the only
        # place the distinction exists. Answering is identical, so a mistake here costs
        # display accuracy only - but it is the difference between the task list saying
        # 练习 and saying 测验.
        #
        # A card that lazy-loads its quiz iframe (about:blank until clicked) even after the
        # tab is opened carries no url to classify; fallback_label (the task tab's own text,
        # e.g. 「2学习检测」) is then the only signal left, so it is consulted before the
        # about:blank url gives up.
        label = str(point.get("label") or "") or fallback_label
        if kind_of_label(label) == KIND_PRACTICE:
            return KIND_PRACTICE
        kind = kind_of_job_url(str(point.get("url") or ""))
        if kind != KIND_UNKNOWN:
            return kind
        # The iframe may still be about:blank (a lazy quiz is absent until opened), so fall
        # back to what the card itself contains.
        if point.get("video"):
            return KIND_VIDEO
        if point.get("audio"):
            return KIND_AUDIO
        if point.get("document"):
            return KIND_DOCUMENT
        if point.get("work"):
            return KIND_QUIZ
        return kind_of_label(label)

    def _active_page_kind(self) -> str:
        """Kind of the displayed task point: structure first, label last."""
        points = self._job_points()
        ordered = [p for p in points if not p["done"]] + [p for p in points if p["done"]]
        for point in ordered:
            kind = self._kind_of_point(point)
            if kind != KIND_UNKNOWN:
                return kind
        return KIND_UNKNOWN

    def current_task_kind(self) -> str:
        """Kind of the task point the engine should work on right now.

        ref jobpoint.ts pickActiveJob: the first unfinished point, preferring the one in
        view; when nothing is left unfinished the answer is "unknown" so the caller stops
        instead of pumping a finished page. Labels are only consulted when the page
        carries no measurable task point at all.
        """
        points = self._job_points()
        unfinished = [point for point in points if not point["done"]]
        if unfinished:
            in_view = [point for point in unfinished if point["inView"]]
            chosen = in_view[0] if in_view else unfinished[0]
            # The in-view card is usually empty for a lazy quiz (about:blank), and a quiz
            # tab clicked open leaves the previous document card in view. So when the card
            # itself says nothing (no url/video/audio/document/work evidence) fall back to
            # the tab row, which names the point even before its iframe loads.
            if not (chosen.get("url") or chosen.get("video") or chosen.get("audio")
                    or chosen.get("document") or chosen.get("work")):
                tabs = self.task_tabs()
                by_label = next(
                    (t for t in tabs if t["index"] and not t["done"]
                     and t["kind"] in (KIND_QUIZ, KIND_PRACTICE)), None)
                if by_label is not None:
                    return by_label["kind"]
            return self._kind_of_point(chosen)
        if points:
            return KIND_UNKNOWN
        for item in self._read_tabs_raw():
            if item["active"]:
                return kind_of_label(item["label"])
        return KIND_UNKNOWN

    def is_chapter_finished(self) -> bool:
        """Whether the open chapter has no work left.

        Ported warning from the reference: 「tabIndex 走满 != 本章做完了」. Reaching the last
        tab proves nothing - its task point may still be untouched, and that bug quietly
        skipped a 章节测验 for good. Completion needs independent confirmation, so here
        every tab must be confirmed done, or - when the chapter does not paginate - every
        card must carry `ans-job-finished`. A chapter with no measurable task point is
        never reported as finished.
        """
        tabs = self.task_tabs()
        if tabs:
            return all(tab["done"] for tab in tabs)
        points = self._job_points()
        if points:
            return all(point["done"] for point in points)
        return False

    def quiz_url(self) -> str | None:
        """The work/quiz page belonging to the open chapter, or None.

        The quiz iframe is lazy-loaded and lives in its own tab (AGENTS.md 事实4), so it is
        looked for in the displayed cards first, then by opening the quiz-labelled tab, and
        only then as a work/exam link on the page.
        """
        url = _quiz_url_of(self._job_points())
        if url:
            return url
        for item in self._read_tabs_raw():
            if item["active"] or kind_of_label(item["label"]) not in (KIND_QUIZ, KIND_PRACTICE):
                continue
            try:
                self.open_task_tab(item["index"])
            except XuexitongPageError:
                continue
            url = _quiz_url_of(self._job_points())
            if url:
                return url
        link = self._eval(_js(_JS_WORK_LINK))
        return str(link) if link else None

    # --- library-facing view -------------------------------------------
    def task_points(self) -> list[dict]:
        """Flat task-point list for :mod:`.jobpoint`, in page order."""
        if self._read_tabs_raw():
            out: list[dict] = []
            for tab in self.task_tabs():
                out.append(
                    {
                        "uid": "tab-%d-%s" % (tab["index"], _digest(tab["label"])),
                        "label": tab["label"],
                        "kind": tab["kind"],
                        "done": tab["done"],
                        "tab_index": tab["index"],
                    }
                )
            return out
        # Old pages put several task points side by side instead of paginating them.
        out = []
        for pos, point in enumerate(self._job_points(), start=1):
            out.append(
                {
                    "uid": "card-%d-%s" % (pos, _digest(point["url"] or point["label"])),
                    "label": point["label"],
                    "kind": self._kind_of_point(point),
                    "done": point["done"],
                    "tab_index": 0,
                }
            )
        return out

