# -*- coding: utf-8 -*-
"""系统地图 —— 把「谁引用谁」变成可查的事实。

## 为什么要有这个东西

红线是**名单**：人维护，写一条算一条。它回答「准不准改」。
依赖图是**关系**：机器算，扫一遍就是全部。它回答「改了会连累谁」。

名单必然漏：一份判据可能散在五份代码里，名单上一条都没有——直到有人把五份
都改过一遍才发现。这类漏不是「看不见」，是**信息不在动手那一刻的眼前**。

所以这个模块只做一件事：把引用关系算出来、存下来，动手前能问一句。
它不拦任何东西（no-self-rule：缺保护只报不加），也不加门槛。
`gov.py brief` 会顺手把答案贴出来，但判定权仍在门和人手上。

## 三条口径

1. **只算能算的。** AST 扫 import + 字符串里的 .py 字面量。靠 `sys.path.insert`
   动态拼路径的解析不到——那种记进 `unresolved`，**不猜**。猜错比留空更坏：
   留空人会去查，猜错人就不查了。
2. **同源副本用内容哈希定，不用名字猜。** 归一化（CRLF→LF、去尾空白）后 sha256
   全等才算「逐字节同源」。名字相同只是「同 stem 多份」——那是线索，不是结论。
3. **歧义要显形。** 一个 import 名如果对应多个文件（`tools/` 这种目录名到处都是），
   全部记下并标 `ambiguous`。这类歧义本身就说明 sys.path 不干净，是缺陷不是噪声。
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
import sys
import warnings
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from lib import common as C
from lib.i18n import tr

MAP_PATH = C.STATE_DIR / 'map.json'
IGNORE_PATH = C.STATE_DIR / 'map-ignore.json'
SCHEMA = 'gov-map-1'
# 标准库不算「依赖」：`import json` 不是关系边，把它记成 unresolved 会让
# 真问题（自己写的模块解析不到）淹没在 4000 条噪声里。
_STDLIB = set(getattr(sys, 'stdlib_module_names', ())) or {
    'os', 'sys', 're', 'json', 'time', 'datetime', 'pathlib', 'math', 'ast',
    'shutil', 'subprocess', 'typing', 'collections', 'itertools', 'logging',
    'argparse', 'hashlib', 'csv', 'io', 'functools', 'urllib', 'socket',
}

# 不扫的目录：产物、打包件、缓存、以及指向别处的 junction。
# 指向别处的 junction 同理：跟着走会把同一份内容算两遍，入度直接翻倍，
# 那种「影响面」是假的。
SKIP_DIRS = set(C.SKIP_DIRS) | {
    'dist', 'dist_pack_tmp', 'build', '_internal', 'tmp', '.temp',
    'runs', 'runs_v2', 'cache', 'artifact', 'artifacts', 'evidence',
    '.mypy_cache', '.pytest_cache',
}
_DAY_DIR = re.compile(r'^20\d\d-\d\d-\d\d$')
_PY_LITERAL = re.compile(r'([\w./\\-]+\.py)\b')
# 靠 basename 兜底解析时，候选超过这个数就不连边——9 个同名 `_roots.py`
# 挨个连一遍，得到的是「61 个文件各引用 9 份」这种假影响面。
_MAX_STEM_CANDIDATES = 4

# 「打包隔离副本」的那一侧目录：这些目录下的同名文件是该逻辑的发布形态，
# 与源树那份内容必然不同（路径解析被内联进去），不算漂移。
# 默认只认 engines/——那是本地起源项目的约定；别的项目走 config.json 的
# map.mirror_dirs 覆盖，不写就是空。
def _mirror_dirs():
    cfg = C.load_json(C.CONFIG_PATH, {}) or {}
    v = (cfg.get('map') or {}).get('mirror_dirs')
    if v is None:
        return ('engines/',)
    return tuple(x.replace('\\', '/').rstrip('/') + '/'
                 for x in (v or []) if str(x).strip())


def _in_mirror(rel, dirs=None):
    return any(rel.startswith(d) for d in (dirs if dirs is not None else _mirror_dirs()))


# ---------------------------------------------------------------- 扫描

def _iter_py(root):
    """遍历 root 下的 py，返回 [(绝对路径, posix 相对路径)]。

    日期目录（20xx-xx-xx）整枝跳过：那里的 py 是当天一次性台账脚本，
    引用关系对「改了谁受影响」没有意义，混进来只会把图撑大。
    """
    root = Path(root)
    out = []
    for p in sorted(root.rglob('*.py')):
        try:
            rel = p.relative_to(root)
        except ValueError:
            continue
        parts = rel.parts[:-1]
        if any(x in SKIP_DIRS for x in parts):
            continue
        if any(_DAY_DIR.match(x) for x in parts):
            continue
        out.append((p, rel.as_posix()))
    return out


def _norm_bytes(b):
    """归一化后再哈希：CRLF 与尾空白不计差异。

    同日两份文件只有行尾不同，人看是「一样」，逐字节比是「不同」——
    拿后者去说「不同源」，就是把格式差异报成判据分歧。
    """
    return b.replace(b'\r\n', b'\n').rstrip()


def _mirror_key(rel):
    """`<父目录>/<stem>` —— 用来认「打包隔离副本对」。

    `engines/` 下的那份是把 work 那份的路径解析**内联**进去的产物：
    work 版 `import _fz_root`，engines 版把整段解析写死在文件里。两份内容必然不同，
    却不是「各改各的」——是同一份逻辑的两个发布形态。认不出来，成批的打包副本
    会永远挂在「已分裂」名单上，把真正要处置的那几组淹掉。

    键只取最后两级：`engines/pkgA/scripts/x.py` 与 `work/pkgA/scripts/x.py`
    都是 `scripts/x`，成对；`engines/a/control.py` 与 `work/b/control.py` 是
    `a/control` 与 `b/control`，不成对——那两个本来就不是同一样东西。
    """
    p = rel.split('/')
    if len(p) < 2 or not p[-1].endswith('.py'):
        return None
    return '%s/%s' % (p[-2], p[-1][:-3])


def _load_ignore(target):
    """人已经定过性的「同名异物」。

    地图能算「名字撞了」，算不出「撞的这个是不是同一样东西」——`desk.py` 有两份
    （一份 2900 行的界面 / 一份 180 行的同名模块），机器只能说「同名不同内容」，
    只有人知道它们从来不该合并。这类判定记进 `state/map-ignore.json` 一次，
    以后自动归到「已定性」，不再混进待处置清单。

    宁可留白不可代断：不在白名单里的一律照旧报分裂，多看一眼不亏。
    """
    if not IGNORE_PATH.is_file():
        return {}
    try:
        doc = json.loads(IGNORE_PATH.read_text(encoding='utf-8'))
    except Exception:                                            # noqa: BLE001
        return {}
    per = (doc.get(target) or {}) if isinstance(doc, dict) else {}
    return per if isinstance(per, dict) else {}


def _code_lines(src):
    """非空、非注释、非模块 docstring 的行数——判「壳」要看这个，不看总行数。

    壳通常背着十几行「为什么改壳」的说明，真源反过来注释少、代码密。
    按总行数比，一个把原因写清楚的壳会被判成「真分裂」（实测 42/103=41% 卡在阈值上），
    写清理由反倒挨罚。按代码行比，注释怎么写都不影响判定。
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', SyntaxWarning)
            doc = ast.get_docstring(ast.parse(src), clean=False)
    except SyntaxError:
        doc = None
    n = sum(1 for ln in src.splitlines()
            if ln.strip() and not ln.strip().startswith('#'))
    if doc:
        n -= doc.count('\n') + 1
    return max(n, 1)


