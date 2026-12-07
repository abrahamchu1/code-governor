# -*- coding: utf-8 -*-
"""症状线 1 · 规范：同一个东西写了几遍、写得多啰嗦、名字起得乱不乱。

这条线是三组检查的合称，对应「agent 大量重复造轮子、乱命名、工程内部混乱」：

  A 重复   同一份实现有几份（克隆函数／影子文件／同源异名／同名不同义）
  B 简洁   一份实现写得多绕（超长函数／深嵌套／参数爆炸／冗余返回／无用 import／超长行）
  C 命名   名字能不能被读懂（非 snake_case／非 PascalCase／无意义名／单字母参数）

为什么合成一条线而不是拆三条：对外它是同一个病——**工程没有规范**。
拆开报，用户看到的是「重复 86 分、简洁 71 分、命名 64 分」三个数，
他不知道自己该先修哪个；合成一条报 74 分，下面挂三组证据，指向同一个动作：
把规范定下来，然后按规范改。规范定不下来，三组问题会一直长回来。

A 组复用 officers/align/source_audit.py 的解析与指纹（scan_one / fingerprint），
只把「文件从哪来」换成任意根目录——官员那套绑死在 scope.json 与 inventory.json 上，
对别人的仓库跑不起来。

B、C 组用 ast 而不是正则：嵌套层数、参数个数、冗余返回这些东西，
正则判不准，判不准的检查会变成噪声，噪声比不查更坏。
"""
from __future__ import annotations

import ast
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import common as C          # noqa: E402
from lib.i18n import tr              # noqa: E402
from symptoms import common as S     # noqa: E402
from symptoms import thresholds as T  # noqa: E402


def _apply_cfg():
    """把 config 里的阈值写进模块全局。

    函数体里到处引用 LONG_FUNC／DEEP_NEST 这些名字，逐个改成参数传递
    只会让调用链更长、更容易漏传；配置是进程级一份，用全局是这里最省的做法。
    取不到或值不合法就保留默认——配置写坏了不能让整条线停摆。
    """
    T.apply(globals(), 's1', {
        'long_func': 'LONG_FUNC', 'deep_nest': 'DEEP_NEST',
        'many_args': 'MANY_ARGS', 'long_line': 'LONG_LINE',
        'min_long_lines': 'MIN_LONG_LINES', 'min_shared': 'MIN_SHARED',
        'min_collide_lines': 'MIN_COLLIDE_LINES',
        'min_meaningless': 'MIN_MEANINGLESS',
    })

# 复用官员的解析器：不重造轮子，也保证与「对齐官·真源审计」口径一致。
_ALIGN = C.GOV_HOME / 'officers' / 'align'
if str(_ALIGN) not in sys.path:
    sys.path.insert(0, str(_ALIGN))
try:
    import source_audit as SA        # noqa: E402
except Exception as _e:              # 对齐官目录被挪走时，这条线降级而不是崩
    SA = None
    _IMPORT_ERR = str(_e)


# ---------------- A 重复 ----------------
MIN_SHARED = 3          # 同源异名：共享 ≥3 个逐字相同函数才报（1~2 个多是通用工具函数）
MIN_COLLIDE_LINES = 5   # 同名不同义：函数体短于 5 行的不算——那多是约定俗成的壳

# 约定俗成的名字：每个模块都有 main/run/cli，同名不同实现是正常的，
# 报出来只会让「命名撞车」这个数变成噪声。真要抓的是**业务概念**撞名——
# 同一个指标算法有两个版本，两边算出来的数不一样，这才是事故源。
CONVENTION_NAMES = {
    'main', 'run', '_run', 'cli', 'init', '__init__', 'setup', 'teardown',
    'get', 'set', 'load', 'save', 'read', 'write', 'parse', 'render',
    'call', 'check', 'fetch', 'scan', 'snap', 'report', 'dump', 'print',
    'handle', 'process', 'execute', 'start', 'stop', 'close', 'open',
    'test', 'verify', 'validate', 'build', 'make', 'create', 'update',
    '__call__', '__enter__', '__exit__', '__repr__', '__str__',
}

# ---------------- B 简洁 ----------------
LONG_FUNC = 80          # 单个函数超过 80 行：读完一遍要靠滚动条，改错的概率随行数上升
DEEP_NEST = 4           # if/for/while/try 嵌套 ≥4 层：条件已经没法在脑子里展开
MANY_ARGS = 7           # 参数 ≥7 个：调用方每次都要数位置
LONG_LINE = 120         # 单行 120 字符：超出后多数编辑器要折行，读起来断句
MIN_LONG_LINES = 3      # 超长行少于 3 处不报——一两行是偶然，连续出现才是习惯

