# -*- coding: utf-8 -*-
"""症状线 5 · 缺陷：多少 bug 挂着没动。

这条线的麻烦在于：**非程序员的 bug 不在工单里**。
治理器有自己的工单池（五态、假关单、回写判据），那是给「已经被人发现」的问题用的。
但个人项目里绝大多数问题是**从来没被登记过**的——它们躺在代码注释里：

    # TODO: 这里先这么写，回头改成按自然日算
    # FIXME: 断连后不重连
    # HACK: 绕过闸门，只在测试环境用

这些注释才是真实的 bug 池，而且它们会一直躺到有人问「这行为什么这样」。

所以两个来源一起报：
  工单池    未结／超期／假关单（只在治理器管得到的工程里有）
  TODO 债务  TODO/FIXME/HACK/XXX 的数量、密度、最老的年龄

工单池要分两栏看，因为两类单的处置代价不同：
  bug   东西不对，不修就会出错
  tune  东西对但不够好（体检建议单最后都落成这一类，见 s4_tune.to_tickets）
混在一起报「还有 12 单」，人会以为有 12 个 bug，然后一个都不修。
这条线是**唯一的出口**：s4 出的建议、巡检报的缺陷，最后都在这里被追着算天数。

年龄用文件 mtime 近似。精确年龄要 git blame，一条条走历史，几百个文件要跑几分钟，
对「体检」这个场景不值得——文件三个月没动，里面的 TODO 大概率也是三个月前写的。
"""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import common as C          # noqa: E402
from lib.i18n import tr              # noqa: E402
from symptoms import common as S     # noqa: E402
from symptoms import thresholds as TH  # noqa: E402

STALE_DAYS = 30          # 兜底值；真源在 config.json 的 check.thresholds.s5.stale_days


def _apply_cfg():
    """阈值从 config 来，取不到就保留默认。"""
    TH.apply(globals(), 's5', {'stale_days': 'STALE_DAYS'})



RE_TODO = re.compile(
    r'^[ \t]*(?:#|//|/\*|\*)?[ \t]*(TODO|FIXME|HACK|XXX|BUG)\b[ \t]*[:：]?[ \t]*(.*)$',
    re.M)
# 静默失败：吞掉异常、留个 pass 当占位。AI 写的代码尤其爱这么干——
# 它不会写 TODO，但会把「这里出错了」变成「这里什么也没发生」。
# 这类写法不制造 TODO 债务，它制造的是**看不见的**债务，所以单独数。
#
# 只认「真静默」：裸 except 与 Exception 家族。`except OSError: pass` 是在
# 扫盘／探路径时跳过读不到的条目，那是定向忽略一个已知失败，不是把 bug 藏起来。
# 两者混成一类时，实测 52 处里 46 处是噪声——报一堆噪声等于没报。
# 兜底分支确实该忽略时，在 except 行写「有意忽略」四个字，判据就不数它：
# 那是作者当场声明「我知道这里会失败，且不需要管」，不是事后消音。
RE_SWALLOW = re.compile(
    r'except[ \t]*(?:Exception|BaseException)?[ \t]*(?:as[ \t]+\w+)?[ \t]*:'
    r'[ \t]*\n?[ \t]*(?:pass|\.\.\.)[ \t]*(?:#.*)?$', re.M)
IGNORE_MARK = '有意忽略'  # i18n: ok —— 匹配的是源码注释，不是输出


def _tickets(root):
    """读工单池。只在 root 落在治理器管的工程里时返回数据，否则 (None, 原因)。

    三条路认工程：page、project、origin.ref（体检建单写的是 `check:<路径>`）。
    只认 page 会漏掉巡检建的单——那些单的 page 是页签名，不是路径。
    """
    p = C.STATE_DIR / 'tickets.json'
    d = S.read_json(p, {}) or {}
    rows = d.get('tickets') or []
    if not rows:
        return None, tr('工单池为空', 'ticket pool is empty')
    rp = str(Path(root).resolve()).replace('\\', '/').lower()
    hit = []
    for t in rows:
        keys = [t.get('page'), t.get('project'),
                (t.get('origin') or {}).get('ref')]
        for k in keys:
            k = (k or '').replace('check:', '').replace('\\', '/').lower()
            if k and (k in rp or rp in k):
                hit.append(t)
                break
    if not hit:
        return None, tr('工单池里没有指向这个工程的单',
                        'no ticket in the pool points at this project')
    return hit, ''


