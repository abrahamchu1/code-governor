# -*- coding: utf-8 -*-
"""六条症状线 · 公共层。

为什么单开一层：
  八官是「按检查方法」分的（哈希比对／扫描／测试／对齐），它们的范围由
  config.json 与 scope.json 写死在自己的工程上。六条线要能对**任意仓库**跑，
  所以文件收集必须自己来，不能借用官员那套写死根目录的采集器。

  这一层只做三件事：收 .py、算相对路径、装统一的结果结构。
  检测算法本身仍复用 officers/align/source_audit.py —— 不重造轮子。

结果结构（六条线共用，面板与报告只认这一份）：
  {
    "id": "s1", "name": "重复", "ask": "同一个东西你写了几遍",
    "score": 0..100,            # 越高越健康
    "summary": "一句话结论",
    "metrics": {...},           # 出数字，报告表头用
    "evidence": [ {...} ],      # 带坐标的证据，建议生成器的输入
    "gaps": [ {...} ],          # 差距：metric 名 / 现值 / 目标 / 差多少
  }
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

# 收 .py 时跳过的目录：版本库、缓存、依赖、打包产物。
# 与官员的 SKIP_DIRS 不同，这里要能对别人的仓库跑，所以只认公认的垃圾目录，
# 不认本机特有的名字（如 dist_prev-0.11.5）——那种写死会变成对别人仓库的误伤。
SKIP_DIRS = {
    '.git', '.hg', '.svn', '__pycache__', '.mypy_cache', '.pytest_cache',
    '.ruff_cache', '.tox', '.venv', 'venv', 'env', 'node_modules',
    'dist', 'build', '.next', '.nuxt', 'site-packages', '.idea', '.vscode',
    '_snapshots', '.eggs', 'htmlcov',
    # 临时与备份目录：里面往往是整棵树的副本，算进体检会把同一份代码数两遍，
    # 让「重复」和「膨胀」两个数一起虚高。
    'tmp', '.tmp', '_backup', '_archive', 'legacy', 'bak', '_bak',
}

# 产物体积的判定：这些后缀是数据/日志/缓存，不是代码。
ARTIFACT_SUFFIX = {
    '.log', '.tmp', '.bak', '.old', '.pyc', '.pyo', '.pkl', '.pickle',
    '.parquet', '.feather', '.h5', '.hdf5', '.npy', '.npz', '.db', '.sqlite',
    '.zip', '.gz', '.tar', '.7z', '.png', '.jpg', '.jpeg', '.gif', '.pdf',
    '.mp4', '.wav', '.csv', '.xlsx', '.xls',
}

MAX_FILES = 20000          # 到了就停，标 partial：错配的根不能把机器拖死
MAX_FILE_BYTES = 2 << 20   # 单文件 2MB 以上不读内容，只记大小

# 源码后缀 → 语言。2026-12-07 前只认 .py，于是前端项目（TS+Vite 那类）
# 一个文件都体检不了——开源出去，非 Python 项目直接 0 分。
# .jsx/.tsx 归到 js/ts：语法差在类型和 JSX 标记上，正则级检查不用区分。
SRC_SUFFIX = {'.py': 'py', '.js': 'js', '.jsx': 'js', '.ts': 'ts', '.tsx': 'ts'}
LANG_ZH = {'py': 'Python', 'js': 'JS', 'ts': 'TS'}

# 第三方源码目录。里面的代码不是自己写的，套「规范／命名／文档」三条判据只会
# 给别人的代码挑毛病，还把自己仓库的分数拉下去。体积统计（S2）仍会算它们，
# 那是磁盘占用，跟「谁写的」无关。
VENDOR_DIRS = {'vendor', 'third_party', 'thirdparty', 'external', '_vendor',
               'vendored'}


def is_vendor(rel_path):
    """路径里有没有第三方源码目录。"""
    return any(p in VENDOR_DIRS for p in Path(rel_path).parts)


def collect_src(root, max_files=MAX_FILES, exts=None, with_vendor=False):
    """收 root 下的源码（py/js/ts）。返回 ([{abs, r, lang}], partial)。

    exts 给了就只收这些后缀（如 {'.py'}），用于「只查改动文件」。
    with_vendor=True 时连第三方源码一起收（体积统计用）。
    """
    root = Path(root).resolve()
    items = []
    partial = False
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith('.')]
        for fn in filenames:
            suf = os.path.splitext(fn)[1].lower()
            lang = SRC_SUFFIX.get(suf)
            if not lang or (exts and suf not in exts):
                continue
            p = Path(dirpath) / fn
            try:
                if p.stat().st_size > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            r = rel(root, p)
            if not with_vendor and is_vendor(r):
                continue
            items.append({'abs': p, 'r': r, 'lang': lang})
            if len(items) >= max_files:
                partial = True
                return items, partial
    items.sort(key=lambda x: x['r'])
    return items, partial


def collect_py(root, max_files=MAX_FILES):
    """只收 .py。老调用方（六条线里的 py 专属逻辑）继续用它。

    返回 [{abs, r}]，不带 lang——加了字段不影响老代码，但也没必要。
    """
    items, partial = collect_src(root, max_files, exts={'.py'})
    return [{'abs': it['abs'], 'r': it['r']} for it in items], partial


def collect_all(root, max_files=MAX_FILES):
    """收 root 下全部文件（用于体积拆分）。返回 [(rel, suffix, size)]。"""
    root = Path(root).resolve()
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith('.')]
        for fn in filenames:
            p = Path(dirpath) / fn
            try:
                st = p.stat()
            except OSError:
                continue
            out.append((rel(root, p), p.suffix.lower(), st.st_size))
            if len(out) >= max_files * 5:
                return out
    return out


def rel(root, p):
    """相对路径，正斜杠。落不出相对就返回绝对路径（跨盘/符号链接时）。"""
    try:
        return str(Path(p).resolve().relative_to(Path(root).resolve())).replace('\\', '/')
    except (ValueError, OSError):
        return str(p).replace('\\', '/')


def read_json(p, default=None):
    try:
        with open(p, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def read_text(p, limit=None):
    try:
        with open(p, 'r', encoding='utf-8-sig', errors='ignore') as f:
            return f.read(limit) if limit else f.read()
    except OSError:
        return ''


def clamp(v, lo=0, hi=100):
    return max(lo, min(hi, v))


def to_num(v):
    """把「人能写出来的数」变成 float：90／'90'／'90%'／90.0 都认。

    目标文件是人手写的，`"s1": "90%"` 和 `"s1": 90` 都该读成 90。
    读不出来返回 None——**不要用 0 兜底**，0 是个合法目标（「这个指标我要 0」），
    把「写错了」当成「目标是 0」会让整条线的差距算反。
    """
    try:
        return float(str(v).rstrip('%').strip())
    except (TypeError, ValueError):
        return None


RE_FROM = re.compile(
    r'^[ \t]*from[ \t]+(\.*[\w\.]*)[ \t]+import[ \t]+\(?([^\n\)]+)', re.M)
RE_IMPORT = re.compile(r'^[ \t]*import[ \t]+([\w\.]+(?:[ \t]*,[ \t]*[\w\.]+)*)', re.M)
# JS/TS：import x from './a'、import './a'、require('./a')、import('./a')
RE_JS_FROM = re.compile(r"""(?:from|require\s*\(|import\s*\()\s*['"]([^'"]+)['"]""")


def _js_import_targets(txt):
    """JS/TS 里指向工程内文件的名字。只认相对路径：`react`、`@scope/x`
    是包，不是本仓库的文件，把它们算进引用图会让孤儿判定全部失真。
    """
    names = set()
    for m in RE_JS_FROM.finditer(txt):
        spec = m.group(1)
        if not spec.startswith('.'):
            continue
        part = spec.split('/')[-1]
        part = re.sub(r'\.(?:js|jsx|ts|tsx|mjs|cjs)$', '', part)
        if part:
            names.add(part)
    return names


def _import_targets(txt):
    """从源码里抽出「可能指向工程内文件」的名字集合。

    三种写法都要认，少认一种就会把被 import 的模块误报成孤儿：
      from lib import brief          → lib、brief
      from .roots import ROOT        → roots、ROOT
      import a.b.c                   → a.b.c 的最后一段
    """
    names = set()
    for m in RE_FROM.finditer(txt):
        pkg = (m.group(1) or '').strip('.')
        if pkg:
            names.add(pkg.split('.')[-1])
        for part in m.group(2).split(','):
            # 行尾注释必须先剥：`from lib import llm  # noqa: E402` 若把
            # 「llm  # noqa: E402」当成模块名，这条 import 等于没看见，
            # 被它引用的模块就会被误判成孤儿。工程里 noqa 越多，误报越多。
            part = part.split('#')[0].strip().split(' as ')[0].strip().strip('()')
            if part and part not in ('*', ''):
                names.add(part.split('.')[-1])
    for m in RE_IMPORT.finditer(txt):
        for part in m.group(1).split(','):
            part = part.strip().split(' as ')[0].strip()
            if part:
                names.add(part.split('.')[-1])
    return names


def import_graph(root, items=None):
    """工程内 import 引用图。返回 {rel: 被多少个不同文件 import}。

    同名文件有多个时必须就近解析：8 个目录各放一份 `_roots.py`，全局按名匹配
    会把每个都算成被 import 几十次，枢纽表直接被同一个误报填满。
    规则：同名唯一就用它；否则从引用方所在目录逐级向上找，找不到就跳过。

    2026-12-07 起认 JS/TS：前端项目里没人 import 的 .ts 和没人 import 的 .py
    是同一个病，不能只查一半。
    """
    if items is None:
        items, _ = collect_src(root)
    stems = {}
    for e in items:
        stems.setdefault(e['abs'].stem, []).append(e['r'])
    refs = {}
    for e in items:
        txt = read_text(e['abs'], 400000)
        if not txt:
            continue
        names = (_import_targets(txt) if e.get('lang', 'py') == 'py'
                 else _js_import_targets(txt))
        seen = set()
        for name in names:
            cands = stems.get(name) or []
            if not cands:
                continue
            target = None
            if len(cands) == 1:
                target = cands[0]
            else:
                d = Path(e['r']).parent
                while True:
                    for c in cands:
                        if Path(c).parent == d:
                            target = c
                            break
                    if target or str(d) in ('.', ''):
                        break
                    d = d.parent
            if target and target != e['r'] and target not in seen:
                seen.add(target)
                refs[target] = refs.get(target, 0) + 1
    return refs


RE_STR_TOKEN = re.compile(r'''['"]([\w][\w./\\\-]{3,80})['"]''')


def dyn_names(root, items=None):
    """源码里以字符串字面量出现过的名字，用来认「动态加载」。

    静态 import 图看不见 spec_from_file_location / importlib.import_module /
    插件表这类加载方式——官员实现（`'janitor'`、`'officers/guard.py'`）就是
    这样被拉起来的。只看 import 会把它们全判成孤儿，而它们正跑在生产上。

    判据放宽到「名字在某个字符串里出现过」：动态加载必然要在某处写名字，
    这比静态 import 弱，但足以把「根本没人提」和「提了但没 import」分开。
    """
    if items is None:
        items, _ = collect_src(root)
    out = set()
    for e in items:
        txt = read_text(e['abs'], 400000)
        if not txt:
            continue
        for tok in RE_STR_TOKEN.findall(txt):
            out.add(tok)
            out.add(tok.replace('\\', '/').rsplit('/', 1)[-1])
            out.add(tok.rsplit('/', 1)[-1].split('.')[0])
    return out


def line_score(value, good, bad):
    """把「越小越好」的指标压成 0..100。

    value <= good 给 100；value >= bad 给 0；中间线性。
    good/bad 必须不同，否则退化成台阶。
    """
    if bad == good:
        return 100 if value <= good else 0
    t = (value - good) / float(bad - good)
    return clamp(round(100 * (1 - t)))


def ev(text, path='', line=0, kind='', weight=1.0):
    """装一条带坐标的证据。建议生成器只认带坐标的条目。"""
    return {'text': text, 'path': path, 'line': line, 'kind': kind, 'weight': weight}


def result(sid, name, ask, score, summary, metrics=None, evidence=None, gaps=None):
    """六条线统一的结果结构，字段固定，少一个下游就崩。

    score 传 None 表示「这条线对当前仓库不适用」——不是 0 分，也不是满分。
    聚合时整条剔除、剩余权重归一化，界面上显示「—」。

    为什么不给个数字凑合：3 个文件的小工具没有红线清单，给 25 分等于说
    「你做得很差」，给 100 分等于说「你做得很好」，两句话都是假的。事实是
    这件事对它不成立。一个不会说「这件事不归我管」的检查器，只能靠调阈值
    假装自己没说错——而调阈值会把大仓库一起放过。
    """
    return {
        'id': sid, 'name': name, 'ask': ask,
        'score': None if score is None else clamp(round(score)),
        'summary': summary,
        'metrics': metrics or {},
        'evidence': evidence or [],
        'gaps': gaps or [],
    }