# ---------------- C 命名 ----------------
RE_SNAKE = re.compile(r'^_{0,2}[a-z][a-z0-9_]*_{0,2}$')
RE_PASCAL = re.compile(r'^_{0,2}[A-Z][A-Za-z0-9]*$')
# 无意义名：它们不表达任何东西，看到的人必须读完整段才能知道是什么。
# 只收真正的空壳词；result/value/item 这类过于常见但有含义的不收，
# 收了会让「命名问题」这个数变成对风格的苛责。
MEANINGLESS = {
    'tmp', 'tmp1', 'tmp2', 'temp', 'temp1', 'temp2', 'data', 'data1', 'data2',
    'foo', 'bar', 'baz', 'qux', 'var', 'var1', 'var2', 'val', 'val1', 'val2',
    'ret', 'ret1', 'res1', 'res2', 'a1', 'a2', 'b1', 'b2', 'x1', 'x2',
    'thing', 'stuff', 'obj1', 'obj2', 'test1', 'test2', 'new1', 'old1',
}
MIN_MEANINGLESS = 2     # 同一个空壳名出现 ≥2 次才算习惯；一次可能是随手写的临时变量
# 单字母变量（v / c / s / p）故意不查。它在这类代码里是惯用法——
# for v in ...、k, v in d.items()、with open() as f——报出来近两千处，
# 人只会关掉检查，不会改一个。检查要能被人接受，先得不说废话。
# 框架约定名也不查：do_GET / do_POST 是 HTTP handler 的规定写法，
# 按 snake_case 判它是错，等于让框架背锅。
FRAMEWORK_NAMES = ('do_GET', 'do_POST', 'do_PUT', 'do_DELETE', 'do_HEAD',
                   'do_PATCH', 'do_OPTIONS', 'setUp', 'tearDown',
                   'setUpClass', 'tearDownClass')


def _parse(items):
    """把 [{abs, r}] 解析成 scan_one 结果。解析失败的丢掉，不拉低分数。"""
    out = []
    for e in items:
        try:
            it = SA.scan_one({'abs': e['abs'], 'r': e['r'], 'area': 'root'})
        except Exception:
            continue
        if not it.get('parse_error'):
            out.append(it)
    return out


def _scan(root, paths=None):
    """扫 .py。

    paths 给了就只扫这些（相对 root 的路径），用于「只查改动文件」：
    pre-commit 阶段要的是「这次改动引入了什么」，不是把整个仓库的存量
    再报一遍——存量报一遍人也不会改，只会让人习惯性跳过检查。
    """
    if paths is None:
        items, partial = S.collect_py(root)
    else:
        items, partial = [], False
        base = Path(root)
        for p in paths:
            if not str(p).lower().endswith('.py'):
                continue
            ap = base / p
            try:
                if not ap.is_file():
                    continue
            except OSError:
                continue
            items.append({'abs': ap, 'r': str(p).replace('\\', '/')})
    if SA is None:
        return [], partial, tr('对齐官解析器不可用：%s', 'source parser unavailable: %s') % _IMPORT_ERR
    return _parse(items), partial, ''


def _baseline(root, mine):
    """全仓里除改动文件以外的解析结果，只当比对基线，不参与评分。

    没有它，只扫改动文件的克隆检测就只能在改动文件之间比——单文件提交永远
    检不出「新写的函数抄了已有实现」，而那正是 pre-commit 最该拦的一种。
    """
    if SA is None:
        return []
    items, _ = S.collect_py(root)
    return _parse([e for e in items if e['r'] not in mine])


# ================= A 重复 =================

