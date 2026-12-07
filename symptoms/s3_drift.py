# -*- coding: utf-8 -*-
"""症状线 3 · 漂移：还有多少代码没人讲得清。

「我和 agent 和最终代码严重对不齐」这条最痛，也最难量化——「看不懂」没法直接测。
但它的三个物证都能测：

  文档覆盖   工程里的 .py，有多少在任何 .md 里被提到过
             没被提过的文件，就是「没人解释过它为什么存在」
  孤儿文件   既不被任何文件 import，也没有 __main__ 入口
             这类文件谁都不敢删，也没人知道该不该留
  沉默文件   90 天没改过、但仍被引用
             它还在跑，可它的行为没人记得当初为什么这么写

「函数多长、套几层」不在这条线里——那是规范（s1）的事，重复报两次会让
两条线互相稀释。这里只管「有没有人讲得清它为什么存在」。

判据口径：覆盖率越高越健康。一个 400 个 .py 的工程，如果只有 30 个被文档提过，
剩下 370 个就是「黑箱」——它们能跑，但没人能说清它们该不该这么跑。
"""
from __future__ import annotations

import ast
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import common as C          # noqa: E402
from lib.i18n import tr              # noqa: E402
from symptoms import common as S     # noqa: E402
from symptoms import thresholds as T  # noqa: E402

SILENT_DAYS = 90
MIN_ORPHAN_LINES = 30      # 短于 30 行的孤儿多半是小工具，报出来是噪声
STALE_DOC_DAYS = 30        # 代码改了 30 天内文档没跟着动 = 文档已经过期
MIN_DOC_FUNC_LINES = 8     # 8 行以下的函数不要求 docstring：它自己就是说明
DOC_CONTEXT = 12           # 覆盖判定：文件名之外至少要有这么多列宽的描述
MIN_FILES = 5              # 少于这个数只要求「有文档」，不要求逐个文件被点名


def _apply_cfg():
    """阈值从 config 来，取不到就保留默认。"""
    T.apply(globals(), 's3', {
        'silent_days': 'SILENT_DAYS',
        'min_orphan_lines': 'MIN_ORPHAN_LINES',
        'stale_doc_days': 'STALE_DOC_DAYS',
        'min_doc_func_lines': 'MIN_DOC_FUNC_LINES',
        'doc_context_chars': 'DOC_CONTEXT',
        'min_files': 'MIN_FILES',
    })


# 文档里提到的文件名：必须带扩展名。只匹配裸词会把 "common practice"、
# "test runner" 这类英文短语算成对 common.py／test.py 的解释，
# 覆盖率高得毫无意义——那是自欺。
RE_DOC_FILE = re.compile(r'([\w][\w./\\\-]*\.(?:py|js|jsx|ts|tsx))')


def _doc_index(doc_text):
    """{文件名（不含目录、不含扩展名）: [提到它的每一行]}。

    留整行而不是只留出现位置：判「有没有说明」要看同一行里除了文件名
    还写了什么。只判「出现过」，写一句「详见 xxx.py」就算解释过了——
    这正是 S3 一直给假信号的原因。
    """
    idx = {}
    for line in doc_text.splitlines():
        for m in RE_DOC_FILE.finditer(line):
            name = Path(m.group(1).replace('\\', '/')).name
            idx.setdefault(name, []).append(line)
    return idx


def _explained(lines, name):
    """这些行里，至少有一行在文件名之外还写了实质内容吗。

    实质内容按显示宽度算（中文占 2 列）：`| lib/tickets.py | 工单池状态机 |`
    去掉文件名后剩 12 列，够；`见 tickets.py` 只剩 2 列，不够。
    表格、列表符号、markdown 标记先清掉，否则「|」和「-」会被当成描述。
    """
    for line in lines:
        rest = line.replace(name, ' ')
        rest = re.sub(r'[|`*_#>\-\[\]()：:，,。.、/\\]', ' ', rest).strip()
        w = sum(2 if ord(ch) > 127 else 1 for ch in rest)
        if w >= DOC_CONTEXT:
            return True
    return False

