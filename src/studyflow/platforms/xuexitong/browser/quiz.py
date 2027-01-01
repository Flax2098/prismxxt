"""Chapter quiz answering engine (章节测验 / 作业).

WHY this module exists
======================
A chapter quiz is not part of the chapter page. Measured on the current
Chaoxing Vue build: the chapter is paginated by tabs (ul.prev_ul > li, each one
calling changeDisplayContent(...)) and the quiz lives on its OWN tab, inside an
iframe that is only created when that tab is activated. jobUnfinishCount is
absent, knowledgeJobCount counts COMPLETED task points, and only the current
task point is rendered. So "open the chapter and look for questions" finds
nothing; the quiz has to be located frame by frame, and reaching the last tab
means nothing at all.

Three hard-won rules shape the code below:
  1. Never guess an answer. Every question must come back from the answer
     channel as one exact option letter; anything else is skipped and counted
     against the coverage gate. A wrong answer is scored against the student; a
     blank is not.
  2. Never submit a paper that is not (mostly) answered. Measured: submitting at
     less than 80% coverage means handing in the wrong answers you already know
     about, so the gate refuses before anything is clicked.
  3. Clicking submit is not submitting. The reference build logged success while
     the score never moved, because the confirmation lives in a THIRD frame with
     <a> buttons that look exactly like the cancel link. Submission is only
     reported after the page itself shows a success or a marked result.

Deliberate deviations from the reference (documented, not accidental):
  * Multi-select and 图片/字体替换 questions are left to the user, not
    force-answered. The answer channel returns ONE option index; a partial
    multi-select answer is scored wrong by construction, and the reference's
    own vision pass measured 5/5 image questions answered wrong when the model
    invented options it could not read.
  * Image questions: the reference cropped the element. The CDP page object
    here has no element-clip screenshot, so the card is scrolled to the centre
    of every ancestor viewport and the whole viewport is captured. Layout is the
    same; the model sees a little extra chrome.
"""
from __future__ import annotations

import base64
import json
import time
import urllib.request
from dataclasses import dataclass, replace
from typing import Any, Mapping, Sequence

from .ai import AIError, AIClient, ERROR_AI_DISABLED
from . import paper as _paper
from . import cxsecret as _cxsecret

ERROR_QUIZ_INVALID_MODE = "XUEXITONG_QUIZ_INVALID_MODE"

STATUS_ANSWERED = "answered"
STATUS_SKIPPED = "skipped"
STATUS_UNSUPPORTED = "unsupported"
STATUS_SUBMITTED = "submitted"

MODE_ASSIST = "assist"
MODE_AUTO = "auto"
MODES = (MODE_ASSIST, MODE_AUTO)

#: Measured in the reference: below this share of confidently answered
#: questions, handing the paper in is worse than leaving it to the user.
ANSWER_COVER_RATE = 0.8

#: Lazy-loaded cards appear a moment after the frame exists, so the scan is
#: repeated instead of concluding "empty quiz" from the first probe.
WAIT_FOR_QUESTIONS = 12.0
SCAN_INTERVAL = 0.6
#: A 练习 page renders the paper only after its 开始练习 gate is clicked, so the
#: rescan has to wait for the new document to settle.
START_SETTLE = 2.0
CONFIRM_WINDOW = 8.0
SUBMIT_WINDOW = 14.0
MAX_QUESTIONS = 60
MAX_STEM_CHARS = 400