def _dups(scanned, extra=None):
    """找重复。

    extra 是基线（全仓除改动文件以外的解析结果）。给了它就合并比对、只报涉及
    改动文件的组，分数仍按改动文件算——这样「新文件抄了存量」能被抓到，而存量
    自己的老问题不会被扣到这次提交头上。
    """
    extra = extra or []
    files = len(scanned)
    mine = {it['r'] for it in scanned}
    pool = {it['r']: it for it in extra}
    pool.update({it['r']: it for it in scanned})
    allit = list(pool.values())

    # ---- 1 克隆函数：同名 + 同指纹，跨文件出现
    by_fp = defaultdict(list)          # (name, fp) -> [(file, line, nlines)]
    for it in allit:
        for f in it['funcs']:
            by_fp[(f['name'], f['fp'])].append((it['r'], f['line'], f['nlines']))

    clone_groups = []
    cloned_instances = 0
    func_total = sum(len(it['funcs']) for it in scanned)
    for (name, _fp), places in by_fp.items():
        srcs = {p[0] for p in places}
        if len(srcs) >= 2 and (srcs & mine):
            clone_groups.append({'name': name, 'files': sorted(srcs),
                                 'count': len(srcs), 'lines': places[0][2]})
            cloned_instances += sum(1 for p in places if p[0] in mine)
    clone_groups.sort(key=lambda x: (-x['count'], -x['lines'], x['name']))

    # ---- 2 影子文件：整文件 sha 相同
    by_sha = defaultdict(list)
    for it in allit:
        # 0 字节文件全工程 sha 都一样（空内容就是空内容）。每个包的 __init__.py
        # 都是空的时候，这一条会给每个包刷一条「复制了 N 份」——不是重复，是都没有。
        if not it.get('bytes'):
            continue
        by_sha[it['sha']].append(it['r'])
    shadow = [{'sha': k, 'files': sorted(v), 'count': len(v)}
              for k, v in by_sha.items() if len(v) >= 2 and (set(v) & mine)]
    shadow.sort(key=lambda x: -x['count'])

    # ---- 3 同源异名：倒排 fp -> 文件，统计文件对共现次数
    fp_files = defaultdict(set)
    for it in allit:
        for f in it['funcs']:
            fp_files[f['fp']].add(it['r'])
    pair_hits = Counter()
    for fp, fs in fp_files.items():
        if len(fs) < 2 or len(fs) > 40:      # 出现太广的多是模板代码，不算同源
            continue
        fl = sorted(fs)
        for i in range(len(fl)):
            for j in range(i + 1, len(fl)):
                if fl[i] in mine or fl[j] in mine:
                    pair_hits[(fl[i], fl[j])] += 1
    same_code = [{'a': a, 'b': b, 'shared': n}
                 for (a, b), n in pair_hits.items() if n >= MIN_SHARED]
    same_code.sort(key=lambda x: -x['shared'])

    # ---- 4 同名不同义：同名函数有 ≥2 个不同指纹
    name_fps = defaultdict(set)
    name_files = defaultdict(set)
    name_lines = defaultdict(int)
    for it in allit:
        for f in it['funcs']:
            name_fps[f['name']].add(f['fp'])
            name_files[f['name']].add(it['r'])
            name_lines[f['name']] = max(name_lines[f['name']], f['nlines'])
    collisions = [{'name': n, 'variants': len(fps), 'files': sorted(name_files[n])[:6],
                   'lines': name_lines[n]}
                  for n, fps in name_fps.items()
                  if len(fps) >= 3 and len(name_files[n]) >= 3
                  and (name_files[n] & mine)
                  and n not in CONVENTION_NAMES
                  and name_lines[n] >= MIN_COLLIDE_LINES]
    collisions.sort(key=lambda x: (-x['variants'], -x['lines'], x['name']))

    dup_rate = (cloned_instances / float(func_total)) if func_total else 0.0
    return {
        'files': files, 'func_total': func_total,
        'clone_groups': clone_groups, 'cloned_instances': cloned_instances,
        'dup_rate': dup_rate, 'shadow': shadow,
        'shadow_files': sum(1 for x in shadow for f in x['files'] if f in mine),
        'same_code': same_code, 'collisions': collisions,
    }


# ================= B 简洁 + C 命名（一遍 ast 走完） =================

def _nest_depth(node, depth=0):
    """函数体内 if/for/while/with/try 的最大嵌套层数。"""
    best = depth
    for ch in ast.iter_child_nodes(node):
        if isinstance(ch, (ast.If, ast.For, ast.AsyncFor, ast.While,
                           ast.With, ast.AsyncWith, ast.Try)):
            best = max(best, _nest_depth(ch, depth + 1))
        elif isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue                      # 内嵌函数另算，不算外层深度
        else:
            best = max(best, _nest_depth(ch, depth))
    return best


def _is_bool_ret(stmt):
    """return True / return False 这类常量返回。"""
    return (isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.Constant)
            and isinstance(stmt.value.value, bool))


