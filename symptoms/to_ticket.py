# -*- coding: utf-8 -*-
"""体检结果 → 工单。检测只负责报，处置一律走工单池。

为什么不让每条线自己建单：
  六条线各写一套建单逻辑，去重规则就会六份，一份改漏就把池子灌满。
  这里统一做三件事：归组、去重、填验收。

归组：按证据的 kind 分。一个 kind 一张单，不按证据条数建单——
      486 处简洁问题建 486 张单，池子当天就废了。单里带计数和前几条坐标。

去重：键用 code（`check:s1:clone`），不用标题。
      标题里带数字（「245 处空壳名」），数字一变就是另一张单，
      跑一周能堆出七张一模一样的单。code 是稳定的，只跟「哪条线的哪类问题」有关。

闭环：单建出来只是开始。关单必须回写判据（`gov.py ticket close --rule`），
      不回写就等于这个问题下次还会以同样的样子回来。

边界：红线（s6）不出单。要不要加红线、加在哪，是人的判断——
      AI 提「给这 10 个文件补红线」等于给自己上闸门，然后自己绕过去。
"""
from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib.i18n import is_en, tr  # noqa: E402

# 每线最多出几张单：出多了人会关掉通知，然后一张都不看。
MAX_PER_LINE = 3

# kind -> 一张单的定义。字段说明：
#   code  去重键的后半段，稳定不变
#   title 标题模板，{n} 是真实问题数，{sample} 是能点开的样例文件名
#   count 真实问题数从 metrics 的哪个字段取。**不能数证据条数**——
#         证据只留前几条给人看，数它会把「36 组克隆」报成「5 组」，
#         这种数字一旦进单，接单的人按 5 组排期，永远修不完。
#   why / accept / kind / sev 同工单字段
SPEC = {  # i18n: ok —— 每个字段中英成对写，取哪句由 _sp() 按语言决定
    's1': {
        'clone': dict(code='clone', count='clone_groups',
                      title='合并 {n} 组克隆函数（{sample}）',
                      title_en='Merge {n} duplicate implementation groups ({sample})',
                      why='同一个实现在多个文件里各有一份，改一处另几处不会跟着变',
                      why_en='the same implementation lives in several files; change one '
                             'and the others will not follow',
                      accept='重跑 check：克隆组数下降',
                      accept_en='re-run check: the number of duplicate groups goes down',
                      kind='tune', sev='high'),
        'shadow': dict(code='shadow', count='shadow_files',
                       title='清掉 {n} 个逐字节相同的影子文件（{sample}）',
                       title_en='Delete {n} byte-identical shadow files ({sample})',
                       why='整文件复制，连改都没改——留着只会让人以为有两份不同的实现',
                       why_en='whole files copied verbatim — keeping them only makes it '
                              'look like there are two implementations',
                       accept='重跑 check：影子文件数归零',
                       accept_en='re-run check: shadow files reach zero',
                       kind='tune', sev='mid'),
        'collision': dict(code='collision', count='name_collisions',
                          title='统一 {n} 处同名不同义（{sample}）',
                          title_en='Reconcile {n} cases of one name, several meanings '
                                   '({sample})',
                          why='同名函数有多个不同实现，读代码的人会当成同一个东西',
                          why_en='one name with several implementations: readers take them '
                                 'for the same thing',
                          accept='重跑 check：同名不同义归零',
                          accept_en='re-run check: name collisions reach zero',
                          kind='tune', sev='high'),
        'c_long_func': dict(code='long-func', count='style_long_func',
                            title='拆开 {n} 个超长函数（{sample}）',
                            title_en='Split {n} oversized functions ({sample})',
                            why='单函数几百行，任何一次改动都只能靠记忆，改错概率随行数上升',
                            why_en='a function of several hundred lines can only be '
                                   'changed from memory; the chance of breaking it grows '
                                   'with every line',
                            accept='重跑 check：超长函数数下降',
                            accept_en='re-run check: the number of oversized functions '
                                      'goes down',
                            kind='tune', sev='mid'),
        'c_deep_nest': dict(code='deep-nest', count='style_deep_nest',
                            title='压平 {n} 处深嵌套（{sample}）',
                            title_en='Flatten {n} deeply nested blocks ({sample})',
                            why='嵌套超过 4 层，条件没法在脑子里展开，改一个分支要重新读整段',
                            why_en='past four levels the conditions stop fitting in your '
                                   'head; touching one branch means re-reading the block',
                            accept='重跑 check：深嵌套数下降',
                            accept_en='re-run check: deep nesting goes down',
                            kind='tune', sev='mid'),
        'c_unused_import': dict(code='unused-import', count='style_unused_import',
                                title='清掉 {n} 处没用到的 import（{sample}）',
                                title_en='Remove {n} unused imports ({sample})',
                                why='文件头挂着一堆没用到的 import，读的人以为都用到了，删哪个都不知道',
                                why_en='a pile of unused imports at the top makes readers '
                                       'assume they matter, and nobody knows which to drop',
                                accept='重跑 check：无用 import 归零',
                                accept_en='re-run check: unused imports reach zero',
                                kind='tune', sev='low'),
        'n_meaningless': dict(code='meaningless-name', count='name_meaningless',
                              title='改掉 {n} 处空壳命名（{sample}）',
                              title_en='Rename {n} placeholder identifiers ({sample})',
                              why='tmp／data／val 这类名字不表达任何东西，读的人必须读完整段才知道它是什么',
                              why_en='names like tmp / data / val say nothing; you have to '
                                     'read the whole block to learn what they are',
                              accept='重跑 check：有命名问题的文件占比下降',
                              accept_en='re-run check: the share of files with naming '
                                        'problems goes down',
                              kind='tune', sev='high'),
        'n_func_case': dict(code='func-case', count='name_func_case',
                            title='统一 {n} 个函数名的写法（{sample}）',
                            title_en='Unify the casing of {n} function names ({sample})',
                            why='同一个工程里两种命名风格混用，靠名字猜不出它是不是同一个东西',
                            why_en='two naming styles in one project: the name no longer '
                                   'tells you whether it is the same thing',
                            accept='重跑 check：命名风格混用归零',
                            accept_en='re-run check: mixed naming styles reach zero',
                            kind='tune', sev='low'),
    },
    's2': {
        'fat_file': dict(code='fat-file', count='fat_files',
                         title='拆开 {n} 个超预算的大文件（{sample}）',
                         title_en='Split {n} files over the size budget ({sample})',
                         why='单文件几千行时，谁都不敢改，改了也不知道影响哪',
                         why_en='past a few thousand lines nobody dares to touch the '
                                'file, and nobody can tell what a change breaks',
                         accept='重跑 check：超预算文件数下降',
                         accept_en='re-run check: the number of over-budget files goes '
                                   'down',
                         kind='tune', sev='high'),
        'artifact_dominant': dict(code='artifact', count=None,
                                  title='处理占比过高的运行产物（{sample}）',
                                  title_en='Deal with the run artifacts that dominate the '
                                           'size ({sample})',
                                  why='体积涨的是数据和快照，不是代码——先分清两笔账再谈瘦身',
                                  why_en='the size comes from data and snapshots, not '
                                         'code — separate the two before slimming down',
                                  accept='重跑 check：产物体积占比下降，代码行数不变',
                                  accept_en='re-run check: the artifact share goes down '
                                            'while the code line count stays the same',
                                  kind='tune', sev='low'),
        # 死代码（2026-12-11 用户令「放在膨胀项下」）。
        # 可清的直接出单；「疑似恒假守卫」不出单——它要人先判「这个值是不是
        # 外部系统送进来的」，机器判不了，出单只会变成人替机器做二次筛选。
        'dead_unreachable': dict(code='dead-unreachable', count=None,
                                 title='清掉 {n} 处不可达语句（{sample}）',
                                 title_en='Remove {n} unreachable statements ({sample})',
                                 why='return／raise 之后还写着代码，那段一次都不会执行，但占着行数让人以为它在生效',
                                 why_en='there is code after a return / raise: it never '
                                        'runs, yet it takes up lines and makes readers '
                                        'think it does something',
                                 accept='重跑 check：不可达语句归零',
                                 accept_en='re-run check: unreachable statements reach zero',
                                 kind='tune', sev='mid'),
        'dead_const_false': dict(code='dead-const-false', count=None,
                                 title='删掉 {n} 处恒不成立的 if／while（{sample}）',
                                 title_en='Delete {n} if / while blocks that can never be '
                                          'true ({sample})',
                                 why='条件是字面量 False 或 0，块里的代码永远是死的',
                                 why_en='the condition is the literal False or 0, so the '
                                        'code inside is dead for good',
                                 accept='重跑 check：恒假条件归零',
                                 accept_en='re-run check: always-false conditions reach zero',
                                 kind='tune', sev='mid'),
        'dead_def': dict(code='dead-def', count='dead_defs',
                         title='处置 {n} 处零引用定义（{sample}）',
                         title_en='Deal with {n} definitions nothing references ({sample})',
                         why='模块级函数／常量全仓没有第二个引用点——要么删，要么是动态调用（那就写清怎么调）',
                         why_en='a module-level function or constant with no second '
                                'reference anywhere — either delete it, or it is called '
                                'dynamically (then write down how)',
                         accept='重跑 check：零引用定义数下降，工程仍能跑',
                         accept_en='re-run check: zero-reference definitions go down and '
                                   'the project still runs',
                         kind='tune', sev='mid'),
    },
    's3': {
        'orphan': dict(code='orphan', count='orphans',
                       title='处置 {n} 个孤儿文件（{sample}）',
                       title_en='Decide what to do with {n} orphan files ({sample})',
                       why='既不被人 import 也没有入口，谁都不敢删，也没人知道该不该留',
                       why_en='nothing imports them and nothing enters through them: '
                              'nobody dares to delete them, nobody knows whether to keep '
                              'them',
                       accept='重跑 check：孤儿文件数下降，工程仍能跑',
                       accept_en='re-run check: orphan files go down and the project '
                                 'still runs',
                       kind='tune', sev='mid'),
        'silent': dict(code='silent', count='silent',
                       title='认领 {n} 个没人记得的文件（{sample}）',
                       title_en='Take ownership of {n} files nobody remembers ({sample})',
                       why='几个月没改过但还在被引用，它的行为没人记得当初为什么这么写',
                       why_en='untouched for months but still imported: nobody remembers '
                              'why it behaves this way',
                       accept='重跑 check：沉默文件数下降',
                       accept_en='re-run check: silent files go down',
                       kind='tune', sev='low'),
        'doc_missing': dict(code='doc-missing', count='doc_missing',
                            title='{n} 个文件没有任何文档提到过（{sample}）',
                            title_en='{n} files that no document ever mentions ({sample})',
                            why='这些文件能跑，但没人能说清它该不该这么跑——这是「对不齐」的物证',
                            why_en='they run, but nobody can say whether they should run '
                                   'this way — that is what "not lined up" looks like',
                            accept='重跑 check：文档覆盖率上升',
                            accept_en='re-run check: documentation coverage goes up',
                            kind='tune', sev='mid'),
        'no_docstring': dict(code='docstring', count='no_docstring',
                             title='{n} 个公开函数没有一句话说明（{sample}）',
                             title_en='{n} public functions with no sentence of '
                                      'explanation ({sample})',
                             why='函数名只说了它叫什么，没说它做什么。看代码的人只能靠读实现反推意图',
                             why_en='the name says what it is called, not what it does; '
                                    'readers have to reverse-engineer the intent',
                             accept='重跑 check：docstring 覆盖率上升',
                             accept_en='re-run check: docstring coverage goes up',
                             kind='tune', sev='mid'),
        'stale_doc': dict(code='stale-doc', count='stale_docs',
                          title='{n} 个模块改了代码但没动文档（{sample}）',
                          title_en='{n} modules whose code changed but whose docs did not '
                                   '({sample})',
                          why='代码变了说明没跟上，文档里写的已经不是现在发生的事',
                          why_en='the code moved on and the docs did not; what they '
                                 'describe is no longer what happens',
                          accept='重跑 check：改了代码没动文档的模块数下降',
                          accept_en='re-run check: the number of modules with stale docs '
                                    'goes down',
                          kind='tune', sev='high'),
    },
    's5': {
        'swallow': dict(code='swallow', count='swallow_total',
                        title='把 {n} 处「except 后直接 pass」改成至少记一行日志（{sample}）',
                        title_en='Turn {n} bare "except: pass" blocks into at least one '
                                 'log line ({sample})',
                        why='异常被吞掉，出错了没有任何痕迹——这是 bug 满天飞却查不到的直接原因',
                        why_en='the exception is swallowed, so a failure leaves no trace — '
                               'that is why bugs are everywhere and untraceable',
                        accept='重跑 check：静默吞异常数下降',
                        accept_en='re-run check: silently swallowed exceptions go down',
                        kind='bug', sev='high'),
        'todo': dict(code='todo', count='todo_total',
                     title='处理 {n} 处 TODO／FIXME 债务（{sample}）',
                     title_en='Work through {n} TODO / FIXME debts ({sample})',
                     why='写代码的人当时知道这里不对，但没写完就放下了',
                     why_en='the author knew it was wrong and stopped before finishing it',
                     accept='重跑 check：TODO 密度下降',
                     accept_en='re-run check: TODO density goes down',
                     kind='bug', sev='mid'),
    },
}

