# -*- coding: utf-8 -*-
"""系统地图 · 结构图。

回答一个问题：**这个程序是怎么搭起来的**——分成哪几块、谁依赖谁、哪块是地基。

数据全来自 `state/map-<target>.json`（`lib/map.py` 建的那份），这里只做
「缩到能看」的变换：

  1 **分组**：162 个文件画不下，按目录聚成块。块太大就往下切一段，
    直到每块不超过 `max_files`（治理器 6 块，FusionDesk 二十来块）。
  2 **分层**：只看 `kind=import` 的边——`literal` 是「代码里提到了某个 .py」，
    不是依赖，画进来会把层级搞反（`lib/map.py` 的 docstring 里写了
    「gov.py map build」，于是 lib 看起来依赖 gov.py）。
  3 **排坐标**：纯函数，不碰 Qt。能写测试，也不会因为换了控件形状就变。

分层方向：**被依赖的在下，入口在上**。程序往上看是「谁在用我」。
"""
from __future__ import annotations

from collections import defaultdict

from lib.i18n import tr

# 一个块里最多放多少个文件：超过就往下切一段目录。
# 110 是量出来的——治理器的 officers（55）和 tools（32）能各占一块，
# FusionDesk 的 work（417）必须切开，engines（245）也要切。
MAX_FILES = 110
MAX_DEPTH = 3

BOX_W = 168.0
BOX_H = 58.0
GAP_X = 26.0
LAYER_H = 100.0
PAD = 18.0


# ---------------------------------------------------------------- 分组

def _key_of(rel, depth):
    """文件 → 组前缀（只取目录段，最多 depth 段）。顶层文件归 ''（根）。"""
    parts = rel.split('/')[:-1]
    if not parts:
        return ''
    return '/'.join(parts[:depth])


def _label(key):
    if not key:
        return tr('根', 'root')
    return key


def _split(rels, key, depth, max_files, max_depth):
    """按目录逐段切，直到每块 ≤ max_files。切不动就留着，不硬拆。

    `key` 显式传进来：到最深一段时只剩「这一组叫什么」这一个信息，
    再拿 `rels[0]` 的路径去反推会把整组的名字挂到第一个文件的目录上。
    """
    if len(rels) <= max_files or depth > max_depth:
        return [(key, rels)]
    buckets = defaultdict(list)
    for r in rels:
        k = _key_of(r, depth)
        buckets[k or key].append(r)
    others = [k for k in buckets if k != key]
    if len(others) <= 1:                     # 再切也没有更多目录，到此为止
        return [(key, rels)]
    out = []
    for k in sorted(buckets):
        out += _split(buckets[k], k, depth + 1, max_files, max_depth)
    return out


def groups(doc, max_blocks=12, max_files=MAX_FILES, max_depth=MAX_DEPTH):
    """返回 [{key,label,n,code,top}]，按 key 排序，稳定。

    **默认只按第一段目录分块**：治理器 6 块、FusionDesk 5 块，一张图看完
    程序由哪几块搭起来。切到二级只在顶层目录超过 `max_blocks` 时发生——
    平时就切，会把 736 个文件的工程画成 25 个框，那不叫结构图，叫目录树。

    `top` 是块里代码行最多的几个文件：只给目录名时，光看「work/trading」
    不知道里面是什么，跟三个文件名就够定位了。
    """
    files = doc.get('files') or {}
    if not files:
        return []
    rels = sorted(files)
    first = defaultdict(list)
    for r in rels:
        first[_key_of(r, 1)].append(r)

    chunks = []
    over = len(first) > max_blocks
    for k in sorted(first):
        rs = first[k]
        if over and len(rs) > max_files:
            chunks += _split(rs, k, 2, max_files, max_depth)
        else:
            chunks.append((k, rs))

    by_key = {}
    for k, rs in chunks:
        if k in by_key:
            by_key[k]['files'] += rs
            continue
        codes = sum((files[r].get('code') or 0) for r in rs)
        top = sorted(rs, key=lambda r: -(files[r].get('code') or 0))[:3]
        by_key[k] = {'key': k, 'label': _label(k), 'n': 0, 'code': codes,
                     'top': [t.rsplit('/', 1)[-1] for t in top], 'files': list(rs)}

    out = []
    for k in sorted(by_key):
        g = by_key[k]
        g['n'] = len(g['files'])
        out.append(g)
    return out