def _redundant_returns(fn):
    """if cond: return True  ……  return False  → 直接 return cond。

    这是「写得多绕」里最典型的一种：三行说一件一行能说清的事。
    只在 if 体恰好是一条布尔 return、无 else、且函数最后一条是相反布尔 return 时判。
    """
    hits = 0
    body = fn.body
    if not body or not _is_bool_ret(body[-1]):
        return 0
    last = body[-1].value.value
    for st in body[:-1]:
        if not isinstance(st, ast.If) or st.orelse:
            continue
        if len(st.body) == 1 and _is_bool_ret(st.body[0]) \
                and st.body[0].value.value != last:
            hits += 1
    return hits


def _unused_imports(tree, txt):
    """导入后全文件再没出现过的名字。__init__.py 的 re-export 不算，靠调用方过滤。

    这是「简洁」里最能被直接感知的一条：文件头挂着一堆 import，
    读的人会以为都用到了，实际上改不动——删哪个都不知道。
    """
    bound = []            # (name, lineno)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                bound.append((a.asname or a.name.split('.')[0], node.lineno))
        elif isinstance(node, ast.ImportFrom):
            # `from __future__ import annotations` 是编译器指令，不是名字绑定：
            # 它永远「再没出现过」，但删了会让整个文件的类型注解在旧版本上崩。
            # 报它等于教人删掉一行必须留的代码。
            if node.module == '__future__':
                continue
            for a in node.names:
                if a.name == '*':
                    continue
                bound.append((a.asname or a.name, node.lineno))
    if not bound:
        return []
    lines = txt.splitlines()
    # 只统计 import 块之外的文本，避免「名字出现在 import 行自己身上」被当成使用过。
    rest = '\n'.join(l for i, l in enumerate(lines, 1)
                     if i not in {ln for _, ln in bound})
    out = []
    for name, ln in bound:
        if not name or name.startswith('_'):
            continue
        if len(name) <= 1:
            continue
        if not re.search(r'\b%s\b' % re.escape(name), rest):
            out.append((name, ln))
    return out