def _docstring_lines(txt):
    """文件里属于 docstring 的行号集合（1 起）。

    docstring 里写 `# TODO: xxx` 是在**举例说明什么叫 TODO**，不是给自己留债。
    不排除这一段，每份讲清楚这条线的文档都会被自己的例子判成债务。
    """
    import ast
    out = set()
    try:
        tree = ast.parse(txt)
    except (SyntaxError, ValueError):
        return out
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.FunctionDef,
                                 ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        body = getattr(node, 'body', None) or []
        if not body:
            continue
        first = body[0]
        if not (isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)):
            continue
        out.update(range(first.lineno, (first.end_lineno or first.lineno) + 1))
    return out


def run(root):
    """跑缺陷与积压这条线：待办标记、静默吞异常、超期单、假关单。"""
    root = Path(root).resolve()
    _apply_cfg()
    items, partial = S.collect_py(root)

    # ---- TODO 债务
    todos = []
    swallows = []
    code_lines = 0
    now = time.time()
    for e in items:
        txt = S.read_text(e['abs'])
        if not txt:
            continue
        code_lines += txt.count('\n') + 1
        try:
            age = int((now - e['abs'].stat().st_mtime) / 86400.0)
        except OSError:
            age = 0
        skip = _docstring_lines(txt)
        for m in RE_TODO.finditer(txt):
            line_no = txt[:m.start()].count('\n') + 1
            if line_no in skip:
                continue
            todos.append({'kind': m.group(1), 'text': (m.group(2) or '').strip()[:80],
                          'path': e['r'], 'line': line_no, 'age': age})
        for m in RE_SWALLOW.finditer(txt):
            if IGNORE_MARK in m.group(0):
                continue
            line_no = txt[:m.start()].count('\n') + 1
            if line_no in skip:
                continue
            swallows.append({'path': e['r'], 'line': line_no, 'age': age})

    density = (len(todos) / (code_lines / 1000.0)) if code_lines else 0.0
    swallow_density = (len(swallows) / (code_lines / 1000.0)) if code_lines else 0.0
    oldest = max([t['age'] for t in todos], default=0)

    # ---- 工单：bug 与 tune 分栏
    from lib import tickets as T
    rows, why = _tickets(root)
    open_n = stale_n = fake_n = 0
    bug_open = tune_open = bug_stale = tune_stale = 0
    if rows:
        for t in rows:
            st = t.get('state')
            kd = T.kind_of(t)
            if st in ('fixing', 'verifying', 'notaken'):
                open_n += 1
                if kd == 'bug':
                    bug_open += 1
                else:
                    tune_open += 1
                opened = (t.get('opened_at') or '')[:10]
                try:
                    from datetime import date
                    y, m, d = [int(x) for x in opened.split('-')]
                    if (date.today() - date(y, m, d)).days >= STALE_DAYS:
                        stale_n += 1
                        if kd == 'bug':
                            bug_stale += 1
                        else:
                            tune_stale += 1
                except (ValueError, TypeError):
                    pass
            # 假关单：关了但没有回归实跑
            if st == 'closed' and not (t.get('verify') or {}).get('ran'):
                fake_n += 1

    # 评分：待办标记与静默失败两条各占一半。
    # 待办标记为 0 时不给满分、但也不能记中性 60——那会让「干净工程」在这条线上
    # 永远到不了 80 分，等于告诉人「这条线你怎么干都没用」。记 85：
    # 没留下记录说明没有已知的债，但「看不见的债」也可能存在，扣 15 是留白。
    zero_score = TH.get('thresholds.s5.todo_zero_score')
    if not isinstance(zero_score, int) or isinstance(zero_score, bool):
        zero_score = 85
    todo_score = S.line_score(density, *TH.curve('s5_todo')) if todos else zero_score
    swallow_score = S.line_score(swallow_density, *TH.curve('s5_swallow'))
    parts = TH.get('curve.s5_parts') or {}
    score = (parts.get('todo', 0.5) * todo_score
             + parts.get('swallow', 0.5) * swallow_score)
    if rows:
        # 超期单按「代价」加权：一张 bug 单挂着等于一个已知的错还在跑，
        # 一张 tune 单挂着只是不够好。同权会把调优积压算成事故。
        debt = bug_stale + 0.4 * tune_stale + 1.5 * fake_n
        if debt:
            score = min(score, S.line_score(debt, *TH.curve('s5_debt')))

    ev = []
    for t in sorted(todos, key=lambda x: (-x['age'], x['kind']))[:5]:
        ev.append(S.ev(tr('%s · %s（%d 天）', '%s · %s (%d days)')
                       % (t['kind'], t['text'] or tr('无说明', 'no note'), t['age']),
                       path=t['path'], line=t['line'], kind='todo', weight=1.0))
    for t in sorted(swallows, key=lambda x: -x['age'])[:5]:
        ev.append(S.ev(tr('异常被吞掉：except 后面直接 pass，出错了没有任何痕迹（%d 天）',
                          'swallowed exception: `except` followed by a bare pass, '
                          'so a failure leaves no trace (%d days)') % t['age'],
                       path=t['path'], line=t['line'], kind='swallow', weight=1.4))
    if bug_stale:
        ev.append(S.ev(tr('%d 张 bug 单挂了超过 %d 天没动',
                          '%d bug tickets untouched for over %d days') % (bug_stale, STALE_DAYS),
                       kind='stale_ticket', weight=bug_stale))
    if tune_stale:
        ev.append(S.ev(tr('%d 张调优单挂了超过 %d 天没动——建议出了没人接',
                          '%d tuning tickets untouched for over %d days — '
                          'the advice went out and nobody picked it up')
                       % (tune_stale, STALE_DAYS),
                       kind='stale_tune', weight=tune_stale * 0.4))
    if rows and fake_n:
        ev.append(S.ev(tr('%d 张单关了但没有回归实跑记录',
                          '%d tickets closed without an actual regression run') % fake_n,
                       kind='fake_close', weight=fake_n))

    summary = tr(
        '代码里 %d 处 TODO/FIXME/HACK（密度 %.1f／千行，最老 %d 天）、'
        '%d 处静默吞异常（%.1f／千行）',
        '%d TODO/FIXME/HACK markers (%.1f per 1k lines, oldest %d days), '
        '%d swallowed exceptions (%.1f per 1k lines)'
    ) % (len(todos), density, oldest, len(swallows), swallow_density)
    if not todos:
        summary += tr('；零 TODO 不等于没问题——是问题没被写下来',
                      '; zero TODOs does not mean no problems — it means '
                      'nobody wrote them down')
    if rows:
        summary += tr('；工单 %d 张：bug 未结 %d（超期 %d）、调优未结 %d（超期 %d）、假关 %d',
                      '; %d tickets: %d bugs open (%d overdue), '
                      '%d tuning open (%d overdue), %d closed without a run') \
            % (len(rows), bug_open, bug_stale, tune_open, tune_stale, fake_n)
    else:
        summary += '；%s' % why

    return S.result(
        's5', tr('缺陷', 'Defects'),
        tr('挂着没动的单，和没登记的隐患',
           'tickets sitting still, and hazards nobody logged'), score, summary,
        metrics={
            'todo_total': len(todos), 'todo_density': round(density, 2),
            'todo_oldest_days': oldest, 'swallow_total': len(swallows),
            'swallow_density': round(swallow_density, 2), 'code_lines': code_lines,
            'tickets': len(rows or []), 'open': open_n, 'stale': stale_n,
            'bug_open': bug_open, 'tune_open': tune_open,
            'bug_stale': bug_stale, 'tune_stale': tune_stale,
            'fake_close': fake_n, 'partial': partial,
        },
        evidence=ev,
        gaps=[{'metric': 'swallow_density', 'now': round(swallow_density, 2),
               'target': 0.5, 'label': tr('静默吞异常（每千行）', 'swallowed exceptions (per 1k lines)')}])