def _module_key(rel):
    """a/b/c.py → a.b.c；a/b/__init__.py → a.b"""
    s = rel[:-3] if rel.endswith('.py') else rel
    if s.endswith('/__init__'):
        s = s[:-9]
    return s.replace('/', '.')


def _imports(tree):
    """抽出 (模块名, [名字], 行号, 是否相对)。

    `from .x import y` 的 level 要留着：不带 level 去找 `x.y` 会命中一个
    完全不相关的同名模块，把边连错地方。
    """
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                out.append((a.name, [], node.lineno, 0))
        elif isinstance(node, ast.ImportFrom):
            out.append(((node.module or ''), [a.name for a in node.names],
                        node.lineno, node.level or 0))
    return out


def _literals(tree):
    """字符串字面量里的 .py 引用。

    只收形如 `xxx.py` / `a/b/xxx.py` 的，且必须是常量字符串。
    f-string 与拼接一律跳过——那是运行时才知道的路径，收进来等于编。
    """
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if len(node.value) > 300:
                continue
            for m in _PY_LITERAL.finditer(node.value):
                out.append((m.group(1), node.lineno))
    return out


# ---------------------------------------------------------------- 解析

def _build_index(entries):
    """模块键 → 相对路径；另建 basename → 路径列表。"""
    by_key, by_stem = {}, defaultdict(list)
    for _abs, rel in entries:
        by_key[_module_key(rel)] = rel
        stem = rel.rsplit('/', 1)[-1][:-3]
        if stem == '__init__':
            stem = rel.rsplit('/', 2)[-2] if '/' in rel else stem
        by_stem[stem].append(rel)
    return by_key, by_stem


def _resolve(mod, by_key, by_stem):
    """模块名 → (命中的相对路径列表, 解析强度)。

    解析强度三档，**用途不同**：
      exact / suffix  确定边。源码里写的就是这条路径，计入入度出度。
      stem            兜底边。靠 `sys.path.insert` 才能 import 的短名，
                      靠文件名猜。候选唯一时算确定；多候选时连边但标歧义、
                      **不计入入度**——9 个同名 `_roots.py` 挨个记一次，
                      会得到「61 个文件各引用 9 份」这种假影响面。
      none            解析不到，进 unresolved。不猜。
    """
    if not mod:
        return [], 'none'
    if mod in by_key:
        return [by_key[mod]], 'exact'
    # 只有带点的模块名才按包路径匹配。
    # `import _roots` 是单段短名，靠的是 sys.path.insert，不是包层级——
    # 拿 `._roots` 去比 `work.trading.tools._roots` 会命中全部 9 份同名文件，
    # 于是「51 个文件各引用 9 份」，把入度抬成 9 倍。单段名只准走文件名兜底。
    if '.' in mod:
        suf = '.' + mod
        hits = [v for k, v in by_key.items() if k.endswith(suf)]
        if hits:
            return sorted(set(hits)), 'suffix'
    hits = sorted(set(by_stem.get(mod.rsplit('.', 1)[-1], [])))
    if hits:
        return hits, 'stem'
    return [], 'none'