def _style_and_names(txt, rel):
    """一遍 ast，同时收简洁问题与命名问题。返回 (简洁列表, 命名列表, 标识符数)。"""
    try:
        tree = ast.parse(txt)
    except (SyntaxError, ValueError):
        return [], [], 0

    style, naming = [], []
    idents = 0

    def push(kind, line, text, weight=1.0, mag=0):
        # mag 只用来在同类里挑「最重的那一处」给人看坐标，不参与打分。
        # 少了它，同 kind 的 weight 是常数，挑出来的永远是先扫到的那个——
        # 于是报告让你去修一个 120 行的函数，而旁边那个 128 行的一声不响。
        (style if kind.startswith('c') else naming).append(
            {'kind': kind, 'path': rel, 'line': line, 'text': text,
             'weight': weight, 'mag': mag})

    # ---- 未使用 import（整文件级）
    if not rel.endswith('__init__.py'):
        for name, ln in _unused_imports(tree, txt):
            push('c_unused_import', ln, tr('import 了 `%s`，全文件再没出现过',
                        'imports `%s`, never used again') % name, 1.2)

    # ---- 超长行（跳过纯注释行与含 URL 的行：注释长是因为话说得多，不是代码绕）
    long_lines = []
    for i, line in enumerate(txt.splitlines(), 1):
        if len(line) <= LONG_LINE:
            continue
        st = line.strip()
        if st.startswith('#') or 'http://' in st or 'https://' in st:
            continue
        long_lines.append(i)
    if len(long_lines) >= MIN_LONG_LINES:
        push('c_long_line', long_lines[0],
             tr('%d 行超过 %d 字符，最长一行 %d 字符',
             '%d lines over %d chars, longest %d')
             % (len(long_lines), LONG_LINE,
                max(len(l) for l in txt.splitlines() if len(l) > LONG_LINE)), 1.0)

    for node in ast.walk(tree):
        # ---- 函数
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            name = node.name
            nlines = (getattr(node, 'end_lineno', node.lineno) or node.lineno) - node.lineno + 1
            args = node.args
            nargs = (len(args.posonlyargs) + len(args.args)
                     + len(args.kwonlyargs)
                     + (1 if args.vararg else 0) + (1 if args.kwarg else 0))
            if not (name.startswith('__') and name.endswith('__')):
                idents += 1

                # B 简洁
                if nlines >= LONG_FUNC:
                    push('c_long_func', node.lineno,
                         tr('`%s` 一个函数 %d 行', '`%s` is %d lines long') % (name, nlines), 1.4, mag=nlines)
                if nargs >= MANY_ARGS:
                    push('c_many_args', node.lineno,
                         tr('`%s` 有 %d 个参数，调用时只能靠数位置',
                          '`%s` takes %d args; callers must count positions') % (name, nargs),
                         1.1, mag=nargs)
                depth = _nest_depth(node)
                if depth >= DEEP_NEST:
                    push('c_deep_nest', node.lineno,
                         tr('`%s` 里套了 %d 层 if/for/try，条件没法在脑子里展开',
                          '`%s` nests if/for/try %d deep; the conditions stop fitting in your head')
                         % (name, depth), 1.3, mag=depth)
                rb = _redundant_returns(node)
                if rb:
                    push('c_redundant_ret', node.lineno,
                         tr('`%s` 有 %d 处 `if x: return True` 后接 `return False`',
                          '`%s` has %d spots where `if x: return True` is followed by `return False`')
                         % (name, rb), 1.0)
                if len(node.body) == 1 and isinstance(
                        node.body[0], (ast.Pass, ast.Expr)) and (
                        isinstance(node.body[0], ast.Pass)
                        or isinstance(getattr(node.body[0], 'value', None), ast.Constant)):
                    push('c_stub', node.lineno,
                         tr('`%s` 函数体是空的（只有 pass 或 ...）',
                          '`%s` has an empty body (just pass or ...)') % name, 1.0)

                # C 命名
                if not RE_SNAKE.match(name) and name not in FRAMEWORK_NAMES:
                    push('n_func_case', node.lineno,
                         tr('函数名 `%s` 不是 snake_case', 'function `%s` is not snake_case') % name, 1.0)
                if name.lower() in MEANINGLESS:
                    push('n_meaningless', node.lineno,
                         tr('函数名 `%s` 看不出它做什么', 'function `%s` does not say what it does') % name, 1.5)

            # 参数名
            all_args = list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs)
            for a in all_args:
                an = a.arg
                if an in ('self', 'cls', '_'):
                    continue
                if an.lower() in MEANINGLESS:
                    push('n_meaningless', a.lineno,
                         tr('参数名 `%s` 看不出它是什么', 'argument `%s` does not say what it is') % an, 1.2)


        # ---- 类
        elif isinstance(node, ast.ClassDef):
            idents += 1
            if not RE_PASCAL.match(node.name):
                push('n_class_case', node.lineno,
                     tr('类名 `%s` 不是 PascalCase', 'class `%s` is not PascalCase') % node.name, 1.0)

        # ---- 变量赋值目标
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                for sub in ast.walk(t):
                    if not isinstance(sub, ast.Name):
                        continue
                    idents += 1
                    if sub.id.lower() in MEANINGLESS:
                        push('n_meaningless', getattr(sub, 'lineno', node.lineno),
                             tr('变量名 `%s` 看不出它是什么', 'variable `%s` does not say what it is') % sub.id, 1.0)


    return style, naming, idents


