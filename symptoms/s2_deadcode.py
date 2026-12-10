# -*- coding: utf-8 -*-
"""症状线 2 · 膨胀 · 子项「死代码」：写得出来，永远不会执行。

为什么挂在膨胀下（2026-12-11 用户令「把检查死代码放在膨胀项下。定期检查」）：
  死代码是一种只增不减的膨胀——它占着行数、占着读代码人的注意力，却一次都不跑。
  判据句和「单文件超 1500 行」是同一条：比它该有的大了。

2026-12-11 的真实来由（`b_plan` 那次）：
  `card_auto.py` 判 `chosen == "b_plan"` 决定首腿起点要不要取反向极值。
  11-24 起选线函数的值域收窄成 week／sim／NO_TRADE，`b_plan` 再也产不出来，
  这条守卫从此恒假。它不报错、不写日志、返回 None 是合法值——17 个交易日
  没人发现，直到有人手算起点对不上。清理工具（文件/产物白名单）和六条线
  原来那五项都碰不到它：既不是垃圾文件，也不是未使用 import。

四类判据，全部机器可判：
  A 不可达语句   return/raise/break/continue 之后同一块里还有语句
  B 恒假条件     if False／while 0 这类常量条件
  C 零引用定义   模块级函数/类/常量，全仓只在这一行出现过（只在 .py 里数）
  D 疑似死守卫   某字符串字面量出现在「比较位＋字典键位」，全仓却从不被产出
                 （B 计划那次就是这一种；只报不改，需人确认）

C 的边界：动态调用（getattr／插件注册表）、`__all__` 导出、装饰过的东西一律不报，
因为机器判不了——宁可漏报，不可把活代码报成死的。D 同理，只作证据，不计违规。
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.i18n import tr            # noqa: E402
from symptoms import common as S   # noqa: E402

TERMINAL = (ast.Return, ast.Raise, ast.Break, ast.Continue)
BODY_ATTRS = ('body', 'orelse', 'finalbody')
# 这些名字太大路，零引用也只说明它在别处被动态取用，不报。
NAME_SKIP = {'main', 'run', 'setUp', 'tearDown', 'setup', 'teardown'}
WORD = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
# 会话目录（一次性取证脚本所在）：`2026-12-10/` 这种。
ARCHIVE_DIR = re.compile(r'/\d{4}-\d{2}-\d{2}/')


def _blocks(tree):
    """遍历所有「语句块」：模块体、函数体、if/for/while/try 的各段。"""
    for node in ast.walk(tree):
        for a in BODY_ATTRS:
            lst = getattr(node, a, None)
            if isinstance(lst, list) and lst:
                yield lst


def _unreachable(tree):
    """A：终止语句之后还有语句。返回 [(行号, 终止语句名, 死语句行号)]。"""
    out = []
    for body in _blocks(tree):
        for i, st in enumerate(body[:-1]):
            if isinstance(st, TERMINAL):
                nxt = body[i + 1]
                out.append((getattr(nxt, 'lineno', 0),
                            type(st).__name__.lower(),
                            ' '.join(ast.unparse(nxt).split())[:60]))
    return out


def _const_false(tree):
    """B：`if False:`／`while 0:` 这类常量条件。返回 [(行号, 关键字, 字面量, 块行数)]。"""
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.If, ast.While)):
            continue
        t = node.test
        if isinstance(t, ast.Constant) and not t.value:
            out.append((node.lineno, 'if' if isinstance(node, ast.If) else 'while',
                        repr(t.value), len(getattr(node, 'body', []) or [])))
    return out


def _module_defs(tree):
    """C：模块级定义（函数/类/简单赋值常量）。跳过装饰过的、dunder、__all__ 里的。"""
    exported = set()
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == '__all__':
                    v = node.value
                    if isinstance(v, (ast.List, ast.Tuple)):
                        exported = {e.value for e in v.elts
                                    if isinstance(e, ast.Constant) and isinstance(e.value, str)}
    out = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.decorator_list:
                continue
            name = node.name
            if name.startswith('__') or name in NAME_SKIP or name in exported:
                continue
            if isinstance(node, ast.ClassDef):
                # 测试类由 pytest／unittest 按**名字**发现（`Test*`），没有显式调用方——
                # 不是死代码。两种基类写法都要认：`unittest.TestCase` 与自定义 `Base`。
                if name.startswith('Test') or name.endswith(('Test', 'Tests')):
                    continue
                bases = ast.unparse(node.bases) if hasattr(ast, 'unparse') \
                    and node.bases else ''
                if 'TestCase' in bases:
                    continue
            elif name.startswith('test') or name.endswith(('Test', 'Tests')):
                continue
            out.append((name, node.lineno, type(node).__name__))
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            t = node.targets[0]
            if isinstance(t, ast.Name):
                name = t.id
                if (not name.isupper() and not name.startswith('_')) or name in exported \
                        or name.startswith('__'):
                    continue
                out.append((name, node.lineno, 'Assign'))
    return out


def _field_of(expr):
    """从一个比较表达式里找出它读的是哪个配置字段。

    只认「从字典里按字符串键取值」这一种来源，因为只有这种的字面量值域
    是本仓库自己产出的（写盘的那个 `chosen=`）。券商回报、外部 JSON 里来的
    值（`side == "SELL"`）不在这个范围——那种「全仓没有产出」是正常的。

    认的形状（含外面套 `str()`／`or ""`／`bool()` 的情况）：
      d.get("chosen")           ｜  d["chosen"]
      str(d.get("chosen") or "") ｜  (r.get("kind") or "").strip()
    返回字段名或 None。
    """
    for node in ast.walk(expr):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == 'get' and node.args:
            a0 = node.args[0]
            if isinstance(a0, ast.Constant) and isinstance(a0.value, str):
                return a0.value
        if isinstance(node, ast.Subscript):
            s = node.slice
            if isinstance(s, ast.Constant) and isinstance(s.value, str):
                return s.value
    return None


def _field_guards(tree):
    """D 用：`某字段 == "字面量"` 这类守卫，且看清它比的是哪个字段。

    只认上面 `_field_of` 那几种形状，是为了精度：普通 `关键词 == "字符串"`
    （`if mode == "live"`、`side == "SELL"`）不给字段来源，报出来全是噪音。
    返回 [(字段名, 字面量, 行号)]。
    """
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare) or len(node.ops) != 1:
            continue
        if not isinstance(node.ops[0], (ast.Eq, ast.NotEq)):
            continue
        for lit_side, field_side in ((node.left, node.comparators[0]),
                                     (node.comparators[0], node.left)):
            if not (isinstance(lit_side, ast.Constant) and isinstance(lit_side.value, str)):
                continue
            key = _field_of(field_side)
            if key:
                out.append((key, lit_side.value, lit_side.lineno))
    return out


def _parents(tree):
    """子节点 → 父节点。判「这串字面量是产出还是消费」要看它在谁下面。"""
    out = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            out[id(child)] = parent
    return out


def _seq_values(node, parents):
    """序列里的字符串元素。被 `in／not in` 当候选集合用时不算产出。

    `x in ("a","b")` 是**消费方**列出的可接受值。2026-12-11 那次 `b_plan`
    就是靠这句 `funnel_core.py:2648 if _chosen in ("live","ov","b_plan")`
    假报成「已产出」，整条检测因此多报 15 处。
    """
    p = parents.get(id(node))
    if isinstance(p, ast.Compare) and node in p.comparators \
            and any(isinstance(op, (ast.In, ast.NotIn)) for op in p.ops):
        return ()
    return [e.value for e in node.elts
            if isinstance(e, ast.Constant) and isinstance(e.value, str)]


def _node_values(node, parents):
    """一个节点能「产出」的字符串值。按类型分派，不写成一条大 if/elif 链。"""
    if isinstance(node, ast.Dict):
        return [v.value for v in node.values
                if isinstance(v, ast.Constant) and isinstance(v.value, str)]
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        v = getattr(node, 'value', None)
        return [v.value] if isinstance(v, ast.Constant) and isinstance(v.value, str) else []
    if isinstance(node, ast.Return):
        v = node.value
        return [v.value] if isinstance(v, ast.Constant) and isinstance(v.value, str) else []
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return _seq_values(node, parents)
    if isinstance(node, ast.Call):
        # 只认**关键字**参数：`Foo(trigger="NEXT_LEG")` 是明确的「给字段赋值」。
        # 位置参数不算——`doc.get("b_plan")` 是读一个键，不是产出。
        return [k.value.value for k in node.keywords
                if isinstance(k.value, ast.Constant) and isinstance(k.value.value, str)]
    if isinstance(node, ast.IfExp):             # x if ok else "b_plan" 也算产出
        return [s.value for s in (node.body, node.orelse)
                if isinstance(s, ast.Constant) and isinstance(s.value, str)]
    return ()


def _produced_values(parsed):
    """全仓「被产出」的字符串值集合：字典值、赋值右值、返回、序列元素（非 in／not in
    的候选集合）、三元、关键字参数。刻意不算位置参数与比较位，理由见 `_seq_values`。
    """
    vals = set()
    for _rel, tree, _txt in parsed:
        parents = _parents(tree)
        for node in ast.walk(tree):
            vals.update(_node_values(node, parents))
    return vals


def scan(root):
    """扫一个仓库。返回 {'unreachable':[…], 'const_false':…, 'dead_defs':…, 'dead_guard':…}。"""
    root = Path(root).resolve()
    items, partial = S.collect_py(root)
    parsed = []
    for e in items:
        txt = S.read_text(e['abs'])
        if not txt:
            continue
        try:
            parsed.append((e['r'], ast.parse(txt), txt))
        except SyntaxError:
            continue

    unreachable, const_false, defs = [], [], []
    for rel, tree, _txt in parsed:
        for ln, term, code in _unreachable(tree):
            unreachable.append((rel, ln, term, code))
        for ln, kw, lit, n in _const_false(tree):
            const_false.append((rel, ln, kw, lit, n))
        for name, ln, kind in _module_defs(tree):
            defs.append((rel, name, ln, kind))

    # C：全仓词频。只在 .py 里数——文档里提到不算调用。
    freq = {}
    for _rel, _tree, txt in parsed:
        for w in WORD.findall(txt):
            freq[w] = freq.get(w, 0) + 1
    dead_defs = [(rel, name, ln, kind) for rel, name, ln, kind in defs
                 if freq.get(name, 0) <= 1]

    # D：`某字段 == "字面量"` 的守卫，而该字面量全仓从不被产出 ⇒ 该守卫恒假。
    #
    # 额外要求「这个字面量在本仓当过字典键」：那说明它是本仓自己维护的枚举词汇
    # （`b_plan` 在 triple_gate 的 `_map`、run_spy 的 `_LINE_CN` 里都当过键）。
    # 不加这一条就从 3 处涨到 18 处，其中大半是外部系统送进来的值
    # （`precision == "time"` 来自事件 JSON、`side == "SELL"` 来自券商回报）——
    # 那些「本仓不产出」是正常的，报出来只会让人关掉通知。
    #
    # 剩下的仍然只是**疑似**：值也可能经变量赋值产出（`"wait": wait` 这种），
    # 静态分析看不见。所以这一类默认不计违规，只进证据等人工确认。
    val_all = _produced_values(parsed)
    enum_words = set()
    for _rel, tree, _txt in parsed:
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                for k in node.keys:
                    if isinstance(k, ast.Constant) and isinstance(k.value, str):
                        enum_words.add(k.value)
    guards = {}
    for rel, tree, _txt in parsed:
        for field, lit, ln in _field_guards(tree):
            guards.setdefault((field, lit), []).append((rel, ln))
    dead_guard = [((field, lit), hits)
                  for (field, lit), hits in guards.items()
                  if len(lit) >= 3 and lit not in val_all and lit in enum_words]
    dead_guard.sort(key=lambda x: -len(x[1]))

    # 分批：生产件里的死代码算违规；会话目录（`YYYY-MM-DD/` 下的一次性脚本）
    # 只作证据。后者多半是当天取证留下的临时件，清了也不影响系统，
    # 混进违规数会把「23 处」这种人一看到就想关掉体检的数字塞进周报。
    def _archived(rel):
        return bool(ARCHIVE_DIR.search('/' + rel.replace('\\', '/')))

    prod_defs = [d for d in dead_defs if not _archived(d[0])]
    arch_defs = [d for d in dead_defs if _archived(d[0])]

    return {'unreachable': unreachable, 'const_false': const_false,
            'dead_defs': prod_defs, 'dead_defs_archived': arch_defs,
            'dead_guard': dead_guard, 'partial': partial}


def summarize(root, res, limit=5):
    """把 scan 的原始结果压成 S2 要的三样：违规数、证据、gaps。"""
    ev = []

    for rel, ln, term, code in res['unreachable'][:limit]:
        ev.append(S.ev(tr('%s 之后的语句永远不会执行：%s',
                          'the statement after %s never runs: %s') % (term, code),
                       path=rel, line=ln, kind='dead_unreachable', weight=1.5))
    for rel, ln, kw, lit, n in res['const_false'][:limit]:
        ev.append(S.ev(tr('%s %s 恒不成立，块里 %d 条语句是死的',
                          '%s %s is never true, so the %d statements inside are dead')
                       % (kw, lit, n),
                       path=rel, line=ln, kind='dead_const_false', weight=1.5))
    for rel, name, ln, kind in res['dead_defs'][:limit]:
        ev.append(S.ev(tr('模块级%s `%s` 全仓只在这一行出现过，没有任何调用方',
                          'module-level %s `%s` appears only here in the whole repo; '
                          'nothing calls it')
                       % (tr('常量', 'constant') if kind == 'Assign' else tr('定义', 'def'),
                          name),
                       path=rel, line=ln, kind='dead_def', weight=1.0))
    for (field, lit), hits in res['dead_guard'][:limit]:
        rel, ln = hits[0]
        ev.append(S.ev(tr('`%s == "%s"` 恒假：全仓没有任何地方把 `%s` 赋成这个值'
                          '（%d 处守卫），疑似死支，需人工确认',
                          '`%s == "%s"` is never true: nothing in the repo ever sets '
                          '`%s` to that value (%d guards) — likely dead, needs a human '
                          'to confirm')
                       % (field, lit, field, len(hits)),
                       path=rel, line=ln, kind='dead_guard', weight=0.5))

    n = {'unreachable': len(res['unreachable']),
         'const_false': len(res['const_false']),
         'dead_defs': len(res['dead_defs']),
         'dead_defs_archived': len(res.get('dead_defs_archived') or []),
         'dead_guard': len(res['dead_guard'])}
    return n, ev