def group_index(gs):
    """相对路径 → 所属块 key。"""
    idx = {}
    for g in gs:
        for r in g['files']:
            idx[r] = g['key']
    return idx


# ---------------------------------------------------------------- 边

def edges_between(doc, gs, kind='import'):
    """返回 (确定边, 歧义边)，都是 {(a,b): 边数}。

    确定边＝源码里写的就是这条路径；歧义边＝只靠文件名猜中的。
    **歧义边不进分层、不画实线**：FusionDesk 1052 条组间边里 947 条是猜的，
    拿它算依赖深度会得出一张假图——「17 个块各引用 9 份 `_roots.py`」。
    它照样有用（提示「这里可能有你没看见的引用」），所以单独计数给人看。
    """
    idx = group_index(gs)
    strong = defaultdict(int)
    amb = defaultdict(int)
    for e in doc.get('edges') or []:
        if kind and e.get('kind') != kind:
            continue
        a, b = idx.get(e.get('src')), idx.get(e.get('dst'))
        if a is None or b is None or a == b:
            continue
        if e.get('ambiguous'):
            amb[(a, b)] += 1
        else:
            strong[(a, b)] += 1
    return dict(strong), dict(amb)


# ---------------------------------------------------------------- 分层

def _scc(keys, edges):
    """Tarjan：返回 {key: 组号}。环必须收缩，否则最长路径算不出来。"""
    adj = defaultdict(list)
    for (a, b) in edges:
        adj[a].append(b)
    index, low, on, stack, out = {}, {}, set(), [], {}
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
            while True:
                w = stack.pop()
                on.discard(w)
                out[w] = index[v]
                if w == v:
                    break

    for k in keys:
        if k not in index:
            strong(k)
    return out


def layers(keys, edges):
    """({key: 层号}, {key: 层内错位})。层号 0 = 最底。

    环必须收缩（`lib/pages` 引 `officers`、`officers` 又引 `lib`），否则最长
    路径算不出来。收缩后同一个环的所有成员共一层，再按「被引用次数」在层内
    错开——被引用最多的（地基）压在最下，一眼能看出谁在底下托着。

    不把环内成员各占一整层：那会把治理器画成一条竖线（6 块 6 层），
    信息量反而更低。
    """
    if not keys:
        return {}, {}
    comp = _scc(keys, edges)
    dag = defaultdict(set)
    for (a, b) in edges:
        if comp[a] != comp[b]:
            dag[comp[a]].add(comp[b])
    cdep = {}

    def cd(c, seen=()):
        if c in cdep:
            return cdep[c]
        if c in seen:                       # 已收缩，不该发生；保底
            return 0
        nxt = [cd(x, seen + (c,)) for x in dag[c]]
        cdep[c] = 1 + max(nxt) if nxt else 0
        return cdep[c]

    for c in set(comp.values()):
        cd(c)

    indeg = defaultdict(int)
    for (_a, b), n in edges.items():
        indeg[b] += n
    mem = defaultdict(list)
    for k in keys:
        mem[comp[k]].append(k)
    for c in mem:
        # 入度大的排前面 → 错位 0 → 压在最下
        mem[c].sort(key=lambda k: (-indeg[k], k))

    depth, sub = {}, {}
    for c, ks in mem.items():
        for i, k in enumerate(ks):
            depth[k] = cdep[c]
            # 入度最大的（地基）错位最大 → 画得最低，视觉上压在底下托着。
            sub[k] = len(ks) - 1 - i
    return depth, sub


# ---------------------------------------------------------------- 坐标