_JS_LIB = r"""
var SF_MAX_QUESTIONS = 60;
var SF_QUIZ_WORDS = /随堂练习|章节练习|练习|章节测验|单元测验|作业|待完成|请作答|限时答题|回答下列|选择题|判断题|单选题|多选题/;
var SF_TYPE_BADGE = /[（(]?\s*(单选|多选|判断|填空|问答|简答|论述|选择)[）)]?\s*题?/;
var SF_QUIZ_URL = /selectWorkQuestion|work\/work|VideoQuestion|ExamWork|\/(work|exam)\/(start|answer|question)/i;
var SF_MARKED_URL = /selectWorkQuestionYiPiYue|selectWorkQuestion.*workAnswerId/i;
var SF_NONQUIZ_URL = /\/mycourse\/studentstudy|\/mycourse\/studentPage|\/studentstudy/i;
var SF_QUESTION_SELECTORS = ['.TiMu.newTiMu', '.TiMu', '.Zi_mu', '.newTiMu', '[id^="question"]', '.TiMuList li', '.mark_letter', '.ZYAnswer .clearfix'];
var SF_OPTION_LINE = /^\s*([A-Ha-h])\s*[\.、．,)）:：]\s*(\S[^\n]{0,200}?)\s*$/;
var SF_RARE_CJK = /[递遁叉厾孤宂呢喟唍嗔啶吓唙唔唘吇吱嗰嵢汥娓吆逓途逕遂遃遇銹銸]|(?<=[矩阵方])[遁叉厾孤宂呢]/;
var SF_PUA = /[\uE000-\uF8FF]/;
// A 练习 set opens on a gate button instead of on the paper itself. Exact, short
// labels only: the surrounding page also carries 我的练习 and 练习记录 nav links.
var SF_START_WORDS = /^(开始练习|开始答题|进入练习|立即练习|继续练习|继续答题|开始测验|开始作答|开始做题)$/;

function sfText(el) {
  try { return String(el.innerText || el.textContent || ''); } catch (e) { return ''; }
}

function sfAll(root, sel) {
  try { return Array.prototype.slice.call(root.querySelectorAll(sel)); } catch (e) { return []; }
}

function sfVisible(el) {
  if (!el) return false;
  try {
    var style = window.getComputedStyle(el);
    if (style && (style.display === 'none' || style.visibility === 'hidden')) return false;
  } catch (e) {}
  var rect = null;
  try { rect = el.getBoundingClientRect(); } catch (e) { return false; }
  if (!rect) return false;
  if (rect.width > 0 && rect.height > 0) return true;
  try { return el.offsetParent !== null; } catch (e) { return false; }
}

function sfWalkDocs() {
  var out = [];
  function visit(win, path, depth) {
    if (!win || depth > 4) return;
    var doc = null;
    try { doc = win.document; } catch (e) { return; }
    if (!doc) return;
    out.push({ doc: doc, path: path });
    var frames = [];
    try { frames = doc.querySelectorAll('iframe,frame'); } catch (e) { frames = []; }
    for (var i = 0; i < frames.length; i++) {
      var child = null;
      try { child = frames[i].contentWindow; } catch (e) { child = null; }
      if (!child) continue;
      visit(child, path ? path + '.' + i : String(i), depth + 1);
    }
  }
  visit(window, '', 0);
  return out;
}

function sfInlineFonts(onlyPath) {
  var docs = sfWalkDocs(), out = [], seen = {};
  for (var d = 0; d < docs.length; d++) {
    if (onlyPath && docs[d].path !== onlyPath) continue;
    var sheets = [];
    try { sheets = docs[d].doc.styleSheets || []; } catch (e) { continue; }
    for (var s = 0; s < sheets.length; s++) {
      var rules = null;
      try { rules = sheets[s].cssRules; } catch (e) { continue; }
      if (!rules) continue;
      for (var r = 0; r < rules.length; r++) {
        if (rules[r].type !== 5) continue;
        var family = String((rules[r].style && rules[r].style.fontFamily) || '');
        var src = String((rules[r].style && rules[r].style.src) || '');
        var match = /;base64,([^"')]+)/i.exec(src);
        if (!match) continue;
        var data = String(match[1]).replace(/\s+/g, '');
        if (!data || seen[data]) continue;
        seen[data] = 1;
        out.push({family: family, data: data});
        if (out.length >= 24) return out;
      }
    }
  }
  return out;
}

function sfFindDoc(path) {
  var docs = sfWalkDocs();
  for (var i = 0; i < docs.length; i++) if (docs[i].path === path) return docs[i].doc;
  return null;
}

function sfStartGate() {
  var docs = sfWalkDocs();
  for (var d = 0; d < docs.length; d++) {
    var doc = docs[d].doc;
    var nodes = sfAll(doc, 'a,button,span,div,li,p,strong,em,td');
    var best = null;
    var bestLen = 0;
    for (var i = 0; i < nodes.length && i < 4000; i++) {
      var el = nodes[i];
      var label = sfText(el).replace(/\s+/g, '');
      if (!label || label.length > 12) continue;
      if (!SF_START_WORDS.test(label)) continue;
      if (!sfVisible(el)) continue;
      if (best === null || label.length < bestLen) { best = el; bestLen = label.length; }
    }
    if (!best) continue;
    try { best.click(); } catch (e) { continue; }
    return docs[d].path + '|' + sfText(best).replace(/\s+/g, '').slice(0, 12);
  }
  return '';
}

function sfDocKind(doc) {
  var href = '';
  try { href = String(doc.location.href || ''); } catch (e) { href = ''; }
  if (href) {
    if (SF_MARKED_URL.test(href)) {
      // 「暂时保存」之后继续作答，地址里也会带 workAnswerId。只看 URL 会把
      // 还能作答的试卷判成已批阅，AI 就再也不填这一页了。只有页面真的写出
      // 我的答案 + 分数时才当作已批阅。
      var body = sfText(doc.body || doc.documentElement || {});
      if (body.indexOf('我的答案') >= 0 && /\d+(\.\d+)?\s*分/.test(body)) return 'marked';
      return 'quiz';
    }
    if (SF_QUIZ_URL.test(href)) return 'quiz';
    if (SF_NONQUIZ_URL.test(href)) return 'other';
  }
  var text = sfText(doc.body || doc.documentElement || {});
  if (text.length > 20 && SF_QUIZ_WORDS.test(text)) return 'quiz';
  return 'other';
}

function sfScanOptionLines(text) {
  var out = [];
  var re = /(?:^|[\s\u3000])([A-Ha-h])\s*[\.、．,)）:：]\s*([^\s\u3000][^]*?)(?=(?:[\s\u3000][A-Ha-h]\s*[\.、．,)）:：])|$)/g;
  var m = null;
  var guard = 0;
  while ((m = re.exec(text)) !== null && out.length < 8 && guard < 40) {
    guard++;
    var body = String(m[2] || '').split(/我的答案\s*[:：]?/)[0].trim();
    if (body.length > 0 && body.length <= 200) out.push({ L: String(m[1]).toUpperCase(), text: body });
    if (m.index === re.lastIndex) re.lastIndex++;
  }
  return out;
}

function sfOutermost(list) {
  var out = [];
  for (var i = 0; i < list.length; i++) {
    var nested = false;
    for (var j = 0; j < list.length; j++) {
      if (i === j || list[j] === list[i]) continue;
      if (list[j].contains && list[j].contains(list[i])) { nested = true; break; }
    }
    if (!nested) out.push(list[i]);
  }
  return out;
}

function sfHeuristic(doc) {
  var out = [];
  var nodes = sfAll(doc.body || doc.documentElement, 'div,li,td,section,p,dd,article,form');
  for (var i = 0; i < nodes.length && out.length < 60; i++) {
    var el = nodes[i];
    var text = sfText(el);
    if (text.length < 4 || text.length > 1200) continue;
    var numbered = /^\s*\d{1,3}\s*[\.、．,)）:：]/.test(text);
    if (!numbered && !SF_TYPE_BADGE.test(text.slice(0, 40))) continue;
    var controls = sfAll(el, 'input[type="radio"],input[type="checkbox"],label,[aria-label],[role="radio"],[role="checkbox"]');
    if (controls.length < 2 && sfScanOptionLines(text).length < 2) continue;
    out.push(el);
  }
  out = sfOutermost(out);
  return out.slice(0, 30);
}

function sfOptionBody(host) {
  var text = sfText(host).replace(/\s+/g, ' ').trim();
  // The letter is kept as its own field; when the option's own text still carries the
  // "A " badge (the live paper renders it inside the label), strip it so the written
  // Markdown does not read "A. A 承担...".
  text = text.replace(/^([A-Ha-h])\s+/, '').trim();
  var m = text.match(/^([A-Ha-h])\s*[\.、．,)）:：]\s*([\s\S]*)$/);
  if (m) text = String(m[2]).trim();
  return text.slice(0, 200);
}

function sfChromeChars() {
  // Every CJK character the page's own chrome (headers, nav, buttons, the non-quiz
  // frames) paints is real text. A quiz stem / option character that appears nowhere
  // else on the page cannot have come from that chrome, so a question whose glyphs are
  // largely absent from this set is font-substituted even when the font face lives in a
  // different document (the live 学习检测 page does exactly that).
  var seen = {};
  var docs = [];
  try { docs = sfWalkDocs(); } catch (e) { docs = []; }
  for (var d = 0; d < docs.length; d++) {
    var kind = 'other';
    try { kind = sfDocKind(docs[d].doc); } catch (e) { kind = 'other'; }
    if (kind === 'quiz') continue;
    var t = '';
    try { t = sfText(docs[d].doc.body || docs[d].doc.documentElement || {}); } catch (e) { t = ''; }
    for (var i = 0; i < t.length; i++) seen[t.charAt(i)] = 1;
  }
  return seen;
}

function sfReadStem(el, badgeEl, full) {
  var titleEl = null;
  try { titleEl = el.querySelector('.Zy_TItle, .tiMuTitle, .mark_letter'); } catch (e) {}
  var stem = '';
  if (titleEl) {
    var clone = null;
    try { clone = titleEl.cloneNode(true); } catch (e) { clone = null; }
    if (clone) {
      var junk = sfAll(clone, 'i.fl, .newZy_TItle, .answerScore, .newAnswerScore');
      for (var i = 0; i < junk.length; i++) {
        if (junk[i].parentNode) junk[i].parentNode.removeChild(junk[i]);
      }
      stem = sfText(clone);
    }
  }
  if (!stem.replace(/\s+/g, '')) {
    var lines = full.split(/\n+/);
    var keep = [];
    for (var j = 0; j < lines.length; j++) {
      var line = lines[j].trim();
      if (!line) continue;
      if (/^\s*(我的答案|得分|分值|正确答案)/.test(line)) continue;
      if (SF_OPTION_LINE.test(line)) continue;
      keep.push(line);
    }
    stem = keep.join(' ');
  }
  stem = stem.replace(/\u00a0/g, ' ').replace(/[ \t]+/g, ' ').trim();
  if (stem === full.replace(/\s+/g, ' ').trim()) stem = '';
  stem = stem.replace(/^\s*\d{1,3}\s*[\.、．,)）:：】\[\s]*/, '').trim();
  return stem.slice(0, 400);
}

function sfResolveUrl(src, node) {
  src = String(src || '').trim();
  if (!src) return '';
  if (/^data:image\//i.test(src)) return src;
  if (/^https?:\/\//i.test(src)) return src;
  if (src.slice(0, 2) === '//') {
    try { return new URL(src, 'https:').href; } catch (e) { return ''; }
  }
  var base = '';
  try {
    var doc = node && node.ownerDocument ? node.ownerDocument : document;
    base = String(doc.baseURI || (doc.location && doc.location.href) || '');
  } catch (e) { base = ''; }
  if (!base) return '';
  try { return new URL(src, base).href; } catch (e) { return ''; }
}
function sfAbsImg(img) {
  try {
    var src = String(img.currentSrc || img.src || '').trim();
    if (!src) {
      var attrs = ['data-src', 'data-original', 'data-url', 'imagedata'];
      for (var i = 0; i < attrs.length; i++) {
        var live = String(img.getAttribute(attrs[i]) || '').trim();
        if (live) { src = live; break; }
      }
    }
    return sfResolveUrl(src, img);
  } catch (e) { return ''; }
}
function sfCssImg(el) {
  if (!el || !el.getAttribute) return '';
  var bg = '';
  try { bg = String(window.getComputedStyle(el).backgroundImage || ''); } catch (e) { bg = ''; }
  if (!bg || bg === 'none') {
    try { bg = String(el.getAttribute('style') || ''); } catch (e) { bg = ''; }
  }
  var m = String(bg || '').match(/url\(\s*(?:"([^"]*)"|'([^']*)'|([^)'"]+))\s*\)/i);
  return m ? sfResolveUrl(m[1] || m[2] || m[3] || '', el) : '';
}
function sfImgSize(img) {
  var w = 0, h = 0;
  try { w = img.naturalWidth || 0; h = img.naturalHeight || 0; } catch (e) {}
  if (!w || !h) {
    try {
      var rect = img.getBoundingClientRect();
      w = w || rect.width || 0;
      h = h || rect.height || 0;
    } catch (e) {}
  }
  return [w, h];
}
function sfFirstImg(el) {
  var url = '', best = -1;
  try {
    var imgs = el && el.querySelectorAll ? el.querySelectorAll('img') : [];
    for (var i = 0; i < imgs.length; i++) {
      var cand = sfAbsImg(imgs[i]);
      if (!cand) continue;
      var size = sfImgSize(imgs[i]);
      var score = size[0] * size[1];
      if (score > best) { best = score; url = cand; }
    }
  } catch (e) {}
  if (!url) url = sfCssImg(el);
  return url;
}
function sfReadQuestion(el, qIdx) {
  var full = sfText(el);
  if (!full) return null;
  var badgeEl = null;
  try { badgeEl = el.querySelector('.newZy_TItle, .Zy_TItle, .tiMuTitle'); } catch (e) {}
  var badge = badgeEl ? sfText(badgeEl).slice(0, 40) : full.slice(0, 40);
  var controls = sfAll(el, 'input[type="radio"],input[type="checkbox"],label,[aria-label],[role="radio"],[role="checkbox"]');
  var rawLines = sfScanOptionLines(full);
  if (!SF_TYPE_BADGE.test(badge) && controls.length < 2 && rawLines.length < 2) return null;

  var kind = '';
  if (/多选|多项/.test(badge)) kind = 'multi';
  else if (/判断/.test(badge)) kind = 'judge';
  else if (/填空|输入|下拉/.test(badge)) kind = 'fill';
  else if (/单选|单项/.test(badge)) kind = 'single';
  else if (/问答|简答|论述/.test(badge)) kind = 'fill';
  if (!kind) {
    var head = full.slice(0, 40);
    if (/多选|多项/.test(head)) kind = 'multi';
    else if (/判断/.test(head)) kind = 'judge';
    else if (/填空|输入|下拉/.test(head)) kind = 'fill';
    else if (/单选|单项/.test(head)) kind = 'single';
    else if (/问答|简答|论述/.test(head)) kind = 'fill';
  }
  if (!kind) {
    if (sfAll(el, 'input[type="checkbox"]').length > 0) kind = 'multi';
    else if (sfAll(el, 'input[type="radio"]').length > 0) kind = 'single';
  }

  var options = [];
  var boxes = sfAll(el, 'input[type="radio"],input[type="checkbox"]');
  for (var b = 0; b < boxes.length; b++) {
    var box = boxes[b];
    var host = null;
    try { host = box.closest('label') || box.parentElement; } catch (e) { host = null; }
    if (box.id) {
      try {
        var safe = String(box.id).replace(/["\\]/g, '');
        var lab = el.querySelector('label[for="' + safe + '"]');
        if (lab) host = lab;
      } catch (e) {}
    }
    var mark = null;
    try { mark = sfText(host).trim().match(/^([A-Ha-h])\s*[\.、．,)）:：]/); } catch (e) {}
    var letter = mark ? String(mark[1]).toUpperCase() : String.fromCharCode(65 + options.length);
    var hImg = sfFirstImg(host);
    options.push({ el: host, letter: letter, text: sfOptionBody(host), img: hImg });
  }
  if (options.length < 2) {
    var roles = sfAll(el, '[role="radio"],[role="checkbox"],li.before-after');
    var guarded = [];
    for (var r = 0; r < roles.length; r++) {
      var rt = sfText(roles[r]).trim();
      if (rt.length > 2 || /[A-H]/.test(rt)) guarded.push(roles[r]);
    }
    for (var g = 0; g < guarded.length; g++) {
      var gm = sfText(guarded[g]).trim().match(/^([A-Ha-h])\s*[\.、．,)）:：]/);
      var gl = gm ? String(gm[1]).toUpperCase() : String.fromCharCode(65 + options.length);
      var gImg = sfFirstImg(guarded[g]);
      options.push({ el: guarded[g], letter: gl, text: sfOptionBody(guarded[g]), img: gImg });
    }
  }
  if (options.length < 2 && rawLines.length >= 2) {
    var hay = sfAll(el, 'li,label,div,span,p,td');
    for (var k = 0; k < rawLines.length; k++) {
      var line = rawLines[k];
      var host2 = null;
      for (var h = 0; h < hay.length; h++) {
        var cand = sfText(hay[h]).replace(/\s+/g, ' ').trim();
        if (cand.indexOf(line.text) >= 0) { host2 = hay[h]; break; }
      }
      var lImg = sfFirstImg(host2);
      options.push({ el: host2, letter: line.L, text: line.text, img: lImg });
    }
  }

  var stem = sfReadStem(el, badgeEl, full);
  var cxClass = false;
  try {
    cxClass = /font-cxsecret/.test(String(el.className || '')) || !!el.querySelector('.font-cxsecret');
  } catch (e) {}
  var titleHasImg = false;
  if (badgeEl && badgeEl.parentElement) {
    try { titleHasImg = !!badgeEl.parentElement.querySelector('img') || !!sfCssImg(badgeEl.parentElement); } catch (e) {}
  }
  if (!titleHasImg) {
    try { titleHasImg = !!el.querySelector('.Zy_TItle img, .tiMuTitle img') || !!sfCssImg(badgeEl || el); } catch (e) {}
  }
  var encrypted = titleHasImg || SF_PUA.test(stem) || SF_RARE_CJK.test(stem)
    || (cxClass && SF_RARE_CJK.test(stem));
  if (!encrypted && stem) {
    var seen = sfChromeChars();
    var han = 0, miss = 0;
    for (var ci = 0; ci < stem.length; ci++) {
      var ch = stem.charAt(ci);
      if (ch >= '\u4e00' && ch <= '\u9fff') { han++; if (!seen[ch]) miss++; }
    }
    if (han >= 6 && miss / han >= 0.3) encrypted = true;
  }
  // The stem is dropped (those glyphs are not the characters on screen) but the option
  // LETTERS stay: a picture answer is applied by letter, and an empty stem with no
  // letters cannot be answered at all.
  var stemCopy = String(stem || '');
  if (encrypted) stem = '';
  var stemImgs = [];
  try {
    var scopes = [badgeEl && badgeEl.parentElement, el];
    for (var si = 0; si < scopes.length; si++) {
      if (!scopes[si] || !scopes[si].querySelectorAll) continue;
      var imgs = scopes[si].querySelectorAll('img');
      for (var ii = 0; ii < imgs.length && stemImgs.length < 12; ii++) {
        var size = sfImgSize(imgs[ii]);
        if (size[0] && size[0] < 12) continue;
        if (size[1] && size[1] < 12) continue;
        var au = sfAbsImg(imgs[ii]);
        if (au && stemImgs.indexOf(au) < 0) stemImgs.push(au);
      }
      var bgEls = [scopes[si]];
      try { bgEls = bgEls.concat(sfAll(scopes[si], '[style*="background"]')); } catch (e) {}
      for (var bi = 0; bi < bgEls.length && stemImgs.length < 12; bi++) {
        var bu = sfCssImg(bgEls[bi]);
        if (bu && stemImgs.indexOf(bu) < 0) stemImgs.push(bu);
      }
    }
  } catch (e) {}

  var fills = sfAll(el, 'input[type="text"],input:not([type]),textarea');
  var revealed = false;
  var checked = sfAll(el, 'input:checked,[aria-checked="true"]');
  if (checked.length > 0) revealed = true;
  if (!revealed) {
    for (var q = 0; q < controls.length; q++) {
      try {
        if (/\b(checked|selected|active|on)\b/i.test(String(controls[q].className || ''))) { revealed = true; break; }
      } catch (e) {}
    }
  }

  el.setAttribute('data-sf-q', String(qIdx));
  var outOptions = [];
  for (var o = 0; o < options.length && o < 8; o++) {
    var opt = options[o];
    if (opt.el) {
      try { opt.el.setAttribute('data-sf-opt', qIdx + ':' + opt.letter); } catch (e) {}
    }
    outOptions.push({ L: opt.letter, text: opt.text, img: opt.img || '' });
  }
  for (var f = 0; f < fills.length; f++) {
    try { fills[f].setAttribute('data-sf-fill', qIdx + ':' + f); } catch (e) {}
  }
  return {
    i: qIdx,
    kind: kind || 'unknown',
    stem: stem,
    options: outOptions,
    hasInput: fills.length > 0,
    encrypted: encrypted,
    revealed: revealed,
    images: stemImgs,
    rawStem: stemCopy
  };
}

function sfScanDoc(doc, path) {
  var stale = sfAll(doc, '[data-sf-q],[data-sf-opt],[data-sf-fill]');
  for (var s = 0; s < stale.length; s++) {
    stale[s].removeAttribute('data-sf-q');
    stale[s].removeAttribute('data-sf-opt');
    stale[s].removeAttribute('data-sf-fill');
  }
  if (!doc.body) return [];
  var picked = [];
  var seen = [];
  for (var a = 0; a < SF_QUESTION_SELECTORS.length; a++) {
    var els = sfAll(doc.body, SF_QUESTION_SELECTORS[a]);
    for (var b = 0; b < els.length; b++) {
      var el = els[b];
      if (seen.indexOf(el) >= 0) continue;
      seen.push(el);
      if (sfText(el).length < 4) continue;
      picked.push(el);
      if (picked.length >= 120) break;
    }
    if (picked.length >= 120) break;
  }
  picked = sfOutermost(picked);
  if (!picked.length) picked = sfHeuristic(doc);
  var out = [];
  for (var qi = 0; qi < picked.length && out.length < SF_MAX_QUESTIONS; qi++) {
    var q = sfReadQuestion(picked[qi], out.length + 1);
    if (q) out.push(q);
  }
  return out;
}

function sfScanAll() {
  var docs = sfWalkDocs();
  var info = [];
  for (var i = 0; i < docs.length; i++) {
    var kind = sfDocKind(docs[i].doc);
    var qs = kind === 'quiz' ? sfScanDoc(docs[i].doc, docs[i].path) : [];
    if (qs.length) {
      var dref = '';
      try { dref = String(docs[i].doc.location.href || ''); } catch (e) { dref = ''; }
      if (!dref) { try { dref = String(docs[i].doc.URL || ''); } catch (e) { dref = ''; } }
      for (var qq = 0; qq < qs.length; qq++) { qs[qq].docUrl = dref; }
    }
    info.push({ path: docs[i].path, kind: kind, count: qs.length, questions: qs });
  }
  var best = null;
  var marked = false;
  for (i = 0; i < info.length; i++) {
    if (info[i].kind === 'marked') marked = true;
    if (info[i].kind !== 'quiz') continue;
    if (best === null || info[i].count > best.count) best = info[i];
  }
  var summary = [];
  for (i = 0; i < info.length; i++) summary.push({ path: info[i].path, kind: info[i].kind, count: info[i].count });
  // A frame that swaps its text face for a downloadable font renders codepoints that are
  // NOT the characters on screen, so the model must read the picture instead of the text.
  var webfont = false;
  if (best) {
    for (i = 0; i < docs.length; i++) {
      if (docs[i].path !== best.path) continue;
      try {
        var sheets = docs[i].doc.styleSheets || [];
        for (var s = 0; s < sheets.length && !webfont; s++) {
          var rules = null;
          try { rules = sheets[s].cssRules; } catch (e) { continue; }
          if (!rules) continue;
          for (var r = 0; r < rules.length; r++) {
            if (rules[r].type !== 5) continue;
            var src = String((rules[r].style && rules[r].style.src) || '');
            if (src.indexOf('url(') >= 0) { webfont = true; break; }
          }
        }
      } catch (e) {}
    }
  }
  try { window.SF_WEBFONT = webfont; } catch (e) {}
  return {
    docs: summary,
    marked: marked,
    best: best ? best.path : null,
    webfont: webfont,
    questions: best ? best.questions : []
  };
}

function sfSetValue(el, value) {
  var proto = null;
  try { proto = Object.getPrototypeOf(el); } catch (e) { proto = null; }
  var desc = null;
  if (proto) {
    try { desc = Object.getOwnPropertyDescriptor(proto, 'value'); } catch (e) { desc = null; }
  }
  if (desc && desc.set) { try { desc.set.call(el, value); } catch (e) {} }
  else { try { el.value = value; } catch (e) {} }
  try { el.dispatchEvent(new Event('input', { bubbles: true })); } catch (e) {}
  try { el.dispatchEvent(new Event('change', { bubbles: true })); } catch (e) {}
}

function sfClickByLetterText(doc, letter) {
  var cands = sfAll(doc, 'li,label,div,span,p,td,a');
  var best = null;
  for (var i = 0; i < cands.length; i++) {
    var t = sfText(cands[i]).replace(/\s+/g, ' ').trim();
    if (!t) continue;
    if (!new RegExp('^' + letter + '\\s*[\\.、．,)）:：]').test(t)) continue;
    if (t.length > 220) continue;
    if (best === null || t.length < sfText(best).length) best = cands[i];
  }
  if (!best) return false;
  try { best.click(); return true; } catch (e) { return false; }
}

function sfApplyAnswers(docPath, answers) {
  var doc = sfFindDoc(docPath);
  if (!doc) return { clicked: 0, done: [] };
  var clicked = 0;
  var done_q = [];
  for (var a = 0; a < answers.length; a++) {
    var ans = answers[a];
    if (!ans) continue;
    if (ans.letter) {
      var sel = '[data-sf-opt="' + ans.i + ':' + ans.letter + '"]';
      var target = null;
      try { target = doc.querySelector(sel); } catch (e) { target = null; }
      var done = false;
      if (target) {
        try { target.scrollIntoView({ block: 'center' }); } catch (e) {}
        try { target.click(); done = true; } catch (e) { done = false; }
      }
      if (!done) done = sfClickByLetterText(doc, ans.letter);
      if (done) { clicked++; done_q.push(ans.i); }
    } else if (ans.letters && ans.letters.length) {
      var hits = 0;
      for (var l = 0; l < ans.letters.length; l++) {
        var lsel = '[data-sf-opt="' + ans.i + ':' + ans.letters[l] + '"]';
        var ltarget = null;
        try { ltarget = doc.querySelector(lsel); } catch (e) { ltarget = null; }
        var lok = false;
        if (ltarget) {
          try { ltarget.scrollIntoView({ block: 'center' }); } catch (e) {}
          try { ltarget.click(); lok = true; } catch (e) { lok = false; }
        }
        if (!lok) lok = sfClickByLetterText(doc, ans.letters[l]);
        if (lok) hits++;
      }
      clicked += hits;
      if (hits > 0 && hits === ans.letters.length) done_q.push(ans.i);
    } else if (typeof ans.text === 'string' && ans.text) {
      var fills = sfAll(doc, '[data-sf-fill^="' + ans.i + ':"]');
      var parts = String(ans.text).split(/[；;，,|]/);
      for (var f = 0; f < fills.length; f++) {
        var value = parts.length > f ? parts[f].trim() : parts[0].trim();
        sfSetValue(fills[f], value);
        clicked++;
      }
      if (fills.length) done_q.push(ans.i);
    }
  }
  return { clicked: clicked, done: done_q };
}

function sfScrollCard(docPath, qIdx) {
  var doc = sfFindDoc(docPath);
  if (!doc) return false;
  var el = null;
  try { el = doc.querySelector('[data-sf-q="' + qIdx + '"]'); } catch (e) { el = null; }
  if (!el) return false;
  try { el.scrollIntoView({ block: 'center', inline: 'center' }); } catch (e) {}
  // The card lives in a nested iframe. scrollIntoView normally scrolls every
  // ancestor, but a fixed-height shell can swallow that scroll; compute the
  // card's viewport position and move the top window explicitly when needed.
  try {
    var rect = el.getBoundingClientRect();
    var frameTop = 0, frameLeft = 0, win = doc.defaultView;
    while (win && win !== window) {
      var frame = win.frameElement;
      if (!frame) break;
      var fr = frame.getBoundingClientRect();
      frameTop += fr.top; frameLeft += fr.left;
      win = win.parent;
    }
    var vh = window.innerHeight || 0;
    var vy = frameTop + rect.top;
    if (vh > 0 && (vy < 0 || vy + rect.height > vh)) {
      var target = Math.max(0, (window.pageYOffset || window.scrollY || 0)
        + vy - Math.max(24, (vh - rect.height) / 2));
      window.scrollTo(0, target);
    }
  } catch (e) {}
  return true;
}

// Viewport box of one question card (the window that OWNS the frame), so a picture of the
// question does not also carry the rest of the paper.
function sfCardBox(docPath, qIdx) {
  var doc = sfFindDoc(docPath);
  if (!doc) return '';
  var el = null;
  try { el = doc.querySelector('[data-sf-q="' + qIdx + '"]'); } catch (e) { el = null; }
  if (!el) return '';
  var rect = null;
  try { rect = el.getBoundingClientRect(); } catch (e) { rect = null; }
  if (!rect || rect.width < 40 || rect.height < 20) return '';
  var top = 0, left = 0, win = doc.defaultView;
  try {
    while (win && win !== window) {
      var frame = win.frameElement;
      if (!frame) break;
      var fr = frame.getBoundingClientRect();
      top += fr.top; left += fr.left;
      win = win.parent;
    }
  } catch (e) {}
  var sx = 0, sy = 0;
  try { sx = window.scrollX || 0; sy = window.scrollY || 0; } catch (e) {}
  return JSON.stringify({
    x: Math.max(0, left + rect.left + sx),
    y: Math.max(0, top + rect.top + sy),
    width: Math.min(rect.width, 1600),
    height: Math.min(rect.height, 2000)
  });
}

function sfCardViewBox(docPath, qIdx) {
  var doc = sfFindDoc(docPath);
  if (!doc) return '';
  var el = null;
  try { el = doc.querySelector('[data-sf-q="' + qIdx + '"]'); } catch (e) { el = null; }
  if (!el) return '';
  var rect = null;
  try { rect = el.getBoundingClientRect(); } catch (e) { rect = null; }
  if (!rect || rect.width < 40 || rect.height < 20) return '';
  var top = 0, left = 0, win = doc.defaultView;
  try {
    while (win && win !== window) {
      var frame = win.frameElement;
      if (!frame) break;
      var fr = frame.getBoundingClientRect();
      top += fr.top; left += fr.left;
      win = win.parent;
    }
  } catch (e) {}
  var vw = window.innerWidth || 0;
  var vh = window.innerHeight || 0;
  var x0 = Math.max(0, left + rect.left);
  var y0 = Math.max(0, top + rect.top);
  var x1 = Math.min(vw, left + rect.left + rect.width);
  var y1 = Math.min(vh, top + rect.top + rect.height);
  if (x1 - x0 < 80 || y1 - y0 < 40) return '';
  return JSON.stringify({x: x0, y: y0, width: x1 - x0, height: y1 - y0});
}

function sfSubmitClick(docPath) {
  var doc = sfFindDoc(docPath);
  if (!doc) return false;
  var cands = sfAll(doc, 'button,a,input[type="submit"],input[type="button"],[role="button"]');
  var hits = [];
  for (var i = 0; i < cands.length; i++) {
    var el = cands[i];
    if (!sfVisible(el)) continue;
    var text = (sfText(el) || el.value || '').replace(/\s+/g, '').trim();
    if (!text || text.length > 8) continue;
    if (!/^(提交|确定|确认|交卷|完成|提交答案)$/.test(text)) continue;
    hits.push(el);
  }
  if (!hits.length) return false;
  var last = hits[hits.length - 1];
  try { last.scrollIntoView({ block: 'center' }); } catch (e) {}
  try { last.click(); return true; } catch (e) { return false; }
}

function sfDraftSaveClick(docPath) {
  var doc = sfFindDoc(docPath);
  if (!doc) return false;
  var cands = sfAll(doc, 'button,a,input[type="submit"],input[type="button"],[role="button"]');
  var hits = [];
  for (var i = 0; i < cands.length; i++) {
    var el = cands[i];
    if (!sfVisible(el)) continue;
    var text = (sfText(el) || el.value || '').replace(/\s+/g, '').trim();
    if (!text || text.length > 8) continue;
    // Exact match only: a loose /保存/ hit would click "保存并提交" or a page
    // settings save, and "暂时保存" is the draft button the paper actually has.
    if (!/^(暂时保存|暂存|保存|保存答案)$/.test(text)) continue;
    hits.push(el);
  }
  if (!hits.length) return false;
  var chosen = hits[hits.length - 1];
  for (var j = 0; j < hits.length; j++) {
    var label = (sfText(hits[j]) || hits[j].value || '').replace(/\s+/g, '').trim();
    if (label === '暂时保存' || label === '暂存') { chosen = hits[j]; break; }
  }
  try { chosen.scrollIntoView({ block: 'center' }); } catch (e) {}
  try { chosen.click(); return true; } catch (e) { return false; }
}

function sfConfirmClick() {
  var docs = sfWalkDocs();
  var exact = ['#confirmSubWin[role="alertdialog"] a.bluebtn[onclick*="submitCheckTimes"]',
               '#confirmSubWin a.bluebtn', '#popok'];
  for (var d = 0; d < docs.length; d++) {
    for (var i = 0; i < exact.length; i++) {
      var el = null;
      try { el = docs[d].doc.querySelector(exact[i]); } catch (e) { el = null; }
      if (el) { try { el.click(); return 'exact'; } catch (e) {} }
    }
  }
  // The confirmation is skinned several ways (layui, AlertCon02, a Vue modal).
  // Search inside *every visible dialog* instead of guessing one class, because
  // a missed confirm leaves the paper open and the run reports "not submitted".
  var DIALOGS = '.AlertCon02,.layui-layer,.layui-layer-dialog,[role="alertdialog"],'
              + '[role="dialog"],.modal,.ant-modal,.el-dialog,.van-dialog,.weui-dialog,'
              + '.popDiv,.popupBox,.dialog';
  var OK = /^(提交|确定|确认|交卷|完成|提交答案|是|OK)$/;
  for (d = 0; d < docs.length; d++) {
    var boxes = sfAll(docs[d].doc, DIALOGS);
    for (var b = 0; b < boxes.length; b++) {
      var box = boxes[b];
      if (!sfVisible(box)) continue;
      var cands = sfAll(box, 'a,button,[role="button"],input[type="button"],'
                             + 'input[type="submit"],span,div');
      var hits = [];
      for (i = 0; i < cands.length; i++) {
        var cand = cands[i];
        if (!sfVisible(cand)) continue;
        if (cand.querySelector && cand.querySelector('a,button,[role="button"],input')) continue;
        var text = (sfText(cand) || cand.value || '').replace(/\s+/g, '').trim();
        if (!OK.test(text)) continue;
        hits.push(cand);
      }
      if (hits.length) {
        var target = hits[hits.length - 1];
        try { target = target.closest('a,button,[role="button"],input') || target; } catch (e) {}
        try { target.click(); return 'dialog'; } catch (e) {}
      }
    }
  }
  // Last resort for skins whose dialog carries no recognised wrapper: a visible
  // confirm button that is not the paper's own 提交 row.
  var CONTAINERS = '.popBottom a, .popDiv a, .layui-layer a, .layui-layer button, button';
  for (d = 0; d < docs.length; d++) {
    var cands = sfAll(docs[d].doc, CONTAINERS);
    var hits = [];
    for (i = 0; i < cands.length; i++) {
      var cand = cands[i];
      if (!sfVisible(cand)) continue;
      var cls = String(cand.className || '');
      if (cls.indexOf('btnSubmit') >= 0 || cls.indexOf('workBtnIndex') >= 0) continue;
      var text = sfText(cand).replace(/\s+/g, '').trim();
      if (!OK.test(text)) continue;
      hits.push(cand);
    }
    if (hits.length) {
      try { hits[hits.length - 1].click(); return 'text'; } catch (e) {}
    }
  }
  return '';
}

function sfDoneCheck() {
  var DONE = /提交成功|交卷成功|作业已提交|恭喜[\s\S]{0,12}(提交|完成)/;
  var docs = sfWalkDocs();
  for (var d = 0; d < docs.length; d++) {
    var text = sfText(docs[d].doc.body);
    if (text && DONE.test(text)) return 'done';
  }
  for (d = 0; d < docs.length; d++) {
    var blocks = sfAll(docs[d].doc, '.TiMu,.Cy_TItle,.result,.answerScore,.mark_item,.mark_table');
    for (var i = 0; i < blocks.length; i++) {
      var bt = sfText(blocks[i]);
      if (!bt || bt.length > 200) continue;
      if (bt.indexOf('我的答案') >= 0 && /\d+(\.\d+)?\s*分/.test(bt)) return 'marked';
    }
  }
  return '';
}
"""


