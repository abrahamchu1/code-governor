# -*- coding: utf-8 -*-
"""症状线 1 · JS/TS 部分：正则级的规范检查。

为什么不做完整 AST：
  树上有 typescript-eslint，真要精判应该调它。但体检要能对**任意仓库**跑，
  不能要求对方先 npm install 一套工具链——那样这个检查只在装了它的机器上有用。
  所以这里只做三件正则能判准的事：函数多长、套几层、名字像不像样。
  判不准的一律不查——噪声比不查更坏。

能判准的边界：
  长函数   按大括号配对算，字符串和注释先抹掉（不然字符串里的 `{` 会让配对全乱）
  深嵌套   同一套配对里的最大大括号深度。阈值比 Python 放宽 2 层：
           对象字面量 `{ a: { b: 1 } }` 也占层数，按 Python 的 4 层判会全报
  命名     只报「含下划线却不是全大写常量」和「空壳名」。
           camelCase／PascalCase／UPPER_SNAKE 三种都算合规——
           前端这两派混用是常态，判成错只会让检查变成对风格的苛责
  克隆     同名 + 归一化函数体哈希相同，跨文件出现
"""
from __future__ import annotations

import hashlib
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.i18n import tr              # noqa: E402
from symptoms import common as S     # noqa: E402

# 函数定义三种写法：函数声明、箭头函数赋值、类方法/对象方法
RE_FUNC_DEF = re.compile(r'(?:^|\n)[ \t]*(?:export[ \t]+)?(?:default[ \t]+)?'
                         r'(?:async[ \t]+)?function[ \t]+(\w+)[ \t]*[(<]', re.M)
RE_ARROW = re.compile(r'(?:^|\n)[ \t]*(?:export[ \t]+)?const[ \t]+(\w+)[ \t]*'
                      r'(?::[^=\n]+)?=[ \t]*(?:async[ \t]*)?(?:\([^)\n]*\)|\w+)[ \t]*=>', re.M)
RE_METHOD = re.compile(r'(?:^|\n)[ \t]{2,}(?:public[ \t]+|private[ \t]+|protected[ \t]+|'
                       r'static[ \t]+|async[ \t]+|get[ \t]+|set[ \t]+)*(\w+)[ \t]*'
                       r'\([^)\n]*\)[ \t]*(?::[^{}\n]+)?\{', re.M)

# 这些不是函数，是控制流被 RE_METHOD 误抓
JS_KEYWORDS = {
    'if', 'for', 'while', 'switch', 'catch', 'with', 'do', 'else', 'return',
    'function', 'class', 'interface', 'type', 'enum', 'constructor',
}

RE_JS_CAMEL = re.compile(r'^[a-z][A-Za-z0-9]*$')
RE_JS_PASCAL = re.compile(r'^[A-Z][A-Za-z0-9]*$')
RE_JS_UPPER = re.compile(r'^[A-Z][A-Z0-9_]*$')

MEANINGLESS = {'tmp', 'tmp1', 'tmp2', 'temp', 'temp1', 'data', 'data1', 'data2',
               'foo', 'bar', 'baz', 'qux', 'val', 'val1', 'val2', 'thing', 'stuff'}


def _mask(txt):
    """把字符串和注释抹成空格，长度与换行位置保持不变。

    不抹掉的话，`"{"` 或 `// {` 会让大括号配对整体错位，
    函数长度和嵌套层数全算错——错得还很有规律，看起来像真的。
    """
    out = list(txt)
    i, n = 0, len(txt)
    while i < n:
        ch = txt[i]
        if ch in ('"', "'", '`'):
            q = ch
            i += 1
            while i < n:
                if txt[i] == '\\':
                    out[i] = ' '
                    i += 2
                    continue
                if txt[i] == q:
                    i += 1
                    break
                if txt[i] == '\n' and q != '`':
                    i += 1
                    break
                out[i] = ' '
                i += 1
            continue
        if ch == '/' and i + 1 < n and txt[i + 1] == '/':
            while i < n and txt[i] != '\n':
                out[i] = ' '
                i += 1
            continue
        if ch == '/' and i + 1 < n and txt[i + 1] == '*':
            out[i] = out[i + 1] = ' '
            i += 2
            while i + 1 < n and not (txt[i] == '*' and txt[i + 1] == '/'):
                if txt[i] != '\n':
                    out[i] = ' '
                i += 1
            if i + 1 < n:
                out[i] = out[i + 1] = ' '
                i += 2
            continue
        i += 1
    return ''.join(out)