RE_MAIN_GUARD = re.compile(r'^if[ \t]+__name__[ \t]*==[ \t]*[\'"]__main__[\'"]', re.M)
# JS/TS 的「这个文件是入口」写法。Node 的 require.main 判定、ESM 的 import.meta.main。
RE_JS_MAIN = re.compile(r'require\.main\s*===?\s*module|import\.meta\.main', re.M)

# 按日期命名的目录（2026-10-12 之类）放的是当天的一次性产出脚本，不是在用代码。
# 对齐官的 scope.json 也是这个口径：按日期的产出目录一律不算在用件。
RE_DATED = re.compile(r'(?:^|/)\d{4}-\d{2}(?:-\d{2})?(?:/|$)')


def _docs(root):
    """收工程内所有 .md。

    返回 (合并文本, md 文件数, {目录: 最新 md mtime}, {文件名: 提到它的最新 md mtime})。

    第四个返回值是 2026-12-07 加的：此前「文档过期」按目录判——同目录任何一份 md
    比代码新，整个目录的代码都不算过期。结果是根目录放一份今天改过的 README，
    底下几十个改了代码没改文档的文件全被豁免。改按文件判：只有**提到这个文件**
    的 md 比它旧，才算「文档说的已经不是现在的事」。
    """
    texts = []
    n = 0
    newest = {}
    by_file = {}
    root = Path(root)
    for dirpath, dirnames, filenames in __import__('os').walk(root):
        dirnames[:] = [d for d in dirnames
                       if d not in S.SKIP_DIRS and not d.startswith('.')]
        for fn in filenames:
            if not fn.lower().endswith('.md'):
                continue
            p = Path(dirpath) / fn
            t = S.read_text(p, 200000)
            try:
                mt = p.stat().st_mtime
            except OSError:
                continue
            if t:
                texts.append(t)
                n += 1
                for m in RE_DOC_FILE.finditer(t):
                    name = Path(m.group(1).replace('\\', '/')).name
                    if mt > by_file.get(name, 0):
                        by_file[name] = mt
            d = S.rel(root, Path(dirpath))
            if mt > newest.get(d, 0):
                newest[d] = mt
    return '\n'.join(texts), n, newest, by_file


def _docstring_stats(txt):
    """公开函数的 docstring 情况。返回 (公开函数总数, 没写说明的列表)。

    这是「对不齐」比「文件名有没有被 md 提到」强得多的一条：
    文件名被提到只证明有人知道它存在，docstring 才证明有人写下过它做什么。
    私有函数（_ 开头）和短函数不算——它们的意图靠上下文就能看出来。
    """
    try:
        tree = ast.parse(txt)
    except (SyntaxError, ValueError):
        return 0, []
    total = 0
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        name = node.name
        if name.startswith('_'):
            continue
        if (getattr(node, 'end_lineno', node.lineno) or node.lineno) - node.lineno < MIN_DOC_FUNC_LINES:
            continue
        total += 1
        if not ast.get_docstring(node):
            out.append((name, node.lineno))
    return total, out


def _is_script(tree):
    """模块顶层有实质可执行语句 → 这是脚本，一 import 就会跑，本来就不该被 import。

    `tools/` 下的核验脚本都长这样：顶层直接 print、sys.exit、for 循环打结果，
    既没有 main 函数也没有 `if __name__`。只看「有没有人 import 它」会把这一类
    全判成孤儿，而它们正是每次回归要手动跑的东西。

    不认 Try：`try: from x import y / except ImportError: y = None` 是条件导入，
    顶层到处都是，算进来就等于关掉这条判定。也不认 If：顶层 if 多是条件定义。
    """
    if tree is None:
        return False
    for node in tree.body:
        if isinstance(node, ast.Expr):
            if not isinstance(node.value, ast.Constant):
                return True           # print(...) / 直接调用
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.While, ast.With,
                               ast.AsyncWith, ast.Raise)):
            return True
    return False


