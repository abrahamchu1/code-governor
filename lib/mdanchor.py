# -*- coding: utf-8 -*-
"""md 锚点：让断言跟着句子走，不跟着行号走。

为什么要有这个模块（2026-12-11 用户令「必须要能管住 MD」）：
    `facts.json` 每条断言原来只记 `src: path#L399`。行号是最脆的坐标——
    `AUTOMATION-COMMON.md` 一份挂 27 条断言、行号集中在 399–615，
    中间插一行，27 条同时作废。2026-12-11 实测：md 一天改几轮，
    md5 一路变，每改一轮就甩掉一批锚点，靠人手工捡。

    所以锚点不能只有行号，要记「那句话是什么」：
      - `sha`  该行内容（折叠后）的指纹，用于全文精确定位
      - `text` 该行原文，用于内容小改后的模糊定位

三级定位，只有第四级才算真欠账：
    hit    #Lnn 还在原位、行内容指纹对得上        → 不动
    moved  行号漂了，全文按指纹找回来了          → 自动改行号
    fuzzy  句子有小改（补字、改标点），按原文找回 → 自动改行号，报一句
    lost   指纹和原文都找不到                    → 必须人工重审

为什么指纹用「折叠后的文本」：
    全角/半角、破折号、空白差异不算改句子。`fold()` 把这些抹平，
    与 `align_check._fold()` 同一口径（那边判值、这边判句，规则必须一致）。
"""
from __future__ import annotations

import hashlib
import re

from lib.i18n import tr

# 折叠：去空白、全角数字转半角、各种减号/破折号/波浪线统一、小写。
# 与 officers/align/align_check.py:_fold 同口径——两处都在判「同一句话」，
# 口径不一致会出现「这边说没变、那边说变了」的分歧。
_DASHES = "\u2013\u2014\u2212\uff0d\uff5e\u301c"
_WS = re.compile(r"[\s\u3000]")


def fold(text) -> str:
    """把一行文本折成可比较的形态。只抹掉排版差异，不抹语义。"""
    t = str(text or "").replace(",", "").replace("，", "")
    for ch in _DASHES:
        t = t.replace(ch, "-")
    t = "".join(chr(ord(c) - 0xFEE0) if "\uff01" <= c <= "\uff5e" else c for c in t)
    t = _WS.sub("", t)
    return t.lower()


def line_sha(text) -> str:
    """一行内容的指纹（16 位十六进制）。折叠后再算，排版改动不影响它。"""
    return hashlib.sha256(fold(text).encode("utf-8")).hexdigest()[:16]


def make_anchor(text, at=""):
    """给一行原文生成锚点记录。`at` 是写入时间，只做留痕。"""
    return {"sha": line_sha(text), "text": str(text or "").strip(), "at": at}


def _lcs_len(a: str, b: str) -> int:
    """最长公共子串长度。句子级比较，几百字符的规模，直方近似够用。"""
    if not a or not b:
        return 0
    prev = [0] * (len(b) + 1)
    best = 0
    for ai in a:
        cur = [0] * (len(b) + 1)
        for j, bj in enumerate(b, 1):
            if ai == bj:
                cur[j] = prev[j - 1] + 1
                best = max(best, cur[j])
        prev = cur
    return best


def scope_variables(scope_path):
    """读 `scope.json` 的变量表（$ROOT／$SKILLS…）。读不到返回空表。

    锚点里的路径都是变量形态，展开要有这张表。放这里是因为「定位一条断言」
    和「知道 $ROOT 指哪」是同一件事：mdwatch 与 reconcile 各存一份必分叉
    （2026-12-11 规范自查当场抓到 5 行逐字重复）。
    """
    import json
    from pathlib import Path
    try:
        doc = json.loads(Path(scope_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return (doc or {}).get("variables") or {}


def _fuzzy_locate(lines, text, value):
    """指纹没命中时的兜底：先按值圈候选，再按原文比相似度。"""
    if not text:
        return (None, "lost", tr("缺原句，无法模糊定位",
                                  "no stored sentence, cannot fuzzy-locate"))
    want = fold(text)
    if len(want) < 4:
        return (None, "lost", tr("原句过短（%d 字），不当作锚点",
                                  "stored sentence too short (%d chars) to anchor")
                % len(want))
    cand = [(i, l) for i, l in enumerate(lines)
            if (not value) or fold(value) in fold(l)]
    if not cand and value:
        cand = list(enumerate(lines))            # 值也不在，退回全文
    if not cand:
        return (None, "lost", tr("文件为空", "the file is empty"))
    scored = sorted(((_lcs_len(want, fold(l)), i) for i, l in cand), reverse=True)
    top_score, top_i = scored[0]
    ratio = top_score / float(len(want))
    tie = [i for s, i in scored if s == top_score]
    if ratio >= 0.70 and len(tie) == 1:
        return (top_i + 1, "fuzzy",
                tr("句子有改动，模糊命中 L%d（相似 %.0f%%）",
                   "sentence edited; fuzzy hit at L%d (%.0f%% alike)")
                % (top_i + 1, ratio * 100))
    why = (tr("多处同分（%d 行）", "%d lines tie") % len(tie) if len(tie) > 1
           else tr("相似度仅 %.0f%%", "only %.0f%% alike") % (ratio * 100))
    return (None, "lost", tr("原句找不到：%s", "stored sentence not found: %s") % why)


def locate(lines, line_no=None, sha=None, text=None, value=None):
    """在 `lines` 里找这条断言指向的那一声明句。

    返回 `(n, level, note)`，n 是 1 起的行号（找不到为 None）：
      hit   原行号内容指纹对得上
      moved 指纹在别处，唯一命中
      fuzzy 指纹没了，但原文的公共子串 ≥70%，且唯一最高
      lost  找不到（句子被删或整体改写）

    `value` 是断言的期望值。它是最硬的过滤器：md 里值一般只出现一两次，
    先用它把候选砍小，再比句子，能躲开表格里几十行长得差不多的兄弟行。
    """
    if sha:
        for i, line in enumerate(lines):
            if line_sha(line) != sha:
                continue
            if line_no and i + 1 == line_no:
                return (i + 1, "hit", "")
            return (i + 1, "moved", tr("指纹命中 L%d→L%d", "fingerprint hit L%d→L%d")
                    % (line_no or 0, i + 1))
    return _fuzzy_locate(lines, text, value)


def split_src(src):
    """拆 `path#L399` → (path, 399)；不带行号返回 (path, None)。"""
    path, sep, ln = str(src or "").rpartition("#L")
    if not sep:
        return (str(src or ""), None)
    try:
        return (path, int(ln))
    except ValueError:
        return (path, None)


def join_src(path, n):
    return "%s#L%d" % (path, n) if n else path