def run(root, paths=None):
    """跑代码规范这条线：克隆、影子、同源异名、同名不同义、简洁、命名。"""
    root = Path(root).resolve()
    _apply_cfg()
    scanned, partial, err = _scan(root, paths)
    if err:
        return S.result('s1', tr('规范', 'Standard'),
        tr('重复、啰嗦、乱命名，三样都算',
           'duplication, verbosity, bad names — all three count'), 0,
                        tr('无法扫描：%s', 'cannot scan: %s') % err, metrics={'error': err})

    files = len(scanned)

    # ---- JS/TS：正则级，边界见 s1_js.py 顶部。
    # 只查 py 的体检对前端项目等于没跑——一个 TS+Vite 的仓库，一个文件都进不来。
    from symptoms import s1_js
    js_exts = ('.js', '.jsx', '.ts', '.tsx')
    if paths is None:
        js_items, js_partial = S.collect_src(root, exts=set(js_exts))
    else:
        js_items, js_partial = [], False
        for p in paths:
            if str(p).lower().endswith(js_exts):
                ap = root / p
                try:
                    if ap.is_file():
                        js_items.append({'abs': ap, 'r': str(p).replace('\\', '/'),
                                         'lang': 'js'})
                except OSError:
                    continue
    # 只有 TS、没有一行 Python 的项目也得体检：files 为 0 不代表没代码。
    if not files and not js_items:
        return S.result('s1', tr('规范', 'Standard'),
        tr('重复、啰嗦、乱命名，三样都算',
           'duplication, verbosity, bad names — all three count'), 100,
                        tr('没有可解析的源码（.py/.js/.ts），本项不判',
                        'no parseable source (.py/.js/.ts); not scored'), metrics={'files': 0})

    # 增量模式（pre-commit）要拿全仓当基线：只在改动文件之间比，抄存量永远抓不到。
    base = None
    if paths is not None:
        base = _baseline(root, {it['r'] for it in scanned})
    d = _dups(scanned, base)

    js_style, js_naming, js_funcs, js_lines = s1_js.scan(
        js_items, long_func=LONG_FUNC, deep_nest=DEEP_NEST + 2,
        long_line=LONG_LINE, min_long_lines=MIN_LONG_LINES,
        min_collide_lines=MIN_COLLIDE_LINES)
    js_clones = s1_js.clones(js_funcs, min_lines=MIN_COLLIDE_LINES)

    # ---- B/C 走 ast。按 mtime 无关的固定顺序扫，保证两次跑结果一致。
    style, naming = [], []
    idents = 0
    code_lines = 0
    for it in scanned:
        txt = S.read_text(it['abs'] if 'abs' in it else root / it['r'])
        if not txt:
            continue
        code_lines += txt.count('\n') + 1
        st, nm, idn = _style_and_names(txt, it['r'])
        style.extend(st)
        naming.extend(nm)
        idents += idn

    # 两条语言线合并成同一组数：总分只有一个，分母也只有一个。
    style.extend(js_style)
    naming.extend(js_naming)
    code_lines += js_lines
    files += len(js_items)
    partial = partial or js_partial
    clone_groups = list(d['clone_groups']) + js_clones
    func_total = d['func_total'] + len(js_funcs)
    cloned_instances = d['cloned_instances'] + sum(g['count'] for g in js_clones)
    dup_rate = (cloned_instances / float(func_total)) if func_total else 0.0

    # 空壳名要求 ≥2 次：一次可能是随手写的临时变量，两次以上才是习惯。
    mless = Counter(x['text'].split('`')[1] for x in naming if x['kind'] == 'n_meaningless'
                    and '`' in x['text'])
    naming = [x for x in naming
              if x['kind'] != 'n_meaningless'
              or mless.get(x['text'].split('`')[1], 0) >= MIN_MEANINGLESS]

    # ---- 三组各自的密度
    style_density = (len(style) / (code_lines / 1000.0)) if code_lines else 0.0
    # 命名问题按「多少文件里有」评，不按标识符占比：一个文件里 20 处 tmp
    # 和 20 个文件各 1 处，后者才是「没规范」，但按标识符占比算前者更重。
    name_files = len({x['path'] for x in naming})
    name_density = (name_files / float(files)) if files else 0.0

    dup_score = S.line_score(dup_rate, *T.curve('s1_dup'))
    style_score = S.line_score(style_density, *T.curve('s1_style'))
    name_score = S.line_score(name_density, *T.curve('s1_name'))

    # 重复占主：它是唯一会直接导致「改一处漏三处」的问题，其余两组是它的温床。
    # 三组权重也走配置：不同团队对「重复 vs 命名」的容忍度不一样。
    parts = T.get('curve.s1_parts') or {}
    score = (parts.get('dup', 0.45) * dup_score
             + parts.get('style', 0.35) * style_score
             + parts.get('name', 0.20) * name_score)

    ev = []
    for g in clone_groups[:5]:
        ev.append(S.ev(tr('`%s` 有 %d 份逐字相同的实现（%d 行）',
                          '`%s` is implemented %d times identically (%d lines)')
                       % (g['name'], g['count'], g['lines']),
                       path=g['files'][0], kind='clone', weight=g['count']))
    for x in d['shadow'][:2]:
        ev.append(S.ev(tr('整个文件逐字节相同，复制了 %d 份',
                          'whole file is byte-identical, copied %d times') % x['count'],
                       path=x['files'][0], kind='shadow', weight=x['count']))
    for x in d['same_code'][:2]:
        ev.append(S.ev(tr('两个文件共享 %d 个逐字相同的函数（同源异名）',
                          'two files share %d byte-identical functions (same code, different names)') % x['shared'],
                       path=x['a'], kind='same_code', weight=x['shared']))
    for x in d['collisions'][:3]:
        ev.append(S.ev(tr('`%s` 有 %d 种不同实现，读代码的人会当成同一个东西',
                          '`%s` has %d different implementations; readers will assume they are one thing')
                       % (x['name'], x['variants']),
                       path=x['files'][0], kind='collision', weight=x['variants']))
    # 简洁：按 kind 各取最重的一条，避免同一个 kind 刷满证据区
    for kind in ('c_long_func', 'c_deep_nest', 'c_many_args',
                 'c_unused_import', 'c_redundant_ret', 'c_long_line', 'c_stub'):
        best = [x for x in style if x['kind'] == kind]
        if best:
            b = max(best, key=lambda x: (x['weight'], x.get('mag') or 0))
            ev.append(S.ev(tr('%s（同类共 %d 处）', '%s (%d more of the same kind)') % (b['text'], len(best)),
                           path=b['path'], line=b['line'], kind=b['kind'],
                           weight=b['weight']))
    # 命名：同类合并成一条，坐标取第一个
    by_nk = defaultdict(list)
    for x in naming:
        by_nk[x['kind']].append(x)
    for kind in ('n_func_case', 'n_class_case', 'n_meaningless'):
        g = by_nk.get(kind) or []
        if not g:
            continue
        b = g[0]
        ev.append(S.ev(tr('%s（同类共 %d 处）', '%s (%d more of the same kind)') % (b['text'], len(g)),
                       path=b['path'], line=b['line'], kind=kind,
                       weight=min(len(g), 20)))

    summary = tr(
        '%d 个源文件（py %d／js·ts %d）／%d 个函数：克隆 %d 组（重复率 %.0f%%）、'
        '同名不同义 %d 处；简洁问题 %d 处（%.1f／千行）；'
        '命名问题 %d 处，涉及 %d 个文件（%.0f%%）',
        '%d source files (py %d / js·ts %d), %d functions: '
        '%d clone groups (%.0f%% duplicated), %d names meaning different things; '
        '%d style issues (%.1f per 1k lines); '
        '%d naming issues across %d files (%.0f%%)'
    ) % (files, len(scanned), len(js_items), func_total, len(clone_groups),
         dup_rate * 100, len(d['collisions']),
         len(style), style_density, len(naming), name_files,
         name_density * 100)

    return S.result(
        's1', tr('规范', 'Standard'),
        tr('重复、啰嗦、乱命名，三样都算',
           'duplication, verbosity, bad names — all three count'), score, summary,
        metrics={
            'files': files, 'py_files': len(scanned), 'js_files': len(js_items),
            'js_funcs': len(js_funcs), 'js_lines': js_lines,
            'func_total': func_total, 'code_lines': code_lines,
            'clone_groups': len(clone_groups),
            'cloned_instances': cloned_instances,
            'dup_rate': round(dup_rate, 4),
            'shadow_files': d['shadow_files'],
            'same_code_pairs': len(d['same_code']),
            'name_collisions': len(d['collisions']),
            'style_issues': len(style), 'style_density': round(style_density, 2),
            # 分项计数：建议单要说清「哪一类最多」，只给总数等于没说。
            **{'style_' + k.replace('c_', ''): v
               for k, v in Counter(x['kind'] for x in style).items()},
            'name_issues': len(naming), 'idents': idents,
            **{'name_' + k.replace('n_', ''): v
               for k, v in Counter(x['kind'] for x in naming).items()},
            'name_files': name_files, 'name_density': round(name_density, 4),
            'dup_score': dup_score, 'style_score': style_score,
            'name_score': name_score,
            'partial': partial,
        },
        evidence=ev,
        gaps=[{'metric': 'dup_rate', 'now': round(dup_rate, 4),
               'target': T.curve('s1_dup')[0],
               'label': tr('重复率', 'dup rate')},
              {'metric': 'style_density', 'now': round(style_density, 2),
               'target': T.curve('s1_style')[0],
               'label': tr('简洁问题（每千行）', 'style issues (per 1k lines)')},
              {'metric': 'name_density', 'now': round(name_density, 4),
               'target': T.curve('s1_name')[0],
               'label': tr('有命名问题的文件占比', 'files with naming issues')}],
    )


if __name__ == '__main__':
    import json
    print(json.dumps(run(sys.argv[1] if len(sys.argv) > 1 else '.'), ensure_ascii=False, indent=2))