# --------------------------------------------------------------------------- #
# question model
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Question:
    """One question card as read from the page.

    stem is EMPTY for image / font-substituted questions: the glyphs Chaoxing
    renders there are pua or lookalike CJK and sending them to the model
    produces confident nonsense.
    """

    index: int
    kind: str
    stem: str
    options: tuple[tuple[str, str], ...]
    has_input: bool
    encrypted: bool
    revealed: bool
    #: Absolute http(s) URLs of images in the stem and of each option's own image,
    #: captured so a paper can be written to disk (with its pictures) and read by
    #: the model even when the on-screen glyphs are font-substituted.
    images: tuple[str, ...] = ()
    option_images: tuple[str, ...] = ()
    #: The document URL the card lives in, so relative assets resolve.
    doc_url: str = ""
    #: The literal stem text when it was NOT dropped (kept for the written paper).
    raw_stem: str = ""
    #: True when the page's font-cxsecret substitution was reversed: stem and
    #: options then hold the characters actually painted on screen, so they are
    #: safe for the exported paper and for the text answer channel.
    decoded: bool = False

    @property
    def texts(self) -> list[str]:
        return [text for _, text in self.options]

    @property
    def letters(self) -> list[str]:
        return [letter for letter, _ in self.options]


def _https_url(value: Any) -> str:
    text = str(value or "").strip()
    if text.startswith(("http://", "https://")):
        return text[:2048]
    return ""