def build(root, target=None):
    """扫一遍，返回地图文档（不写盘）。"""
    root = Path(root)
    entries = _iter_py(root)
    by_key, by_stem = _build_index(entries)

    files = {}
    edges = []
    unresolved = []
    digests = defaultdict(list)

    for abs_p, rel in entries:
        try:
            raw = abs_p.read_bytes()
            src = raw.decode('utf-8', errors='replace')
        except OSError as e:
            files[rel] = {'error': '%s: %s' % (type(e).__name__, e), 'in': 0, 'out': 0}
            continue
        files[rel] = {
            'in': 0, 'out': 0, 'in_amb': 0, 'out_amb': 0,
            'lines': src.count('\n') + 1, 'bytes': len(raw),
            'code': _code_lines(src),
            'sha': hashlib.sha256(_norm_bytes(raw)).hexdigest()[:16],
            # 转发壳的硬标志：文件里真的写了「按路径加载另一个模块」的机制，
            # **并且**点了要加载的那个文件名。只认机制+文件名，不认「薄壳」「转发」
            # 这类字样——字一改判据就失效；只认机制也不够，有些文件用
            # globals().update() 做别的事，会被误当成壳。
            # `globals()[` 也算：elliott-weekly/_helpers/indicators.py 那种壳是
            # 逐个名字搬（`for _k,_v in vars(_mod).items(): globals()[_k]=_v`），
            # 只认 `globals().update(` 会把它一直报成「已分裂」。
            'fwd': ((('spec_from_file_location' in src) or ('globals().update(' in src)
                     or ('globals()[' in src))
                    and (rel.rsplit('/', 1)[-1] in src)),
        }
        digests[files[rel]['sha']].append(rel)
        try:
            # 被扫的仓里有些文件本来就有无效转义（`"\F"`），ast.parse 会往 stderr
            # 刷 SyntaxWarning。那是那些文件的问题，不该混进地图输出里当噪声。
            with warnings.catch_warnings():
                warnings.simplefilter('ignore', SyntaxWarning)
                tree = ast.parse(src, filename=rel)
        except SyntaxError as e:
            files[rel]['error'] = 'SyntaxError: %s (L%s)' % (e.msg, e.lineno)
            continue
        for mod, names, lineno, level in _imports(tree):
            if level:
                # 相对导入：拼上本文件所在包的前缀
                base = rel.rsplit('/', 1)[0] if '/' in rel else ''
                base = base.replace('/', '.')
                for _ in range(level - 1):
                    base = base.rsplit('.', 1)[0] if '.' in base else ''
                target_mod = (base + '.' + mod) if base and mod else (base or mod)
            else:
                target_mod = mod
            # `from a.b import c` 里 c 可能是子模块
            hit, kind = [], 'none'
            if names and target_mod:
                for n in names:
                    h2, k2 = _resolve('%s.%s' % (target_mod, n), by_key, by_stem)
                    if h2 and k2 != 'stem':
                        hit += h2
                        kind = kind if kind != 'none' else k2
            if not hit:
                hit, kind = _resolve(target_mod, by_key, by_stem)
            if not hit:
                top = (target_mod or '').split('.')[0]
                if target_mod and top not in _STDLIB:
                    unresolved.append({'from': rel, 'line': lineno,
                                       'name': target_mod,
                                       'why': tr('找不到同名模块', 'no module with that name')})
                continue
            if kind == 'none':
                continue
            # 命中多份就是歧义，不管走的是包路径还是文件名：
            # `modules.base_module` 在 engines/ 和 work/ 各有一份，源码里那行
            # `from modules.base_module import BaseModule` 落到哪份，由 sys.path 顺序决定，
            # 不由代码决定——这种边不能当确定引用计数。
            amb = len(hit) > 1
            for dst in hit:
                if dst == rel:
                    continue
                edges.append({'src': rel, 'dst': dst, 'kind': 'import',
                              'line': lineno, 'ambiguous': amb,
                              'weak': kind == 'stem'})

        for lit, lineno in _literals(tree):
            basename = lit.replace('\\', '/').rsplit('/', 1)[-1]
            hits = [x for x in by_stem.get(basename[:-3], []) if x != rel]
            if len(hits) == 1:
                edges.append({'src': rel, 'dst': hits[0], 'kind': 'literal',
                              'line': lineno, 'ambiguous': False, 'weak': False})
            elif 1 < len(hits) <= _MAX_STEM_CANDIDATES:
                # 多处同名：不猜是哪一份，全记并标歧义（不计入入度）
                for dst in hits:
                    edges.append({'src': rel, 'dst': dst, 'kind': 'literal',
                                  'line': lineno, 'ambiguous': True, 'weak': True})

    # 去重（同一对 SR/目标可能被 import 多次）
    uniq, seen = [], set()
    for e in edges:
        k = (e['src'], e['dst'], e['kind'])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(e)
    for e in uniq:
        # 歧义边不进硬入度：一条 `import _roots` 在 9 个同名文件上都可能落地，
        # 给它记 9 次入度，读出来的「影响面」就是编的。
        if e.get('ambiguous'):
            files[e['src']]['out_amb'] = files[e['src']].get('out_amb', 0) + 1
            files[e['dst']]['in_amb'] = files[e['dst']].get('in_amb', 0) + 1
        else:
            files[e['src']]['out'] = files[e['src']].get('out', 0) + 1
            files[e['dst']]['in'] = files[e['dst']].get('in', 0) + 1

    copies = [{'sha': s, 'members': sorted(m)} for s, m in digests.items() if len(m) > 1]
    copies.sort(key=lambda x: -len(x['members']))

    # 同 stem 多份：这不是结论，是线索——同一模块散成几份就是这么暴露的
    stems = {s: sorted(v) for s, v in by_stem.items() if len(v) > 1}

    # **隔离副本对**：`engines/` 下那份 vs 非 engines 的同名同父目录那份。
    # 这类差异是打包时把路径解析内联进去造成的，结构性的，不是漂移。
    # 摘出去单独报，别混进「已分裂」——把正常的发布形态报成事故，
    # 真正的事故就没人看了。
    mirror_pairs, mirror_members = [], set()
    by_mkey = defaultdict(list)
    for _abs, rel in entries:
        k = _mirror_key(rel)
        if k:
            by_mkey[k].append(rel)
    for k, mem in sorted(by_mkey.items()):
        if len(mem) < 2:
            continue
        eng = [m for m in mem if _in_mirror(m)]
        oth = [m for m in mem if not _in_mirror(m)]
        if not eng or not oth:
            continue
        for a in sorted(eng):
            for b in sorted(oth):
                if a in mirror_members or b in mirror_members:
                    continue
                la = (files.get(a) or {}).get('lines', 0) or 0
                lb = (files.get(b) or {}).get('lines', 0) or 0
                mirror_pairs.append({
                    'key': k, 'engine': a, 'work': b,
                    'same': (files.get(a) or {}).get('sha') == (files.get(b) or {}).get('sha'),
                    'd_lines': la - lb,
                })
                mirror_members.add(a)
                mirror_members.add(b)

    # **同名但内容已分裂** —— 最危险的一类副本。
    # 逐字节同源的副本（copies）至少还能靠哈希查出来；分裂的那些人以为是同一份，
    # 改一份、另几份不动，谁也发现不了。实测见过一个模块 9 份 3 种内容：
    # 根目录那份缺后加的环境校验，大部分缺后加的分支，工具目录那份连早先的
    # 校验都没跟上——没有一份是全的。
    #
    # 但「多份 + 内容不同」不全都是问题：把副本改造成**转发壳**之后，组内仍然是
    # 2 种内容（真源 + 壳），可那次分裂已经治好了。所以这里再分一层。
    # 判定「壳」要**两条件同时成立**：体积不到最大那份的 45%，且文件里真的写了
    # 转发机制（spec_from_file_location / globals().update / globals()[…]）。
    # 只看体积会误判——真正各写各的那几份，主文件往往比另两份都大得多，
    # 按体积就被当成「真源+壳」，可它们是分裂，不是转发。
    # 阈值 35% → 45%：壳通常背着十几行「为什么改壳」的注释，42 行壳对 103 行真源
    # 就是 40.8%，按 35% 会被判成真分裂，白报一轮。
    # 宁可漏报壳（继续报成分裂，人多看两眼），不可误报壳（把真分裂藏起来）。
    diverged = []
    ignore = _load_ignore(target)
    for stem, members_all in by_stem.items():
        # 镜像对已经单独报过；剩下的成员才是「要不要处理」的对象。
        # `__init__.py` 一律不算：by_stem 为了解析 `import a.b` 把它记在父目录名下，
        # 于是 `symptoms/__init__.py` 与 `lib/symptoms.py` 撞 stem——那不是同名分裂，
        # 是包标记和模块撞名，报出来只会浪费人一轮核对。
        members = [m for m in members_all
                   if m not in mirror_members and m.rsplit('/', 1)[-1] != '__init__.py']
        if len(members) < 2:
            continue
        by_sha = defaultdict(list)
        for m in members:
            by_sha[(files.get(m) or {}).get('sha') or '?'].append(m)
        if len(by_sha) < 2:
            continue
        if stem in ignore:
            ent = ignore[stem] if isinstance(ignore[stem], dict) else {}
            k = ent.get('kind') or 'namesake'
            if k not in ('namesake', 'twin'):
                k = 'namesake'
            diverged.append({
                'stem': stem, 'n_files': len(members), 'kind': k,
                'src': '', 'stubs': [], 'why': ent.get('why') or '',
                'variants': [{'sha': s, 'n': len(v), 'members': sorted(v)}
                             for s, v in by_sha.items()],
            })
            continue
        big = max(members, key=lambda m: (files.get(m) or {}).get('code', 0) or 0)
        big_code = (files.get(big) or {}).get('code', 0) or 1
        big_sha = (files.get(big) or {}).get('sha')
        stubs = []
        for sha, mem in by_sha.items():
            if sha == big_sha or not mem:
                continue
            if all(((files.get(x) or {}).get('code', 0) or 0) < big_code * 0.5
                   and (files.get(x) or {}).get('fwd') for x in mem):
                stubs.extend(mem)
        kind = 'source+stub' if len(stubs) == len(members) - len(by_sha.get(big_sha, [])) else 'true'
        diverged.append({
            'stem': stem,
            'n_files': len(members),
            'kind': kind,
            'src': big,
            'stubs': sorted(stubs),
            'variants': [{'sha': s, 'n': len(v), 'members': sorted(v)}
                         for s, v in by_sha.items()],
        })
    _order = {'true': 0, 'source+stub': 1, 'namesake': 2, 'twin': 3}
    diverged.sort(key=lambda d: (_order.get(d['kind'], 9), -len(d['variants']), -d['n_files']))

    return {
        'schema': SCHEMA,
        'at': C.now_iso(),
        'root': root.as_posix(),
        'target': target,
        'n_files': len(files),
        'n_edges': len(uniq),
        'files': files,
        'edges': uniq,
        'unresolved': unresolved,
        'copies': copies,
        'same_stem': stems,
        'mirrors': mirror_pairs,
        'diverged': diverged,
    }