def _funcs(txt, rel):
    """抽函数：名字、起始行、行数、最大括号深度、归一化体哈希。"""
    masked = _mask(txt)
    out = []
    seen = set()
    for rx in (RE_FUNC_DEF, RE_ARROW, RE_METHOD):
        for m in rx.finditer(masked):
            name = m.group(1)
            if name in JS_KEYWORDS:
                continue
            j = masked.find('{', m.end())
            if j < 0:
                continue
            depth, k, maxd = 0, j, 0
            while k < len(masked):
                if masked[k] == '{':
                    depth += 1
                    if depth > maxd:
                        maxd = depth
                elif masked[k] == '}':
                    depth -= 1
                    if depth == 0:
                        break
                k += 1
            if depth != 0:               # 括号没配上（多半是 JSX 或模板），跳过不猜
                continue
            line = txt.count('\n', 0, m.start()) + 1
            if (name, line) in seen:
                continue
            seen.add((name, line))
            body = re.sub(r'\s+', '', txt[j:k + 1])
            out.append({
                'name': name, 'line': line, 'path': rel,
                'lines': txt.count('\n', j, k) + 1,
                'depth': maxd,
                'hash': hashlib.md5(body.encode('utf-8', 'ignore')).hexdigest(),
                'body_len': len(body),
            })
    return out


def scan(items, long_func=80, deep_nest=6, long_line=120,
         min_long_lines=3, min_collide_lines=5):
    """扫 JS/TS。返回 (简洁问题, 命名问题, 函数列表, 行数)。

    返回的函数列表给克隆检测用；行数用于把密度算在同一个分母上。
    """
    style, naming, funcs = [], [], []
    total_lines = 0
    for e in items:
        txt = S.read_text(e['abs'])
        if not txt:
            continue
        total_lines += txt.count('\n') + 1
        fs = _funcs(txt, e['r'])
        funcs.extend(fs)
        for f in fs:
            if f['lines'] > long_func:
                style.append({'kind': 'c_long_func', 'path': e['r'], 'line': f['line'],
                              'weight': f['lines'] / 50.0,
                              'text': tr('`%s` 有 %d 行（阈值 %d）',
                                        '`%s` is %d lines long (limit %d)')
                                      % (f['name'], f['lines'], long_func)})
            if f['depth'] > deep_nest:
                style.append({'kind': 'c_deep_nest', 'path': e['r'], 'line': f['line'],
                              'weight': f['depth'] / 3.0,
                              'text': tr('`%s` 嵌套 %d 层（阈值 %d）',
                                        '`%s` nests %d deep (limit %d)')
                                      % (f['name'], f['depth'], deep_nest)})
        long_lines = [i for i, ln in enumerate(txt.splitlines(), 1) if len(ln) > long_line]
        if len(long_lines) >= min_long_lines:
            style.append({'kind': 'c_long_line', 'path': e['r'],
                          'line': long_lines[0], 'weight': len(long_lines) / 10.0,
                          'text': tr('%d 行超过 %d 字符', '%d lines over %d chars')
                                  % (len(long_lines), long_line)})
        for f in fs:
            nm = f['name']
            if len(nm) <= 1:
                continue
            if nm.lower() in MEANINGLESS:
                naming.append({'kind': 'n_meaningless', 'path': e['r'],
                               'line': f['line'], 'weight': 1.0,
                               'text': tr('空壳名 `%s`', 'empty name `%s`') % nm})
                continue
            if '_' in nm and not RE_JS_UPPER.match(nm):
                naming.append({'kind': 'n_func_case', 'path': e['r'],
                               'line': f['line'], 'weight': 1.0,
                               'text': tr('`%s` 用了下划线',
                                         '`%s` uses underscores') % nm})
                continue
            if not (RE_JS_CAMEL.match(nm) or RE_JS_PASCAL.match(nm)):
                naming.append({'kind': 'n_func_case', 'path': e['r'],
                               'line': f['line'], 'weight': 1.0,
                               'text': tr('`%s` 命名不合规范',
                                         '`%s` is not named in the local style') % nm})
    return style, naming, funcs, total_lines


def clones(funcs, min_lines=5):
    """跨文件同名同体：与 Python 侧同口径，短函数不算（多是约定俗成的壳）。"""
    by_fp = defaultdict(list)
    for f in funcs:
        if f['lines'] >= min_lines:
            by_fp[(f['name'], f['hash'])].append(f)
    groups = []
    for (name, _h), places in by_fp.items():
        srcs = {p['path'] for p in places}
        if len(srcs) >= 2:
            groups.append({'name': name, 'files': sorted(srcs),
                           'count': len(srcs), 'lines': places[0]['lines'],
                           'lang': 'js'})
    groups.sort(key=lambda x: (-x['count'], -x['lines'], x['name']))
    return groups
