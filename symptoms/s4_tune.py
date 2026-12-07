# -*- coding: utf-8 -*-
"""症状线 4 · 调优：先修哪个。

前五条线回答「哪里烂了」，这一条回答「先动哪」。后者更值钱——体检报告看完
人只会焦虑，建议单看完人会动手。

一条建议能不能用，只有一个判据：**带不带坐标**。
  「建议加强单元测试」        → 废话，只能被点赞
  「tests/ 下 12 个文件零断言，先补 test_gate.py」→ 能直接吃下去干活

所以建议不是生成的，是**从证据里挑出来的**：每条建议必须挂至少一条带路径的证据，
挂不上的不进单。

排序用杠杆率，不用差距大小：
  杠杆 = 一次动作拉动几条线 ÷ 成本
合并 30 组克隆同时降重复率、降行数、降阅读难度——一个动作拉三条线。
补测试只拉一条。差得最多不等于最该先做。

只出前 3 条。出 20 条等于没出，人看到第 4 条就不看了。

建议单最后要落成工单：建议只在报告里，看完就忘；进了工单池，它就有状态、
有验收命令、有超期天数，会被 s5 那条线追着算。to_tickets() 干这件事。

目标从哪来：
  默认用六条线各自的目标线（内建，写在 symptoms/thresholds.py）。
  项目自己声明目标时（`.governor/goals.json`，或用 `--goal` 临时给），
  传进来的 goals 优先于内建——这条接口就是「系统按目标自我调整」的入口。

目标改什么、不改什么（这是这一条线的边界，越界就是另一回事了）：
  · 改**排序**：目标 95 的线比目标 70 的线更急，同样的动作先做它。
  · 改**差距**：`items` 里点名某个指标要多少，gaps 就按那个数算差多少。
  · 不改**分数**：S1~S6 的分是判据算出来的，目标不能把它抬高或压低。
    否则「把目标填低」就成了提分手段，分数一毛钱都不值了。

所以这里进化的是「推荐」，不是「尺子」。尺子要人签字才动，
推荐随目标立刻变——这两件事分开，系统才不会自己给自己松绑。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import common as C          # noqa: E402
from lib.i18n import tr              # noqa: E402
from symptoms import common as S     # noqa: E402

COST_RANK = {'低': 1, '中': 2, '高': 3}  # i18n: ok —— 排序用的键，显示走 tr
TOP_N = 3

# 每条线在总分里的权重，与 lib/symptoms.WEIGHTS 同源：病得越重的线，
# 同样的动作越该先做。没有这个乘数，排序会退化成「谁便宜先做谁」。
LINE_WEIGHT = {'s1': 0.28, 's2': 0.17, 's3': 0.28, 's5': 0.10, 's6': 0.17}


def _sug(action, why, evidence, lever, cost, accept, line, severity=0.5):
    """一条建议。

    排序分 = 杠杆 × 这条线的权重 × 这条线病得多重 ÷ 成本
      lever    一次动作拉动几条线
      severity (100 - 该线得分) / 100，病越重越大
      cost     低/中/高 → 1/2/3
    只用 lever/cost 会把「改个名字」排到「合并 36 组克隆」前面——
    低成本软活永远赢，真正值钱的活永远排不上。
    """
    score = lever * LINE_WEIGHT.get(line, 0.15) * severity / float(COST_RANK.get(cost, 2))
    return {
        'action': action, 'why': why,
        'evidence': evidence[:5], 'lever': lever, 'cost': cost,
        'accept': accept, 'line': line, 'severity': round(severity, 3),
        'score': round(score, 4),
    }


def _sev(r):
    # 不适用的线不出建议：它没有 gap，也就没有「该先动哪一处」。
    # 用 0 顶会把它算成最重的病（severity 1.0），一条不成立的判据
    # 就成了「先做这三件」的第一条。
    if r.get('score') is None:
        return 0.0
    return max(0.05, (100 - r['score']) / 100.0)


# ---------------- 目标线：把「用户的意图」翻译成排序 ----------------

def goal_items(goals):
    """按指标名给的目标值。`{'静默吞异常': 0, 'docstring覆盖率': 95}`"""
    it = (goals or {}).get('items')
    return it if isinstance(it, dict) else {}


def goal_scores(goals):
    """按线给的目标分。`{'s1': 90, 's3': 95}`"""
    sc = (goals or {}).get('scores')
    return sc if isinstance(sc, dict) else {}


def _match_item(metric, items):
    """指标名匹配。精确优先，其次包含——指标名带单位后缀（「静默吞异常（处）」），
    人不会照着抄全，所以允许目标名是指标名的子串。"""
    if not metric or not items:
        return None
    if metric in items:
        return items[metric]
    for k, v in items.items():
        if k and k in metric:
            return v
    return None


def _urgency(line_id, now, goals):
    """紧迫度 = 1 + 离目标的分差/100。已达标或没给目标 → 1.0（不加急）。

    没有这个乘数，「目标」就只是报告末尾的一行字：排序还是那套内建的，
    填了目标和没填一个样。有了它，同一个仓库换一组目标，建议顺序立刻变。
    """
    tgt = S.to_num(goal_scores(goals).get(line_id))
    now = S.to_num(now)
    if tgt is None or now is None:
        return 1.0
    gap = tgt - now
    return 1.0 + gap / 100.0 if gap > 0 else 1.0


# 指标方向：这几个越高越好，其余越低越好。
#
# 为什么要一张表：gaps 只记「现在」和「目标」，不记方向。方向判反的后果不是
# 数字难看，是模型据此给出相反的建议——「重复率 0.0085 目标 0.03」被当成差距，
# 它会认真建议你去降低重复率，而你已经达标了。这种错比漏报更难发现，
# 因为建议读起来完全合理。
HIGHER_BETTER = ('cover_rate', 'docstring_rate', 'assert_rate', 'coverage')


def _reached(metric, now, target):
    """这条差距是不是已经达标了。None 当「不知道」，不判达标。"""
    n, t = S.to_num(now), S.to_num(target)
    if n is None or t is None:
        return False
    if metric in HIGHER_BETTER:
        return n >= t
    return n <= t


def goal_view(lines, goals):
    """目标进度：每条给了目标的线，现在多少、还差多少、达没达标。

    没给目标的线不进这张表——「没设目标」和「目标 0 分」是两件事，
    混在一起看的人会以为那几条不用管。
    """
    sc = goal_scores(goals)
    if not sc:
        return None
    rows = []
    for r in lines:
        tgt = S.to_num(sc.get(r['id']))
        if tgt is None:
            continue
        now = r.get('score')
        rows.append({
            'line': r['id'], 'name': r['name'],
            'now': now, 'target': tgt,
            'gap': None if now is None else round(tgt - now, 1),
            'hit': now is not None and now >= tgt,
        })
    hit = sum(1 for x in rows if x['hit'])
    g = goals or {}
    # 使命是人的话，两种语言各存一份；没写英文就照原文显示。
    mission = tr(g.get('mission') or '', g.get('mission_en'))
    return {'mission': mission or '',
            'lines': rows, 'hit': hit, 'total': len(rows)}


def _clean(evidence):
    """坐标优先给非日期目录的文件：按日归档的一次性脚本不是修复目标。"""
    dated = __import__('re').compile(r'(?:^|/)\d{4}-\d{2}(?:-\d{2})?(?:/|$)')
    good = [e for e in evidence if not dated.search(e.get('path') or '')]
    return (good or evidence)


def _from_s1(r):
    out = []
    m = r.get('metrics') or {}
    groups = [e for e in r.get('evidence') or [] if e.get('kind') == 'clone']
    coll = [e for e in r.get('evidence') or [] if e.get('kind') == 'collision']
    style = [e for e in r.get('evidence') or []
             if (e.get('kind') or '').startswith('c_')]
    naming = [e for e in r.get('evidence') or []
              if (e.get('kind') or '').startswith('n_')]

    # 规范线是三组合称，建议跟着短板走：哪组分最低，就出哪组的动作。
    # 三组一起出会互相挤占 TOP_N，人只看到最便宜的那个。
    subs = {'dup': m.get('dup_score', 100), 'style': m.get('style_score', 100),
            'name': m.get('name_score', 100)}
    worst = min(subs, key=lambda k: subs[k])

    if worst == 'name' and naming:
        nf = m.get('name_files', 0)
        out.append(_sug(
            tr('统一 %d 个文件的命名：%d 处空壳名（tmp／data／val 这类）先改掉',
               'Rename across %d files: start with the %d empty names '
               '(tmp / data / val and friends)')
            % (nf, m.get('name_issues', 0)),
            tr('空壳名不表达任何东西，读的人必须读完整段才知道它是什么——'
               '这是「看不懂自己的代码」最直接的原因',
               'An empty name says nothing; a reader has to go through the whole '
               'block to learn what it is. That is the most direct cause of '
               '"I cannot read my own code".'),
            _clean(naming)[:3], 3, tr('低', 'low'),
            tr('重跑 check：有命名问题的文件占比从 %.0f%% 降下来',
               're-run check: the share of files with naming issues drops below %.0f%%')
            % (m.get('name_density', 0) * 100),
            's1', _sev(r)))
        return out

    if worst == 'style' and style:
        out.append(_sug(
            tr('%d 处简洁问题先挑最重的改：%d 个函数超 80 行、%d 个文件有没用到的 import',
               '%d style issues — take the heaviest first: %d functions over '
               '80 lines, %d files with unused imports')
            % (m.get('style_issues', 0), m.get('style_long_func', 0),
               m.get('style_unused_import', 0) or 0),
            tr('同一个文件里既有 200 行的函数又有 10 个没用的 import，'
               '谁接手都得先花半天读完才知道哪句在生效',
               'A file holding both a 200-line function and ten unused imports '
               'costs whoever takes over half a day just to learn which lines '
               'actually run.'),
            _clean(style)[:3], 3, tr('中', 'medium'),
            tr('重跑 check：简洁问题密度从 %.1f／千行 降下来',
               're-run check: style issues per 1k lines drops below %.1f')
            % m.get('style_density', 0),
            's1', _sev(r)))
        return out

    # 克隆组多的时候只出克隆，不出同名：克隆是根问题（一份逻辑多处维护），
    # 同名是表象。两条一起出，廉价的「改名字」会把「合并实现」挤下去。
    if groups and m.get('clone_groups', 0) >= 5:
        top = groups[:3]
        names = '、'.join('`%s`' % e['text'].split('`')[1] for e in top if '`' in e['text'])
        out.append(_sug(
            tr('合并 %d 组克隆函数，先从 %s 这三组下手',
               'Merge %d clone groups, starting with %s')
            % (m.get('clone_groups', len(groups)), names),
            tr('同一个实现有多份，改一处另几处不会跟着变——这是后面所有分叉的源头',
               'One implementation lives in several places; fixing one leaves the '
               'rest behind. This is where every later fork starts.'),
            _clean(top), 3, tr('中', 'medium'),
            tr('重跑 check：重复率从 %.1f%% 降下来，克隆组数减少',
               're-run check: duplication drops below %.1f%% and clone groups shrink')
            % (m.get('dup_rate', 0) * 100),
            's1', _sev(r)))
    elif coll:
        out.append(_sug(
            tr('统一 %d 处同名不同义，先定一个名字只指一件事',
               'Settle the %d names that mean different things: one name, one thing')
            % m.get('name_collisions', 0),
            tr('同名不同义不会让测试变红，但会让人（和下一个 AI）读错',
               'Names meaning different things never turn a test red, but they '
               'make people — and the next AI — read the wrong thing.'),
            _clean(coll)[:3], 2, tr('低', 'low'),
            tr('重跑 check：同名不同义从 %d 降到 0',
               're-run check: names meaning different things goes from %d to 0')
            % m.get('name_collisions', 0),
            's1', _sev(r)))
    return out


def _from_s2(r):
    out = []
    m = r.get('metrics') or {}
    fat = [e for e in r.get('evidence') or [] if e.get('kind') == 'fat_file']
    if fat:
        out.append(_sug(
            tr('拆开 %d 个超 1500 行的大文件，先拆最大的那个',
               'Split the %d files over 1500 lines, biggest first')
            % m.get('fat_files', 0),
            tr('单文件几千行时，任何一次改动都只能靠记忆，改错的概率随行数上升',
               'At a few thousand lines per file every change runs on memory '
               'alone, and the odds of breaking something grow with the count.'),
            _clean(fat)[:3], 2, tr('高', 'high'),
            tr('重跑 check：超 1500 行的文件数减少，总行数不应上升',
               're-run check: fewer files over 1500 lines, total lines must not grow'),
            's2', _sev(r)))
    if m.get('artifact_ratio', 0) > 0.9:
        out.append(_sug(
            tr('清产物不是清代码：产物体积已占 %.0f%%，先处理数据与快照',
               'Cleaning artifacts is not cleaning code: artifacts already take '
               '%.0f%% of total size — deal with data and snapshots first')
            % (m['artifact_ratio'] * 100),
            tr('膨胀看起来是代码问题，其实九成是运行产物。先分清这两笔账再谈瘦身',
               'Bloat looks like a code problem; nine times out of ten it is '
               'runtime artifacts. Separate the two ledgers before talking slimming.'),
            [e for e in r.get('evidence') or [] if e.get('kind') == 'artifact_dominant'][:2],
            1, tr('低', 'low'),
            tr('重跑 check：产物体积占比下降，代码行数不变',
               're-run check: artifact share drops, code lines unchanged'),
            's2', _sev(r)))
    return out


def _from_s3(r):
    out = []
    m = r.get('metrics') or {}
    if m.get('cover_rate', 1) < 0.6:
        orph = [e for e in r.get('evidence') or [] if e.get('kind') == 'orphan']
        missing = m.get('files', 0) - m.get('covered', 0)
        out.append(_sug(
            tr('%d 个文件没有任何文档提到过，先给被引用最多的 10 个补一句',
               '%d files are not mentioned in any doc; add one line to the '
               '10 most imported ones first')
            % missing,
            tr('文档覆盖率 %.0f%%，低于 60%%：这些文件能跑，但没人能说清它该不该这么跑',
               'Doc coverage is %.0f%%, below 60%%: these files run, but nobody '
               'can say whether they should run this way.')
            % (m.get('cover_rate', 0) * 100),
            _clean(orph)[:3], 2, tr('低', 'low'),
            tr('重跑 check：文档覆盖率到 60% 以上',
               're-run check: doc coverage above 60%'),
            's3', _sev(r)))
    if m.get('orphans', 0):
        orph = [e for e in r.get('evidence') or [] if e.get('kind') == 'orphan']
        out.append(_sug(
            tr('处置 %d 个孤儿文件：要么接进入口，要么删',
               'Deal with the %d orphan files: wire them into an entry point, or delete them')
            % m['orphans'],
            tr('既不被人 import 也没有入口的文件，谁都不敢删，也没人知道该不该留',
               'Nothing imports them and nothing enters through them: nobody '
               'dares delete them, nobody knows whether they should stay.'),
            _clean(orph)[:3], 2, tr('低', 'low'),
            tr('重跑 check：孤儿文件数下降，工程仍能跑',
               're-run check: fewer orphans and the project still runs'),
            's3', _sev(r)))
    return out


def _from_s5(r):
    out = []
    m = r.get('metrics') or {}
    sw = [e for e in r.get('evidence') or [] if e.get('kind') == 'swallow']
    if sw:
        out.append(_sug(
            tr('把 %d 处「except 后直接 pass」改成至少记一行日志',
               'Turn the %d bare `except: pass` blocks into at least one log line each')
            % m.get('swallow_total', 0),
            tr('异常被吞掉，出错了没有任何痕迹——这是 bug 满天飞却查不到的直接原因',
               'Swallowed exceptions leave no trace when things fail — the direct '
               'reason bugs pile up with nothing to trace them by.'),
            _clean(sw)[:4], 2, tr('低', 'low'),
            tr('重跑 check：静默吞异常从 %d 降下来',
               're-run check: swallowed exceptions drops below %d')
            % m.get('swallow_total', 0),
            's5', _sev(r)))
    if m.get('stale', 0) or m.get('fake_close', 0):
        out.append(_sug(
            tr('清掉 %d 张超期单与 %d 张假关单',
               'Clear %d overdue tickets and %d closed without a run')
            % (m.get('stale', 0), m.get('fake_close', 0)),
            tr('挂了没动的单和没跑回归就关的单，会让工单池失去可信度',
               'Tickets that sit still, and tickets closed without a regression '
               'run, make the whole pool untrustworthy.'),
            [], 1, tr('低', 'low'),
            tr('重跑 check：超期 0／假关 0',
               're-run check: 0 overdue, 0 closed without a run'),
            's5', _sev(r)))
    return out


def _from_s6(r):
    """红线不出建议，只报事实。

    「要不要给这个文件加红线」是人的判断，不是 AI 该派的活：
      - 加错了会变成过度设置（用户第 6 条痛点正是这个）
      - 系统自己提「补红线」，等于 AI 给自己上闸门，然后自己绕过去
    所以这条线只在报告里给数：被 import 最多的 N 个文件里 M 个无保护。
    人看了自己决定加不加。缺保护只报不加。
    """
    return []


BUILDERS = [_from_s1, _from_s2, _from_s3, _from_s5, _from_s6]


def run(root, lines=None, goals=None):
    """出建议单。lines 传进来就复用（省一次扫描），否则现跑。"""
    if lines is None:
        from symptoms import s1_standard, s2_bloat, s3_drift, s5_bug, s6_redline
        lines = [m.run(root) for m in (s1_standard, s2_bloat, s3_drift, s5_bug, s6_redline)]
    by_id = {r['id']: r for r in lines}

    pool = []
    for fn in BUILDERS:
        sid = fn.__name__.replace('_from_', '')
        r = by_id.get(sid)
        if r:
            pool.extend(fn(r))

    # 没有坐标的建议一律丢弃：没有落点的建议是废话，不是建议。
    pool = [s for s in pool if s['evidence'] or s['line'] in ('s5', 's6')]

    # 目标参与排序：给过目标的线按离目标的分差加急。目标变了顺序就变，
    # 不用重新配置任何东西——这是「按目标自我调整」的全部实现，就这三行。
    now_of = {r['id']: r.get('score') for r in lines}
    if goals:
        for s in pool:
            s['urgency'] = round(_urgency(s['line'], now_of.get(s['line']), goals), 3)
            s['score'] = round(s['score'] * s['urgency'], 4)
    pool.sort(key=lambda s: -s['score'])

    # 每条线最多出一条：三条都指向同一个病，等于只给了一个建议。
    picked, seen = [], set()
    for s in pool:
        if s['line'] in seen:
            continue
        seen.add(s['line'])
        picked.append(s)
        if len(picked) >= TOP_N:
            break

    # 差距总表：六条线的目标线与现值，给人看「离目标多远」
    # items 里点名的指标，用点名的数顶掉内建目标——不然报告说「还差 3」，
    # 而用户明明写着「这个我要 0」，两句话打架。
    gaps, overridden = [], 0
    items = goal_items(goals)
    for r in lines:
        for g in r.get('gaps') or []:
            tgt = _match_item(g['metric'], items)
            row = {'line': r['id'], 'name': r['name'],
                   'metric': g['metric'], 'now': g['now'],
                   'target': g['target'], 'label': g['label']}
            tv = S.to_num(tgt)
            if tv is not None:
                row['target'] = tv
                row['from_goal'] = True
                overridden += 1
            row['reached'] = _reached(row['metric'], row['now'], row['target'])
            gaps.append(row)

    return {
        'suggestions': picked,
        'pool_size': len(pool),
        'gaps': gaps,
        'goals_overridden': overridden,
        'goal_view': goal_view(lines, goals),
    }


# ---------------- 建议 → 工单 ----------------

def _detail(s, root):
    """工单正文：为什么 + 验收 + 坐标。三样缺一条，接单的人就得回来问。"""
    o = [tr('为什么：%s', 'why: %s') % s['why'], '',
         tr('验收：%s', 'done when: %s') % s['accept'], '']
    coords = [e for e in (s.get('evidence') or []) if e.get('path')]
    if coords:
        o.append(tr('坐标：', 'where:'))
        for e in coords[:6]:
            o.append('  - %s%s' % (e['path'],
                                   (':%d' % e['line']) if e.get('line') else ''))
        o.append('')
    o.append(tr('来源：%s 体检 · %s 线（杠杆 %s／成本 %s）',
                'source: %s check · line %s (lever %s / cost %s)')
             % (root, s['line'], s['lever'], s['cost']))
    return '\n'.join(o)


def to_tickets(suggestions, root, by='check'):
    """把建议单落成工单。返回 (新建列表, 跳过列表)。

    去重按 code（`tune-<线>`）：同一份建议重跑十次，不该在池子里躺十张单。
    不按标题——标题里带数字（「245 处空壳名」），数字一变就是另一张单。
    只在「未结」的单里比：已经关掉的问题又冒出来，是该重新立单的。
    """
    from lib import tickets as T
    made, skipped = [], []
    root_s = str(root).replace('\\', '/')
    for s in suggestions:
        # 每轮重新读一次池子：T.new 自己会 load/save，外层持有的旧副本
        # 一旦拿去 save，就把刚建的单整个盖掉（seq 会原地打转，单号重复）。
        d = T.load()
        live = {(t.get('code') or '') for t in d.get('tickets') or []
                if t.get('state') not in T.DONE_STATES}
        # 跨前缀去重：这条线已经有一张 check 单了（`check:s1:clone` 之类），
        # 就不再从建议里另立一张——同一件事两张单，人只关一张，另一张永远挂着。
        if ('tune-' + s['line']) in live or any(
                c.startswith('check:%s:' % s['line']) for c in live):
            skipped.append(s['action'])
            continue
        refs = []
        for e in s.get('evidence') or []:
            p = e.get('path')
            if p and p not in refs:
                refs.append(p)
        # 杠杆高 + 成本低的先做，落成工单时高杠杆的记 high：
        # 严重度不是「多急」，是「不做会挡住别的多少活」。
        sev = 'high' if s['score'] >= 0.30 else ('mid' if s['score'] >= 0.12 else 'low')
        t = T.new(
            title=s['action'], kind='tune', severity=sev,
            source='check:tune', code='tune-' + s['line'],
            refs=refs, detail=_detail(s, root_s),
            by=by, page=root_s, project=root_s,
            origin={'kind': 'patrol',
                    'label': tr('体检 · 调优建议', 'check · tuning advice'),
                    'ref': 'check:%s' % root_s},
            block='review',
            block_note=tr('调优建议自动建单，人复核后改 ready 才算接下',
                          'filed automatically from a check; nothing is '
                          'accepted until a human moves it to ready'),
        )
        # 验收命令预填：工单的 verify 字段本来就该在立单时写，
        # 让人接单时不用再想「怎么算修好了」。new() 已保存过一次，
        # 这里补写 verify 要重新读一遍再存，不能复用上面的 d。
        d2 = T.load()
        t2 = T.get(d2, t['id'])
        if t2:
            t2['verify'] = {'cmd': s['accept'], 'last_run': '', 'last_result': ''}
            T.save(d2)
        made.append(t['id'])
    return made, skipped