def _image_ref(value: Any) -> str:
    """An image the paper can save: http(s) or an inline data:image payload."""
    text = str(value or "").strip()
    if text.startswith(("http://", "https://")):
        return text[:2048]
    if text.startswith("data:image/"):
        return text[:2_000_000]
    return ""


def _image_headers(page: Any, urls: Sequence[str], *, referer: str = "") -> dict[str, str]:
    """Cookie/Referer headers the platform's image host expects."""
    connection = getattr(page, "connection", None)
    if connection is None:
        return {}
    unique = sorted({url for url in urls if url.startswith(("http://", "https://"))})
    if not unique:
        return {}
    try:
        result = connection.call("Network.getCookies", {"urls": unique[:32]}, timeout=10)
    except Exception:
        return {}
    cookies = result.get("cookies") if isinstance(result, dict) else None
    pairs: dict[tuple[str, str], str] = {}
    for item in cookies if isinstance(cookies, list) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        value = str(item.get("value") or "")
        domain = str(item.get("domain") or "")
        if name and value and len(name) <= 100 and len(value) <= 4096:
            pairs[(name, domain)] = name + "=" + value
    headers: dict[str, str] = {}
    cookie = "; ".join(pairs.values())
    if cookie:
        headers["Cookie"] = cookie[:8192]
    if referer:
        headers["Referer"] = referer
    headers["Accept"] = ("image/avif,image/webp,image/apng,image/svg+xml,"
                         "image/*,*/*;q=0.8")
    return headers