# 根问题优先级。只按数量排，「237 处空壳名」会把「36 组克隆」挤下去——
# 而克隆才是根：名字改对了但实现还是三份，下个月照样分叉。
RANK = {
    'clone': 3, 'collision': 3, 'shadow': 2, 'n_meaningless': 2,
    'c_long_func': 2, 'c_deep_nest': 1.5, 'c_unused_import': 1, 'n_func_case': 1,
    'fat_file': 3, 'artifact_dominant': 1,
    'dead_unreachable': 3, 'dead_const_false': 3, 'dead_def': 2,
    'stale_doc': 3, 'orphan': 2, 'doc_missing': 2, 'no_docstring': 2, 'silent': 1,
    'swallow': 3, 'todo': 2,
}

# 这几类不出单：它们是「单的状态」，不是「要修的活」。
# 给一张挂着没动的单再建一张单，等于在池子里生单，永远关不完。
SKIP_KINDS = {'stale_ticket', 'stale_tune', 'fake_close', 'hub_unprotected',
              'zero_hit', 'long_func',
              # 规则违反不单独出单：具体动作已经挂在 fat_file／artifact 单里，
              # 再建一张「违反了 2 条规则」的单，人得自己再拆一遍。
              'rule_violation',
              # 疑似恒假守卫不出单：它要人先判「这个值是不是外部系统送进来的」，
              # 机器判不了。出成单等于让接单的人替机器做二次筛选。
              'dead_guard'}