def run(root):
    """跑文档漂移这条线：覆盖、孤儿、docstring、文档过期。"""
    root = Path(root).resolve()
    _apply_cfg()
    items, partial = S.collect_src(root)
    total = len(items)
    if not total:
        return S.result('s3', tr('漂移', 'Drift'),
                        tr('还有多少代码没人讲得清',
                           'how much of this code nobody can explain'), 100,
                        tr('没有可解析的源码（.py/.js/.ts），本项不判',
                           'no parseable source (.py/.js/.ts); not scored'),
                        metrics={'files': 0})

    doc_text, doc_files, doc_mtime, doc_by_file = _docs(root)
    doc_idx = _doc_index(doc_text)
    refs = S.import_graph(root, items)
    # 动态加载的名字（官员表、插件表、spec_from_file_location）静态 import 图看不见，
    # 只用 refs 会把它们全判成孤儿——那些正跑在生产上。
    dyn = S.dyn_names(root, items)
    now = time.time()

    covered, orphans, silent = [], [], []
    no_doc, stale_doc, no_module_doc = [], [], []
    pub_funcs = 0
    for e in items:
        fname = e['abs'].name
        stem = e['abs'].stem
        lang = e.get('lang', 'py')
        # 文档覆盖：文件名出现在 md 里、且那一行还写了别的内容才算解释过。
        # 只写「见 xxx.py」不算——那只是索引，不是解释。
        if doc_idx and _explained(doc_idx.get(fname, []), fname):
            covered.append(e['r'])
        txt = S.read_text(e['abs'])
        tree = None
        if txt and lang == 'py':
            try:
                tree = ast.parse(txt)
            except (SyntaxError, ValueError):
                tree = None
        has_main = (bool(RE_MAIN_GUARD.search(txt)) if lang == 'py'
                    else bool(RE_JS_MAIN.search(txt))) if txt else False
        is_pkg = fname == '__init__.py' or fname == 'index.ts' or fname == 'index.js'
        is_test = (stem.startswith('test_') or stem.endswith('_test')
                   or '.test.' in fname or '.spec.' in fname
                   or 'tests' in Path(e['r']).parts
                   or '__tests__' in Path(e['r']).parts)
        is_dated = bool(RE_DATED.search(e['r']))
        # 孤儿：有实质内容、不被 import、不是入口、不是包初始化、不是测试、
        # 也不是按日归档的一次性脚本，更不是顶层直接开跑的脚本。
        if (not has_main and not is_pkg and not is_test and not is_dated
                and not _is_script(tree)
                and refs.get(e['r'], 0) == 0
                and stem not in dyn and e['r'] not in dyn
                and txt and (txt.count('\n') + 1) >= MIN_ORPHAN_LINES):
            orphans.append(e['r'])
        # 沉默：90 天没改，但还在被引用
        try:
            age = (now - e['abs'].stat().st_mtime) / 86400.0
        except OSError:
            age = 0
        if age >= SILENT_DAYS and refs.get(e['r'], 0) > 0:
            silent.append((e['r'], int(age), refs.get(e['r'], 0)))
        if txt:
            # docstring 只对 Python 有意义：JS/TS 的「说明」写在函数上面的注释里，
            # 用 ast 抓不到，硬套会把这个数变成对语言的偏见。
            if lang == 'py':
                # 模块级 docstring：文件最上面那段话，是「这个文件为什么存在」的最小答案。
                # 没有它，读代码的人只能从函数名反推整个文件的分工。
                if (txt.count('\n') + 1) >= MIN_ORPHAN_LINES and not is_test:
                    if tree is not None and not ast.get_docstring(tree):
                        no_module_doc.append(e['r'])
                _tot, _miss = _docstring_stats(txt)
                pub_funcs += _tot
                for fn_name, ln in _miss:
                    no_doc.append({'path': e['r'], 'line': ln, 'name': fn_name})
            # 代码近期改过，但同目录的 md 更旧 → 文档已经过期。
            # 只判「有 md 但旧」：同目录根本没有 md 的情况归「覆盖」那条管，
            # 两处都报会让同一个文件被数两遍，治理器 133 个文件报出 110 个
            # 「文档过期」——全是噪声，人一眼就不看了。
            if age <= STALE_DOC_DAYS and not is_test and not is_dated:
                try:
                    file_mt = e['abs'].stat().st_mtime
                except OSError:
                    file_mt = 0
                doc_mt = doc_by_file.get(fname, 0)
                # 留一分钟余量：刚 clone 下来的仓库，所有文件是同一秒写出来的，
                # 毫秒级先后差异会让整棵树被判「文档过期」——那不是文档的问题，
                # 是 checkout 的顺序。一分钟内的改动本来就还没到「该同步」的时候。
                if doc_mt and file_mt and doc_mt < file_mt - 60:
                    stale_doc.append({'path': e['r'], 'days': int(age)})

    # 覆盖口径分两档。小项目（文件数 < MIN_FILES）只要求「有文档」：
    # 3 个文件的项目，README 写「我的小工具」就够了，没人会写「详见 app.py」，
    # 按逐个文件点名去判，它永远是 0%——那不是它写得差，是判据问错了问题。
    # 大项目照旧逐个文件判，那里的「没被提到」是真的没人解释过它为什么存在。
    if total < MIN_FILES:
        cover_rate = 1.0 if doc_files else 0.0
        cover_txt = (tr('有 %d 份 md；%d 个文件的小项目不逐个点名',
                        '%d md files; a %d-file project is not checked file by file')
                     % (doc_files, total) if doc_files
                     else tr('%d 个文件但一份 md 都没有',
                             '%d files and not a single md') % total)
    else:
        cover_rate = len(covered) / float(total)
        cover_txt = tr('文档提到过 %d 个（覆盖 %.0f%%）',
                              '%d mentioned in docs (%.0f%% covered)') % (len(covered), cover_rate * 100)
    orphan_rate = len(orphans) / float(total)
    py_n = sum(1 for e in items if e.get('lang', 'py') == 'py')
    silent.sort(key=lambda x: -x[2])
    stale_doc.sort(key=lambda x: x['days'])

    # 评分三块：
    #   文档覆盖 40%  —— 有没有人解释过这个文件
    #   孤儿     25%  —— 有没有人还在用它
    #   对不齐   35%  —— 文档说的事和代码做的是不是同一件
    # 第三块是新增的：前两块都只证明「有人知道它存在」，
    # 证明不了「有人说得清它做什么」。
    docstring_rate = 1.0 - (len(no_doc) / float(max(1, pub_funcs)))
    # 模块级 docstring 缺一半权重：它比函数 docstring 粗，但比「文件名被提到」实。
    # 「对不齐」由两件事组成，必须分开算再合：
    #   · 函数级——多少公开函数没有一句话说明（分母是函数数）
    #   · 文件级——多少文件的说明已经比代码旧（分母是文件数）
    # 早先写成 (缺说明的函数数 + 过期文件数) / 文件数，两个不同量纲直接相加，
    # 一个 156 文件的工程只要有 259 个函数没写说明，比值就到 1.66，
    # 直接顶到 0 分——这条线再怎么补文档也涨不动，等于失效。
    doc_gap = len(no_doc) / float(max(1, pub_funcs))
    stale_rate = len(stale_doc) / float(max(1, total))
    mismatch = 0.6 * doc_gap + 0.4 * stale_rate
    # 模块级 docstring 缺失单算：它比函数级更严重（读代码的人连这文件干什么都不知道），
    # 但数量少，混进上面两项会把信号稀释掉，所以直接扣分。
    mismatch = min(1.0, mismatch + 0.15 * (len(no_module_doc) / float(max(1, total))))
    parts = T.get('curve.s3_parts') or {}
    score = (parts.get('cover', 0.40) * S.line_score(-cover_rate, *[-x for x in T.curve('s3_cover')])
             + parts.get('orphan', 0.25) * S.line_score(orphan_rate, *T.curve('s3_orphan'))
             + parts.get('mismatch', 0.35) * S.line_score(mismatch, *T.curve('s3_mismatch')))

    ev = []
    for r in orphans[:5]:
        ev.append(S.ev(tr('既不被人 import，也没有入口——没人知道它该不该留',
                       'nothing imports it and nothing enters through it — '
                       'nobody knows whether it should still be here'),
                       path=r, kind='orphan', weight=1.5))
    for r, age, n in silent[:4]:
        ev.append(S.ev(tr('%d 天没改过，但还被 %d 个文件引用',
                          'untouched for %d days, still imported by %d files') % (age, n),
                       path=r, kind='silent', weight=1.2))
    for x in stale_doc[:4]:
        when = (tr('今天', 'today') if x['days'] <= 0
                else tr('%d 天前', '%d days ago') % x['days'])
        ev.append(S.ev(tr('%s改过代码，同目录的说明没跟着动',
                          'code changed %s; the docs beside it did not follow') % when,
                       path=x['path'], kind='stale_doc', weight=1.5))
    for x in no_doc[:4]:
        ev.append(S.ev(tr('公开函数 `%s` 没有一句话说明它做什么',
                          'public function `%s` has no sentence saying what it does') % x['name'],
                       path=x['path'], line=x['line'], kind='no_docstring', weight=1.0))
    for r in no_module_doc[:3]:
        ev.append(S.ev(tr('文件开头没有一句话说明它为什么存在',
                       'the file does not open with a sentence saying why it exists'), path=r,
                       kind='no_module_doc', weight=1.0))
    summary = tr(
        '%d 个源文件（py %d／js·ts %d），%s；'
        '孤儿 %d 个、沉默 %d 个；公开函数 %d 个没写说明（docstring 覆盖 %.0f%%）、'
        '%d 个文件改了代码没动文档、%d 个文件没有模块说明；工程内 %d 份 md',
        '%d source files (py %d / js·ts %d), %s; '
        '%d orphans, %d silent; %d public functions undocumented '
        '(%.0f%% docstring coverage), %d files changed without their docs, '
        '%d files with no module note; %d md files in the project'
    ) % (total, py_n, total - py_n, cover_txt,
         len(orphans), len(silent),
         len(no_doc), docstring_rate * 100, len(stale_doc),
         len(no_module_doc), doc_files)

    return S.result(
        's3', tr('漂移', 'Drift'),
        tr('还有多少代码没人讲得清',
           'how much of this code nobody can explain'), score, summary,
        metrics={
            'files': total, 'doc_files': doc_files,
            'covered': len(covered), 'cover_rate': round(cover_rate, 3),
            'orphans': len(orphans), 'silent': len(silent),
            'doc_missing': total - len(covered),
            'no_docstring': len(no_doc), 'docstring_rate': round(docstring_rate, 3),
            'no_module_doc': len(no_module_doc),
            'stale_docs': len(stale_doc), 'partial': partial,
        },
        evidence=ev,
        gaps=[{'metric': 'cover_rate', 'now': round(cover_rate, 3),
               'target': T.get('thresholds.s3.cover_target', 0.60),
               'label': tr('文档覆盖率', 'doc coverage')},
              {'metric': 'orphans', 'now': len(orphans), 'target': 0, 'label': tr('孤儿文件', 'orphan files')},
              {'metric': 'docstring_rate', 'now': round(docstring_rate, 3),
               'target': T.get('thresholds.s3.docstring_target', 0.8),
               'label': tr('docstring 覆盖率', 'docstring coverage')}])