def layout(doc, width=900.0, max_files=MAX_FILES):
    """排成一张图：{boxes, edges, width, height}。

    返回的坐标是「图坐标系」，不是屏幕坐标；控件负责按自己的宽度缩放。
    """
    gs = groups(doc, max_files=max_files)
    if not gs:
        return {'boxes': [], 'edges': [], 'width': width, 'height': 0}
    keys = [g['key'] for g in gs]
    ecount, amb = edges_between(doc, gs)
    depth, sub = layers(keys, ecount)
    gmap = {g['key']: g for g in gs}

    n_layer = max(depth.values()) + 1 if depth else 1
    rows = defaultdict(list)
    for k in keys:
        rows[depth[k]].append(k)
    # 层内顺序：入度大的排前面（被最多块依赖的靠左，一眼看到地基），
    # 同入度按名字，保证两次刷新位置不跳。
    indeg = defaultdict(int)
    for (_a, b), n in ecount.items():
        indeg[b] += n
    for r in rows.values():
        r.sort(key=lambda k: (-indeg[k], k))

    # 层内换行：一行放不下就折，别把图拉成一条横线。
    pos = {}
    y = PAD
    for d in range(n_layer - 1, -1, -1):     # 从上往下画：层号大的在上
        row = rows.get(d) or []
        if not row:
            continue
        per_line = max(1, int((width - 2 * PAD + GAP_X) // (BOX_W + GAP_X)))
        lines = [row[i:i + per_line] for i in range(0, len(row), per_line)]
        for line in lines:
            used = len(line) * BOX_W + (len(line) - 1) * GAP_X
            x = (width - used) / 2.0
            for k in line:
                pos[k] = (x, y)
                x += BOX_W + GAP_X
            y += BOX_H + 26.0
        y += LAYER_H - BOX_H - 26.0

    boxes = []
    for k in keys:
        if k not in pos:
            continue
        g = gmap[k]
        x, yy = pos[k]
        boxes.append({'key': k, 'label': g['label'], 'n': g['n'], 'code': g['code'],
                      'top': g['top'], 'x': x, 'y': yy, 'w': BOX_W, 'h': BOX_H,
                      'depth': depth[k], 'in': indeg[k]})

    es = []
    seen = set()
    slot = 0
    for (a, b), n in sorted(ecount.items(), key=lambda kv: (-kv[1], kv[0])):
        if a not in pos or b not in pos:
            continue
        if (a, b) in seen:
            continue
        # 双向引用只画一条：「A→B 25、B→A 8」画成两根线，一根必然压在另一根上，
        # 数字叠在一起谁也看不清。合并成「25 ⇄ 8」，粗细按主方向。
        back = ecount.get((b, a), 0)
        seen.add((a, b))
        seen.add((b, a))
        ax, ay = pos[a]
        bx, by = pos[b]
        da, db = depth[a], depth[b]
        via = None
        if da == db:
            # 同层（环里那几块）。挨着就直连左右边；中间隔着别的块就绕到下方，
            # 否则线会从第三块身上压过去（FusionDesk 的 work→engines 就横穿 app）。
            if abs(bx - ax) < BOX_W + GAP_X * 1.6:
                if ax <= bx:
                    x1, y1, x2, y2 = ax + BOX_W, ay + BOX_H / 2, bx, by + BOX_H / 2
                else:
                    x1, y1, x2, y2 = ax, ay + BOX_H / 2, bx + BOX_W, by + BOX_H / 2
            else:
                x1, y1 = ax + BOX_W / 2, ay + BOX_H
                x2, y2 = bx + BOX_W / 2, by + BOX_H
                # 每条绕行的边各占一层，叠在同一条水平线上会糊成一根。
                via = max(ay, by) + BOX_H + 24.0 + slot * 15.0
                slot += 1
        elif da > db:
            # a 在上、b 在下：从 a 的底边下来，落在 b 的顶边
            x1, y1, x2, y2 = ax + BOX_W / 2, ay + BOX_H, bx + BOX_W / 2, by
        else:
            # a 在下、b 在上：反向依赖，从 a 的顶边上去，落在 b 的底边
            x1, y1, x2, y2 = ax + BOX_W / 2, ay, bx + BOX_W / 2, by + BOX_H
        es.append({'a': a, 'b': b, 'n': n, 'back': back, 'amb': amb.get((a, b), 0),
                   'rev': da < db, 'same': da == db, 'via': via,
                   'x1': x1, 'y1': y1, 'x2': x2, 'y2': y2})
    extra = max([e['via'] - (y - PAD) for e in es if e.get('via')] or [0])
    return {'boxes': boxes, 'edges': es, 'width': width,
            'height': y + PAD + max(0.0, extra)}


def stats(doc):
    """图的头条：多少文件、多少依赖边、分成几块。"""
    gs = groups(doc)
    ecount, amb = edges_between(doc, gs)
    return {'n_files': len(doc.get('files') or {}),
            'n_groups': len(gs),
            'n_dep': sum(ecount.values()),
            'n_literal': len([e for e in (doc.get('edges') or [])
                              if e.get('kind') == 'literal']),
            'n_amb': sum(amb.values())}