def _sp(sp, field):
    """取单模板里的一格。英文缺了就退回中文——宁可读到中文，也不要交一张空标题的单。"""
    if is_en():
        v = sp.get(field + '_en')
        if v:
            return v
    return sp.get(field) or ''


def _sample(evidence):
    """样例说明：取前两个**不同**文件的文件名，给人一个能点开的落点。

    不去重会出现「（gov.py、gov.py）」这种标题：一类问题往往集中在同一个大文件的
    头两处，而括号里的名字是给接单的人点开用的，重复等于没有第二个落点。
    """
    names = []
    for e in evidence:
        p = e.get('path') or ''
        if not p:
            continue
        n = Path(p).name
        if n not in names:
            names.append(n)
        if len(names) >= 2:
            break
    return (tr('、', ', ').join(names) if names
            else tr('见单内坐标', 'see the coordinates inside the ticket'))


def plan(lines, root):
    """从六条线的结果算出「该建哪些单」。不写盘，方便先看。

    返回 [{'code','title','why','accept','kind','severity','refs','detail','line'}]
    """
    out = []
    for r in lines:
        sid = r.get('id')
        specs = SPEC.get(sid) or {}
        if not specs:
            continue
        by_kind = defaultdict(list)
        for e in r.get('evidence') or []:
            k = e.get('kind') or ''
            if k in SKIP_KINDS or k not in specs:
                continue
            by_kind[k].append(e)

        m = r.get('metrics') or {}
        cand = []
        for k, evs in by_kind.items():
            sp = specs[k]
            # 真实问题数从 metrics 取；取不到才退回证据条数（并在单里说清楚）。
            n = m.get(sp['count']) if sp.get('count') else None
            if n is None:
                n = len(evs)
            title = _sp(sp, 'title').format(n=n, sample=_sample(evs))
            cand.append({
                'code': 'check:%s:%s' % (sid, sp['code']),
                'title': title, 'why': _sp(sp, 'why'), 'accept': _sp(sp, 'accept'),
                'kind': sp['kind'], 'severity': sp['sev'],
                'line': sid, 'n': n, 'rank': RANK.get(k, 1),
                'refs': [e['path'] for e in evs if e.get('path')][:12],
                'evidence': evs[:6],
            })
        # 排序 = 根问题优先，再看数量。
        # 只按数量排，「237 处空壳名」会把「36 组克隆」挤下去——而克隆才是根：
        # 名字改对了但实现还是三份，下个月照样分叉。
        cand.sort(key=lambda x: (-x['rank'], -x['n']))
        out.extend(cand[:MAX_PER_LINE])
    return out