def _inline_fonts(page: Any, doc_path: str = "") -> list[dict[str, str]]:
    """Inline @font-face payloads, preferring the quiz document's own sheets."""
    def collect(path: str) -> list[dict[str, str]]:
        body = ("return JSON.stringify(sfInlineFonts(" + json.dumps(path) + "));"
                if path else "return JSON.stringify(sfInlineFonts());")
        try:
            raw: Any = page.evaluate(_expr(body))
        except Exception:
            return []
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except ValueError:
                return []
        if not isinstance(raw, list):
            return []
        fonts: list[dict[str, str]] = []
        for item in raw:
            if not isinstance(item, Mapping):
                continue
            data = str(item.get("data") or "").strip()
            family = str(item.get("family") or "").strip()
            if data and len(data) <= 4_000_000:
                fonts.append({"family": family, "data": data})
        return fonts

    fonts = collect(doc_path) if doc_path else []
    if not fonts:
        fonts = collect("")
    return fonts


def _font_mapping(page: Any, doc_path: str = "") -> dict[int, str]:
    """Codepoint map for the live page's inline font-cxsecret faces."""
    fonts = _inline_fonts(page, doc_path)
    if not fonts:
        return {}
    preferred = [f for f in fonts if "cxsecret" in f["family"].lower()]
    ordered = preferred + [f for f in fonts if f not in preferred]
    mapping: dict[int, str] = {}
    for font in ordered:
        try:
            data = base64.b64decode(font["data"], validate=False)
        except (ValueError, TypeError):
            continue
        if not data or len(data) > 2_000_000:
            continue
        for code, char in _cxsecret.glyph_map(data).items():
            mapping.setdefault(code, char)
    return mapping