# ---------------------------------------------------------------- 存取

def save(doc, path=None):
    """落盘。按工程分开存：`map-<target>.json`。

    分开存不是洁癖：地图只覆盖一个根，而治理器管着好几个工程。合成一份的话，
    `map build --target A` 会把 B 那张图覆盖掉，接着 `brief` 对着 B 的文件回
    「地图里没有」——一次正常的建图把另一边的证据抹了。
    `map.json` 保留为「最近一次建的那张」的别名，老调用方不用改。
    """
    if path is None:
        t = (doc.get('target') or '').strip()
        path = (C.STATE_DIR / ('map-%s.json' % t)) if t else MAP_PATH
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding='utf-8')
    if path.name != MAP_PATH.name:
        MAP_PATH.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding='utf-8')
    return path


def load(path=None):
    """读地图。没有就返回 None——地图没建不是错误，`brief` 少一段而已。"""
    path = Path(path or MAP_PATH)
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
    except Exception:                                            # noqa: BLE001
        return None
    if doc.get('schema') != SCHEMA:
        return None
    return doc


def load_all(state_dir=None):
    """所有已建的地图（每个工程一张）。"""
    d = Path(state_dir or C.STATE_DIR)
    out, seen = [], set()
    for p in sorted(d.glob('map*.json')):
        doc = load(p)
        if not doc:
            continue
        key = (doc.get('root'), doc.get('at'))
        if key in seen:
            continue
        seen.add(key)
        out.append(doc)
    return out


def doc_for(path, docs):
    """这份文档该用哪张图：根是这条路径前缀的那张。"""
    s = str(path).replace('\\', '/')
    best = None
    for doc in docs or []:
        root = (doc.get('root') or '').replace('\\', '/').rstrip('/')
        if root and s.startswith(root + '/'):
            if best is None or len(root) > len((best.get('root') or '')):
                best = doc
    return best


# ---------------------------------------------------------------- 查询

def _rel_of(doc, path):
    """把任意写法收敛成地图里的相对路径。对不上返回 None。"""
    s = str(path).strip().replace('\\', '/')
    root = (doc.get('root') or '').replace('\\', '/').rstrip('/')
    if root and s.startswith(root + '/'):
        s = s[len(root) + 1:]
    s = re.sub(r'^\./', '', s)
    if s in doc.get('files') or {}:
        return s
    # 允许只给文件名或路径尾段
    cands = [k for k in (doc.get('files') or {}) if k == s or k.endswith('/' + s)]
    return cands[0] if len(cands) == 1 else None


def query(doc, path, limit=60):
    """一个文件的影响面：谁引用我、我引用谁、有没有同源副本。"""
    if not doc:
        return {'ok': False,
                'why': tr('还没有地图（先跑 gov.py map build）',
                          'no map yet (run gov.py map build)')}
    rel = _rel_of(doc, path)
    if rel is None:
        return {'ok': False,
                'why': tr('地图里没有这个文件', 'this file is not in the map'),
                'path': str(path),
                'hint': tr('文件可能是新加的、或在被排除的目录里（产物/日期台账/junction）',
                           'the file may be new, or inside an excluded directory '
                           '(build output / dated ledger / junction)')}
    meta = doc['files'][rel]
    imported_by = [e for e in doc['edges'] if e['dst'] == rel]
    imports = [e for e in doc['edges'] if e['src'] == rel]
    twins = [c for c in doc['copies'] if rel in c['members']]
    stem = rel.rsplit('/', 1)[-1][:-3]
    same_stem = doc['same_stem'].get(stem, [])
    # 已定性过的同名组，顺手把结论带出来：不然每次 brief 都提示「另有 N 份同名」，
    # 人得重复查一遍才知道那 N 份是早就看过的异物。
    stem_note = None
    ign = _load_ignore(doc.get('target') or '')
    if stem in ign and stem not in ('__init__',):
        ent = ign[stem] if isinstance(ign[stem], dict) else {}
        stem_note = {'kind': ent.get('kind') or 'namesake',
                     'why': ent.get('why') or ''}
    return {
        'ok': True, 'path': rel, 'meta': meta,
        'imported_by': imported_by[:limit], 'n_imported_by': len(imported_by),
        # 边数 ≠ 文件数：一条 `import foo` 落在 3 个同名候选上会产出 3 条边，
        # 但引用它的是同一个文件。说「28 个文件引用」，人就以为有 28 处在用它。
        'n_src_files': len({e['src'] for e in imported_by}),
        'imports': imports[:limit], 'n_imports': len(imports),
        'n_dst_files': len({e['dst'] for e in imports}),
        'twins': twins, 'same_stem': same_stem, 'stem_note': stem_note,
        'unresolved': [u for u in doc['unresolved'] if u['from'] == rel][:10],
    }


def hubs(doc, top=15):
    """入度最高的一批：改它们风险最大。"""
    fs = (doc or {}).get('files') or {}
    rows = [{'path': k, 'in': v.get('in', 0), 'out': v.get('out', 0),
             'in_amb': v.get('in_amb', 0), 'lines': v.get('lines', 0)}
            for k, v in fs.items()]
    rows.sort(key=lambda r: (-r['in'], -r['in_amb'], -r['out']))
    return rows[:top]