def _detail(s, root):
    o = [tr('为什么：%s' % s['why'], 'Why: %s' % s['why']), '',
         tr('验收：%s' % s['accept'], 'Accepted when: %s' % s['accept']), '']
    if s.get('evidence'):
        o.append(tr('坐标（前 %d 条）：' % len(s['evidence']),
                    'Coordinates (first %d):' % len(s['evidence'])))
        for e in s['evidence']:
            if e.get('path'):
                o.append('  - %s%s' % (e['path'],
                                       (':%d' % e['line']) if e.get('line') else ''))
                if e.get('text'):
                    o.append('      %s' % e['text'][:70])
        o.append('')
    o.append(tr('来源：%s 体检 · %s 线' % (root, s['line'].upper()),
                'From: a check run on %s · line %s' % (root, s['line'].upper())))
    o.append('')
    o.append(tr('这条单由体检自动建，只说明「检测到了什么」。要不要修、怎么修，由人复核后决定。',
                'This ticket was filed by a check run. It only says what was detected. '
                'Whether and how to fix it is for a person to decide after review.'))
    return '\n'.join(o)


def create(plans, root, by='check'):
    """按 plan 建单。返回 (新建单号, 跳过说明)。

    去重键是 code：同一类问题重复体检不会重复建单。
    已经关掉的单不算——问题又冒出来，是该重新立单的。

    否决记忆（2026-12-07 加）：人驳回过的建议，只要问题数没明显恶化就不再建单。
    此前 wontfix 属于 DONE_STATES，去重时被排除，下次体检原样再建一张——
    人驳一次，系统当没听见。现在驳回要写理由，理由进记忆，同一 code 不再复活。
    """
    from lib import tickets as T
    from symptoms import thresholds as TH
    root_s = str(root).replace('\\', '/')
    ratio = TH.get('ticket.reject_revive_ratio', 1.2)
    made, skipped = [], []
    for s in plans:
        # 每轮重新读：T.new 自己会 load/save，外层拿旧副本再 save 会把新单盖掉
        d = T.load()
        live = {(t.get('code') or '') for t in d.get('tickets') or []
                if t.get('state') not in T.DONE_STATES}
        if s['code'] in live:
            skipped.append(tr('%s（池里已有同类未结单）' % s['title'],
                              '%s (the pool already has an open ticket of this kind)'
                              % s['title']))
            continue
        mem = T.reject_memory().get(s['code'])
        if mem:
            n0 = mem.get('n_at_reject') or 0
            # n0 为 0 说明驳回时没记下数量（老单），按永久否决处理：
            # 没有基线就没法判「恶化了多少」，此时复活等于无视人的判断。
            if not n0 or s['n'] <= n0 * ratio:
                skipped.append(tr('%s（曾被驳回：%s）'
                                  % (s['title'], (mem.get('why') or '')[:40]),
                                  '%s (rejected before: %s)'
                                  % (s['title'], (mem.get('why') or '')[:40])))
                continue
        t = T.new(
            title=s['title'], kind=s['kind'], severity=s['severity'],
            source='check:%s' % s['line'], code=s['code'],
            refs=s['refs'], detail=_detail(s, root_s),
            by=by, page=root_s, project=root_s,
            # i18n: ok —— 落盘写中文，英文另存 label_en
            origin={'kind': 'patrol', 'label': '体检 · %s 线' % s['line'].upper(),
                    'label_en': 'check · line %s' % s['line'].upper(),
                    'ref': 'check:%s' % root_s},
            # 等复核，不是可动手：体检只负责说清「检测到了什么」，
            # 修不修由人点头。人看完把卡点改成 ready 才算接下这条。
            block='review',
            block_note=tr('体检自动建单，只说明检测结果；人复核后改 ready 才算接下',
                          'filed by a check run; it only reports the detection — a person '
                          'has to review it and set it to ready to take it on'),
        )
        d2 = T.load()
        t2 = T.get(d2, t['id'])
        if t2:
            t2['verify'] = {'cmd': s['accept'], 'last_run': '', 'last_result': ''}
            # 记下建单时的问题数：驳回时它是「恶化多少算复活」的基线，
            # 不记的话下次只能按永久否决处理，人会嫌太死。
            t2['count'] = s['n']
            T.save(d2)
        made.append(t['id'])
    return made, skipped