def _decode_question(question: Question, mapping: Mapping[int, str]) -> Question:
    """Reverse the page's substituted glyphs on one card.

    A card with no glyph from the font is returned unchanged. When decoding
    worked but the card still carries pictures, it stays on the vision channel
    (the picture is still part of the question); a plain-text card moves to the
    normal text channel so it can actually be answered.
    """
    if not mapping:
        return question
    source = question.raw_stem or question.stem
    stem = _cxsecret.decode_text(source, mapping)
    options = tuple(
        (letter, _cxsecret.decode_text(text, mapping))
        for letter, text in question.options
    )
    hits = sum(1 for char in source if ord(char) in mapping)
    hits += sum(
        1 for _, text in question.options for char in text if ord(char) in mapping
    )
    if not hits or not stem.strip():
        return question
    has_images = bool(question.images or question.option_images)
    text_options = sum(1 for _, text in options if text.strip()) >= 2
    return replace(
        question,
        stem=stem[:MAX_STEM_CHARS],
        raw_stem=stem[:MAX_STEM_CHARS],
        options=options,
        decoded=True,
        encrypted=question.encrypted and (has_images or not text_options),
    )


def _question(raw: Any, fallback_index: int, *, webfont: bool = False) -> Question | None:
    if not isinstance(raw, Mapping):
        return None
    try:
        index = int(raw.get("i") or fallback_index)
    except (TypeError, ValueError):
        index = fallback_index
    options: list[tuple[str, str]] = []
    for item in raw.get("options") or []:
        if not isinstance(item, Mapping):
            continue
        letter = str(item.get("L") or "").strip().upper()[:1]
        text = str(item.get("text") or "").strip()[:200]
        if letter and "A" <= letter <= "H":
            options.append((letter, text))
    if index <= 0:
        index = fallback_index
    kind = str(raw.get("kind") or "unknown").strip().lower()
    if kind not in ("single", "multi", "judge", "fill", "unknown"):
        kind = "unknown"
    images = tuple(
        url for url in (
            _image_ref(item.get("img"))
            for item in (raw.get("options") or []) if isinstance(item, Mapping)
        ) if url
    )
    raw_images = raw.get("images")
    image_urls = tuple(
        url for url in (
            _image_ref(u) for u in (raw_images if isinstance(raw_images, list) else [])
        ) if url
    )
    return Question(
        index=index,
        kind=kind,
        stem=str(raw.get("stem") or "")[:MAX_STEM_CHARS],
        options=tuple(options[:8]),
        has_input=bool(raw.get("hasInput")),
        # A frame that paints its text with a downloadable face re-encodes the glyphs, so
        # every question on it is answered from a picture even when the card itself looked
        # plain text.
        encrypted=bool(raw.get("encrypted")) or webfont,
        revealed=bool(raw.get("revealed")),
        raw_stem=str(raw.get("rawStem") or "")[:MAX_STEM_CHARS],
        images=image_urls,
        option_images=images,
        doc_url=_https_url(raw.get("docUrl")) or "",
        decoded=False,
    )


# --------------------------------------------------------------------------- #
# page plumbing
# --------------------------------------------------------------------------- #
def _now() -> float:
    """Monotonic clock seam: tests drive the polling loops without waiting."""
    return time.monotonic()


def _expr(body: str) -> str:
    """Wrap one JS body in the shared library.

    The page object evaluates in the TOP document only (no frame API, no
    element clip), so the library walks window.frames itself and every helper
    lives in this function scope: a module-scope constant would simply be
    absent inside the page.
    """
    return "(function(){" + _JS_LIB + "\n" + body + "\n})()"


def _start_gate(page: Any, control: Any) -> str:
    """Click the 开始练习 gate a 练习 page puts before its questions.

    A 练习 set opens on a button, not on the paper: scanning first finds an empty
    document and the run concludes no_questions on a page that is one click away
    from a full paper. Returns the gate text, or "" when the page has no gate (a
    章节测验, an already opened paper, a 已批阅 page).
    """
    try:
        hit: Any = page.evaluate(_expr("return sfStartGate();"))
    except Exception:
        return ""
    if not isinstance(hit, str) or not hit:
        return ""
    control.sleep(START_SETTLE)
    return hit


def _scan(page: Any, control: Any, *, wait: float = WAIT_FOR_QUESTIONS) -> dict[str, Any]:
    """Repeat the frame scan until question cards show up or nothing can.

    Cards are lazy-loaded after the iframe exists; a single probe reports an
    empty quiz on a page that is about to render ten questions.
    """
    empty: dict[str, Any] = {"docs": [], "marked": False, "best": None, "questions": []}
    deadline = _now() + max(0.0, wait)
    last: dict[str, Any] = empty
    while True:
        control.throw_if_stopped()
        raw: Any = ""
        try:
            raw = page.evaluate(_expr("return JSON.stringify(sfScanAll());"))
        except Exception:
            raw = ""
        data: dict[str, Any] | None = None
        if isinstance(raw, str) and raw:
            try:
                parsed = json.loads(raw)
            except ValueError:
                parsed = None
            if isinstance(parsed, dict):
                data = parsed
        if data is not None:
            last = data
            questions = data.get("questions")
            if isinstance(questions, list) and questions:
                return data
            docs = data.get("docs")
            has_quiz = any(isinstance(doc, Mapping) and doc.get("kind") == "quiz"
                           for doc in (docs if isinstance(docs, list) else []))
            if not has_quiz:
                # No quiz-shaped frame at all (course home, video page, 已批阅):
                # waiting longer cannot help.
                return data
        if _now() >= deadline:
            return last
        control.sleep(SCAN_INTERVAL)


def _done(page: Any) -> bool:
    try:
        return bool(page.evaluate(_expr("return sfDoneCheck();")))
    except Exception:
        return False


def _apply(page: Any, control: Any, doc_path: str, answers: list[dict[str, Any]]) -> int:
    if not answers:
        return 0
    control.throw_if_stopped()
    expression = _expr(
        "return JSON.stringify(sfApplyAnswers("
        + json.dumps(doc_path)
        + ", "
        + json.dumps(answers, ensure_ascii=False)
        + "));"
    )
    try:
        raw = page.evaluate(expression)
        data = json.loads(raw) if isinstance(raw, str) and raw else {}
    except Exception:
        return 0
    clicked = data.get("clicked") if isinstance(data, dict) else 0
    if not isinstance(clicked, int) or isinstance(clicked, bool):
        clicked = 0
    # One question can need several clicks (multi-select) or one (fill / single
    # choice), so the page also reports which questions it fully applied. The
    # old click count inflated a 3-option multi-select into 3 "answered".
    done = data.get("done") if isinstance(data, dict) else None
    if isinstance(done, list):
        return len({item for item in done if isinstance(item, int) and not isinstance(item, bool)})
    return clicked


