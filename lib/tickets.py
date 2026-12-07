# -*- coding: utf-8 -*-
"""工单池。

审计报出来的东西是一次性的：今天报，明天被覆盖，后天重新发现。
工单池把「发现」变成「有状态的待办」，并用一个硬条件卡住关单：
没有登记、没有回归、没有回写规则，就不许关。

五种状态（2026-11-25 取消签单，proposed／signed 两态删掉）：
  fixing     待修：单子建出来就落这里，可以直接动手
  verifying  改完待验
  notaken    没接管：单子走完过流程，但问题没真解决，也没人接过去
  closed     已关（必须满足四条件）
  wontfix    明确不修（必须写理由）

为什么不再有「等签」：建单就是开工。2026-12-02 取消候选池后，巡检与对话的
发现验真通过就直接进池（lib/intake.py）；再签一遍只是把同一个判断写两次。
真正卡质量的是 claim + 回归 + 回写规则，那三道闸留在关单上，一克没松。

为什么要 wontfix 这个状态：
  「评估过、代价可接受」和「根本没发现」是两件事。
  没有这个状态，系统里所有沉默都会退化成后者。

为什么要 notaken（2026-11-22 加）：
  「已关」被读成「已修」，是这套池子最容易骗人的地方——回归跑的是治理器自己的
  冒烟，跟被修的东西没关系，照样能关。真解决的单删掉；没解决的不许装成关了，
  单独记「没接管」：它还是未结项，会一直站在待办里，直到有人真接过去。

为什么关单要三个硬条件：
  保洁和修 bug 的区别不在难度，在可逆性。删错了能重建，改错了会引入新 bug。
  所以修单线的每一单都必须留下三样证据：谁改的、怎么验的、下次怎么防。
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import common as C  # noqa: E402
from lib.i18n import is_en, tr  # noqa: E402
# 显示名统一从 labels 取，这里再导出一次：调用方（intake、面板）拿的是
# tickets.state_label，多跳一层没有意义，反而容易两处各建一张表。
from lib.labels import (BLOCK_ZH, KIND_ZH, OFFICER_ZH, ORIGIN_ZH,  # noqa: E402,F401
                        STATE_ZH, block_label, kind_label, label_of,
                        officer_label, origin_kind_label, state_label, zh_of)

PATH = C.STATE_DIR / 'tickets.json'
# 关单回写的流水。工单里记一句「回写：criteria 某条」等于没记——
# 那张单第二天沉到已关列，谁也翻不到「该给规则加哪一条」。
BACKLOG = C.STATE_DIR / 'rule_backlog.jsonl'
# 复核流水（2026-12-07 加）：体检自动建的单标了「等复核」，此前唯一的动作是
# `block --as ready`——等于「我看过了」，不记谁看、为什么同意。
# 谁在什么时候、按什么理由接下或驳回一条建议，是这套系统最该留的证据。
REVIEW_LOG = C.STATE_DIR / 'review_log.jsonl'
# 否决记忆：驳回过的建议不再重复建单。
# 没有它，wontfix 属于 DONE_STATES，去重时被排除，下次体检会原样再建一张——
# 人驳回一次，系统就当没听见，一周堆出七张一样的单。
REJECT_MEMORY = C.STATE_DIR / 'reject_memory.json'
# 「签单」环节已于 2026-11-25 取消（伙伴：这一步对我没意义）。原因：
# 建单那一刻就已经认下这件事，再签一遍只是把同一个判断写两次；真正拦质量的
# 是后面的 claim + 回归 + 回写，不是这一签。现在建单即「待修（fixing）」，
# 直接开工，少了中间两态。
STATES = ('fixing', 'verifying', 'notaken', 'closed', 'wontfix')
FLOW = {
    'fixing': ('verifying', 'wontfix'),
    'verifying': ('closed', 'fixing'),
    # 关错了要能退回来：单子「已关」而问题还在，这条通路就是给它留的。
    'closed': ('notaken',),
    'notaken': ('fixing', 'verifying'),
    'wontfix': ('notaken',),
}
RULE_TARGETS = ('criteria', 'redlines', 'none')
# 「已结」只算真结的两种；notaken 是未结，别把它并进已结里骗自己。
DONE_STATES = ('closed', 'wontfix')

# 「卡在哪」（2026-11-25 伙伴点头加的）。状态只说走到哪一步，说不出为什么停在那儿：
# 九张单一起显示「待修」时，「我现在就能动手」和「得等人去后台点一下」长得一模一样。
# 这一列只做标注，不新增任何门禁——没标也能开工、能关单，缺标不挡流程。
# review（2026-12-07 加）：体检自动建的单落在这里。
# AI 只负责「检测到了什么」，修不修、怎么修是人点头的事——
# 建单时直接标「可动手」，等于替人做了决定。
# 和人写的单一样，这只做标注：标了 review 也能开工、能关单，缺标不挡流程。
BLOCKS = ('ready', 'review', 'external', 'rule', 'record')
KINDS = ('bug', 'tune')
TUNE_HINTS = ('product-', 'bloat', 'cleanup-', 'mutation-off', 'goal-gap')
_SEVERITY_ORDER = {'high': 0, 'mid': 1, 'low': 2}
_SRC_OFFICER = {'alignwatch': 'align', 'gate': 'guard', 'security': 'security',
                'redline': 'redline', 'tester': 'tester', 'review': 'review',
                'cleaner': 'cleaner', 'align': 'align', 'product': 'product'}


def infer_kind(source='', code='', title=''):
    """没有 kind 字段的老工单靠这条推。宁可猜成 bug：猜错成 tune 会让人
    以为「这条不急」，而默认急的代价只是多看两眼。"""
    s = f'{source} {code} {title}'
    return 'tune' if any(h in s for h in TUNE_HINTS) else 'bug'


def kind_of(t):
    k = (t or {}).get('kind') or ''
    if k in KINDS:
        return k
    return infer_kind(t.get('source'), t.get('code'), t.get('title'))


def by_kind(d, kind):
    return [t for t in (d.get('tickets') or []) if kind_of(t) == kind]


def _roots(cfg=None):
    """工程的根，一个工程可能有多个（接管区 + also_roots）。"""
    cfg = cfg if cfg is not None else (C.load_json(C.CONFIG_PATH, {}) or {})
    out = []
    for key, t in (cfg.get('targets') or {}).items():
        for r in [t.get('root')] + list(t.get('also_roots') or []):
            if r:
                out.append((key, str(r).replace('\\', '/').rstrip('/')))
    return out


def infer_project(refs, cfg=None):
    """按引用路径把工单归到一个工程，取最长匹配的根。

    必须取最长：`work/alpha` 与 `work/beta` 是并列的两个根，用「包含」
    判会把 alpha 的文件算成 beta 的。没有命中就返回空——
    「归不到」比「归错」诚实，页面上单独列成未归属。
    """
    best, best_len = '', -1
    refs = [str(r).replace('\\', '/') for r in (refs or [])]
    for key, root in _roots(cfg):
        if len(root) <= best_len:
            continue
        for s in refs:
            if s == root or s.startswith(root + '/'):
                best, best_len = key, len(root)
                break
    return best


def project_of(t, cfg=None):
    """这条工单属于哪个工程。新单有 project 字段，老单按 refs 现推。"""
    return (t or {}).get('project') or infer_project((t or {}).get('refs') or [], cfg)


def by_project(d, key, cfg=None):
    return [t for t in (d.get('tickets') or []) if project_of(t, cfg) == key]


def origin_of(t):
    """工单来源。老单没有这个字段，按 source 前段补一个「推断」的来源。

    补的时候要标明是推断：把猜的写成记的，比没有来源更坏——
    以后查「这条凭什么立的」，会查到一段没人真的录过的历史。
    """
    o = (t or {}).get('origin') or {}
    if o:
        return o
    src = str((t or {}).get('source') or '').split(':')[0].strip()
    officer = _SRC_OFFICER.get(src, '')
    if officer:
        return {'kind': 'patrol', 'officer': officer,
                'officer_name': officer_label(officer),
                'ref': (t or {}).get('source') or '', 'at': (t or {}).get('opened_at') or '',
                'label': tr(f'巡检 · {officer_label(officer)}（旧单推断）',
                            f'patrol · {officer_label(officer)} (inferred from an old ticket)'),
                'backfilled': True}
    return {'kind': 'manual', 'ref': (t or {}).get('source') or '',
            'at': (t or {}).get('opened_at') or '',
            'label': (tr(f'手记 · {(t or {}).get("opened_by") or "未记"}（旧单推断）',
                         f'note · {(t or {}).get("opened_by") or "unrecorded"} '
                         f'(inferred from an old ticket)')
                      if (t or {}).get('source') in ('', None) else
                      tr(f'手记 · {(t or {}).get("source")}（旧单推断）',
                         f'note · {(t or {}).get("source")} (inferred from an old ticket)')),
            'backfilled': True}


def origin_label(t):
    """来源的显示名。

    老单的 label 是建单时写死的中文，英文模式下不能直接拿它顶上——
    英文报告里冒出一行中文，读的人会以为这工具只翻了一半。
    所以没有 label_en 就按结构化字段现拼一句；新单建单时两种标签一起写。
    """
    o = origin_of(t) or {}
    if not is_en():
        return o.get('label') or '—'
    if o.get('label_en'):
        return o['label_en']
    kind = o.get('kind') or 'manual'
    who = officer_label(o.get('officer') or '') if o.get('officer') else ''
    ref = o.get('ref') or ''
    if kind == 'patrol':
        s = f'patrol · {who or ref or "?"}'
    elif kind in ('dialog', 'review'):
        s = f'{origin_kind_label(kind)} · {ref or "?"}'
    else:
        s = f'note · {ref or o.get("opened_by") or "?"}'
    return s + (' (inferred from an old ticket)' if o.get('backfilled') else '')


def origin_kind(t):
    return (origin_of(t) or {}).get('kind') or 'manual'


def log_rule_back(t, rule, entry, reason, by):
    """把「这次该给规则加哪一条」落成流水，而不是只存进工单里的一句话。"""
    row = {'at': C.now_iso(), 'ticket': t.get('id') or '', 'title': t.get('title') or '',
           'target': rule, 'entry': (entry or '').strip(),
           'reason': (reason or '').strip(), 'by': by or 'human'}
    C.STATE_DIR.mkdir(parents=True, exist_ok=True)
    with open(BACKLOG, 'a', encoding='utf-8', newline='\n') as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + '\n')
    return row


def read_backlog():
    """读关单回写流水：哪一条声称进了判据、哪一条还没。"""
    rows = []
    if BACKLOG.is_file():
        for ln in BACKLOG.read_text(encoding='utf-8', errors='replace').splitlines():
            ln = ln.strip()
            if not ln:
                continue
            try:
                rows.append(json.loads(ln))
            except json.JSONDecodeError:
                continue  # 坏行跳过，不因为一行坏了就整本读不出来
    return rows


def latest_findings():
    """把最近一轮各官的「待人决策」摊平，序号从 1 开始。

    立单必须由人挑——自动转会把审计噪声直接变成待办；
    但「挑」不该是复制粘贴标题、代码和路径，那样人会越挑越少。
    """
    data = C.all_latest()
    rows = []
    for k in C.OFFICER_ORDER:
        d = data.get(k) or {}
        for f in d.get('to_human') or []:
            rows.append({'no': len(rows) + 1, 'officer': k,
                         'officer_name': d.get('name') or k,
                         'level': f.get('level') or '', 'code': f.get('code') or '',
                         'title': f.get('title') or '', 'detail': f.get('detail') or '',
                         'refs': f.get('refs') or []})
    return rows


def _rule_text(target, criteria_text=None):
    """这条回写声称去哪，就读哪个真源。

    原来只读 criteria.json，于是 `--rule redlines` 的条目永远匹配不上、
    一直挂在流水里（T-0104 就是这条）。红线条目落在 `redlines.json` 的
    `rulings`（一条一行，原句照抄），不塞进 `groups.deny` —— 那是判定用的清单，
    别把裁定流水混进去。
    """
    if target == 'criteria' and criteria_text is not None:
        return criteria_text
    p = C.REDLINES_PATH if target == 'redlines' else C.CRITERIA_PATH
    try:
        raw = p.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return ''
    # 原句照抄进 JSON 时引号会被转义（d["date"] 在文件里是 d[\"date\"]），
    # 拿文件原文比 substring 永远不中——T-0121 就这样挂着「待并入」，
    # 而判据里明明已经有那句。所以把解码后的 text/how/entry 一并拼进来。
    try:
        d = json.loads(raw)
    except ValueError:
        return raw
    parts = [raw]
    if isinstance(d, dict):
        for r in d.get('rules') or []:
            if isinstance(r, dict):
                parts.append(str(r.get('text') or ''))
                parts.append(str(r.get('how') or ''))
        for r in d.get('rulings') or []:
            if isinstance(r, dict):
                parts.append(str(r.get('entry') or ''))
    return '\n'.join(parts)


def pending_backlog(criteria_text=None):
    """哪几条回写还没真进真源。

    判定靠「entry 原句是否出现在它声称去的那份文件里」。粗糙，但不需要人再养
    一张「已并入」表——那张表迟早会和判据本身不一致，而没人会去核它。
    """
    out = []
    for r in read_backlog():
        tgt = r.get('target')
        if tgt == 'none':
            continue
        entry = (r.get('entry') or '').strip()
        if entry and entry in _rule_text(tgt, criteria_text):
            continue
        # entry 为空的也算待并入：它压根没写进判据，只是以前被这里跳过，
        # 「待并入 0」于是把纸面回写当成了已并入。
        out.append(r)
    return out


# 单子的结构骨架。字段是陆续加的，恢复一份旧备份、或从异地拷一份 tickets.json
# 进来时，缺字段不是在渲染时才发现的——`close_gaps` 读 `t['fix']`、`show` 读
# `t['decision']`，少一个键就是 KeyError 把整页工单表打空（2026-12-02 实证）。
# 所以在读入口一次补齐：结构由这里定义，下游一律按「字段一定在」写。
_STRUCT = {
    'decision': lambda: {'by': '', 'at': '', 'why': ''},
    'fix': lambda: {'by': '', 'at': '', 'claim': '', 'note': '', 'paths': []},
    'verify': lambda: {'cmd': '', 'last_run': '', 'last_result': ''},
    'rule_back': lambda: {'target': '', 'entry': '', 'reason': ''},
}


def _fill_struct(t):
    for k, make in _STRUCT.items():
        if not isinstance(t.get(k), dict):
            t[k] = make()
    # block 早期存成过字符串（只有一个代码）。读的时候要认它，不然
    # `(t['block'] or {}).get('note')` 这类写法会在老单上 AttributeError。
    b = t.get('block')
    if not isinstance(b, dict):
        t['block'] = {'code': b if isinstance(b, str) and b in BLOCK_ZH else '',
                      'note': '', 'by': '', 'at': ''}
    if not isinstance(t.get('refs'), list):
        t['refs'] = []
    for k in ('source', 'code', 'severity', 'detail', 'page',
              'opened_at', 'closed_at', 'closed_by'):
        if t.get(k) is None:
            t[k] = ''
    return t


def load():
    """读工单池；文件不在就给一份空池，调用方不用判空。"""
    d = C.load_json(PATH) or {}
    d.setdefault('version', 1)
    d.setdefault('seq', 0)
    d.setdefault('tickets', [])
    if not isinstance(d['tickets'], list):
        d['tickets'] = []
    # 手改坏一行（比如把数组写成了字符串）不该让整页读不出来。
    d['tickets'] = [t for t in d['tickets'] if isinstance(t, dict)]
    # project 是后加的字段，早于它的单没写。缺了就按引用路径补——
    # 不补的话，按工程筛选时老单一条都选不出来，人以为那个工程没欠账。
    for t in d['tickets']:
        # 先补结构，再读字段：infer_project 要按 refs 列表遍历，refs 坏成字符串
        # 时会被逐字符迭代，算出一堆假工程名。
        _fill_struct(t)
        if not t.get('project'):
            t['project'] = infer_project(t.get('refs') or [])
        # 来源后加。老单在 load 里补一次并标 backfilled，
        # 免得页面上「来源」一栏对老单永远空着，看着像漏录。
        if not t.get('origin'):
            t['origin'] = origin_of(t)
        # proposed／signed 两态 2026-11-25 已废。在这里迁一次，而不是让每个
        # 显示点都自己 `_norm_state`：迁完之后 list 的「状态」列、页面的
        # state_zh、stats 的计数天然一致。不迁的话同一屏会自相矛盾——
        # 列表写 `proposed`，下面汇总写「待修 1」（2026-12-02 实证）。
        if t.get('state') in ('proposed', 'signed'):
            t['state'] = 'fixing'
        elif not t.get('state'):
            t['state'] = 'fixing'
    return d


def save(d):
    C.save_json(PATH, d)


def get(d, tid):
    if not tid:
        return None
    for t in d['tickets']:
        if str(t.get('id', '')).lower() == str(tid).lower():
            return t
    return None


def done_tickets(limit=800, rec=None):
    """已结的单：池里的和 purge 出去的都算（closed／wontfix）。

    为什么要把流水也读进来：`purge` 会把已关单从 tickets.json 删掉、整单追加到
    `state/deleted_tickets.jsonl`，而 purge 跑得很勤（每天收尾）。只看 load()，
    「同题已处置」这条判据在 purge 之后就瞎了 —— 2026-12-01 六条假候选正是
    从这条路漏回来的。流水只追加，取尾部 limit 条够用（按 id 去重，池里优先）。
    """
    out = {}
    for t in load().get('tickets') or []:
        if (t.get('state') or '') in DONE_STATES:
            out[t.get('id')] = t
    p = Path(rec) if rec else (C.STATE_DIR / 'deleted_tickets.jsonl')
    try:
        lines = p.read_text(encoding='utf-8', errors='replace').splitlines()[-max(1, limit):]
    except OSError:
        lines = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            t = (json.loads(line) or {}).get('t') or {}
        except Exception:            # noqa: BLE001 —— 坏行不该让判重整条失效
            continue
        if (t.get('state') or '') in DONE_STATES and t.get('id'):
            out.setdefault(t['id'], t)
    return list(out.values())


def hard_delete(d, tid, by='human'):
    """从工单池彻底删掉一条，流水写 state/deleted_tickets.jsonl。

    删掉不等于没发生过：事后要能查到这一单曾经存在、谁删的。
    单条删除和批量清理共用这一处，别让两条路的留痕格式分叉。
    """
    t = get(d, tid)
    if not t:
        return None
    d['tickets'] = [x for x in d['tickets'] if x is not t]
    rec = C.STATE_DIR / 'deleted_tickets.jsonl'
    try:
        with open(rec, 'a', encoding='utf-8', newline='\n') as fh:
            fh.write(json.dumps({'t': t, 'by': by or 'human', 'at': C.now_iso()},
                                ensure_ascii=False) + '\n')
    except OSError:
        pass
    return t


def new(title, source='', code='', severity='mid', refs=None,
        detail='', by='human', kind='', page='', project='', origin=None,
        block='', block_note=''):
    """建一张单。去重是调用方的事（见 symptoms/to_ticket.py）。"""
    d = load()
    d['seq'] += 1
    o = dict(origin or {})
    if not o.get('kind'):
        o['kind'] = 'manual'
    if not o.get('label'):
        o['label'] = f'手记 · {by or "未记"}'          # i18n: ok —— 落盘字段写中文
    if not o.get('label_en'):
        # 两种标签一起写：单子是长期存在的，而语言是当下的选择。
        # 只写一种，半年后切语言，历史单的来源就会显示成另一种语言。
        o['label_en'] = f'note · {by or "unrecorded"}'
    if not o.get('at'):
        o['at'] = C.now_iso()
    if not o.get('ref'):
        o['ref'] = source or f'manual:{by or "?"}'
    t = {
        'id': f'T-{d["seq"]:04d}',
        'title': title,
        'kind': kind if kind in KINDS else infer_kind(source, code, title),
        # 来源必须写进单里：patrol/dialog/manual + 具体标识 + 证据。
        'origin': o,
        'source': source,
        # 这条是从哪一页立起来的。没有它，立完单就回不到出问题的那一页，
        # 人只能在六个标签里挨个找。
        'page': page or '',
        # 属于哪个工程。规范页要按工程列工单，没有这个字段就只能靠来源猜，
        # 而「安全官报了一条」根本看不出是哪个工程的事。
        'project': project or infer_project(refs or []),
        'code': code,
        'severity': severity,
        'state': 'fixing',
        'opened_at': C.now_iso(),
        'opened_by': by,
        'refs': refs or [],
        'detail': detail,
        # 2026-11-25 取消签单：建单的人就是认下这条的人（new --by，或巡检
        # 自动建单记 intake）。这里只留一条痕，不再要第二遍签名。
        'decision': {'by': by, 'at': C.now_iso(),
                     'why': '立单即认下（签单环节已取消，2026-11-25）',  # i18n: ok
                     'why_en': 'filing is taking it on (the signature step was removed '
                               'on 2026-11-25)'},
        'fix': {'by': '', 'at': '', 'claim': '', 'note': '', 'paths': []},
        # 卡在哪：只标注，不当门禁用。'' 就是「还没人看出来卡在哪」。
        'block': {'code': block if block in BLOCK_ZH else '',
                  'note': (block_note or '').strip(),
                  'by': by, 'at': C.now_iso()},
        'verify': {'cmd': '', 'last_run': '', 'last_result': ''},
        'rule_back': {'target': '', 'entry': '', 'reason': ''},
        'closed_at': '',
        'closed_by': '',
    }
    d['tickets'].append(t)
    save(d)
    return t


def move(t, to):
    """改一张单的状态；老单里已废的态按 fixing 处理，免得卡死流程。"""
    cur = t.get('state', 'fixing')
    # 兼容 2026-11-25 之前的老单：proposed / signed 两个态已废，读到时按 fixing 处理，
    # 免得一份没迁移干净的 tickets.json 把整条流程卡死。
    if cur in ('proposed', 'signed'):
        cur = 'fixing'
    if to not in FLOW.get(cur, ()):
        allow = tr('、', ', ').join(FLOW.get(cur, ())) or tr('无（终态）', 'none (final state)')
        raise SystemExit(tr(f'!! {t["id"]} 现在是「{state_label(cur)}」，'
                            f'不能直接到「{state_label(to)}」。允许：{allow}',
                            f'!! {t["id"]} is "{state_label(cur)}", and cannot go straight '
                            f'to "{state_label(to)}". Allowed: {allow}'))
    t['state'] = to
    return t


# 占位回归命令。写这种命令等于没验证：它证明解释器能启动，不证明问题修好了。
# T-0001 就是这么关掉的——回归写 `python -c print(1)`，永远 rc=0，
# 而「对齐报告过期」今天还在报。判据写成代码，不再靠人自觉。
_TOY_BODY = re.compile(
    r'^(?:print\s*\([^()]*\)|pass|exit|exit\s*\(\s*0\s*\)|sys\.exit\s*\(\s*0\s*\)'
    r'|assert\s+true|[;\s])*$', re.I)
_TOY_SHELL = re.compile(r'^(?:true|:|exit\s+0|cmd\s*/c\s*exit\s+0)$', re.I)


def is_toy_cmd(cmd):
    """回归命令是不是占位符。真的回归至少要碰一个文件或调一个工具。"""
    s = (cmd or '').strip()
    if not s:
        return False
    if _TOY_SHELL.match(s):
        return True
    body = s
    m = re.search(r'(?:^|\s)-c\s+(.*)$', s)
    if m:
        body = m.group(1)
    body = body.strip().strip('"\'').strip()
    return bool(body) and bool(_TOY_BODY.match(body))


# 分词只有一处实现（common），工单和官员共用一套，免得同一条命令两处拆得不一样。
split_cmd = C.split_cmd


def claim_lookup(claim_id):
    """claim 编号 → 登记条目；不在登记簿里返回 None。

    登记簿路径只认 config.guard.registry 一处（C.claims_registry），
    不能自己拼 state/changes.json——改配置后两边就看不同的流水了。
    """
    cid = (claim_id or '').strip()
    if not cid:
        return None
    for c in C.claims_registry():
        if str(c.get('id') or '') == cid:
            return c
    return None


def claim_state(claim):
    """登记条目 → (是否可用, 说明)。过期的不算可用：守门官也不认。"""
    exp = (claim.get('expires_at') or '').strip()
    if not exp:
        return True, ''
    try:
        if datetime.strptime(exp, '%Y-%m-%dT%H:%M:%S') < datetime.now():
            return False, tr(f'该登记已于 {exp} 过期', f'that claim expired at {exp}')
    except ValueError:
        return True, ''
    return True, ''


def claim_paths_hit(claim, paths):
    """登记覆盖的路径里，有没有一条落在这单声明的改动路径上。"""
    want = [Path(p).as_posix().rstrip('/') for p in (paths or []) if p]
    if not want:
        return True                     # 没声明改动路径，就无从比
    have = [Path(p).as_posix().rstrip('/') for p in (claim.get('paths') or []) if p]
    for w in want:
        for h in have:
            if w == h or w.startswith(h + '/') or h.startswith(w + '/'):
                return True
    return False


def claim_by(claim_id):
    """claim 编号 → 登记人（changes.json 里的 by）。查不到返回空串。"""
    return ((claim_lookup(claim_id) or {}).get('by') or '').strip()


def live_rows():
    """最新一轮里还挂着的待人决策。用来判「单关了，问题是不是真没了」。"""
    out = []
    d = C.LATEST_DIR
    if not d.is_dir():
        return out
    for p in sorted(d.glob('*.json')):
        if p.stem.endswith('.dry'):
            continue
        r = C.load_json(p) or {}
        for f in (r.get('to_human') or []):
            if (f.get('level') or '').upper() not in ('FAIL', 'WARN'):
                continue
            out.append({'officer': r.get('officer') or p.stem,
                        'name': r.get('name') or p.stem,
                        'code': f.get('code') or '',
                        'title': (f.get('title') or '').strip(),
                        'refs': [str(x).replace('\\', '/') for x in (f.get('refs') or [])]})
    return out


def live_conflicts(t, rows=None):
    """这一单指的那条结论，在最新一轮里还在不在。

    不能只按 code 认：红线官一次报 5 条都是 `deny-hint`，只按 code 判，
    关掉一条会被另外四条挡住。所以 code 唯一时直接认，code 不唯一时
    必须标题或引用路径对得上——宁可认不出来，不要认错。
    """
    rows = live_rows() if rows is None else rows
    code = (t.get('code') or '').strip()
    if not code:
        return []
    same = [r for r in rows if r['code'] == code]
    if not same:
        return []
    if len(same) == 1:
        return same
    title = (t.get('title') or '').strip()
    refs = {str(r).replace('\\', '/') for r in (t.get('refs') or [])}
    hit = [r for r in same
           if (title and r['title'] == title) or (refs & set(r['refs']))]
    return hit


def close_gaps(t, live=None):
    """关单三条件。缺一条就不许关——这是修单线唯一的硬约束。

    live 是「最新一轮还在报什么」的预算结果。算整张表时必须传：不传的话
    每条单都自己调 live_rows() 把 state/latest 整个目录重读一遍，几十条单
    就是几十倍读盘（工单页每次刷新都这样）。
    """
    gaps = []
    if not (t['fix'].get('claim') or '').strip():
        gaps.append(tr('没有 claim 登记（改动必须留痕，否则事后证明不了是谁改的）',
                       'no claim on record (a change with no trace cannot be '
                       'attributed afterwards)'))
    if (t['verify'].get('last_result') or '') != 'pass':
        gates = (tr('回归没跑过', 'the regression has never been run')
                 if not t['verify'].get('last_run') else
                 tr(f'回归上次结果 {t["verify"].get("last_result")}',
                    f'the regression last came out {t["verify"].get("last_result")}'))
        gaps.append(gates)
    if is_toy_cmd((t['verify'] or {}).get('cmd')):
        gaps.append(tr(f'回归命令是占位符（{t["verify"]["cmd"]}）：它永远通过，'
                       '证明不了修好了。换成能复现原问题的那条命令',
                       f'the regression command is a placeholder ({t["verify"]["cmd"]}): '
                       'it always passes, so it proves nothing. Use the command that '
                       'reproduces the original problem'))
    rb = t.get('rule_back') or {}
    target = (rb.get('target') or '').strip()
    if target not in RULE_TARGETS:
        gaps.append(tr('没回写规则（criteria / redlines / none 三选一）',
                       'no write-back target (pick one of criteria / redlines / none)'))
    elif target == 'none':
        if not (rb.get('reason') or '').strip():
            gaps.append(tr('回写选了 none 但没写理由',
                           'write-back is none but no reason is given'))
    elif not (rb.get('entry') or '').strip():
        # 只选了去向、没写哪一条 = 纸面回写。backlog 那边见 entry 为空直接跳过，
        # 于是「待并入」显示 0，看着像已并入判据（2026-12-02 实证：T-0122 关单
        # 时用 -m 而不是 --entry，流水里 target=criteria、entry 空，谁都没报）。
        gaps.append(tr('回写只选了去向（%s），没写加哪一条：用 --entry "规则原文"' % target,
                       'write-back names a target (%s) but not the rule itself: '
                       'use --entry "the rule sentence"' % target))
    if not t.get('force'):
        hit = live_conflicts(t, live)
        if hit:
            who = tr('、', ', ').join(sorted({h['name'] for h in hit}))
            gaps.append(tr(f'这条结论在最新一轮里还在（{who} · {hit[0]["title"][:40]}）。'
                           '单可以关，问题没消失——真修掉，或 wontfix 写明代价；'
                           '确认这次关的是别的东西，加 --force',
                           f'this finding is still in the latest round ({who} · '
                           f'{hit[0]["title"][:40]}). The ticket can close, the problem '
                           'has not gone away — fix it for real, or wontfix it and name '
                           'the cost; if you are closing something else, add --force'))
    return gaps


def age_days(t):
    try:
        opened = datetime.fromisoformat(t.get('opened_at') or '')
    except ValueError:
        return None
    return (datetime.now() - opened).total_seconds() / 86400


def age_str(t):
    """页面上的龄期。取不到就写「—」——`None 天` 会被人当成一个真的天数。"""
    n = age_days(t)
    return '—' if n is None else f'{n:.0f}'


def block_of(t):
    """取卡点代码。老单没有这个字段，一律返回空串（显示「—」），不猜。"""
    b = t.get('block') or {}
    code = b.get('code') if isinstance(b, dict) else str(b or '')
    return code if code in BLOCK_ZH else ''


def block_cell(t):
    """列表里那一格。已结的单不再显示卡点——结了的单没有「卡在哪」这回事。"""
    if (t.get('state') or '') in DONE_STATES:
        return '—'
    return block_label(block_of(t)) if block_of(t) else '—'


def _norm_state(t):
    """取状态，老单的 proposed／signed 两态（已废）一律按 fixing 算。

    这里必须收口：stats_kind 直接用 STATE_ZH[键]，一旦把废态留在统计字典里，
    页面一渲染就 KeyError。
    """
    s = t.get('state') or 'fixing'
    return 'fixing' if s in ('proposed', 'signed') else s


def stats(d):
    out = {s: 0 for s in STATES}
    for t in d.get('tickets') or []:
        s = _norm_state(t)
        out[s] = out.get(s, 0) + 1
    return out


def stats_kind(d, kind):
    out = {s: 0 for s in STATES}
    for t in by_kind(d, kind):
        s = _norm_state(t)
        out[s] = out.get(s, 0) + 1
    return out


def open_tickets(d):
    return [t for t in (d.get('tickets') or []) if t.get('state') not in ('closed', 'wontfix')]


# ---------------------------------------------------------------- 命令

def _require(d, tid):
    t = get(d, tid)
    if not t:
        raise SystemExit(tr(f'!! 没有工单 {tid}。先看：gov.py ticket list\n'
                            '   已修／不修的单会当场从池里删除，历史整单在 '
                            'state/deleted_tickets.jsonl（可查关单理由与回写去向）。',
                            f'!! no ticket {tid}. Start with: gov.py ticket list\n'
                            '   Fixed and wontfix tickets are removed from the pool on the '
                            'spot; the full record stays in state/deleted_tickets.jsonl '
                            '(closing reason and write-back target included).'))
    return t


def review_log(limit=200):
    """复核流水，最近 limit 条。面板和 ticket show 都读它。"""
    rows = []
    try:
        if REVIEW_LOG.exists():
            for ln in REVIEW_LOG.read_text(encoding='utf-8').splitlines():
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    rows.append(json.loads(ln))
                except ValueError:
                    continue
    except OSError:
        return []
    return rows[-limit:]


def reject_memory():
    """{code: {why, at, by, n_at_reject, times}}。空 dict 表示没有否决记录。"""
    return C.load_json(REJECT_MEMORY, {}) or {}


def _remember_reject(t, why, by, n):
    """把「这条建议我否了」写进记忆。code 为空就不记——记不住键的记忆等于没有。"""
    code = (t.get('code') or '').strip()
    if not code:
        return False
    d = reject_memory()
    old = d.get(code) or {}
    d[code] = {'why': why, 'at': C.now_iso(), 'by': by,
               'n_at_reject': int(n or 0),
               'times': int(old.get('times') or 0) + 1,
               'title': t.get('title') or old.get('title') or ''}
    C.save_json(REJECT_MEMORY, d)
    return True


def _log_review(t, verdict, why, by):
    try:
        C.STATE_DIR.mkdir(parents=True, exist_ok=True)
        with open(REVIEW_LOG, 'a', encoding='utf-8', newline='\n') as f:
            f.write(json.dumps({
                'at': C.now_iso(), 'tid': t.get('id'), 'code': t.get('code') or '',
                'title': t.get('title') or '', 'verdict': verdict,
                'why': why, 'by': by,
            }, ensure_ascii=False) + '\n')
    except OSError:
        pass


def review_ticket(tid, verdict, why='', by='human'):
    """复核一条体检建议。accept = 人接下这条；reject = 人否决，且记住否决。

    为什么不做成「改卡点」：改卡点只是标签，它表达不了「我看过、我不同意、
    理由是 X」。否决理由不落盘，下个月同一张单再来，人得重新想一遍为什么否。
    """
    if verdict not in ('accept', 'reject'):
        raise SystemExit(tr('!! 复核要给结论：--accept（接下）或 --reject（驳回）',
                            '!! a review needs a verdict: --accept or --reject'))
    why = (why or '').strip()
    if verdict == 'reject' and not why:
        raise SystemExit(tr('!! 驳回必须写理由：-m "为什么这条不该修、代价是什么"',
                            '!! a rejection needs a reason: -m "why this should not be '
                            'fixed, and what it costs"'))
    d = load()
    t = _require(d, tid)
    if (t.get('state') or '') in DONE_STATES:
        raise SystemExit(tr('!! %s 已经结了（%s），复核没有对象' % (tid, state_label(t.get('state'))),
                            '!! %s is already %s — there is nothing left to review'
                            % (tid, state_label(t.get('state')))))
    _log_review(t, verdict, why, by)

    if verdict == 'accept':
        t['block'] = {'code': 'ready',
                      'note': (tr('复核通过：%s' % why, 'review passed: %s' % why)
                               if why else tr('复核通过', 'review passed')),
                      'by': by, 'at': C.now_iso()}
        t['review'] = {'verdict': 'accept', 'why': why, 'by': by,
                       'at': C.now_iso()}
        save(d)
        print(tr('%s 复核通过，卡点改为「可动手」：%s' % (tid, t.get('title') or ''),
                 '%s accepted, stuck-on is now "ready to start": %s'
                 % (tid, t.get('title') or '')))
        if why:
            print(tr('  理由：%s' % why, '  reason: %s' % why))
        print(tr('  下一步：gov.py ticket start %s' % tid,
                 '  next: gov.py ticket start %s' % tid))
        return 0

    # 驳回：先记记忆再走 wontfix（wontfix 会把单从池里删掉）。
    n = t.get('count') or 0
    remembered = _remember_reject(t, why, by, n)
    move(t, 'wontfix')
    t['wontfix'] = {'by': by, 'at': C.now_iso(), 'why': why, 'verdict': 'reject'}
    t['rule_back'] = t.get('rule_back') or {}
    t['rule_back']['reason'] = why
    save(d)
    print(tr('%s 复核驳回：%s' % (tid, t.get('title') or ''),
             '%s rejected: %s' % (tid, t.get('title') or '')))
    print(tr('  理由：%s' % why, '  reason: %s' % why))
    if remembered:
        print(tr('  已记入否决记忆（%s）：同样的问题不再自动建单，'
                 '除非数量涨到当时的 1.2 倍以上' % (t.get('code') or ''),
                 '  recorded in the rejection memory (%s): the same finding will not be '
                 'filed again automatically unless the count grows past 1.2x'
                 % (t.get('code') or '')))
    else:
        print(tr('  这张单没有 code，记不住否决——下次体检还会再建一次',
                 '  this ticket has no code, so the rejection cannot be remembered — '
                 'the next check will file it again'))
    hard_delete(d, tid, by)
    save(d)
    return 0


def cmd(action, tid=None, **kw):
    """工单池的命令行入口：new/pick/list/show/start/run/submit/verify/close 等。"""
    d = load()

    if action in ('list', 'ls'):
        rows = d['tickets']
        want = (kw.get('state') or '').strip()
        if want:
            # 废态参数也认：人按旧文档敲 --state signed，该看到的是「待修」那批。
            want = 'fixing' if want in ('proposed', 'signed') else want
            rows = [t for t in rows if _norm_state(t) == want]
        want_kind = (kw.get('kind') or '').strip()
        if want_kind in KINDS:
            rows = [t for t in rows if kind_of(t) == want_kind]
        want_block = (kw.get('block') or '').strip()
        if want_block:
            # 未结单才有卡点；--block ready 就只留「现在能动手」的。
            rows = [t for t in rows
                    if (t.get('state') not in DONE_STATES) and block_of(t) == want_block]
        if not rows:
            print(tr('工单池是空的。发现要处置的问题时：gov.py ticket new -t "一句话"',
                     'The pool is empty. When something needs handling: '
                     'gov.py ticket new -t "one sentence"'))
            return 0
        if is_en():
            print(f'{"id":8}{"kind":7}{"state":11}{"stuck":24}{"source":22}title')
        else:
            print(f'{"编号":8}{"类":6}{"状态":7}{"卡点":4}{"来源":20}{"标题"}'
                  )                                        # i18n: ok —— 英文表头在上一个分支
        print('-' * 90)
        for t in rows:
            if is_en():
                print(f'{t["id"]:8}{kind_label(kind_of(t)):7}'
                      f'{state_label(_norm_state(t)):11}{block_cell(t):24}'
                      f'{origin_label(t)[:20]:22}{t.get("title", "")[:40]}')
            else:
                print(f'{t["id"]:8}{kind_label(kind_of(t)):5}'
                      f'{state_label(_norm_state(t)):6}'
                      f'{block_cell(t):4}'
                      f'{origin_label(t)[:18]:20}{t.get("title", "")[:40]}')
        print('-' * 90)
        for k in KINDS:
            s = stats_kind(d, k)
            bits = ' / '.join(f'{state_label(x)} {v}' for x, v in s.items() if v)
            print(tr(f'{kind_label(k)}：{bits or "无"}',
                     f'{kind_label(k)}: {bits or "none"}'))
        # 卡点汇总只算未结：结了的单没有「卡在哪」。
        live = open_tickets(d)
        tally = {k: 0 for k in BLOCKS}
        unmarked = 0
        for t in live:
            c = block_of(t)
            if c:
                tally[c] += 1
            else:
                unmarked += 1
        bits = ' / '.join(f'{block_label(k)} {tally[k]}' for k in BLOCKS if tally[k])
        tail = (tr(f'　·　未标 {unmarked} 张（标了才知道哪张今天就能收）',
                   f' · {unmarked} unmarked (marking is how you see what can close today)')
                if unmarked else '')
        print(tr(f'卡点：{bits or "无"}{tail}', f'stuck on: {bits or "none"}{tail}'))
        return 0

    if action == 'audit':
        rows = live_rows()
        bad = []
        # 2026-12-02：关单/不修已当场从池里删除（整单进 deleted 流水）。只遍历
        # d['tickets'] 的话，「已关但结论还在」这条假关单检查就对所有历史单失明——
        # 而它恰是这套东西最该防的错法（关掉单，问题没修）。
        pool = list(d['tickets'])
        have = {x.get('id') for x in pool}
        for t in done_tickets():
            if t.get('id') not in have:
                pool.append(t)
                have.add(t.get('id'))
        for t in pool:
            why = []
            if t.get('state') == 'closed':
                hit = live_conflicts(t, rows)
                if hit:
                    why.append(tr(f'已关但结论还在：{hit[0]["title"][:44]}',
                                  f'closed, but the finding is still there: '
                                  f'{hit[0]["title"][:44]}'))
            if is_toy_cmd((t.get('verify') or {}).get('cmd')):
                why.append(tr(f'回归是占位符：{t["verify"]["cmd"]}',
                              f'the regression is a placeholder: {t["verify"]["cmd"]}'))
            o = origin_of(t)
            if (o.get('kind') or '') not in ORIGIN_ZH or not (o.get('ref') or '').strip():
                why.append(tr('来源不明：origin 缺 kind 或 ref，说不出这条从哪来',
                              'origin unknown: origin has no kind or no ref, so there is '
                              'no saying where this came from'))
            if why:
                bad.append((t, why))
        if not bad:
            print(tr('工单池自检通过：没有假关单，也没有占位回归。',
                     'Pool self-check passed: no fake closures, no placeholder regressions.'))
            return 0
        print(tr(f'工单池自检：{len(bad)} 单可疑',
                 f'Pool self-check: {len(bad)} suspicious ticket(s)'))
        for t, why in bad:
            print(f'  {t["id"]}  {state_label(t["state"])}  {t["title"][:40]}')
            for w in why:
                print(f'      - {w}')
        print(tr('\n处理：真修掉走 verify → close；确实不修，用 gov.py ticket wontfix 写明代价。',
                 '\nWhat to do: fix it for real and go verify → close; if it truly will not '
                 'be fixed, use gov.py ticket wontfix and name the cost.'))
        return 1

    if action == 'pick':
        rows = latest_findings()
        if not rows:
            print(tr('没有待决策的发现。先 gov.py run --live。',
                     'Nothing is waiting on a decision. Run gov.py run --live first.'))
            return 0
        print(tr(f'最新一轮共 {len(rows)} 条待人决策。挑一条立单：gov.py ticket new --pick N',
                 f'{len(rows)} finding(s) waiting on a decision in the latest round. '
                 'Pick one: gov.py ticket new --pick N'))
        for r in rows:
            k = infer_kind(r['officer'], r['code'], r['title'])
            print(f'  {r["no"]:>2}  [{r["level"]}/{kind_label(k)}] '
                  f'{r["officer_name"]} · {r["title"][:52]}')
        return 0

    if action == 'new':
        picked = None
        if kw.get('pick'):
            rows = latest_findings()
            try:
                picked = rows[int(kw['pick']) - 1]
            except (ValueError, IndexError):
                raise SystemExit(tr(f'!! 没有第 {kw["pick"]} 条。先 gov.py ticket pick 看编号。',
                                    f'!! there is no finding #{kw["pick"]}. '
                                    'Run gov.py ticket pick to see the numbers.'))
        # 挑单时无论有没有自带标题，来源/代码/路径都要带过来。
        # 原来条件是 `picked and not kw.get('title')`：面板传了 -t 就整段跳过，
        # 结果从巡检挑来的单记成「手记」，路径也丢了。
        origin = None
        if picked:
            kw['title'] = kw.get('title') or picked['title']
            kw['source'] = kw.get('source') or f'{picked["officer"]}:{picked["code"]}'
            kw['code'] = kw.get('code') or picked['code']
            kw['severity'] = kw.get('severity') if kw.get('severity') != 'mid' \
                else {'high': 'high', 'FAIL': 'high'}.get(picked['level'], 'mid')
            kw['message'] = kw.get('message') or picked['detail'][:400]
            kw['path'] = (kw.get('path') or []) + list(picked['refs'][:3])
            origin = {'kind': 'patrol', 'officer': picked['officer'],
                      'officer_name': picked['officer_name'],
                      'code': picked['code'],
                      'ref': f'{picked["officer"]}:{picked["code"]}',
                      'label': f'巡检 · {picked["officer_name"]}（挑单）',  # i18n: ok
                      'label_en': f'patrol · {picked["officer_name"]} (picked from a round)',
                      'at': C.now_iso(), 'evidence': (picked['detail'] or '')[:400]}
        elif kw.get('source'):
            # 手工 --from 也尽量认出是哪一官，认不出就老实记手记。
            src = str(kw['source']).split(':')[0]
            officer = _SRC_OFFICER.get(src)
            if officer:
                origin = {'kind': 'patrol', 'officer': officer,
                          'officer_name': officer_label(officer),
                          'code': kw.get('code') or '',
                          'ref': kw['source'],
                          'label': f'巡检 · {zh_of(OFFICER_ZH.get(officer, officer))}'
                                   '（手工录入）',          # i18n: ok —— 落盘写中文
                          'label_en': f'patrol · {officer_label(officer)} (entered by hand)',
                          'at': C.now_iso()}
        if not kw.get('title'):
            raise SystemExit(tr('!! 缺标题：gov.py ticket new -t "一句话说清要修什么"'
                                ' 或 gov.py ticket new --pick 3',
                                '!! no title: gov.py ticket new -t "what needs fixing, '
                                'in one sentence" or gov.py ticket new --pick 3'))
        t = new(kw['title'], source=kw.get('source') or '', code=kw.get('code') or '',
                severity=kw.get('severity') or 'mid', refs=kw.get('path') or [],
                detail=kw.get('message') or '', by=kw.get('by') or 'human',
                kind=kw.get('kind') or '', page=kw.get('page') or '',
                origin=origin, block=kw.get('block') or '')
        print(tr(f'已立案 {t["id"]}［{kind_label(t["kind"])}］：{t["title"]}（待修）',
                 f'Filed {t["id"]} [{kind_label(t["kind"])}]: {t["title"]} (open)'))
        if kw.get('block') in BLOCK_ZH:
            print(tr(f'  卡点：{block_label(kw["block"])}',
                     f'  stuck on: {block_label(kw["block"])}'))
        else:
            print(tr('  没写卡在哪。标一下，列表才看得出哪张现在就能收：'
                     f'gov.py ticket block {t["id"]} --as ready|external|rule|record -m "…"',
                     '  No stuck-on note. Mark one so the list shows what can close today: '
                     f'gov.py ticket block {t["id"]} --as ready|external|rule|record -m "…"'))
        print(tr(f'  开工：gov.py ticket start {t["id"]}',
                 f'  start: gov.py ticket start {t["id"]}'))
        return 0

    if action == 'show':
        t = _require(d, tid)
        rb = t.get('rule_back') or {}
        fx = t.get('fix') or {}
        vf = t.get('verify') or {}
        print(f'{t["id"]}  {t["title"]}')
        print(tr(f'  类别：{kind_label(kind_of(t))}（{kind_of(t)}）',
                 f'  kind: {kind_label(kind_of(t))} ({kind_of(t)})'))
        print(tr(f'  状态：{state_label(t["state"])}（{t["state"]}）',
                 f'  state: {state_label(t["state"])} ({t["state"]})'))
        b = t.get('block') or {}
        if t['state'] not in DONE_STATES:
            line = f'  {tr("卡点：", "stuck on: ")}{block_cell(t)}'
            if b.get('note'):
                line += tr('　', ' ') + b['note']
            if b.get('by'):
                line += tr(f'（{b["by"]} @ {b.get("at")}）',
                           f' ({b["by"]} @ {b.get("at")})')
            print(line)
        o = origin_of(t)
        print(tr(f'  来源：{origin_label(t)}（{o.get("kind")} · {o.get("ref") or "—"}）'
                 + ('  [旧单推断]' if o.get('backfilled') else ''),
                 f'  origin: {origin_label(t)} ({o.get("kind")} · '
                 f'{o.get("ref") or "—"})'
                 + ('  [inferred from an old ticket]' if o.get('backfilled') else '')))
        if o.get('officer') or o.get('code'):
            print(tr(f'        官：{o.get("officer_name") or o.get("officer") or "—"}'
                     f'  代码：{o.get("code") or t.get("code") or "—"}',
                     f'        officer: {o.get("officer_name") or o.get("officer") or "—"}'
                     f'  code: {o.get("code") or t.get("code") or "—"}'))
        if o.get('quote'):
            print(tr(f'        原话：{o["quote"]}', f'        quote: {o["quote"]}'))
        v = o.get('verified') or {}
        if v:
            print(tr(f'        机器验真：{v.get("verdict")} @ {v.get("at")}',
                     f'        machine check: {v.get("verdict")} @ {v.get("at")}')
                  + f'  {", ".join(x.get("note", "") for x in v.get("checks") or [])}')
        if o.get('confirmed_by'):
            print(tr(f'        人确认：{o["confirmed_by"]} @ {o.get("confirmed_at")}',
                     f'        confirmed by a person: {o["confirmed_by"]} @ '
                     f'{o.get("confirmed_at")}'))
        days = age_days(t)
        print(tr(f'  开启：{t.get("opened_at")}', f'  opened: {t.get("opened_at")}') +
              (tr(f'（已 {days:.1f} 天）', f' ({days:.1f} days ago)')
               if days is not None else ''))
        if t.get('detail'):
            print(tr(f'  说明：{t["detail"]}', f'  detail: {t["detail"]}'))
        if t['decision'].get('by'):
            dwhy = ((t['decision'].get('why_en') or t['decision'].get('why') or '')
                    if is_en() else (t['decision'].get('why') or ''))
            print(tr(f'  认下：{t["decision"]["by"]} @ {t["decision"].get("at")}'
                     f'  理由：{dwhy}',
                     f'  taken on by: {t["decision"]["by"]} @ '
                     f'{t["decision"].get("at")}  why: {dwhy}'))
        if fx.get('claim'):
            print(tr(f'  改动：{fx["claim"]} @ {fx.get("at")}  （{fx.get("by") or "未记"}）',
                     f'  change: {fx["claim"]} @ {fx.get("at")}  '
                     f'({fx.get("by") or "unrecorded"})')
                  + f'  {fx.get("note") or ""}')
        # 「不修」「没接管」的理由是这两态唯一的实质内容，不打印等于单子上只剩一个状态词。
        wf = t.get('wontfix') or {}
        if wf.get('why'):
            print(tr(f'  不修：{wf["why"]}（{wf.get("by") or "—"} @ {wf.get("at") or "—"}）',
                     f'  wontfix: {wf["why"]} ({wf.get("by") or "—"} @ '
                     f'{wf.get("at") or "—"})'))
        nt = t.get('notaken') or {}
        if nt.get('why'):
            print(tr(f'  没接管：{nt["why"]}（{nt.get("by") or "—"} @ {nt.get("at") or "—"}）',
                     f'  not taken: {nt["why"]} ({nt.get("by") or "—"} @ '
                     f'{nt.get("at") or "—"})'))
        if vf.get('cmd'):
            print(tr(f'  回归：{vf["cmd"]}  上次 {vf.get("last_run") or "未跑"} → '
                     f'{vf.get("last_result") or "—"}',
                     f'  regression: {vf["cmd"]}  last run '
                     f'{vf.get("last_run") or "never"} → '
                     f'{vf.get("last_result") or "—"}'))
        if rb.get('target'):
            print(tr(f'  回写：{rb["target"]} {rb.get("entry") or ""} {rb.get("reason") or ""}',
                     f'  write-back: {rb["target"]} {rb.get("entry") or ""} '
                     f'{rb.get("reason") or ""}'))
        gaps = close_gaps(t)
        if t['state'] == 'verifying' and gaps:
            print(tr('  还差（不能关）：', '  still missing (cannot close):'))
            for g in gaps:
                print(f'    - {g}')
        return 0

    t = _require(d, tid)

    if action == 'block':
        # 只标注，不改状态、不挡开工。要的是「为什么停在这儿」，不是再一道关。
        code = (kw.get('block') or '').strip()
        if code not in BLOCK_ZH:
            raise SystemExit(tr('!! 卡点只有四种：'
                                + '、'.join(f'{k}（{label_of(v)}）'
                                            for k, v in BLOCK_ZH.items()),
                                '!! stuck-on takes one of: '
                                + ', '.join(f'{k} ({label_of(v)})'
                                            for k, v in BLOCK_ZH.items())))
        note = (kw.get('message') or '').strip()
        if not note:
            raise SystemExit(tr('!! 必须写一句卡在哪（等谁做什么、缺哪样东西）：-m "…"',
                                '!! say what it is stuck on (who must do what, what is '
                                'missing): -m "…"'))
        t['block'] = {'code': code, 'note': note,
                      'by': kw.get('by') or 'ai', 'at': C.now_iso()}
        save(d)
        print(tr(f'{t["id"]} 卡点记为「{block_label(code)}」：{note}',
                 f'{t["id"]} stuck-on set to "{block_label(code)}": {note}'))
        return 0

    if action == 'sign':
        # 2026-11-25 取消签单（伙伴：「这个环节对我没什么意义」）。
        # 保留这个入口只为给老脚本一句人话，不再改任何状态——绝不半签半不签。
        print(tr(f'{t["id"]} 不需要签单：单子建出来就是「{state_label(t.get("state"))}」。'
                 f'直接开工：gov.py ticket start {t["id"]}',
                 f'{t["id"]} needs no signature: a ticket is "{state_label(t.get("state"))}" '
                 f'from the moment it is filed. Start here: '
                 f'gov.py ticket start {t["id"]}'))
        return 0

    if action == 'start':
        # 单子建出来就是「待修」（签单已取消），所以这条命令对刚立的单是空操作。
        # 不能硬 move：move 只认 FLOW 里登记过的转换，fixing→fixing 不在其中，
        # 会抛「现在是待修，不能直接到待修」——而 new 的收尾提示写着
        # 「开工：gov.py ticket start」，等于每条新单照做就报一次错（2026-12-02 实证）。
        if t.get('state') == 'fixing':
            print(tr(f'{t["id"]} 已经是「待修」，直接改就行。改完先登记：'
                     f'gov.py claim -m "改了什么" --impact "影响面" --ran "实跑" -p 路径',
                     f'{t["id"]} is already open — just make the change. Claim it first: '
                     f'gov.py claim -m "what changed" --impact "blast radius" '
                     f'--ran "what you ran" -p path'))
            return 0
        move(t, 'fixing')
        save(d)
        print(tr(f'{t["id"]} 开始改。改完先登记：gov.py claim -m "改了什么" '
                 f'--impact "影响面" --ran "实跑" -p 路径',
                 f'{t["id"]} is open. Claim the change when you are done: '
                 f'gov.py claim -m "what changed" --impact "blast radius" '
                 f'--ran "what you ran" -p path'))
        return 0

    if action == 'run':
        # 「开始跑」：有回归命令就真跑，没有就置为在改。
        # 把这条判断放在这里、而不是面板里，是为了让命令行和面板对同一件事说法一致。
        cmdline = (t['verify'].get('cmd') or '').strip()
        if t['state'] in ('proposed', 'signed'):
            t['state'] = 'fixing'          # 老单兼容，状态机里这两态已废
        if not cmdline:
            save(d)
            print(tr(f'{t["id"]} 没有绑定回归命令，已置为在改（fixing）。'
                     f'要能跑，先登记：gov.py ticket verify {t["id"]} --cmd "..."',
                     f'{t["id"]} has no regression command, so it is just open (fixing). '
                     f'To make it runnable, bind one: '
                     f'gov.py ticket verify {t["id"]} --cmd "..."'))
            return 0
        print(tr(f'{t["id"]} 正在跑：{cmdline}', f'{t["id"]} running: {cmdline}'))
        rc, out, how = C.run_cmd(cmdline, cwd=C.GOV_HOME, timeout=1800)
        if how:
            print(tr(f'  起法：{how}', f'  launched as: {how}'))
        t['verify']['last_run'] = C.now_iso()
        t['verify']['last_result'] = 'pass' if rc == 0 else 'fail'
        if t['state'] == 'fixing':
            move(t, 'verifying')
        save(d)
        print(out[-2000:])
        print(tr(f'结果：{"通过" if rc == 0 else "失败"}（rc={rc}）',
                 f'Result: {"pass" if rc == 0 else "fail"} (rc={rc})'))
        return 0

    if action == 'delete':
        t = hard_delete(d, tid, kw.get('by') or 'human')
        if not t:
            raise SystemExit(tr(f'!! 没有工单 {tid}', f'!! no ticket {tid}'))
        save(d)
        rec = C.STATE_DIR / 'deleted_tickets.jsonl'
        print(tr(f'{tid} 已从工单池删除：{t.get("title")}',
                 f'{tid} deleted from the pool: {t.get("title")}'))
        print(tr(f'  流水留在 {rec.as_posix()}',
                 f'  the record stays in {rec.as_posix()}'))
        return 0

    if action == 'submit':
        claim = (kw.get('claim') or '').strip()
        if not claim:
            raise SystemExit(tr('!! 缺 claim 编号：先跑 gov.py claim 拿编号，'
                                '再 --claim cXXXXXX。没有登记不算改完。',
                                '!! no claim id: run gov.py claim first, then '
                                '--claim cXXXXXX. Without a claim the change is not done.'))
        # 编号必须真在登记簿里。以前只查非空，等于这段留痕可以手写成任何字符串，
        # 事后拿它去 changes.json 对不上任何改动——三样证据里的「谁改的」就是假的。
        rec = claim_lookup(claim)
        if not rec:
            raise SystemExit(tr(
                f'!! 登记簿里没有 {claim}。\n'
                '   先登记再交：gov.py claim -m "改了什么" --impact "影响面" '
                '--ran "实跑" -p 路径\n'
                '   也可能是编号抄错，照登记簿里的 id 核一遍。',
                f'!! no {claim} in the claim registry.\n'
                '   Claim first, then submit: gov.py claim -m "what changed" '
                '--impact "blast radius" --ran "what you ran" -p path\n'
                '   Or the id was copied wrong — check it against the registry.'))
        ok, why = claim_state(rec)
        if not ok:
            raise SystemExit(tr(f'!! {claim} 不能用来交单：{why}。\n'
                                '   过期登记守门官也不认，重新 claim 一次再提交。',
                                f'!! {claim} cannot be used to submit: {why}.\n'
                                '   The gate officer does not accept an expired claim '
                                'either — claim again, then submit.'))
        paths = kw.get('path') or []
        if paths and not claim_paths_hit(rec, paths):
            # 不挡：一单可能同时改了登记范围外的东西，挡了会逼人把真改动拆单。
            print(tr(f'  ! 登记 {claim} 覆盖的路径不含 {paths}——'
                     '守门官会把这部分算成未登记改动。',
                     f'  ! claim {claim} does not cover {paths} — the gate officer will '
                     'count that part as an unclaimed change.'))
        if t['state'] == 'signed':
            t['state'] = 'fixing'          # 老单兼容，签单环节已废
        move(t, 'verifying')
        # 面板提交不带 --by（只有一个 claim 输入框），不补就等于这单「谁改的」空着，
        # 而 claim 编号本身就是 changes.json 里的登记号——按它反查登记人，比留空诚实。
        by = (kw.get('by') or '').strip() or claim_by(claim) or '未记'   # i18n: ok
        t['fix'] = {'by': by, 'at': C.now_iso(), 'claim': claim,
                    'note': kw.get('message') or '', 'paths': paths}
        save(d)
        print(tr(f'{t["id"]} 已提交待验（{by}）。'
                 f'回归：gov.py ticket verify {t["id"]} --cmd "..." --run',
                 f'{t["id"]} submitted for verification ({by}). Regression: '
                 f'gov.py ticket verify {t["id"]} --cmd "..." --run'))
        return 0

    if action == 'verify':
        if t['state'] not in ('verifying', 'fixing'):
            raise SystemExit(tr(f'!! {t["id"]} 现在是{state_label(t["state"])}，'
                                '还没到验证阶段',
                                f'!! {t["id"]} is {state_label(t["state"])} — '
                                'not at the verification stage yet'))
        cmdline = (kw.get('cmd') or '').strip() or (t['verify'].get('cmd') or '').strip()
        if not cmdline:
            raise SystemExit(tr('!! 缺回归命令：--cmd "python tools/xxx.py"',
                                '!! no regression command: --cmd "python tools/xxx.py"'))
        if is_toy_cmd(cmdline):
            raise SystemExit(tr(
                f'!! 「{cmdline}」不算回归：它永远通过，复现不了原问题。\n'
                '   写一条真能判的，例如 python tools/xxx.py --check，'
                '修好前 rc!=0、修好后 rc==0。',
                f'!! "{cmdline}" is not a regression: it always passes, so it cannot '
                'reproduce the original problem.\n'
                '   Write one that can actually decide, e.g. '
                'python tools/xxx.py --check: rc!=0 before the fix, rc==0 after.'))
        t['verify']['cmd'] = cmdline
        if kw.get('run'):
            rc, out, how = C.run_cmd(cmdline, cwd=C.GOV_HOME, timeout=900)
            t['verify']['last_run'] = C.now_iso()
            t['verify']['last_result'] = 'pass' if rc == 0 else 'fail'
            print(tr(f'回归 {"通过" if rc == 0 else "失败"}（rc={rc}',
                     f'Regression {"pass" if rc == 0 else "fail"} (rc={rc}')
                  + (tr(f'，起法 {how}', f', launched as {how}') if how else '')
                  + tr('）', ')'))
            print(out[-500:])
        else:
            t['verify']['last_run'] = C.now_iso()
            t['verify']['last_result'] = 'recorded'
            print(tr('已登记回归命令，未执行。加 --run 真跑一遍。',
                     'Regression command recorded, not run. Add --run to actually run it.'))
        if t['state'] == 'fixing':
            move(t, 'verifying')
        save(d)
        return 0

    if action == 'close':
        # 重复关单是人最常见的误操作（尤其是关完顺手再敲一遍），
        # 直接 move 会抛「已关不能直接到已关」——那句话读起来像状态机坏了。
        if t.get('state') == 'closed':
            print(tr(f'{t["id"]} 已经关过了（{t.get("closed_at") or "—"}，'
                     f'{t.get("closed_by") or "—"}）。不用再关。',
                     f'{t["id"]} is already closed ({t.get("closed_at") or "—"}, '
                     f'{t.get("closed_by") or "—"}). Nothing left to do.'))
            return 0
        rule = (kw.get('rule') or '').strip()
        if rule not in RULE_TARGETS:
            raise SystemExit(tr('!! 关单必须回答「这次给规则加哪一条」：'
                                '--rule criteria|redlines|none，'
                                '选 none 要加 --reason "为什么不加"',
                                '!! closing has to answer "which rule does this add": '
                                '--rule criteria|redlines|none, and none needs '
                                '--reason "why no rule"'))
        t['rule_back'] = {'target': rule, 'entry': kw.get('entry') or '',
                          'reason': kw.get('reason') or ''}
        # force 只放开「结论还在」这一条，不放开登记/回归/回写三条硬门槛。
        t['force'] = bool(kw.get('force'))
        gaps = close_gaps(t)
        t.pop('force', None)   # 不落盘：留一个 force=true 在单上，下次关就不用再问自己
        if gaps:
            save(d)
            print(tr('!! 关不了，还差：', '!! cannot close yet, still missing:'))
            for g in gaps:
                print(f'   - {g}')
            return 2
        move(t, 'closed')
        t['closed_at'] = C.now_iso()
        t['closed_by'] = kw.get('by') or 'human'
        save(d)
        log_rule_back(t, rule, kw.get('entry'), kw.get('reason'), t['closed_by'])
        print(tr(f'{t["id"]} 已关。回写去向：{rule} {kw.get("entry") or ""}',
                 f'{t["id"]} closed. Write-back target: {rule} '
                 f'{kw.get("entry") or ""}'))
        if rule != 'none':
            print(tr('  已记入待并入流水：gov.py backlog。',
                     '  Recorded in the merge queue: gov.py backlog.'))
            print(tr('  真写进判据才算完，否则关的是纸面。',
                     '  It is only done once it is in the criteria; '
                     'otherwise you closed paper.'))
        # ★2026-12-02 用户令：修完的单不再留在池子里等 purge，关单当场归档。
        #   删掉≠没发生过：整单（含 rule_back／closed_at）进 deleted_tickets.jsonl，
        #   `done_tickets()` 仍从流水读到它，判重不会因此复活。
        hard_delete(d, t['id'], kw.get('by') or 'human')
        save(d)
        print(tr('  已从工单池删除（流水 state/deleted_tickets.jsonl）',
                 '  Removed from the pool (record in state/deleted_tickets.jsonl)'))
        return 0

    if action == 'notaken':
        # 「没接管」不是关单：单子还在待办里，只是承认没人真接过。
        # 所以只要求一句话说清「哪一段没解决」，不要求 claim / 回归 / 回写——
        # 那三样是关单的门槛，用它卡「没接管」等于逼人回去走假关单。
        why = (kw.get('message') or '').strip()
        if not why:
            raise SystemExit(tr('!! 没接管必须写清哪一段没解决：-m "…"',
                                '!! "not taken" needs a note on what is still unsolved: '
                                '-m "…"'))
        t = _require(d, tid)
        move(t, 'notaken')
        t['notaken'] = {'by': kw.get('by') or 'human',
                        'at': C.now_iso(), 'why': why}
        # 之前关过的单退回来：旧的关单时点留在记录里，但不能再挂在 closed_at 上
        # 冒充现状——页面上读到「已关 18:31」就会当成已经处理完。
        if t.get('closed_at'):
            t['notaken']['was_closed_at'] = t['closed_at']
            t['notaken']['was_closed_by'] = t.get('closed_by') or ''
            t['closed_at'] = ''
            t['closed_by'] = ''
        save(d)
        print(tr(f'{t["id"]} 记为「没接管」：{why}',
                 f'{t["id"]} marked "not taken": {why}'))
        print(tr('  它仍是未结项，会一直留在待办里；真解决后走正常开工—回归流程。',
                 '  It stays open and stays on the list; once it is really solved, '
                 'go through the normal start → verify flow.'))
        return 0

    if action == 'wontfix':
        if not (kw.get('message') or '').strip():
            raise SystemExit(tr('!! 不修必须写理由：-m "为什么不修、代价是什么"',
                                '!! wontfix needs a reason: -m "why not, and what it '
                                'costs"'))
        move(t, 'wontfix')
        t['rule_back'] = t.get('rule_back') or {}
        t['rule_back']['reason'] = kw['message']
        # 处置时点必须落在单上。候选线的 `_done_at` 靠它判「同题已处置」——
        # 不记的话，直接 fixing→wontfix 的单没有任何时间戳，那条判据判成
        # 「没处置」，同一条候选每天重新进池，人得每天再驳一遍（2026-12-02 实证）。
        t['wontfix'] = {'by': kw.get('by') or 'human', 'at': C.now_iso(),
                        'why': kw['message']}
        save(d)
        print(tr(f'{t["id"]} 标记不修：{kw["message"]}',
                 f'{t["id"]} marked wontfix: {kw["message"]}'))
        # ★2026-12-02 用户令：不修的单也当场归档，不留在池子里等 purge。
        #   `wontfix.why`／`at` 随整单进流水，`_done_at` 仍能判「同题已处置」。
        hard_delete(d, t['id'], kw.get('by') or 'human')
        save(d)
        print(tr('  已从工单池删除（流水 state/deleted_tickets.jsonl）',
                 '  Removed from the pool (record in state/deleted_tickets.jsonl)'))
        return 0

    raise SystemExit(tr(f'!! 不认识的工单动作：{action}'
                        '（new / list / show / block / start / submit / verify / '
                        'close / wontfix）',
                        f'!! unknown ticket action: {action} (new / list / show / block / '
                        'start / submit / verify / close / wontfix)'))