def orphans(doc):
    """入度 0 且有内容的文件：可能是入口，也可能是死件。"""
    fs = (doc or {}).get('files') or {}
    return sorted(k for k, v in fs.items() if v.get('in', 0) == 0)


def cycles(doc, limit=20):
    """循环导入（Tarjan 简化版：只找强连通分量里 >1 的）。"""
    adj = defaultdict(set)
    for e in (doc or {}).get('edges') or []:
        adj[e['src']].add(e['dst'])
    index, low, stack, on, out = {}, {}, [], set(), []
    counter = [0]

    def strong(v):
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in adj[v]:
            if w not in index:
                strong(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                out.append(sorted(comp))

    for v in list(adj):
        if v not in index:
            strong(v)
    out.sort(key=len, reverse=True)
    return out[:limit]


def stale_files(doc, limit=5):
    """图建好之后，根内还有 `.py` 被改过或新建？→ (个数, 样例)。

    过期的影响面比没有影响面更坏：数字看着精确，实际是建图那一刻的旧账，而从
    输出上完全看不出来。**只报不拦**——图旧了照样能读，只是读到的不是现在。

    跳过 `SKIP_DIRS`：`__pycache__`、`runs*`、`tmp` 里也会冒出 .py，不跳的话
    每次跑完测试都喊一次过期，喊久了就没人看了。
    """
    at = doc.get('at') or ''
    root = (doc.get('root') or '').replace('\\', '/')
    if not at or not root:
        return 0, []
    try:
        # +1 秒：at 是扫完之后才写的，同秒内落盘的改动算不算新，宁可算新。
        cut = datetime.fromisoformat(at).timestamp() + 1.0
    except ValueError:
        return 0, []
    base = Path(root)
    if not base.is_dir():
        return 0, []
    n, sample = 0, []
    for p in base.rglob('*.py'):
        if any(x in SKIP_DIRS for x in p.parts):
            continue
        try:
            mt = p.stat().st_mtime
        except OSError:
            continue
        if mt > cut:
            n += 1
            if len(sample) < limit:
                sample.append(p.relative_to(base).as_posix())
    return n, sample


def tree_lines(doc, top=3):
    """结构图：这个程序分成哪几块、谁压在谁身上。`map show --tree` 用它。

    和 `show` 的分工：`show` 回答「哪几个文件是地基、改它们连累谁」，
    这里回答「整台机器由哪几块搭起来」。162 个文件画不进终端，所以按目录聚块，
    只看确定的依赖边——靠文件名猜中的边画进来会把层级弄反。

    分层方向：**被依赖的在下**，一层一行往上排。同一层的块不分先后——
    那是环，硬拆只会拆出一条假竖线。
    """
    from lib import mapview as MV
    gs = MV.groups(doc)
    if not gs:
        return [tr('地图里没有文件。先跑：gov.py map build',
                   'No files in the map. Run: gov.py map build')]
    keys = [g['key'] for g in gs]
    edges, amb = MV.edges_between(doc, gs)
    lvl, _ = MV.layers(keys, edges)
    st = MV.stats(doc)
    L = [tr('结构图 · %s', 'Structure · %s')
         % (doc.get('at', '')[:16].replace('T', ' ')),
         tr('%d 个文件 / %d 块 / %d 条确定依赖（另 %d 条只靠文件名猜的，不计）',
            '%d file(s) / %d block(s) / %d definite dependencies '
            '(%d guessed from names, not counted)')
         % (st['n_files'], st['n_groups'], st['n_dep'], st['n_amb']), '']

    up = {}   # key → 它依赖谁（出去）
    down = {}  # key → 谁依赖它（进来）
    lab = {g['key']: g['label'] for g in gs}
    for (a, b), n in edges.items():
        if a == b:
            continue
        up.setdefault(a, []).append((b, n))
        down.setdefault(b, []).append((a, n))

    for lv in range(max(lvl.values()) + 1 if lvl else 0, -1, -1):
        here = [g for g in gs if lvl.get(g['key'], 0) == lv]
        if not here:
            continue
        L.append(tr('── 第 %d 层 ──', '-- layer %d --') % lv)
        for g in sorted(here, key=lambda x: x['key']):
            L.append(tr('  %-22s %3d 个文件 %6d 行  代表：%s',
                        '  %-22s %3d file(s) %6d lines  top: %s')
                     % (g['label'], g['n'], g['code'],
                        tr('、', ', ').join(g['top'][:top])))
            out_e = sorted(up.get(g['key'], []), key=lambda x: -x[1])[:4]
            in_e = sorted(down.get(g['key'], []), key=lambda x: -x[1])[:4]
            if out_e:
                L.append(tr('      依赖 → %s', '      depends on → %s')
                         % ', '.join('%s(%d)' % (lab.get(k, k), n) for k, n in out_e))
            if in_e:
                L.append(tr('      被用 ← %s', '      used by ← %s')
                         % ', '.join('%s(%d)' % (lab.get(k, k), n) for k, n in in_e))
    if amb:
        L += ['', tr('另有 %d 条边只靠文件名猜中，没进这张图——猜出来的层级不可信。',
                     '%d edge(s) were guessed from filenames and left out — '
                     'a guessed hierarchy is a false one.') % st['n_amb']]
    return L


def summary_lines(doc, top=12):
    """人读概览，给 `map show` 和面板用。"""
    if not doc:
        return [tr('还没有地图。先跑 `py gov.py map build`。',
                   'No map yet. Run `python gov.py map build` first.')]
    L = [tr('系统地图 · %s', 'System map · %s') % (doc.get('at', '')[:16].replace('T', ' ')),
         tr('根：`%s`', 'Root: `%s`') % doc.get('root'),
         tr('扫描 %d 个 py、%d 条引用边（去重后）。',
            'Scanned %d .py files, %d reference edges (deduplicated).')
         % (doc.get('n_files', 0), doc.get('n_edges', 0)), '']

    cx = cycles(doc, limit=5)
    L.append(tr('**循环引用**：%s', '**Import cycles**: %s')
             % (tr('无', 'none') if not cx else tr('%d 组', '%d groups') % len(cx)))
    for c in cx[:3]:
        L.append('  - ' + ' ⇄ '.join(c[:4]) + (' …' if len(c) > 4 else ''))
    L.append('')

    L.append(tr('**枢纽（被引用最多，改它们波及面最大）**',
                '**Hubs (most referenced — changing them ripples furthest)**'))
    for r in hubs(doc, top=top):
        extra = tr('　另 %d 条歧义引用', '  plus %d ambiguous') % r['in_amb'] if r['in_amb'] else ''
        L.append(tr('  %3d 入 / %3d 出  %s%s', '  %3d in / %3d out  %s%s')
                 % (r['in'], r['out'], r['path'], extra))
    L.append('')

    dirs = _mirror_dirs()
    side = tr('、'.join(d.rstrip('/') for d in dirs) + ' ↔ 源树',
              ' ↔ '.join(d.rstrip('/') for d in dirs) + ' vs source tree')
    if doc.get('copies'):
        # 分成两堆：树内同源（改一份必须改全组，容易漏）和打包副本
        # （本来就该有两份，改的是发布形态）。混在一起列，真该盯的那几组会被埋在下面。
        tree_c = [c for c in doc['copies']
                  if not any(_in_mirror(m) for m in c['members'])]
        pack_c = [c for c in doc['copies']
                  if any(_in_mirror(m) for m in c['members'])]
        if tree_c:
            L.append(tr('**树内同源副本**（同一棵树里两份以上，改一份就得改全组）',
                        '**Byte-identical copies in one tree** '
                        '(touch one, touch the whole group)'))
            for c in tree_c[:top]:
                L.append('  - ' + ' ＝ '.join(c['members']))
            L.append('')
        if pack_c:
            L.append(tr('**打包副本**（%s，内容相同，%d 组；改发布形态时同步）',
                        '**Packaging copies** (%s, identical, %d groups; '
                        'sync when the release shape changes)')
                     % (side, len(pack_c)))
            L.append('')

    if doc.get('mirrors'):
        # 只报内容有差的那几对：内容相同的本来就在「逐字节同源」里，再列一遍是噪声。
        # 有差的那几对要报，是为了让人知道「两侧不是同一份文件」，免得照着一侧的行号去找。
        diff = [m for m in doc['mirrors'] if not m.get('same')]
        if diff:
            L.append(tr('**打包隔离副本**（%s，内容有差 %d 对；差异是路径解析内联，不是漂移）',
                        '**Isolated packaging copies** (%s, %d pairs differ; the '
                        'difference is inlined path resolution, not drift)')
                     % (side, len(diff)))
            L.append('')

    if doc.get('diverged'):
        real = [d for d in doc['diverged'] if d.get('kind') == 'true']
        stubbed = [d for d in doc['diverged'] if d.get('kind') == 'source+stub']
        namesake = [d for d in doc['diverged'] if d.get('kind') == 'namesake']
        twins = [d for d in doc['diverged'] if d.get('kind') == 'twin']
        if real:
            L.append(tr('**同名但内容已分裂**（人以为是同一份，其实已经各改各的）',
                        '**Same name, content diverged** (believed identical, '
                        'actually edited apart)'))
            for d in real[:top]:
                L.append(tr('  - `%s.py`　%d 份 / %d 种内容',
                            '  - `%s.py`  %d files / %d variants')
                         % (d['stem'], d['n_files'], len(d['variants'])))
                for v in d['variants']:
                    who = tr('、', ', ').join(x.rsplit('/', 1)[0] or tr('根', 'root')
                                            for x in v['members'][:3])
                    L.append('      sha %s… ×%d　%s' % (v['sha'][:8], v['n'], who))
            L.append('')
        if stubbed:
            L.append(tr('**真源 + 转发壳**（已收口，改真源即全组生效）',
                        '**Source + forwarding shell** (resolved; edit the source, '
                        'the whole group follows)'))
            for d in stubbed[:top]:
                L.append(tr('  - `%s.py`：真源 `%s`，%d 个壳',
                            '  - `%s.py`: source `%s`, %d shell(s)')
                         % (d['stem'], d['src'], len(d['stubs'])))
            L.append('')
        if namesake:
            L.append(tr('**同名异物**（已定性：名字撞了，从来不是同一样东西，不合并）',
                        '**Same name, different things** (decided: the names collide, '
                        'they were never one thing — do not merge)'))
            for d in namesake:          # 不按 top 截：这类是定性记录，每条都要看得见
                L.append(tr('  - `%s.py`　%d 份%s', '  - `%s.py`  %d files%s')
                         % (d['stem'], d['n_files'],
                            (tr('　', '  ') + d['why']) if d.get('why') else ''))
            L.append('')
        if twins:
            L.append(tr('**双处维护**（同一份逻辑两处各存一份，两侧都在禁改区，改动必须两处同步）',
                        '**Maintained in two places** (one logic, two copies, both '
                        'behind red lines — edits must land in both)'))
            for d in twins:
                L.append(tr('  - `%s.py`　%d 份%s', '  - `%s.py`  %d files%s')
                         % (d['stem'], d['n_files'],
                            (tr('　', '  ') + d['why']) if d.get('why') else ''))
            L.append('')

    amb = [e for e in doc.get('edges') or [] if e.get('ambiguous')]
    if amb:
        # 按**模块名**聚合，不按文件聚合：一条 `import foo` 落在 9 个候选上会产出
        # 9 条边，逐条列出来像有 459 个问题，其实只有 1 个——这个名字对应 9 份文件。
        per_stem = Counter(e['dst'].rsplit('/', 1)[-1][:-3] for e in amb)
        L.append(tr('**歧义引用**（同名模块多份，import 落到哪份由 sys.path 顺序定，不由代码定）：'
                    '%d 条 / 涉及 %d 个模块名',
                    '**Ambiguous imports** (several files share the module name; '
                    'which one wins depends on sys.path order, not on the code): '
                    '%d edges / %d module names')
                 % (len(amb), len(per_stem)))
        for stem, n in per_stem.most_common(6):
            cands = (doc.get('same_stem') or {}).get(stem) or []
            L.append(tr('  %4d 条 → `%s`（%d 份候选）', '  %4d edges → `%s` (%d candidates)')
                     % (n, stem, len(cands)))
        L.append('')

    un = doc.get('unresolved') or []
    if un:
        c = Counter(u['name'] for u in un)
        L.append(tr('**解析不到**（动态 sys.path 或第三方包）：%d 条，TOP：%s',
                    '**Unresolved** (dynamic sys.path or third-party): %d edges, top: %s')
                 % (len(un), tr('、', ', ').join('%s×%d' % (k, v)
                                             for k, v in c.most_common(6))))
    return L


# ---------------------------------------------------------------- 命令行

def _map_root(args):
    """决定这次扫哪个根。

    -p/--path 给了就直接扫它（没有 config 的仓库也能用）。
    否则从 config.targets 里挑「没有被别的根包含」的那个：父工程包含子工程时，
    两个都扫会把同一批文件算两遍，入度直接翻倍。
    """
    if getattr(args, 'path', None):
        return (getattr(args, 'target', None) or ''), Path(args.path).resolve().as_posix()
    cfg = C.load_json(C.CONFIG_PATH, {}) or {}
    targets = {k: (v or {}).get('root') for k, v in (cfg.get('targets') or {}).items()}
    targets = {k: v.replace('\\', '/').rstrip('/') for k, v in targets.items() if v}
    if not targets:
        raise SystemExit(tr(
            'config.json 里没有登记任何工程根（targets），也没给 -p。\n'
            '  两种都行：gov.py map build -p <目录>　或　先登记 targets',
            'no project root in config.json (targets), and no -p given.\n'
            '  either: gov.py map build -p <dir>   or register targets first'))
    if getattr(args, 'target', None):
        if args.target not in targets:
            raise SystemExit(tr('没有登记这个工程：%s（可选：%s）',
                                'no such project: %s (available: %s)')
                             % (args.target, tr('、', ', ').join(targets)))
        return args.target, targets[args.target]
    tops = [k for k, r in targets.items()
            if not any(o != r and r.startswith(o + '/') for o in targets.values())]
    if not tops:
        raise SystemExit(tr('config.targets 里没有可扫的根', 'no scannable root in config.targets'))
    if len(tops) > 1:
        print(tr('多个根并列，这次扫 %s（要换用 --target：%s）',
                 'several roots; scanning %s (use --target for: %s)')
              % (sorted(tops)[0], tr('、', ', ').join(sorted(tops))), file=sys.stderr)
    k = sorted(tops)[0]
    return k, targets[k]


def run(args):
    """系统地图：把「谁引用谁」变成可查的事实。

    红线回答「准不准改」，地图回答「改了会连累谁」。前者是名单，人维护必然漏；
    后者是关系，扫一遍就是全部。build 落盘，其余子命令都读那份落盘结果——
    免得每问一句都扫一遍全仓。
    """
    if args.what == 'build':
        key, root = _map_root(args)
        print(tr('扫描 %s …', 'scanning %s …') % root)
        doc = build(root, target=key or None)
        out = save(doc)
        n_amb = len([e for e in doc['edges'] if e['ambiguous']])
        print(tr('地图：%s', 'map: %s') % out.as_posix())
        print(tr('文件 %d 个，引用边 %d 条（确定 %d / 歧义 %d），解析不到 %d 条',
                 '%d files, %d edges (confident %d / ambiguous %d), %d unresolved')
              % (doc['n_files'], doc['n_edges'], doc['n_edges'] - n_amb, n_amb,
                 len(doc['unresolved'])))
        print(tr('逐字节同源副本 %d 组，打包隔离副本 %d 对（内容有差 %d），'
                 '待处置分裂 %d 组、同名异物 %d 组、双处维护 %d 组、已收口 %d 组',
                 '%d byte-identical copy groups, %d isolated packaging pairs '
                 '(%d differ), %d diverged groups to handle, %d namesake groups, '
                 '%d twin groups, %d resolved')
              % (len(doc['copies']), len(doc.get('mirrors') or []),
                 len([m for m in (doc.get('mirrors') or []) if not m.get('same')]),
                 len([d for d in doc['diverged'] if d.get('kind') == 'true']),
                 len([d for d in doc['diverged'] if d.get('kind') == 'namesake']),
                 len([d for d in doc['diverged'] if d.get('kind') == 'twin']),
                 len([d for d in doc['diverged'] if d.get('kind') == 'source+stub'])))
        return 0

    if getattr(args, 'target', None):
        doc = load(C.STATE_DIR / ('map-%s.json' % args.target))
        if doc is None:
            print(tr('没有 %s 的地图。先跑：gov.py map build --target %s',
                     'no map for %s. run: gov.py map build --target %s')
                  % (args.target, args.target), file=sys.stderr)
            return 2
    else:
        doc = load()
    if doc is None:
        print(tr('还没有地图。先跑：gov.py map build',
                 'no map yet. run: gov.py map build'), file=sys.stderr)
        return 2

    if args.what == 'show':
        if getattr(args, 'tree', False):
            print('\n'.join(tree_lines(doc)))
        else:
            print('\n'.join(summary_lines(doc, top=args.top)))
        return 0

    if args.what == 'copies':
        print(tr('工程 %s　根 %s　建于 %s', 'project %s  root %s  built %s')
              % (doc.get('target') or '?', doc.get('root') or '?',
                 (doc.get('at') or '')[:16].replace('T', ' ')))
        print()
        real = [d for d in (doc.get('diverged') or []) if d.get('kind') == 'true']
        stubbed = [d for d in (doc.get('diverged') or []) if d.get('kind') == 'source+stub']
        namesake = [d for d in (doc.get('diverged') or []) if d.get('kind') == 'namesake']
        twins = [d for d in (doc.get('diverged') or []) if d.get('kind') == 'twin']
        dirs = _mirror_dirs()
        mirror_side = tr('、'.join(d.rstrip('/') for d in dirs) + ' ↔ 源树',
                         ' ↔ '.join(d.rstrip('/') for d in dirs) + ' vs source tree')

        if real:
            print(tr('══ 待处置：同名但内容已分裂（人以为是同一份，其实各改各的）══',
                     '== to handle: same name, content diverged (believed one, actually apart) =='))
            for d in real:
                print(tr('【%s.py　%d 份 / %d 种内容】', '[%s.py  %d files / %d variants]')
                      % (d['stem'], d['n_files'], len(d['variants'])))
                for v in d['variants']:
                    print('   %s…' % v['sha'][:10])
                    for m in v['members']:
                        print('       ', m)
                print()
        else:
            print(tr('══ 待处置：无 ══', '== to handle: none =='))
            print()

        if doc.get('copies'):
            tree_c = [c for c in doc['copies']
                      if not any(_in_mirror(m) for m in c['members'])]
            pack_c = [c for c in doc['copies']
                      if any(_in_mirror(m) for m in c['members'])]
            if tree_c:
                print(tr('══ 树内同源（同一棵树里两份以上，改一份就得改全组）══',
                         '== byte-identical inside one tree (touch one, touch the group) =='))
                for c in tree_c:
                    print(tr('【%d 份相同】　%s', '[%d identical]  %s')
                          % (len(c['members']), ' ＝ '.join(c['members'])))
                print()
            if pack_c:
                print(tr('══ 打包副本（%s，内容相同，%d 组）══',
                         '== packaging copies (%s, identical, %d groups) ==')
                      % (mirror_side, len(pack_c)))
                for c in pack_c:
                    print('  %s' % ' ＝ '.join(c['members']))
                print()

        if stubbed:
            print(tr('══ 已收口：真源 + 转发壳（改真源即全组生效）══',
                     '== resolved: source + forwarding shell (edit the source) =='))
            for d in stubbed:
                print(tr('【%s.py】真源 %s；壳 %d 个', '[%s.py] source %s; %d shell(s)')
                      % (d['stem'], d['src'], len(d['stubs'])))
                for m in d['stubs']:
                    print(tr('       壳 ', '       shell '), m)
            print()

        if doc.get('mirrors'):
            diff = [p for p in doc['mirrors'] if not p.get('same')]
            if diff:
                print(tr('══ 正常：打包隔离副本（%s，内容有差；差在路径解析内联）══',
                         '== normal: isolated packaging copies (%s, they differ; '
                         'the difference is inlined path resolution) ==')
                      % mirror_side)
                for p in diff:
                    print('  %-30s %s' % (p['key'], p['engine']))
                    print(tr('  %-30s %s   （%+d 行）', '  %-30s %s   (%+d lines)')
                          % ('', p['work'], p.get('d_lines', 0)))
                print()

        if namesake:
            print(tr('══ 已定性：同名异物（名字撞了，从来不是同一样东西，不合并）══',
                     '== decided: same name, different things (do not merge) =='))
            for d in namesake:
                print(tr('【%s.py　%d 份】%s', '[%s.py  %d files] %s')
                      % (d['stem'], d['n_files'], d.get('why') or ''))
                for v in d['variants']:
                    for m in v['members']:
                        print('       ', m)
            print()

        if twins:
            print(tr('══ 双处维护：同一份逻辑两处各存一份，两侧都在禁改区，改动必须两处同步 ══',
                     '== maintained in two places: one logic, two copies, both behind '
                     'red lines — edits must land in both =='))
            for d in twins:
                print(tr('【%s.py　%d 份】%s', '[%s.py  %d files] %s')
                      % (d['stem'], d['n_files'], d.get('why') or ''))
                for v in d['variants']:
                    for m in v['members']:
                        print('       ', m)
            print()
        return 0

    if args.what == 'query':
        if not args.path:
            print(tr('给一个文件：gov.py map query <路径>',
                     'give a file: gov.py map query <path>'), file=sys.stderr)
            return 2
        q = query(doc, args.path[0])
        if not q.get('ok'):
            print(q.get('why'), file=sys.stderr)
            if q.get('hint'):
                print(q['hint'], file=sys.stderr)
            return 2
        m = q['meta']
        print(tr('文件　%s', 'file   %s') % q['path'])
        # 图旧了先说：下面的入度、同源、同名都是建图那一刻的账。
        n_stale, eg = stale_files(doc)
        if n_stale:
            print(tr('过期　建图之后根内又有 %d 个 .py 改过或新增（%s%s）',
                     'stale  %d .py files changed or appeared since the build (%s%s)')
                  % (n_stale, tr('、', ', ').join(eg),
                     '…' if n_stale > len(eg) else ''))
            print(tr('　　　下面的数字按建图那一刻算，之后的改动不在里面 → py gov.py map build%s',
                     '       numbers below are as of the build; later edits are not in '
                     'them → python gov.py map build%s')
                  % (' --target ' + doc['target'] if doc.get('target') else ''))
        print(tr('规模　%s 行 / %.1f KB', 'size   %s lines / %.1f KB')
              % (m.get('lines'), (m.get('bytes') or 0) / 1024))
        if m.get('error'):
            print(tr('解析　%s', 'parse  %s') % m['error'])
        if m.get('in_amb'):
            print(tr('引用　%d 个文件引用它（引用边 %d 条 ｜ 其中歧义 %d 条）',
                     'refs   %d files import it (edge count %d | %d ambiguous)')
                  % (q.get('n_src_files', q['n_imported_by']),
                     m.get('in', 0) + m.get('in_amb', 0), m.get('in_amb', 0)))
        else:
            print(tr('引用　%d 个文件引用它', 'refs   %d files import it')
                  % q.get('n_src_files', q['n_imported_by']))
        print(tr('　　　它引用 %d 个文件（%d 条边）',
                 '       it imports %d files (%d edges)')
              % (q.get('n_dst_files', q['n_imports']), q['n_imports']))

        # 顺手带红线：地图说影响面，红线说准不准改，两件事一起看才有用。
        # 必须拼回绝对路径——locate 会 resolve，相对路径会落到治理器自己的目录下。
        try:
            from lib import brief as B
            abs_path = '%s/%s' % ((doc.get('root') or '').rstrip('/'), q['path'])
            hits = B.locate(abs_path)
        except Exception:                                        # noqa: BLE001
            hits = []
        if hits:
            for h in hits:
                print(tr('红线　【%s】%s　%s', 'redline [%s] %s  %s')
                      % (h.get('level'), h.get('label'), h.get('group_label')))
        else:
            print(tr('红线　不在红线内', 'redline  not covered'))

        if q['twins']:
            for t in q['twins']:
                print(tr('同源　逐字节相同：%s', 'copies   byte-identical: %s')
                      % ' ＝ '.join(t['members']))
        else:
            print(tr('同源　无逐字节相同的副本', 'copies   none byte-identical'))
        if q['same_stem']:
            same = [x for x in q['same_stem'] if x != q['path']]
            if same:
                note = q.get('stem_note') or {}
                print(tr('同名　另有 %d 份同名文件：', 'stem     %d other files share the name:')
                      % len(same))
                if note.get('kind') == 'namesake':
                    print(tr('       　已定性为同名异物（不合并）：%s',
                             '         decided: same name, different things (do not merge): %s')
                          % (note.get('why') or ''))
                elif note.get('kind') == 'twin':
                    print(tr('       　双处维护（两侧禁改区，改动必须两处同步）：%s',
                             '         maintained in two places (both behind red lines, '
                             'edits must land in both): %s')
                          % (note.get('why') or ''))
                for s in same:
                    print('       ', s)
        if q['imported_by']:
            print(tr('被谁引用（前 %d 条，共 %d）：', 'imported by (first %d of %d):')
                  % (len(q['imported_by']), q['n_imported_by']))
            for e in q['imported_by']:
                print('   %s L%s%s' % (e['src'], e['line'],
                                      tr('（歧义）', ' (ambiguous)')
                                      if e.get('ambiguous') else ''))
        if q['imports']:
            print(tr('它引用（前 %d 条，共 %d）：', 'it imports (first %d of %d):')
                  % (len(q['imports']), q['n_imports']))
            for e in q['imports']:
                print('   %s L%s' % (e['dst'], e['line']))
        if q['unresolved']:
            print(tr('解析不到：%s', 'unresolved: %s')
                  % tr('、', ', ').join(u['name'] for u in q['unresolved'][:6]))
        return 0

    if args.what == 'hubs':
        print(tr('被引用最多的一批（改它们波及面最大）：',
                 'most referenced (changing them ripples furthest):'))
        for r in hubs(doc, top=args.top):
            extra = tr('　另 %d 条歧义', '  plus %d ambiguous') % r['in_amb'] if r['in_amb'] else ''
            print(tr('  %3d 入 / %3d 出  %s%s', '  %3d in / %3d out  %s%s')
                  % (r['in'], r['out'], r['path'], extra))
        return 0

    raise SystemExit(tr('未知子命令：%s', 'unknown subcommand: %s') % args.what)