def _answer_encrypted(page: Any, control: Any, client: AIClient, doc_path: str,
                      question: Question,
                      shots: dict[int, bytes] | None = None) -> tuple[str, Any] | None:
    """Image / font-substituted question: the picture IS the question.

    Chaoxing answers this kind of paper by re-encoding the stem (and sometimes the
    options) through a downloadable "font-cxsecret" face: the codepoints in the DOM are
    not the characters on screen, so any text sent to the model is confident nonsense.
    The card (or the question's own picture, when it has exactly one) is
    therefore captured and the model answers by looking at it.
    """
    if len(question.options) < 2:
        return None
    headers = _image_headers(
        page, list(question.images) + list(question.option_images),
        referer=question.doc_url,
    )
    # One stem picture (a diagram with the options drawn on it) is the whole
    # question. Send that original instead of a cropped page frame, which can be
    # blank or lose the lower half of the card.
    shot = b""
    if question.decoded and len(question.images) == 1 and not any(question.option_images):
        shot = _local_shot(question, headers)
    # Lazy layout can grow the document after the first scroll, so one pass may
    # stop at the old maximum. Recompute the target a few times; the card then
    # sits fully inside the viewport and can be cropped without a full-page
    # capture (which is slow and blanks out nested iframe content).
    if not shot:
        for attempt in range(3):
            try:
                page.evaluate(_expr(
                    "return sfScrollCard(" + json.dumps(doc_path) + ", " + str(question.index) + ");"
                ))
            except Exception:
                if attempt == 0:
                    return None
            control.throw_if_stopped()
            control.sleep(0.35)
        control.sleep(0.25)  # let the last scroll and lazy paint settle
        shot = _card_shot(page, doc_path, question.index)
    if not shot:
        # The automated browser may sit on a blank/login frame while the same paper was
        # already captured to disk; answer from the saved pictures instead of giving up.
        shot = _local_shot(question, headers)
    if not shot:
        return None
    if shots is not None:
        shots[question.index] = shot
    # Decoded text (when the font was reversed) gives the model the real stem and any
    # textual options; the picture still carries the parts that are images.
    letters = [letter for letter, _ in question.options]
    stem = question.stem if question.decoded else ""
    texts = [text for _, text in question.options]
    readable = any(text.strip() for text in texts)
    option_texts = texts if (question.decoded and readable) else letters
    if question.kind == "multi":
        picked = client.answer_multi(stem, option_texts, image_jpeg=shot)
        chosen = [letters[i] for i in picked if isinstance(i, int) and 0 <= i < len(letters)]
        return ("letters", chosen) if len(chosen) >= 2 else None
    index = client.answer_choice(stem, option_texts, image_jpeg=shot)
    if not isinstance(index, int) or isinstance(index, bool):
        return None
    if 0 <= index < len(question.options):
        return ("letter", question.options[index][0])
    return None


def _local_shot(question: Question, headers: Mapping[str, str] | None = None) -> bytes:
    """JPEG bytes of the first picture the captured Markdown paper saved for *question*."""
    for url in list(question.images) + [u for u in question.option_images if u]:
        if url.startswith("data:image/"):
            head, separator, body = url.partition(",")
            if not separator:
                continue
            try:
                if ";base64" in head.lower():
                    data = base64.b64decode(body, validate=False)
                else:
                    from urllib.parse import unquote_to_bytes
                    data = unquote_to_bytes(body)
            except (ValueError, TypeError):
                continue
            if data and len(data) <= 4 * 1024 * 1024:
                return bytes(data)
            continue
        if not url.startswith(("http://", "https://")):
            continue
        try:
            request_headers = {"User-Agent": "Mozilla/5.0 StudyFlow"}
            request_headers.update(dict(headers or {}))
            req = urllib.request.Request(url, headers=request_headers)
            with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310
                data = resp.read(4 * 1024 * 1024 + 1)
            if data and len(data) <= 4 * 1024 * 1024:
                return bytes(data)
        except Exception:
            continue
    return b""


def _card_shot(page: Any, doc_path: str, index: int) -> bytes:
    """JPEG of one question card, clipped to its viewport box; b"" when it cannot be cut.

    A full-page capture wastes the model's attention on the rest of the paper and shrinks
    the glyphs it has to read, so the card's own box is used and the whole page is only a
    fallback.
    """
    viewport_shot = getattr(page, "screenshot_jpeg_viewport", None)
    if callable(viewport_shot):
        box: Any = None
        try:
            box = page.evaluate(_expr(
                "return sfCardViewBox(" + json.dumps(doc_path) + ", " + str(index) + ");"
            ))
        except Exception:
            box = None
        clip: dict[str, Any] | None = None
        if isinstance(box, str) and box.strip():
            try:
                parsed = json.loads(box)
            except ValueError:
                parsed = None
            if isinstance(parsed, dict):
                try:
                    width = float(parsed["width"])
                    height = float(parsed["height"])
                    x = max(0.0, float(parsed["x"]))
                    y = max(0.0, float(parsed["y"]))
                except (KeyError, TypeError, ValueError):
                    clip = None
                else:
                    if width >= 80 and height >= 40:
                        clip = {"x": x, "y": y, "width": width, "height": height, "scale": 2}
        shot = b""
        if clip is not None:
            try:
                shot = viewport_shot(clip=clip, quality=85)
            except Exception:
                shot = b""
        if not isinstance(shot, (bytes, bytearray)) or len(shot) < 8_000:
            try:
                full = page.screenshot_jpeg(quality=85)
            except Exception:
                full = b""
            if isinstance(full, (bytes, bytearray)) and len(full) > len(shot):
                shot = full
        if not isinstance(shot, (bytes, bytearray)) or not shot:
            return b""
        return bytes(shot)

    box = None
    try:
        box = page.evaluate(_expr(
            "return sfCardBox(" + json.dumps(doc_path) + ", " + str(index) + ");"
        ))
    except Exception:
        box = None
    clip: dict[str, Any] | None = None
    if isinstance(box, str) and box.strip():
        try:
            parsed = json.loads(box)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            try:
                width = float(parsed["width"])
                height = float(parsed["height"])
                x = max(0.0, float(parsed["x"]))
                y = max(0.0, float(parsed["y"]))
            except (KeyError, TypeError, ValueError):
                clip = None
            else:
                if width >= 80 and height >= 40:
                    clip = {"x": x, "y": y, "width": width, "height": height, "scale": 2}
    try:
        if clip is not None:
            shot = page.screenshot_jpeg(clip=clip, quality=85)
        else:
            shot = page.screenshot_jpeg()
    except TypeError:
        # Test doubles (and older transports) only accept the plain call.
        try:
            shot = page.screenshot_jpeg()
        except Exception:
            return b""
    except Exception:
        # A clip that falls outside the compositor surface must not turn into
        # "no picture, no answer": the viewport still contains the card after
        # sfScrollCard(), so retry without the crop.
        try:
            shot = page.screenshot_jpeg()
        except Exception:
            return b""
    if clip is not None and shot and len(shot) < 40_000:
        # A mostly blank crop compresses to a tiny JPEG. The card is in the
        # viewport after sfScrollCard(), so a full viewport shot is a safer
        # fallback; keep whichever frame carries more visual information.
        try:
            full = page.screenshot_jpeg()
        except Exception:
            full = b""
        if len(full) > len(shot):
            shot = full
    if not isinstance(shot, (bytes, bytearray)) or not shot:
        return b""
    return bytes(shot)


def _multi_letters(client: AIClient, question: Question, *,
                   image_jpeg: bytes | None = None) -> list[str]:
    """Letters of a multi-select answer; [] when the model is not confident."""
    indexes = client.answer_multi(question.stem, question.texts, image_jpeg=image_jpeg)
    if not isinstance(indexes, list):
        return []
    letters: list[str] = []
    for index in indexes:
        if isinstance(index, int) and not isinstance(index, bool) \
                and 0 <= index < len(question.options):
            letter = question.options[index][0]
            if letter not in letters:
                letters.append(letter)
    return letters if len(letters) >= 2 else []


def _answer_one(page: Any, control: Any, client: AIClient, doc_path: str,
                question: Question,
                shots: dict[int, bytes] | None = None) -> tuple[str, Any] | None:
    """Decide one question. Returns ("letter", "B") / ("text", "...") or None.

    Judge questions are sent with their option TEXT (正确/错误), so the model
    answers by letter. The reference mapped 对/错 onto option text and fell back
    to option 0 when no text matched -- a silent wrong answer; that guess is
    gone here.
    """
    if question.encrypted:
        return _answer_encrypted(page, control, client, doc_path, question, shots)
    if question.kind == "fill":
        text = client.answer_fill(question.stem)
        return ("text", text) if text else None
    if question.kind == "multi":
        picked = _multi_letters(client, question)
        return ("letters", picked) if picked else None
    if len(question.options) < 2:
        return None
    index = client.answer_choice(question.stem, question.texts)
    if not isinstance(index, int) or isinstance(index, bool):
        return None
    if 0 <= index < len(question.options):
        return ("letter", question.options[index][0])
    return None


