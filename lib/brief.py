# -*- coding: utf-8 -*-
"""动手前简报。

规范不是拿来读的，是拿来在动手那一步被检索到的。人不会每次都翻一本手册，
AI 说「我已加载规范」也无从查证；能查证的只有一条：给路径，出简报。

这个模块只回答三个问题：
  这次要改的东西，在名册里是哪一层？（判据 / 抓取件 / 根本没入册）
  这次要改的东西，撞了哪几条红线？
  七条总则里，哪几条真的适用？

三条硬约束：
  1. 内容全部从 criteria.json / redlines.json 生成，一个字不手写。
     规范一旦有第二份抄本，两份迟早说法不同——网页版那次分叉就是教训。
  2. 只列命中的，不列全部。七条总则全铺一遍，等于告诉人「什么都没说」。
  3. 只解释，不判定。这里说「适用」不代表拦截；拦截在 lib/gate.py。
     简报要是敢自己判，就成了第九个官。

为什么不塞历史工单：工单池是「发生过什么」，简报是「这次要注意什么」。
混在一起看，人会把「以前踩过」当成「这次也会踩」，反而看不见眼前的红线。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from lib import common as C
from lib.i18n import is_en, tr

# 判据面：改这些等于改「判什么、怎么判」本身
_CRITERIA_FACE = ('criteria.json', 'redlines.json', '/gov.py',
                  '/lib/', '/officers/')
# 打包与外发面：这些动了一定要过门
_EXPORT_FACE = ('/dist/', '/build/', '/_internal/')
_EXPORT_SUFFIX = ('.spec',)


def _posix(p):
    s = str(p).strip().replace('\\', '/')
    if re.match(r'^[A-Za-z]:/', s) or s.startswith('/'):
        return s.rstrip('/')
    return Path(s).resolve().as_posix().rstrip('/')


def _txt(obj, key, fallback=''):
    """取一条给人读的文本。英文模式优先 `<key>_en`，没有就退回原文。

    与 `C.data_label` 同一个口径：**不硬翻**人写的中文。翻错了比不翻更糟，
    而且下次改中文的人不会想到别处还有一份英文。
    """
    obj = obj or {}
    if is_en():
        return obj.get(key + '_en') or obj.get(key) or fallback
    return obj.get(key) or fallback


def _load_three(cfg=None, redlines=None, criteria=None):
    cfg = cfg if cfg is not None else C.load_verdicts(C.CONFIG_PATH)
    redlines = redlines if redlines is not None else C.load_verdicts(C.REDLINES_PATH)
    criteria = criteria if criteria is not None else C.load_verdicts(C.CRITERIA_PATH)
    return cfg, redlines, criteria


def locate(path, redlines=None):
    """这条路径命中哪些红线条目。

    返回一个条目一条，含配对端。动的是目录时可能命中多条，由调用方截断展示。
    """
    _, redlines, _ = _load_three(redlines=redlines)
    posix = _posix(path)
    hits = []
    for gkey, group in (redlines.get('groups') or {}).items():
        label = C.data_label(group, gkey)
        # root 留空 = 这份清单自己所在的仓库。写成 '' 的话下面会拼出
        # '/symptoms/x.py' 这种不存在的前缀，简报对着真文件报「不在红线内」。
        root = (group.get('root') or C.REDLINES_PATH.parent.as_posix()
                ).replace('\\', '/').rstrip('/')
        for item in group.get('deny') or []:
            lv = item.get('level') or 'advisory'
            for p in item.get('paths') or []:
                q = p.replace('\\', '/')
                fp = q if re.match(r'^[A-Za-z]:/', q) else f'{root}/{q}'
                if C.path_hit(posix, fp):
                    hits.append({
                        'kind': 'deny', 'level': lv, 'group': gkey, 'group_label': label,
                        'id': item.get('id'),
                        'label': C.data_label(item, item.get('id')),
                        'why': _txt(item, 'why'),
                        'paths': [fp], 'other': [],
                        'verdict': (tr('改动即停，须人签放行',
                                                'stop — a human has to sign it off')
                                    if lv == 'absolute'
                                    else tr('只是提示，不拦；知道就好',
                                            'a hint only, not blocked; just so you know')),
                    })
        for pair in group.get('pair') or []:
            plv = pair.get('level') or 'advisory'
            members = [m.replace('\\', '/') for m in (pair.get('members') or [])]
            for m in members:
                if C.path_hit(posix, m):
                    hits.append({
                        'kind': 'pair', 'level': plv, 'group': gkey, 'group_label': label,
                        'id': pair.get('id'),
                        'label': C.data_label(pair, pair.get('id')),
                        'why': _txt(pair, 'why'),
                        'paths': [m], 'other': [x for x in members if x != m],
                        'verdict': (tr('必须同批改；只改一边判「只改了一半」',
                                                'must change as one batch; one side only '
                                                'counts as half a change')
                                    if plv == 'absolute'
                                    else tr('同源文件，改了记得同步；本门不拦',
                                            'same-source files; keep them in sync '
                                            '(this gate does not block)')),
                    })
                    break
    return hits


def _faces(paths, redlines):
    crit = export = sensitive = False
    for p in paths:
        s = p.lower()
        if any(k in s for k in _CRITERIA_FACE):
            crit = True
        if any(k in s for k in _EXPORT_FACE) or s.endswith(_EXPORT_SUFFIX):
            export = True
        for item in (redlines.get('sensitive') or {}).get('paths') or []:
            if C.path_hit(p, str(item).replace('\\', '/')):
                sensitive = export = True
    return crit, export, sensitive


def hit_rules(paths, hits, criteria=None, redlines=None):
    """七条总则里哪几条适用，以及「为什么适用」。

    这张映射是解释，不是新规则——它不改变任何判定，只是把「关我什么事」写出来。
    加一条总则时这里不用改；只有需要新触发条件时才动，且要在 README 里说明。
    """
    _, redlines, criteria = _load_three(criteria=criteria, redlines=redlines)
    crit_face, export_face, sens = _faces(paths, redlines)
    out = []
    for r in criteria.get('total_rules') or []:
        rid, why = r.get('id'), ''
        if rid == 'no-self-rule':
            why = tr('任何改动都适用', 'applies to every change')
        elif rid == 'no-self-pass' and crit_face:
            why = tr('改的是判据或自评材料——自己给自己发合格证',
                     'touching the criteria or self-assessment: grading your own homework')
        elif rid == 'gate-before-irreversible' and hits:
            why = tr('命中红线，属于不可逆出口',
                     'hits a red line: an irreversible exit')
        elif rid == 'no-export-without-gate' and (export_face or sens):
            why = tr('涉及打包 / 外发面', 'touches the packaging / outbound surface')
        if why:
            out.append({'id': rid,
                    'text': (r.get('text_en') if is_en() else None)
                            or r.get('text') or '',
                        'how': r.get('how') or '', 'why': why})
    return out


def map_face(paths, doc=None):
    """这次要改的东西在地图里的影响面：谁引用它、有没有同源副本。

    为什么简报要带这一段：红线回答「准不准改」，地图回答「改了连累谁」。
    名单必然漏——把一套散在 5 份代码里的判据补进红线之前，那份名单上
    一条都没有。关系不会漏：扫一遍就是全部。

    没有地图就返回 None，简报少一段而已——**地图没建不是错误，不报红**。
    这段只陈述事实（入度、同源、同名几份），不判定、不拦截。
    """
    from lib import map as M
    if doc is not None:
        docs = [doc]
    else:
        docs = M.load_all()
    if not docs:
        return None
    rows = []
    used = {}                     # root -> doc，只记这一趟真正查过的图
    for p in paths:
        d = M.doc_for(p, docs) or docs[0]
        used[d.get('root')] = d
        q = M.query(d, p)
        if not q.get('ok'):
            root = (d.get('root') or '').replace('\\', '/').rstrip('/')
            posix = str(p).replace('\\', '/')
            is_abs = bool(re.match(r'^[A-Za-z]:/', posix)) or posix.startswith('/')
            if root and is_abs and not posix.startswith(root + '/'):
                why = (tr('不在已建图的根内（现有多张图：%s）。要查它先 '
                         '`python gov.py map build --target <key>`',
                         'outside every built map root (existing roots: %s). '
                         'build it first: `python gov.py map build --target <key>`')
                       % '、'.join(sorted({(x.get('root') or '?') for x in docs})))
            else:
                why = q.get('why') or tr('地图里没有这个文件', 'not in the map')
            rows.append({'path': str(p), 'found': False, 'why': why})
            continue
        m = q['meta']
        twins_flat = {x for c in q['twins'] for x in c['members']}
        rows.append({
            'path': q['path'], 'found': True,
            'in': m.get('in', 0), 'in_amb': m.get('in_amb', 0),
            'out': m.get('out', 0),
            'n_refs': q['n_imported_by'],
            'n_src': q.get('n_src_files', q['n_imported_by']),
            'refs': [e['src'] for e in q['imported_by'][:6]],
            'twins': [[x for x in c['members'] if x != q['path']] for c in q['twins']],
            # 已经在「逐字节同源」里列过的，不再在「同名」里重复一遍：
            # 同一批文件出现两次，人会以为有两组问题。
            'same_stem': [x for x in q['same_stem']
                          if x != q['path'] and x not in twins_flat],
            'stem_note': q.get('stem_note'),
        })
    # 图旧了要说：下面的入度是按建图那一刻算的，之后的改动不在里面。
    stale = []
    for d in used.values():
        n, sample = M.stale_files(d)
        if n:
            stale.append({'root': d.get('root') or '?',
                          'target': d.get('target') or '',
                          'at': d.get('at') or '', 'n': n, 'sample': sample})
    # 「建于」取这一趟用到的图里最早的那张：混着看两张图时，报最新那张的
    # 时间会让人以为整段都新。
    picked = [d.get('at') or '' for d in used.values()] or \
             [d.get('at') or '' for d in docs]
    return {'at': min(picked) if picked else '',
            'roots': sorted({(d.get('root') or '?') for d in docs}),
            'stale': stale,
            'rows': rows}


def build(paths, cfg=None, redlines=None, criteria=None):
    """结构化简报。面板与网页都吃这份，文本由 render() 生成。"""
    cfg, redlines, criteria = _load_three(cfg, redlines, criteria)
    rows = []
    total = 0
    for p in paths:
        hits = locate(p, redlines=redlines)
        total += len(hits)
        rows.append({'path': _posix(p), 'hits': hits})
    flat = [h for r in rows for h in r['hits']]
    # 同一个红线条目可能被多条路径各命中一次（比如 gov.py 和 lib/common.py
    # 同属「主控与公共层」）。按条目去重，否则同一句话在简报里出现两遍，
    # 人会以为撞了两处。
    seen, uniq = {}, []
    for h in flat:
        k = (h['group'], h['id'])
        if k in seen:
            seen[k]['matched'].append(h['paths'][0])
            continue
        h = dict(h, matched=[h['paths'][0]])
        seen[k] = h
        uniq.append(h)
    rules = hit_rules([r['path'] for r in rows], uniq,
                      criteria=criteria, redlines=redlines)
    n_abs = len([h for h in uniq if h.get('level') == 'absolute'])
    return {
        'at': C.now_iso(),
        'paths': [r['path'] for r in rows],
        'rows': rows,
        'map': map_face([r['path'] for r in rows]),
        'hits': uniq,
        'n_hits': len(uniq),
        'n_abs': n_abs,
        'rules': rules,
        'n_rules_total': len(criteria.get('total_rules') or []),
        # in_redline 只认绝对级：claim 是给「动钱的东西」用的手续。
        # 提示级也要求登记，等于把两级又合回一级。
        'in_redline': n_abs > 0,
    }


def render(paths, cfg=None, redlines=None, criteria=None, limit=12, todo=True):
    """人读的简报。可以直接贴进对话，也可以打出来看。

    todo=False 用于 gate 门内附带：门自己已经给了 claim 提示，
    再贴一遍命令就成了噪声。
    """
    d = build(paths, cfg=cfg, redlines=redlines, criteria=criteria)
    L = [tr('## 动手前简报 · %s', '## Before-you-touch-it brief · %s')
         % d['at'][:16].replace('T', ' '),
         (tr('要改 %d 条路径。', '%d paths to touch.') % len(d['paths'])
          if len(d['paths']) != 1
          else tr('路径：`%s`', 'Path: `%s`') % d['paths'][0]), '']

    if d['hits']:
        shown = d['hits'][:limit]
        n_abs = d['n_abs']
        head = tr('### 命中红线 %d 条（绝对 %d · 提示 %d）',
                  '### %d red lines hit (absolute %d · advisory %d)') % (
            len(d['hits']), n_abs, len(d['hits']) - n_abs)
        if len(d['hits']) > limit:
            head += tr('（只列前 %d 条，缩小到具体文件再看）',
                       ' (first %d shown; narrow to a file to see the rest)') % limit
        L.append(head)
        for h in shown:
            kind = (tr('禁止型', 'deny')
                    if h['kind'] == 'deny' else tr('配对型', 'paired'))
            mark = (tr('绝对', 'absolute') if h.get('level') == 'absolute'
                    else tr('提示', 'advisory'))
            L.append(tr('- **【%s】%s · %s**（%s）', '- **[%s] %s · %s** (%s)')
                     % (mark, h['group_label'], h['label'], kind))
            if h['kind'] == 'pair' and h['other']:
                L.append(tr('  - 配对端（必须同批改）：',
                            '  - paired side (must change in the same batch):'))
                for o in h['other']:
                    L.append(f'    - `{o}`')
            if h['why']:
                L.append(tr('  - 为什么：%s', '  - why: %s') % h['why'])
            L.append(tr('  - 判定：%s', '  - verdict: %s') % h['verdict'])
    else:
        L.append(tr('### 命中红线 0 条', '### No red line hit'))
        L.append(tr('不在红线内——但那不等于可以随便改，总则仍然适用。',
                    'Not behind a red line — which does not mean touch it freely; '
                    'the standing rules still apply.'))

    L.append('')
    if d.get('map') and d['map'].get('rows'):
        mf = d['map']
        mt = (mf.get('at') or '')[:16].replace('T', ' ')
        L.append(tr('### 影响面（系统地图%s）', '### Blast radius (system map%s)')
                 % (tr(' · 建于 ', ' · built ') + mt if mt else ''))
        # 过期提示放在数字前面：先说「这段不可全信」，再给数字。
        for s_ in (mf.get('stale') or []):
            eg = tr('、', ', ').join(f'`{x}`' for x in s_['sample'])
            more = '…' if s_['n'] > len(s_['sample']) else ''
            cmd = 'python gov.py map build'
            if s_.get('target'):
                cmd += ' --target ' + s_['target']
            L.append(tr('- **这张图已过期**：建图之后又有 %d 个 `.py` 在 `%s` 下被改过或新增'
                        '（%s%s）。下面的入度是建图那一刻的账，之后的改动不在里面 → `%s`',
                        '- **This map is stale**: %d .py files under `%s` were changed '
                        'or added after the build (%s%s). The in-degrees below are as '
                        'of the build; later edits are not in them → `%s`')
                     % (s_['n'], s_['root'], eg, more, cmd))
        for r in mf['rows']:
            if not r['found']:
                L.append(tr('- `%s`　%s', '- `%s`  %s')
                         % (r['path'], r.get('why') or tr('地图里没有', 'not in the map')))
                continue
            n = r['in'] + r['in_amb']
            who = r.get('n_src') or n
            if r['in_amb']:
                L.append(tr('- `%s`　**%d 个文件引用它**（引用边 %d 条，其中 %d 条落在'
                            '同名多份上，落点由 sys.path 定）',
                            '- `%s`  **imported by %d file(s)** (%d edges, %d of them land '
                            'on same-name copies — which one wins depends on sys.path)')
                         % (r['path'], who, n, r['in_amb']))
            else:
                L.append(tr('- `%s`　**%d 个文件引用它**，改它要一起看',
                            '- `%s`  **imported by %d file(s)** — change them together')
                         % (r['path'], who))
            if r['refs']:
                L.append(tr('  - 其中：', '  - including: ')
                         + tr('、', ', ').join(f'`{x}`' for x in r['refs']))
            for tw in r['twins']:
                L.append(tr('  - **逐字节同源**（改一份就得改全组）：',
                            '  - **byte-identical** (touch one, touch the group): ')
                         + tr('、', ', ').join(f'`{x}`' for x in tw))
            if r['same_stem']:
                note = r.get('stem_note') or {}
                tail = ''
                if note.get('kind') == 'namesake':
                    tail = tr('　已定性为同名异物：%s', '  decided: same name, different '
                              'things — %s') % (note.get('why')
                                                or tr('不是同一样东西', 'not one thing'))
                elif note.get('kind') == 'twin':
                    tail = tr('　双处维护（两侧禁改区，改动必须两处同步）：%s',
                              '  maintained in two places (both behind red lines, '
                              'edits must land in both) — %s') % (note.get('why') or '')
                head = tr('另有 %d 份同名文件', '%d other files share the name') % len(r['same_stem'])
                if not note:
                    head += tr('（内容可能已分裂）', ' (content may have diverged)')
                L.append(tr('  - %s：%s%s', '  - %s: %s%s')
                         % (head,
                            tr('、', ', ').join(f'`{x}`' for x in r['same_stem'][:4]), tail))
        L.append('')

    head = tr('### 适用总则 %d 条', '### Standing rules in play: %d') % len(d['rules'])
    if d['n_rules_total']:
        head += tr('（共 %d 条，只列命中的）', ' (of %d; only the ones that apply)') % d['n_rules_total']
    L.append(head)
    if d['rules']:
        for r in d['rules']:
            L.append(tr('- **%s**　%s', '- **%s**  %s') % (r['id'], r['text']))
            L.append(tr('  - 为什么适用：%s', '  - why it applies: %s') % r['why'])
    else:
        L.append(tr('（这次不涉及需要特别提醒的总则）',
                    '(no standing rule needs flagging for this change)'))

    L.append('')
    first = d['paths'][0]
    if not todo:
        return '\n'.join(L)
    if d['in_redline']:
        L.append(tr('### 这次必须做的', '### What you must do this time'))
        L.append('```')
        L.append(tr('python gov.py claim --by 你的名字 -m "改了什么、为什么" -p "%s"',
                    'python gov.py claim --by your-name -m "what changed and why" -p "%s"')
                 % first)
        L.append('python gov.py gate --action edit --path "%s"' % first)
        L.append('```')
    elif d['hits']:
        L.append(tr('只命中提示级红线：门不拦，不用 claim。改完跑一次 `python gov.py run` '
                    '看连带影响。',
                    'Only advisory red lines hit: the gate does not block and you do '
                    'not need a claim. Run `python gov.py run` afterwards to see what '
                    'else moved.'))
    else:
        L.append(tr('不在红线内：不需要 claim，也不需要过门。',
                    'Not behind a red line: no claim and no gate needed.'))
        L.append(tr('改完跑一次 `python gov.py run` 看有没有连带影响就够了。',
                    'Running `python gov.py run` afterwards is enough to see whether '
                    'anything else moved.'))
    return '\n'.join(L)


def as_json(paths, cfg=None, redlines=None, criteria=None):
    return json.dumps(build(paths, cfg=cfg, redlines=redlines, criteria=criteria),
                      ensure_ascii=False)


# ---------------------------------------------------------------- AGENTS.md

def groups_of(target_key, cfg=None, redlines=None):
    """这个工程自己名下的红线组。

    只取 root 与工程根（或 also_roots）**相等**的组。用「在其之下」会把子工程
    的组一并收进来——父工程能看到子工程的十几条，跟这个工程本身的改动无关，
    人扫两眼就学会跳过这一节了。
    """
    cfg, redlines, _ = _load_three(cfg, redlines)
    t = (cfg.get('targets') or {}).get(target_key) or {}
    roots = [(t.get('root') or '')] + list(t.get('also_roots') or [])
    roots = [r.replace('\\', '/').rstrip('/') for r in roots if r]
    if not roots:
        return []
    out = []
    for gkey, group in (redlines.get('groups') or {}).items():
        groot = (group.get('root') or C.REDLINES_PATH.parent.as_posix()
                 ).replace('\\', '/').rstrip('/')
        if groot in roots:
            out.append((gkey, group))
    return out

AGENTS_MARK = '由治理器生成，勿手改'   # 英文模式下由 tr() 在 agents_block 里换掉  # i18n: ok
BEGIN = '<!-- 治理器:begin'  # i18n: ok
END = '<!-- 治理器:end -->'  # i18n: ok


def agents_block(target_key, cfg=None, criteria=None, redlines=None, level='##'):
    """受管区块。level='##' 用于追加到人工维护的 AGENTS.md 里，
    level='#' 用于整份新建。

    为什么是区块而不是整份文件：工程根上常常已经有一份人工写的 AGENTS.md
    （口径、命令、坑）。整份覆盖会毁掉它，整份放弃则这个工程永远没有治理约定。
    两边共存只有一个办法——划出一段归治理器管。
    """
    cfg, redlines, criteria = _load_three(cfg, redlines, criteria)
    t = (cfg.get('targets') or {}).get(target_key)
    if not t:
        return None
    gov = Path(C.GOV_HOME).as_posix()
    sep = tr('、', ', ')

    denies, hints, pairs = [], [], []
    for gkey, group in groups_of(target_key, cfg=cfg, redlines=redlines):
        groot = (group.get('root') or C.REDLINES_PATH.parent.as_posix()
                 ).replace('\\', '/').rstrip('/')
        for item in group.get('deny') or []:
            rel = []
            for p in item.get('paths') or []:
                q = str(p).replace('\\', '/')
                rel.append(q[len(groot) + 1:] if q.startswith(groot + '/') else q)
            row = (item.get('label') or item.get('id'), sep.join(rel),
                   (item.get('why') or '').strip())
            if (item.get('level') or 'advisory') == 'absolute':
                denies.append(row)
            else:
                hints.append(row)
        for pair in group.get('pair') or []:
            pairs.append(pair.get('label') or pair.get('id'))

    t_goal = (t.get('goal') or '').strip()
    L = [tr('%s %s｜改这个区块不生效，要改就改 %s/criteria.json 与 redlines.json，'
            '确认后重跑 %s', '%s %s | editing this block does nothing; edit '
            '%s/criteria.json and redlines.json instead, then rerun %s')
         % (BEGIN, tr('由治理器生成，勿手改', 'generated by the governor, do not hand-edit'),
            gov, 'python %s/gov.py brief --agents %s -->' % (gov, target_key)),
         '',
         tr('%s 这个工程要什么', '%s What this project is for') % level,
         '',
         t_goal or tr('（未填目标。写在 config.json 的 targets.%s.goal，改它不动判据。）',
                      '(no goal set. Write it at targets.%s.goal in config.json; '
                      'editing that does not touch the criteria.)') % target_key,
         '']

    # 工程规范：条数由判据表决定，不在这里写死——写死一次，加一条原则就得改两处，
    # 然后总有一处忘掉，AGENTS.md 和规范页从此说的不是同一件事。
    prac = (criteria.get('practices') or {}).get('items') or []
    if prac:
        L += [tr('%s 工程规范（%d 条）', '%s Practices (%d)') % (level, len(prac)), '']
        for i, it in enumerate(prac, 1):
            L.append(tr('%d. **%s**　%s', '%d. **%s**  %s')
                     % (i, it.get('name'), it.get('text')))
            if it.get('how'):
                L.append(tr('   - 怎么算做到：%s', '   - what counts as done: %s') % it['how'])
        L.append('')

    L.append(tr('%s 红线', '%s Red lines') % level)
    L.append('')
    if denies:
        L.append(tr('**绝对 %d 条** —— 改动即停，没有登记不放行：',
                    '**%d absolute** — stop on edit; nothing passes without a claim:')
                 % len(denies))
        L.append('')
        for lab, path, why in denies:
            L.append(f'- **{lab}**　`{path}`'.replace('　', tr('　', '  ')))
            if why:
                L.append(tr('  - 为什么：%s', '  - why: %s') % why)
    else:
        if hints or pairs:
            L.append(tr('本工程没有绝对红线——其余条目都是提示级，门不拦，改完请留痕。',
                        'No absolute red line here — the rest are advisory: the gate '
                        'does not block, just leave a trace when done.'))
        else:
            L.append(tr('本工程还没有登记任何红线。',
                        'No red line is registered for this project yet.'))
    L.append('')
    tail = []
    if hints:
        tail.append(tr('%d 条提示级（%s%s）', '%d advisory (%s%s)')
                    % (len(hints), sep.join(h[0] for h in hints[:4]),
                       tr('等', ', …') if len(hints) > 4 else ''))
    if pairs:
        tail.append(tr('%d 组同源配对', '%d paired groups') % len(pairs))
    if tail:
        L.append(tr('另有 ', 'Also ') + sep.join(tail)
                 + tr('：只在简报里提示，门不拦，改完跑一次 `run` 看连带影响。',
                      ': mentioned in the brief only, not blocked; run `run` '
                      'afterwards to see what else moved.'))
        L.append('')

    L += [
        tr('%s 动手前先跑一条', '%s One command before you touch anything') % level,
        '',
        '```',
        'python %s/gov.py brief <path you are about to change>' % gov,
        '```',
        '',
        tr('它只回答两件事：这条路径撞了哪几条红线（分绝对/提示）、总则里哪几条适用。',
           'It answers exactly two things: which red lines this path hits (absolute '
           'vs advisory), and which standing rules apply.'),
        tr('不看这份简报就改绝对红线，等于跳过判据。',
           'Changing an absolute red line without reading this brief is skipping '
           'the criteria.'),
        '',
        tr('%s 三条硬规矩', '%s Three hard rules') % level,
        '',
        tr('1. **绝对红线内的改动，没有登记就停。** 先 `gov.py claim`；'
           '红线本身的增删要在对话里确认才生效。',
           '1. **An absolute red line with no claim: stop.** Run `gov.py claim` '
           'first; adding or removing a red line itself takes a human confirmation.'),
        tr('2. **同源文件必须同批改。** 只改一边判「只改了一半」，'
           '两边改但不一致判「都改了不一致」。',
           '2. **Same-source files change in one batch.** One side only counts as '
           'half a change; both sides but inconsistent counts as diverged.'),
        tr('3. **缺保护只报不加。** 不加校验、不加闸门、不加软否决——要加得先说，由人点头。',
           '3. **Missing protection: report it, do not add it.** No extra checks, '
           'gates or soft vetoes — ask first, let a human decide.'),
        '',
        tr('%s 常用命令', '%s Common commands') % level,
        '',
        '```',
        tr('python %s/gov.py status                  # 全部检查的最新结论',
           'python %s/gov.py status                  # latest verdicts') % gov,
        tr('python %s/gov.py brief <路径>            # 动手前简报',
           'python %s/gov.py brief <path>            # before-you-touch-it brief') % gov,
        tr('python %s/gov.py map query <路径>        # 谁引用它、它引用谁、有没有同源副本',
           'python %s/gov.py map query <path>        # who imports it, what it '
           'imports, copies') % gov,
        tr('python %s/gov.py claim --by 名字 -m "..." -p <路径>',
           'python %s/gov.py claim --by name -m "..." -p <path>') % gov,
        tr('python %s/gov.py gate --action edit --path <路径>',
           'python %s/gov.py gate --action edit --path <path>') % gov,
        tr('python %s/gov.py ticket list             # 工单池',
           'python %s/gov.py ticket list             # the ticket pool') % gov,
        '```',
        '',
        END,
        '']
    return '\n'.join(L)


def agents_md(target_key, cfg=None, criteria=None, redlines=None):
    """整份新建时用：标题 + 受管区块。"""
    cfg, redlines, criteria = _load_three(cfg, redlines, criteria)
    t = (cfg.get('targets') or {}).get(target_key)
    if not t:
        return None
    head = [tr('# %s · 治理约定', '# %s · governance rules') % (t.get('label') or target_key),
            '',
            tr('本文件由治理器维护；手写内容请放在受管区块之外，重跑不会动它们。',
               'This file is maintained by the governor; keep hand-written content '
               'outside the managed block, reruns will not touch it.'),
            '']
    return '\n'.join(head) + '\n' + agents_block(
        target_key, cfg=cfg, criteria=criteria, redlines=redlines, level='##')


def write_agents(target_key, cfg=None, criteria=None, force=False):
    """写入口文件。

    三种情况分开处理，因为它们的「正确做法」完全不同：
      没有文件         → 整份新建
      有受管区块       → 只换区块，外面的人工内容一字不动
      有人工文件无区块 → 追加区块（除非 --force 整份覆盖）
    """
    cfg, redlines, criteria = _load_three(cfg, criteria=criteria)
    t = (cfg.get('targets') or {}).get(target_key)
    if not t:
        return {'ok': False,
                'why': tr('没有登记这个工程：%s', 'no such project registered: %s')
                       % target_key}
    block = agents_block(target_key, cfg=cfg, criteria=criteria, redlines=redlines)
    dst = Path(t['root']) / 'AGENTS.md'

    if not dst.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(agents_md(target_key, cfg=cfg, criteria=criteria,
                                 redlines=redlines),
                       encoding='utf-8', newline='\n')
        return {'ok': True, 'path': dst.as_posix(), 'mode': 'new',
                'why': tr('整份新建', 'written from scratch')}

    old = dst.read_text(encoding='utf-8', errors='replace')
    if BEGIN in old and END in old:
        head, rest = old.split(BEGIN, 1)
        tail = rest.split(END, 1)[1] if END in rest else ''
        # block 自己以换行结尾，tail 也以换行开头。直接相加会每跑一次多一个空行，
        # 于是「内容一致」永远不成立、文件越长越空——这里只留一个换行。
        new = head + block.rstrip('\n') + (tail if tail else '\n')
        if new == old:
            return {'ok': True, 'path': dst.as_posix(), 'mode': 'block',
                    'why': tr('区块内容一致，无需重写',
                              'block already matches; nothing rewritten')}
        dst.write_text(new, encoding='utf-8', newline='\n')
        return {'ok': True, 'path': dst.as_posix(), 'mode': 'block',
                'why': tr('只替换受管区块，人工内容未动',
                          'managed block replaced; hand-written content untouched')}

    if not force:
        dst.write_text(old.rstrip('\n') + '\n\n' + block,
                       encoding='utf-8', newline='\n')
        return {'ok': True, 'path': dst.as_posix(), 'mode': 'append',
                'why': tr('已有 %d 字节人工内容，区块追加到文末',
                          '%d bytes of hand-written content kept; block appended')
                       % len(old.encode('utf-8'))}
    dst.write_text(agents_md(target_key, cfg=cfg, criteria=criteria,
                             redlines=redlines),
                   encoding='utf-8', newline='\n')
    return {'ok': True, 'path': dst.as_posix(), 'mode': 'replace',
            'why': tr('--force：整份覆盖（原内容已丢弃）',
                      '--force: whole file replaced (previous content discarded)')}
