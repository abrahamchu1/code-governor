# -*- coding: utf-8 -*-
"""调优会话：把「目标 + 现状 + 趋势 + 记忆」摆到模型面前，收它的判断回来。

为什么这一段不能写在 Python 里
----------------------------
「先做哪三件」不是算得出来的。同样是差 10 分，一处是 40 行重复代码，
一处是缺一句 docstring，杠杆能差十倍；而杠杆取决于「这个项目想变成什么」——
那是目标，不是指标。规则只能按阈值排序，模型能读出来「改这一处，
另外三条线的差距一起收窄」，也能读出来「这条差距不值得追」。

所以这里不做判断，只做三段搬运：

  brief  —— 把该看的都摆齐。缺一样，模型就只能在半空中猜，而它会猜得很自信。
  apply  —— 把判断落成工单。不落地的建议等于没发生，下一轮它还会说同一句。
  status —— 上一轮说了什么、做了几件、目标推进了多少。

模型的判断不是命令。apply 建出来的每一张单都挂 `block=review`：
人可以点头、可以驳回。驳回要写理由，理由进否决记忆，下一轮 brief 会把它
摆到模型面前——这是「进化」发生的地方：系统不是变聪明了，是**不再犯同一个错**。

三段的分工不能混：
  目标     人写，写在 <项目>/.governor/goals.json，工具不生成
  诊断     模型做，读 brief 出 plan，工具不替代
  判据     人签字才动，模型只能提议（提在 plan 的 criteria_notes 里）
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import common as C            # noqa: E402
from lib import i18n as I18N          # noqa: E402
from lib import tickets as T          # noqa: E402
from lib.i18n import tr               # noqa: E402
from symptoms import common as S      # noqa: E402

LINES = {'s1': '规范', 's2': '膨胀', 's3': '漂移', 's5': '缺陷', 's6': '红线'}  # i18n: ok —— 与 LINES_EN 成对，显示时用 lname() 取
LINES_EN = {'s1': 'Standard', 's2': 'Bloat', 's3': 'Drift',
            's5': 'Defects', 's6': 'Red lines'}
MAX_ITEMS = 5
PLAN_SCHEMA = 'governor-tune-plan-1'

# 成本在 plan 里是自由文本，但校验只认这三个值。中英两套写法都收，
# 内部统一存中文——换语言不改数据，只改显示。模型按英文模板交回 low，
# 若只认中文，它会被悄悄改成「中」，而报告里看不出这条被改过。
COST_EN = {'低': 'low', '中': 'medium', '高': 'high'}  # i18n: ok —— 成本档位双语
COST_ZH = {'low': '低', 'medium': '中', 'high': '高'}  # i18n: ok —— 英文写回来时归一


def lname(sid, default=''):
    """线的显示名。中文名是主数据（判据、配置都按它），英文只是显示层。"""
    return tr(LINES.get(sid, default), LINES_EN.get(sid))


# ---------------- 读：把材料凑齐 ----------------

def _cfg_goals(root):
    """项目目标。没有就是没有——brief 里要明说「这个项目没设目标」，
    而不是替它编一个。"""
    try:
        p = Path(root).resolve() / '.governor' / 'goals.json'
        d = C.load_json(p, None)
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def _open_tickets(root):
    """这个项目还没结的单。模型不该重复提一条已经有人在做的建议。"""
    key = str(Path(root).resolve()).replace('\\', '/')
    out = []
    try:
        d = T.load()
    except Exception:                 # noqa: BLE001 —— 工单池坏了也要能出简报
        return out
    for t in d.get('tickets') or []:
        if (t.get('state') or '') in T.DONE_STATES:
            continue
        proj = (t.get('project') or '').replace('\\', '/')
        page = (t.get('page') or '').replace('\\', '/')
        if proj == key or page == key:
            out.append({'id': t.get('id'), 'title': t.get('title'),
                        'kind': t.get('kind'), 'state': t.get('state'),
                        'block': t.get('block'), 'opened_at': t.get('opened_at')})
    return out


def _rejected():
    """人驳回过什么、为什么。这是 brief 里最有分量的一段：
    模型读不到它，就会把已经被人否掉的建议再提一遍，三轮之后没人再看报告。"""
    try:
        mem = T.reject_memory()
    except Exception:                 # noqa: BLE001
        return []
    out = []
    for code, m in (mem or {}).items():
        if not isinstance(m, dict):
            continue
        out.append({'code': code, 'why': (m.get('why') or '')[:120],
                    'at': m.get('at') or '', 'n': m.get('n_at_reject')})
    out.sort(key=lambda x: x.get('at') or '', reverse=True)
    return out[:20]


def gather(root, report=None):
    """把 brief 需要的原始材料收成一份 dict。report 传进来就复用，不重跑体检。"""
    from lib import symptoms as SY
    root = Path(root).resolve()
    if report is None:
        report = SY.run_all(root, with_suggest=False, record=False)
    goals = _cfg_goals(root)
    return {
        'root': str(root),
        'name': root.name,
        'report': report,
        'goals': goals,
        'open_tickets': _open_tickets(root),
        'rejected': _rejected(),
    }


# ---------------- 写：任务书 ----------------

def _line_rows(m):
    """六条线的现状表。目标列只有给了目标才填。"""
    rep = m['report']
    sc = ((m['goals'] or {}).get('scores') or {})
    rows = []
    for r in rep.get('lines') or []:
        sid = r['id']
        if sid == 's4':
            continue
        now = r.get('score')
        tgt = S.to_num(sc.get(sid))
        if now is None:
            gap = '—'
        elif tgt is None:
            gap = ''
        else:
            gap = (tr('达标', 'met') if now >= tgt
                   else tr('差 %g', '%g short') % (tgt - now))
        rows.append({'id': sid, 'name': lname(sid, r.get('name', '')),
                     'now': now, 'target': tgt, 'gap': gap,
                     'summary': (r.get('summary') or '').strip()})
    return rows


def brief(m, max_evidence=6):
    """生成任务书（markdown）。这是给模型读的 prompt，不是给人看的报告。

    和人看的那份报告有三处不同：
      1. 带目标——没有目标，模型不知道「往哪收」
      2. 带驳回记忆——不然它会重复提已经被人否掉的建议
      3. 带输出格式——不写清楚，回来的东西没法落单，等于白问

    整份过 tr()：任务书是给模型读的，模型读英文不会更差，而英文用户在
    `--lang en` 下拿到一份中文 prompt，会以为这功能对他没做。
    """
    rep = m['report']
    goals = m['goals'] or {}
    o = []
    o.append(tr('# 调优任务书 · %s', '# Tuning task sheet · %s') % m['name'])
    o.append('')
    o.append(tr('你要做的是判断，不是复述。下面这些数字都是真的，但数字本身不告诉你\n'
                '先做哪一件——那是你要给的答案。',
                'Your job is judgement, not restatement. Every number below is real, '
                'but numbers do not tell you\nwhat to do first — that is the answer '
                'you are here to give.'))
    o.append('')

    # ---- 一、目标
    o.append(tr('## 一、这个项目想变成什么', '## 1. What this project wants to become'))
    o.append('')
    mission = (goals.get('mission') or '').strip()
    mission = tr(mission, goals.get('mission_en')) if mission else ''
    if mission:
        o.append(tr('使命：%s', 'Mission: %s') % mission)
    else:
        o.append(tr('使命：（这个项目还没写使命）',
                    'Mission: (this project has not written one)'))
    sc = goals.get('scores') or {}
    it = goals.get('items') or {}
    if sc:
        # 带当前值：「规范 87→92」比「规范 92」有用得多，前者一眼看出要爬多少
        now_of = {r['id']: r.get('now') for r in _line_rows(m)}
        o.append('')
        o.append(tr('目标分：', 'Target scores: ') + tr('、', ', ').join(
            '%s %s→%s' % (lname(k), '%g' % now_of[k] if now_of.get(k) is not None else '?', v)
            for k, v in sc.items()))
    if it:
        o.append('')
        o.append(tr('指标目标：', 'Metric targets: ')
                 + tr('、', ', ').join('%s=%s' % (k, v) for k, v in it.items()))
    if not sc and not it:
        o.append('')
        o.append(tr('**这个项目没有设目标。** 没有目标时，你只能按「普遍意义上的健康」判断，\n'
                    '要在 reading 里明确说一句「缺目标，建议人补 .governor/goals.json」，\n'
                    '不要自己替它编一个目标。',
                    '**This project has no goals set.** Without goals you can only judge '
                    '"health in general";\nsay so explicitly in `reading` ("no goals set — '
                    'the human should add .governor/goals.json")\nand do not invent a goal '
                    'on its behalf.'))
    o.append('')

    # ---- 二、现状
    o.append(tr('## 二、现在在哪', '## 2. Where it stands'))
    o.append('')
    o.append(tr('总分 %s／100 · %s', 'Score %s/100 · %s')
             % (rep.get('score'), rep.get('grade') or ''))
    prev = rep.get('prev') or {}
    if prev:
        o.append(tr('上次 %s（%s）', 'Previous %s (%s)')
                 % (prev.get('score'), prev.get('at') or ''))
    o.append('')
    o.append(tr('| 线 | 现在 | 目标 | 差距 | 这一线检出了什么 |',
                '| line | now | goal | gap | what this line found |'))
    o.append('|---|---|---|---|---|')
    for r in _line_rows(m):
        now = tr('不适用', 'n/a') if r['now'] is None else r['now']
        tgt = '' if r['target'] is None else '%g' % r['target']
        o.append('| %s %s | %s | %s | %s | %s |'
                 % (r['id'].upper(), r['name'], now, tgt, r['gap'],
                    r['summary'][:110].replace('|', tr('／', '/'))))
    o.append('')

    # ---- 三、差距明细
    # 只列还没达标的。已达标的混进来是致命的：模型会认真建议你去「追」一个
    # 已经超过的数，而建议读起来完全合理，人不会怀疑。
    gaps = (rep.get('tune') or {}).get('gaps') or []
    todo = [g for g in gaps if not g.get('reached')]
    done = [g for g in gaps if g.get('reached')]
    o.append(tr('## 三、离目标还差什么', '## 3. What is still missing'))
    o.append('')
    if todo:
        o.append(tr('（`←目标` 是人明确点名要的数，其余是内建阈值）',
                    '(`←goal` marks a number the human named explicitly; '
                    'the rest are built-in thresholds)'))
        o.append('')
        for g in todo[:16]:
            flag = tr(' ←目标', ' ←goal') if g.get('from_goal') else ''
            o.append(tr('- **%s** · %s：现在 %s，目标 %s%s',
                        '- **%s** · %s: now %s, goal %s%s')
                     % (g['name'], g['metric'], g['now'], g['target'], flag))
    else:
        o.append(tr('这一轮所有目标线都达标了。别硬凑——`items` 给空数组，\n'
                    '在 reading 里说清「已经没有值得动的差距」。',
                    'Every target line is met this round. Do not pad it — give '
                    '`items` an empty array\nand say in `reading` that no gap worth '
                    'moving is left.'))
    if done:
        o.append('')
        o.append(tr('已达标 %d 项（别再提）：%s', 'Already met (%d, do not raise again): %s')
                 % (len(done), tr('、', ', ').join('%s %s' % (g['name'], g['metric'])
                                                  for g in done[:8])))
    o.append('')

    # ---- 四、趋势
    o.append(tr('## 四、比上次变了什么', '## 4. What changed since last time'))
    o.append('')
    ch = rep.get('changes') or []
    if ch:
        for c in ch[:12]:
            o.append(tr('- %s：%s → %s（%+g，%s）', '- %s: %s → %s (%+g, %s)')
                     % (c['label'], c['was'], c['now'], c['delta'],
                        tr('改善', 'better') if c['good'] else tr('变差', 'worse')))
    elif rep.get('prev'):
        o.append(tr('上次 %s 分（%s），但各项指标没有可比的变化。',
                    'Previous score %s (%s), but no metric moved enough to compare.')
                 % ((rep['prev'] or {}).get('score'), (rep['prev'] or {}).get('at') or ''))
    else:
        o.append(tr('这是第一轮，没有可比的历史。趋势要等下一轮才看得出来——\n'
                    '所以这一轮别把「分低」当成「在变差」，它们不是一回事。',
                    'This is the first round, so there is nothing to compare. Trend '
                    'only shows up next round —\nso do not read "low score" as '
                    '"getting worse"; they are not the same thing.'))
    o.append('')

    # ---- 五、已说过的话
    o.append(tr('## 五、已经有人说过什么', '## 5. What has already been said'))
    o.append('')
    if m['open_tickets']:
        o.append(tr('**没结的工单**（别重复提同一件事，要么说清它为什么不够、要么换一件）：',
                    '**Open tickets** (do not repeat the same thing — either say why '
                    'it is not enough, or pick something else):'))
        o.append('')
        for t in m['open_tickets'][:12]:
            o.append('- %s %s（%s／%s）' % (t['id'], t['title'],
                                           t.get('kind') or '?', t.get('state') or '?'))
        o.append('')
    if m['rejected']:
        o.append(tr('**被人驳回过的**（理由在括号里。同一件事不要再提，除非你有新证据）：',
                    '**Rejected before** (reason in brackets. Do not raise the same '
                    'item again unless you have new evidence):'))
        o.append('')
        for r in m['rejected'][:10]:
            o.append('- `%s` —— %s' % (r['code'], r['why'] or tr('（没写理由）', '(no reason given)')))
        o.append('')
    if not m['open_tickets'] and not m['rejected']:
        o.append(tr('还没有。这是第一轮。', 'Nothing yet. This is the first round.'))
        o.append('')

    # ---- 六、边界
    o.append(tr('## 六、你不能做什么', '## 6. What you must not do'))
    o.append('')
    o.append(tr('1. **不要改判据。** `criteria.json`、`redlines.json`、`symptoms/thresholds.py`\n'
                '   是尺子，不是代码。你可以说「这条判据对这个项目不成立」，写在\n'
                '   `criteria_notes` 里，由人决定改不改。',
                '1. **Do not change the criteria.** `criteria.json`, `redlines.json`, '
                '`symptoms/thresholds.py`\n   are the ruler, not the code. You may say '
                '"this criterion does not hold for this project"\n   and put it in '
                '`criteria_notes`; whether to change it is the human\'s call.'))
    o.append(tr('2. **不要宣布合格。** 分数由判据算，你说「差不多了」不算数。',
                '2. **Do not declare it good.** Scores come from the criteria; '
                '"close enough" from you does not count.'))
    o.append(tr('3. **不要编坐标。** 每条建议必须挂真实存在的文件路径，路径不存在会被打回。',
                '3. **Do not invent coordinates.** Every item must cite a file path that '
                'actually exists; invented paths are rejected.'))
    o.append(tr('4. **不要一次给十件。** 人看第 4 条就不看了。最多 %d 件，宁少勿滥。',
                '4. **Do not hand over ten things.** People stop reading at item four. '
                'At most %d; fewer is better.') % MAX_ITEMS)
    o.append('')

    # ---- 七、交付
    o.append(tr('## 七、你要交什么', '## 7. What you must deliver'))
    o.append('')
    o.append(tr('只输出一个 JSON，不要别的文字。格式：',
                'Output a single JSON object and nothing else. Format:'))
    o.append('')
    o.append('```json')
    o.append(json.dumps({
        'schema': PLAN_SCHEMA,
        'reading': tr('两三句话：这个项目现在的主要矛盾是什么，为什么是它',
                      'two or three sentences: what the main tension in this project '
                      'is right now, and why it is that'),
        'items': [{
            'title': tr('动作，一句话，带具体对象（「合并 lib/ 下三个 collect 实现」，'
                        '不是「优化重复代码」）',
                        'an action, one sentence, with a concrete object ("merge the '
                        'three collect implementations under lib/", not "reduce '
                        'duplication")'),
            'line': 's1',
            'kind': 'tune',
            'severity': 'high',
            'why': tr('为什么先做它。要说出它同时拉动哪几条线，或者为什么比其他差距更值钱',
                      'why this one first. Name the lines it moves at once, or why it '
                      'is worth more than the other gaps'),
            'accept': tr('验收：一条能跑的命令，或一个能被数出来的状态',
                         'done when: a command that runs, or a state that can be counted'),
            'evidence': [{'path': 'lib/example.py', 'line': 96}],
            'cost': tr('中', 'medium'),
            'lever': 3,
        }],
        'withheld': [{'title': tr('看到了但建议先不做的事',
                                  'something you saw and decided to hold back'),
                      'why': tr('为什么先不做', 'why not now')}],
        'criteria_notes': [{'line': 's3',
                            'note': tr('这条判据对这个项目可能不成立，理由是……',
                                       'this criterion may not hold for this project '
                                       'because ...')}],
    }, ensure_ascii=False, indent=2))
    o.append('```')
    o.append('')
    o.append(tr('字段说明：', 'Field notes:'))
    o.append(tr('- `kind`：`bug`（东西不对，不修会出错）／`tune`（东西对但不够好）',
                '- `kind`: `bug` (wrong; will break) / `tune` (right but not good enough)'))
    o.append(tr('- `severity`：`high`／`mid`／`low`', '- `severity`: `high` / `mid` / `low`'))
    o.append(tr('- `cost`：`低`／`中`／`高`，做这件事要动多少东西',
                '- `cost`: `low` / `medium` / `high` — how much this touches'))
    o.append(tr('- `lever`：这个动作能同时改善几条线，1~4',
                '- `lever`: how many lines this action improves at once, 1–4'))
    o.append(tr('- `withheld` 比 `items` 更能说明你的判断力：你看到了什么、为什么忍住不做',
                '- `withheld` says more about your judgement than `items`: what you saw, '
                'and why you held back'))
    o.append(tr('- `criteria_notes` 只写「判据不适用」，不写「我想改判据」',
                '- `criteria_notes` is only for "this criterion does not apply", never '
                'for "I want to change the criterion"'))
    o.append('')
    o.append(tr('判断要求：', 'Judgement rules:'))
    o.append('')
    o.append(tr('- 先看有没有**一条动作同时收窄多条线的差距**。有就排第一，'
                '这比「哪条线分最低」重要。',
                '- Look first for **one action that narrows several lines at once**. If '
                'there is one it goes first —\n  that matters more than which line '
                'scores lowest.'))
    o.append(tr('- 已经达标的线不要再提。已经有人在做的事不要重复提。',
                '- Do not raise lines that are already met. Do not repeat what someone '
                'is already doing.'))
    o.append(tr('- 差距小但成本极低的（改个名字、补一句 docstring），值得占一个位置；\n'
                '  差距大但成本高到要重构的，除非它挡住了别的，否则放进 withheld。',
                '- A small gap with very low cost (a rename, one docstring) earns a slot;\n'
                '  a large gap whose cost is a refactor goes into `withheld` unless it '
                'blocks something else.'))
    o.append(tr('- 如果这一轮确实没什么值得做的，`items` 就给空数组，在 reading 里说清为什么。\n'
                '  **凑三条比只给一条更糟。**',
                '- If there is genuinely nothing worth doing this round, give `items` an '
                'empty array and say why in `reading`.\n  **Padding to three is worse '
                'than giving one.**'))
    o.append('')
    return '\n'.join(o)


# ---------------- 收：把判断落成工单 ----------------

def _slug(s):
    s = re.sub(r'[^\w\u4e00-\u9fff]+', '-', s or '').strip('-').lower()
    return s[:40] or 'x'


def _cost(v):
    """成本值归一。模型按英文模板写 low/medium/high，内部一律存中文三档。

    不认就直接回落「中」会让报告说谎：它写着「成本 中」，而模型其实说了 high。
    认不出来要显眼，所以只在这三个值之外回落，且回落值与原值都留着看。
    """
    v = (v or '').strip().lower()
    v = COST_ZH.get(v, v)
    return v if v in ('低', '中', '高') else '中'  # i18n: ok —— 内部值，显示时翻


def validate(plan, root):
    """校验模型交回来的东西。返回 (清洗后的 items, 打回说明)。

    模型会犯三种错，三种都见过：
      · 编路径（看起来像真文件，磁盘上没有）
      · 给动作不给验收（「优化一下架构」——这种单接下来也没法做）
      · 一次给十件（它很勤奋，人不会看）
    打回不是惩罚，是把「不可执行」挡在工单池外面。
    """
    root = Path(root).resolve()
    bad = []
    if not isinstance(plan, dict):
        return [], [tr('整份不是 JSON 对象', 'the whole thing is not a JSON object')]
    items = plan.get('items')
    if not isinstance(items, list):
        return [], [tr('items 不是数组', 'items is not an array')]
    if len(items) > MAX_ITEMS:
        bad.append(tr('给了 %d 件，只收前 %d 件（多的留到下一轮）',
                      '%d items given; only the first %d are taken '
                      '(the rest wait for next round)') % (len(items), MAX_ITEMS))
        items = items[:MAX_ITEMS]
    out = []
    for i, it in enumerate(items, 1):
        if not isinstance(it, dict):
            bad.append(tr('第 %d 件不是对象', 'item %d is not an object') % i)
            continue
        title = (it.get('title') or '').strip()
        why = (it.get('why') or '').strip()
        accept = (it.get('accept') or '').strip()
        if not title:
            bad.append(tr('第 %d 件没有 title', 'item %d has no title') % i)
            continue
        if not why:
            bad.append(tr('「%s」没有 why——不写为什么，接单的人只能猜',
                          '"%s" has no why — without a reason the person taking '
                          'it can only guess') % title[:24])
            continue
        if not accept:
            bad.append(tr('「%s」没有验收标准', '"%s" has no acceptance test') % title[:24])
            continue
        ev = []
        for e in (it.get('evidence') or [])[:5]:
            if not isinstance(e, dict):
                continue
            p = (e.get('path') or '').strip()
            if not p:
                continue
            # 绝对路径和相对路径都认，但必须真的存在——这是防幻觉唯一硬的手段
            cand = Path(p) if Path(p).is_absolute() else (root / p)
            if not cand.exists():
                bad.append(tr('「%s」的坐标不存在：%s',
                              '"%s" points at a path that does not exist: %s')
                           % (title[:24], p))
                continue
            ev.append({'path': p.replace('\\', '/'),
                       'line': e.get('line') if isinstance(e.get('line'), int) else None})
        line = (it.get('line') or '').strip().lower()
        if line not in LINES:
            line = ''
        # 坐标全编的一条不留：没有落点的建议是废话，不是建议。s5／s6 例外——
        # 「静默吞异常 0 处」这类结论本来就落在全仓上，没有单个文件可指。
        if not ev and line not in ('s5', 's6'):
            bad.append(tr('「%s」没有一个真实坐标，整条打回',
                          '"%s" has no real coordinate; the whole item is rejected')
                       % title[:24])
            continue
        out.append({
            'title': title, 'why': why, 'accept': accept, 'evidence': ev,
            'line': line or 's4',
            'kind': 'bug' if (it.get('kind') or '') == 'bug' else 'tune',
            'severity': it.get('severity') if it.get('severity') in ('high', 'mid', 'low') else 'mid',
            'cost': _cost(it.get('cost')),
            'lever': it.get('lever') if isinstance(it.get('lever'), int) else 1,
            'code': 'tune:%s:%s' % (line or 's4', _slug(title)),
        })
    return out, bad


def _detail(it, plan, root):
    """工单正文。模型给的判断原文进单，但要标清是谁给的——
    以后人问「这条为什么这么排」，答案不能在对话记录里，得在单里。"""
    o = [tr('为什么：%s', 'why: %s') % it['why'], '',
         tr('验收：%s', 'done when: %s') % it['accept'], '']
    if it['evidence']:
        o.append(tr('坐标：', 'where:'))
        for e in it['evidence']:
            o.append('  %s%s' % (e['path'], (':%d' % e['line']) if e.get('line') else ''))
        o.append('')
    o.append(tr('成本 %s／杠杆 %s 条线／严重度 %s',
                'cost %s / lever %s lines / severity %s')
             % (tr(it['cost'], COST_EN.get(it['cost'])), it['lever'], it['severity']))
    o.append('')
    if (plan or {}).get('reading'):
        o.append(tr('这一轮的判断：%s', 'this round\'s reading: %s')
                 % plan['reading'].strip())
        o.append('')
    o.append(tr('来源：%s 调优会话（模型给建议，人复核后决定做不做）',
                'source: %s tuning session (the model proposes, a human decides)') % root)
    return '\n'.join(o)


def apply(plan, root, by='tune'):
    """把 plan 落成工单。返回 (建的单号, 跳过说明, 打回说明)。"""
    root_s = str(Path(root).resolve()).replace('\\', '/')
    items, bad = validate(plan, root)
    made, skipped = [], []
    for it in items:
        # 每轮重新读：T.new 自己 load/save，外层拿旧副本再 save 会把新单盖掉
        d = T.load()
        live = {(t.get('code') or '') for t in d.get('tickets') or []
                if t.get('state') not in T.DONE_STATES}
        if it['code'] in live:
            skipped.append(tr('%s（池里已有同类未结单）',
                              '%s (an open ticket of the same kind already exists)')
                           % it['title'][:30])
            continue
        mem = T.reject_memory().get(it['code'])
        if mem:
            skipped.append(tr('%s（曾被驳回：%s）', '%s (rejected before: %s)')
                           % (it['title'][:30], (mem.get('why') or '')[:30]))
            continue
        t = T.new(
            title=it['title'], kind=it['kind'], severity=it['severity'],
            source='tune:%s' % it['line'], code=it['code'],
            refs=[e['path'] for e in it['evidence']],
            detail=_detail(it, plan, root_s),
            by=by, page=root_s, project=root_s,
            origin={'kind': 'patrol',
                    'label': tr('调优 · 按目标自查', 'tuning · self-check against goals'),
                    'ref': 'tune:%s' % root_s},
            block='review',
            block_note=tr('模型给的判断，不是命令；人复核后改 ready 才算接下',
                          'a model\'s judgement, not a command; nothing is '
                          'accepted until a human moves it to ready'),
        )
        d2 = T.load()
        t2 = T.get(d2, t['id'])
        if t2:
            t2['verify'] = {'cmd': it['accept'], 'last_run': '', 'last_result': ''}
            t2['count'] = 1
            T.save(d2)
        made.append(t['id'])
    return made, skipped, bad


def save_plan(plan, root, name='tune_plan.json'):
    """留一份：下一轮 brief 要能读到「上一轮说了什么」。"""
    p = Path(root).resolve() / '.governor' / name
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(plan, ensure_ascii=False, indent=2),
                     encoding='utf-8', newline='\n')
    except OSError:
        return None
    return p


def last_plan(root):
    try:
        return C.load_json(Path(root).resolve() / '.governor' / 'tune_plan.json', None)
    except (OSError, ValueError):
        return None