def _submit(page: Any, control: Any, doc_path: str) -> bool:
    """Click through page submit -> confirmation -> verify. Never assume."""
    control.throw_if_stopped()
    try:
        clicked = bool(page.evaluate(_expr("return sfSubmitClick(" + json.dumps(doc_path) + ");")))
    except Exception:
        return False
    if not clicked:
        return False

    # The confirmation lives in a THIRD frame (outer course page) and its cancel
    # link is visually identical, so an exact selector or an exact short text
    # match is required -- a loose /确定/ scan hits 取消 in some skins.
    deadline = _now() + CONFIRM_WINDOW
    while _now() < deadline:
        control.throw_if_stopped()
        try:
            answer = page.evaluate(_expr("return sfConfirmClick();"))
        except Exception:
            answer = ""
        if isinstance(answer, str) and answer:
            break
        if _done(page):
            return True
        control.sleep(0.4)

    # Clicking is not submitting: the reference logged success while the score
    # never moved. Only a success banner or a marked result counts. Keep
    # answering further confirmations here too: some skins ask twice (once for
    # 确认提交, once for 还有未作答题目) and one click would leave the dialog open.
    deadline = _now() + SUBMIT_WINDOW
    while _now() < deadline:
        control.throw_if_stopped()
        if _done(page):
            return True
        try:
            page.evaluate(_expr("return sfConfirmClick();"))
        except Exception:
            pass
        control.sleep(0.6)
    return False


def _save_draft(page: Any, control: Any, doc_path: str) -> bool:
    """Click 暂时保存 so an unsubmitted paper keeps its answers.

    This is the assist-mode counterpart of _submit: the user still decides when
    to hand the paper in, but leaving a filled page unsaved loses everything on
    a reload. The page saves its own draft; no confirmation dialog is expected.
    """
    control.throw_if_stopped()
    try:
        clicked = bool(page.evaluate(
            _expr("return sfDraftSaveClick(" + json.dumps(doc_path) + ");")))
    except Exception:
        return False
    if clicked:
        # Give the page a moment to issue its save request before navigation.
        control.sleep(0.8)
    return clicked


def _result(status: str, answered: int, total: int, reason: str,
            paper: str = "") -> dict[str, Any]:
    payload = {"status": status, "answered": answered, "total": total, "reason": reason}
    if paper:
        payload["paper"] = paper
    return payload


# --------------------------------------------------------------------------- #
# public entry point
# --------------------------------------------------------------------------- #
def _write_paper(questions: Sequence[Any], course: str, chapter: str,
                 mode: str, chosen: dict[int, str],
                 shots: Mapping[int, bytes] | None = None,
                 headers: Mapping[str, str] | None = None,
                 transcripts: Mapping[int, str] | None = None,
                 course_id: str = "") -> str:
    """Persist the scanned paper beside the installed program; return its path."""
    try:
        from studyflow.core import paths as _paths
        base = _paths.install_root()
    except Exception:
        return ""
    try:
        written = _paper.write_paper(
            base_dir=base, questions=questions, course=course, course_id=course_id, chapter=chapter,
            mode=mode, answers=chosen, shots=shots, headers=headers,
            transcripts=transcripts)
    except Exception:
        return ""
    return str(written) if written else ""


def _transcribe_shots(client: Any, questions: Sequence[Question],
                      shots: Mapping[int, bytes]) -> dict[int, str]:
    """Read visible question text from each captured card.

    This is the fallback for a card whose font-cxsecret mapping could not be
    reversed: only the painted glyphs then carry the real question. Decoded
    cards are skipped so the model is not asked to retype text we already have.
    """
    transcribe = getattr(client, "transcribe_image", None)
    if not callable(transcribe) or not shots:
        return {}
    transcripts: dict[int, str] = {}
    for question in questions:
        if not question.encrypted or question.decoded:
            continue
        shot = shots.get(question.index)
        if not shot:
            continue
        try:
            text = transcribe(shot)
        except Exception:
            continue
        if isinstance(text, str) and text.strip():
            transcripts[question.index] = text.strip()[:4000]
    return transcripts


def answer_chapter_quiz(page: Any, control: Any, client: AIClient, *,
                        mode: str = MODE_ASSIST, course: str = "",
                        chapter: str = "", course_id: str = "") -> dict[str, Any]:
    """Answer the 章节测验/作业 tab that is currently open.

    mode="assist" fills the answers and leaves the submit button to the user;
    mode="auto" additionally submits, but only above ANSWER_COVER_RATE.
    """
    if mode not in MODES:
        raise ValueError(ERROR_QUIZ_INVALID_MODE)
    control.throw_if_stopped()

    # Scan first, and only when the page is empty try the 开始练习 gate: a 章节测验 has no
    # gate, while a 练习 set shows nothing until it is passed. Repeating the probe costs
    # one frame walk when there is no gate at all.
    scan: dict[str, Any] = {}
    for attempt in range(2):
        scan = _scan(page, control)
        found_any = scan.get("questions")
        if (isinstance(found_any, list) and found_any) or scan.get("marked"):
            break
        if attempt or not _start_gate(page, control):
            break
    raw_questions = scan.get("questions") if isinstance(scan.get("questions"), list) else []
    webfont = scan.get("webfont") is True
    questions = [_question(item, index + 1, webfont=webfont) for index, item in enumerate(raw_questions)]
    usable = [q for q in questions if q is not None]
    total = len(usable)
    doc_path = scan.get("best")
    if not isinstance(doc_path, str):
        doc_path = ""
    mapping = _font_mapping(page, doc_path) if total else {}
    if mapping:
        usable = [_decode_question(q, mapping) for q in usable]

    if total == 0:
        if scan.get("marked"):
            # A 已批阅 page renders like an answer page but has no inputs and no
            # submit; answering it re-fills an old scored attempt.
            return _result(STATUS_UNSUPPORTED, 0, 0, "marked_attempt")
        return _result(STATUS_UNSUPPORTED, 0, 0, "no_questions")

    payload: list[dict[str, Any]] = []
    reason = ""
    chosen: dict[int, str] = {}
    shots: dict[int, bytes] = {}
    for question in usable:
        control.throw_if_stopped()
        control.wait_while_paused()
        if question.revealed:
            # The page already shows an answer (checked marks / aria-checked).
            # Never count it as ours and never click it.
            continue
        try:
            decided = _answer_one(page, control, client, doc_path, question, shots)
        except AIError as exc:
            reason = reason or ("ai_disabled" if exc.code == ERROR_AI_DISABLED else "ai_unavailable")
            continue
        except Exception:
            reason = reason or "answer_failed"
            continue
        if not decided:
            reason = reason or "no_confident_answer"
            continue
        kind, value = decided
        if kind == "letter":
            payload.append({"i": question.index, "letter": value})
            chosen[question.index] = str(value)
        elif kind == "letters":
            payload.append({"i": question.index, "letters": list(value)})
            chosen[question.index] = "".join(str(v) for v in value)
        elif kind == "text":
            payload.append({"i": question.index, "text": value})
            chosen[question.index] = str(value)

    image_urls: list[str] = []
    for question in usable:
        image_urls.extend(question.images)
        image_urls.extend(question.option_images)
    referer = next((q.doc_url for q in usable if q.doc_url), "https://mooc1.chaoxing.com/")
    headers = _image_headers(page, image_urls, referer=referer)
    transcripts = _transcribe_shots(client, usable, shots)
    written = _write_paper(usable, course, chapter, mode, chosen, shots, headers,
                           transcripts, course_id)
    applied = _apply(page, control, doc_path, payload)
    answered = min(applied, len(payload))
    if answered == 0:
        return _result(STATUS_SKIPPED, 0, total, reason or "no_confident_answer", written)

    coverage = answered / total if total else 0.0
    if mode != MODE_AUTO:
        # Assist never submits. It must still press 暂时保存: the answers are
        # only kept by the page once its own draft-save button is clicked.
        if _save_draft(page, control, doc_path):
            return _result(STATUS_ANSWERED, answered, total, "assist_saved", written)
        return _result(STATUS_ANSWERED, answered, total, "save_unavailable", written)
    if coverage < ANSWER_COVER_RATE:
        # Submitting a half-answered paper hands in the known-wrong answers.
        # Keep the answers as a draft instead of losing them.
        saved = _save_draft(page, control, doc_path)
        return _result(STATUS_ANSWERED, answered, total,
                       "coverage_low_saved" if saved else "coverage_low", written)
    if _submit(page, control, doc_path):
        return _result(STATUS_SUBMITTED, answered, total, reason or "verified", written)
    return _result(STATUS_ANSWERED, answered, total, "submit_unconfirmed", written)
