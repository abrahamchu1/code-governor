# -*- coding: utf-8 -*-
"""巡检与对话里发现的问题，验真之后**直接进工单池**（2026-12-02 取消候选池）。

为什么不再有候选池：
  两段式（候选 → 人点头 → 工单）的代价是积压。2026-12-02 12:27 查出来 9 条候选
  从 12-01 23:13 躺到次日中午没人点头，其中 6 条 high——里面就有「主进程崩溃第三次」
  「隔夜押宝整档空转」。人不会每天按时点，池子只会越拖越长，最后等于没有。
  所以改成一段式：发现 → 验真 → 直接建单，全库只有一个工单池。

那什么挡噪声（原来的「人点头」换成了三条机器判据，缺一条就会灌爆）：
  1 验真：结论还在不在最新一轮、引用路径还在不在、有没有同题未结单、
    同题是不是已经处置过；
  2 指纹：同一件事只建一张单。指纹 = 来源 + code + 去数字标题，
    巡检每 30 分钟报同一条，不会灌出一排新单；
  3 不开旧账：这个指纹只要建过单（含已关／不修），自动路径就不再建。
    关单是人说「这事完了」，机器不替人判「又犯了」——真复发要人手工 new，
    否则「已关但结论还在」的条目会每轮重新立一遍，池子照样爆。

为什么不再写 state/intake.json：
  候选池那份文件已经没有读者了。历史条目（78 条对话 + 13 条已决）留在
  candidates_memory.json 里当凭据，池文件归档为 intake.retired-20261202.json。

三种来源（写进工单的 origin 字段，页面必须显示）：
  patrol  巡检：某官某轮报的结论，ref 形如 align:stale-report
  dialog  对话：AI 助手在对话里发现的未修 bug / 优化建议，附原话与路径
  manual  手记：人直接写的一条
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import common as C  # noqa: E402
from lib import tickets as T  # noqa: E402
from lib.i18n import is_en, tr  # noqa: E402

# 路径一律走函数，不存成模块常量。常量在 import 那一刻就把真实路径钉死了，
# 测试里改 C.STATE_DIR 改不动它——2026-12-02 的实证是三次实测全部写进真实
# state/candidates_memory.json，78 条历史驳回被覆盖，回滚才救回来。
def pool_path():
    return C.STATE_DIR / 'intake.json'          # 候选池遗物，只读来归档，不再写


def memory_path():
    return C.STATE_DIR / 'candidates_memory.json'


def inbox_path():
    return C.STATE_DIR / 'dialog_inbox.jsonl'

VERDICTS = ('pass', 'weak', 'stale', 'dup', 'handled')
VERDICT_ZH = {  # i18n: ok —— 双列同表，取哪格由 verdict_label 决定
    'pass': ('通过', 'passed'), 'weak': ('存疑', 'in doubt'),
    'stale': ('已失效', 'stale'), 'dup': ('已有同题单', 'already ticketed'),
    'handled': ('同题已处置', 'already handled')}
VERDICT_COLOR = {'pass': '#3B6D11', 'weak': '#8A6D1F', 'stale': '#A32D2D',
                 'dup': '#5F5E5A', 'handled': '#5F5E5A'}
ORIGIN_ZH = {'patrol': ('巡检', 'patrol'), 'dialog': ('对话', 'dialog'),
             'manual': ('手记', 'note')}   # i18n: ok —— 双列同表

_OFFICER_FALLBACK = {  # i18n: ok —— 双列同表
    'redline': ('红线官', 'red-line officer'),
    'guard': ('守门官', 'gate officer'),
    'security': ('信息安全官', 'security officer'),
    'tester': ('测试官', 'test officer'),
    'review': ('复盘官', 'review officer'),
    'cleaner': ('保洁官', 'cleaner'),
    'align': ('对齐官', 'alignment officer'),
    'product': ('产品官', 'product officer')}


def verdict_label(v):
    return T.label_of(VERDICT_ZH.get(v, v))
_PATH_RE = re.compile(r'^(?:[A-Za-z]:[\\/]|/|\.\.?/)')


def _now():
    return C.now_iso()


def _norm(s):
    """标题归一：只留中英文数字，用来认「同一件事」。"""
    return re.sub(r'[\s\W_]+', '', str(s or '')).lower()


def _looks_path(s):
    return bool(s) and bool(_PATH_RE.match(str(s).strip()))


def _strip_line(p):
    """`D:/x/y.py:33` → `D:/x/y.py`。行号是证据，不是路径。"""
    return re.sub(r':\d+(-\d+)?$', '', str(p).strip())


def _officer_name(officer, latest=None):
    d = (latest or {}).get(officer) or {}
    return d.get('name') or T.label_of(_OFFICER_FALLBACK.get(officer, officer))


# ---------------------------------------------------------------- 已决记忆

# 记忆不是候选池的影子，它是「这件事见过了」的账：
#   指纹、见过几次、最后见到什么时候、建成了哪张单、为什么没建。
# 自动建单要读它来判「是不是新发现」，事后也要靠它回答
# 「这条为什么没立单」——删干净的话，同一个问题下轮巡检又建一张新单。
MEM_KEEP = ('cid', 'title', 'fingerprint', 'kind', 'severity', 'state',
            'decided', 'first_seen', 'last_seen', 'recur_of', 'recur_note')
MEM_MAX = 1000


def load_memory():
    d = C.load_json(memory_path(), {}) or {}
    d.setdefault('version', 1)
    d.setdefault('at', '')
    d.setdefault('items', [])
    return d


def save_memory(d):
    d['at'] = _now()
    C.save_json(memory_path(), d)


def _slim_decided(dd):
    """决定本身要留（谁、什么时候、为什么），但理由可以截断。

    驳回理由动辄两三百字（写清了才不会被同一件事再问一次），
    原文在工单流水与对话里都有，记忆里留前 200 字够认人。
    """
    out = dict(dd or {})
    why = (out.get('why') or '').strip()
    if len(why) > 200:
        out['why'] = why[:200] + '…'
    return out


def to_memory(c):
    """池里的已决条 → 记忆条：丢掉发现过程（detail／refs／verify）。

    那些是工单该留的证据，候选池不存第二份。pool_key 要的两个字段
    （fingerprint＋title）必须留，否则记忆认不出同一件事。
    """
    m = {k: c[k] for k in MEM_KEEP if c.get(k) not in (None, '', [], {})}
    m['decided'] = _slim_decided(c.get('decided'))
    return m


def _trim_memory(mem):
    """超上限时先丢过期的：过期是可重算的（下一轮带同指纹会重新进池）。

    rejected／admitted 不主动丢——它们是判重凭据，丢了等于把假 bug 放回来。
    """
    items = mem['items']
    if len(items) <= MEM_MAX:
        return
    items.sort(key=lambda x: (x.get('state') != 'expired', x.get('last_seen') or ''))
    del items[:len(items) - MEM_MAX]


def remember(c):
    """把一条「见过了」的发现写进记忆（建单的、跳过的都写）。

    同一件事只留最新一条：同一件被跳过之后又建了单，记忆里只该有建单那条，
    否则下次判重会同时摸到两个相反结论。

    但 rejected／admitted 是永久凭据，不允许被「本轮跳过」覆盖：
    2026-12-02 实证过后果——第一次 collect_findings 把 78 条历史驳回改写成 skipped，
    第二轮它们全被当成新发现，一口气建了 76 张单，池子当场报废。
    """
    mem = load_memory()
    keyed = [x for x in mem['items'] if same_thing(x, c)]
    keep = keyed[-1] if keyed else None
    if (keep and keep.get('state') in ('rejected', 'admitted')
            and c.get('state') == 'skipped'):
        keep['last_seen'] = c.get('last_seen') or keep.get('last_seen')
        mem['items'] = [x for x in mem['items'] if not same_thing(x, c)] + [keep]
        _trim_memory(mem)
        save_memory(mem)
        return c
    mem['items'] = [x for x in mem['items'] if not same_thing(x, c)]
    mem['items'].append(to_memory(c))
    _trim_memory(mem)
    save_memory(mem)
    return c


def identity(c):
    """一条发现的身份四元：来源指纹、代码位、主引用、标题键。只存不比。

    ★2026-12-02：原来「同一件事」只有「指纹＋去数字标题」一个口径，
    标题一旦与正文错配（标题写的是 A、正文讲的是 B），指纹跟着错，
    判重与人工阅读同时偏。现在四个分量分开存，
    谁可靠用谁——判断在 same_thing。
    """
    o = c.get('origin') or {}
    return ((c.get('fingerprint') or '').strip(),
            (o.get('code') or c.get('code') or '').strip(),
            _primary_ref(c),
            _title_key(c))


def _title_key(c):
    """标题键：只留中英文数字、数字归一成 #。

    「3 个文件」变「6 个文件」仍是同一个键——这是老口径里唯一管用的一半，留着。
    """
    return re.sub(r'\d+', '#', _norm(c.get('title')))


def _primary_ref(c):
    """主引用：第一条像路径的引用，去行号、反斜杠归一、小写。"""
    for r in c.get('refs') or []:
        s = _strip_line(r)
        if _looks_path(s):
            return s.replace('\\', '/').rstrip('/').lower()
    return ''


def same_thing(a, b):
    """两条发现／一张单，是不是同一件事。命中任一条即算同一件：

    1 来源指纹两边都有且不同 → 不是。（不同官、不同来源不互相吞）
    2 代码位相同且非空，且标题键或主引用有一边对得上 → 是。
      代码位是机器标识，标题和路径都是它的注脚：措辞改了、证据文件多了，
      只要还指着同一处，就算同一件事。
    3 标题键相同 → 是。（没有代码位的对话条目、手写的单，只能靠这一条）

    第 2 条特意要求「标题或引用至少一条对得上」，不是只看代码位：红线官的
    deny-hit 一轮会报两个不同对象（A 组／B 组），代码位一样，
    只看代码位会把其中一条吞掉——它俩标题和文件都不同，正好被这一条分开。
    """
    ia, ib = identity(a), identity(b)
    if ia[0] and ib[0] and ia[0] != ib[0]:
        return False
    if ia[1] and ia[1] == ib[1] and (ia[3] == ib[3] or (ia[2] and ia[2] == ib[2])):
        return True
    return bool(ia[3]) and ia[3] == ib[3]


def fp_key(c):
    """身份四元（老名字，调用点还用这个）。"""
    return identity(c)


# 兼容旧调用点（pages/tests 里还按老名字取）
pool_key = fp_key


def _as_cand(t):
    """工单 → 可比的「发现」。老单的 origin.fp 只有两段，按老口径还原。"""
    fp = ((t.get('origin') or {}).get('fp') or [])
    if len(fp) >= 4:
        code, ref = fp[1], fp[2]
    else:
        code = (t.get('origin') or {}).get('code') or t.get('code') or ''
        ref = _primary_ref(t)
    return {'fingerprint': (fp[0] if fp else ''),
            'origin': {'code': code},
            'refs': [ref] if ref else [],
            'title': t.get('title')}


def fp_of_ticket(t):
    """工单上记的指纹。老单没写返回空 tuple——判重会退回标题/引用口径。"""
    fp = ((t.get('origin') or {}).get('fp') or [])
    return tuple(fp) if len(fp) in (2, 4) else ()



# ---------------------------------------------------------------- 收集

def collect_patrol():
    """巡检来源：最新一轮里 FAIL / WARN 的结论。

    只认非 dry-run 的一轮：预演结论本来就不该变成待办。
    """
    data = C.all_latest()
    out = []
    for k in C.OFFICER_ORDER:
        d = data.get(k) or {}
        if not d or d.get('dry_run'):
            continue
        name = _officer_name(k, data)
        stamp = (d.get('stamp') or d.get('started') or '')[:16].replace('T', ' ')
        for f in d.get('findings') or []:
            if (f.get('level') or '').upper() not in ('FAIL', 'WARN'):
                continue
            code = f.get('code') or ''
            title = f.get('title') or ''
            if not title:
                continue
            out.append({
                'title': title,
                'kind': T.infer_kind(k, code, title),
                'severity': 'high' if (f.get('level') or '').upper() == 'FAIL' else 'mid',
                'detail': f.get('detail') or '',
                'refs': [str(x) for x in (f.get('refs') or [])],
                'origin': {
                    'kind': 'patrol', 'officer': k, 'officer_name': name,
                    'code': code, 'ref': f'{k}:{code}' if code else f'{k}:{_norm(title)[:12]}',
                    'label': f'巡检 · {name}' + (f' · {code}' if code else ''),  # i18n: ok
                    'label_en': f'patrol · {name}' + (f' · {code}' if code else ''),
                    'at': stamp, 'evidence': (f.get('detail') or '')[:400],
                },
                'fingerprint': f'patrol|{k}|{code or _norm(title)}',
            })
    return out


def _cand_of(r, idx=0):
    """收件箱的一行 → 一条发现（collect_dialog 与 note 共用，指纹口径只此一处）。"""
    title = (r.get('title') or '').strip()
    if not title:
        return None
    kind = r.get('kind') if r.get('kind') in T.KINDS else T.infer_kind('dialog', '', title)
    refs = [str(x) for x in (r.get('refs') or r.get('path') or []) if x]
    src = r.get('source') if r.get('source') in ('dialog', 'patrol', 'review') else 'dialog'
    at = r.get('at') or ''
    return {
        'title': title, 'kind': kind,
        'severity': r.get('severity') if r.get('severity') in ('high', 'mid', 'low') else 'mid',
        'detail': (r.get('detail') or r.get('message') or '').strip(),
        'refs': refs,
        'origin': {
            'kind': src,
            'ref': f'{src}:{at[:10] or "?"}#{r.get("seq") or idx}',
            'label': (r.get('source_label') or '') or
                     (f'{T.origin_kind_label(src if src in T.ORIGIN_ZH else "dialog")} · '
                      f'{at[:10] or tr("未记日期", "undated")}'),
            'at': at, 'by': r.get('by') or 'ai',
            'session': r.get('session') or '',
            'quote': (r.get('quote') or '')[:300],
            'evidence': ((r.get('quote') or '') + ('｜' + (r.get('detail') or '')
                                                   if r.get('detail') else ''))[:400],
        },
        'fingerprint': f'{src}|{_norm(title)}',
    }


def collect_dialog():
    """对话来源：AI 助手通过 `ticket note` 写进收件箱的条目。

    格式一行一条 JSON。同一标题只认最后一条（人会补充细节，早的那条作废）。
    """
    if not inbox_path().exists():
        return []
    by_fp = {}
    for i, line in enumerate(inbox_path().read_text(encoding='utf-8', errors='replace').splitlines(), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        try:
            r = json.loads(line)
        except Exception:
            continue
        cand = _cand_of(r, i)
        if cand:
            by_fp[cand['fingerprint']] = cand
    return list(by_fp.values())


# ---------------------------------------------------------------- 验真

def _latest(officer):
    return C.load_json(C.LATEST_DIR / f'{officer}.json', {}) or {}


def check_still_reported(c):
    """结论还在不在最新一轮。巡检候选靠这条判真假。"""
    o = (c.get('origin') or {})
    officer = o.get('officer') or ''
    if not officer:
        return None, tr('这条不是巡检来的，没有「还在不在」可判',
                        'this did not come from a patrol, so there is no "still there" '
                        'to judge')
    d = _latest(officer)
    if not d:
        return None, tr('没有最新一轮结果', 'no results from the latest round')
    if d.get('dry_run'):
        return None, tr('最新一轮是预演（dry-run），不作数',
                        'the latest round was a dry run, so it does not count')
    code = o.get('code') or ''
    for f in d.get('findings') or []:
        level = str(f.get('level') or '').upper()
        if code and f.get('code') == code:
            # OK/SKIP 是「这一轮判过了、没问题」，不是「还在报」。原先不分层，
            # 官员把修好的项留成一条 OK 行（标题从「90 分」变「100 分」），
            # 候选就永远判 pass、永远赖在池里（2026-11-23 实况：产品官已 100 分，
            # C-0027 仍显示「最新一轮仍在报（OK）」）。
            if level in ('OK', 'SKIP'):
                continue
            return True, tr(f'最新一轮仍在报（{level}）',
                            f'still reported in the latest round ({level})')
        if not code and _norm(f.get('title')) == _norm(c.get('title')):
            return True, tr(f'最新一轮仍在报（{f.get("level")}）',
                            f'still reported in the latest round ({f.get("level")})')
    return False, tr('最新一轮已不再报这条', 'the latest round no longer reports it')


def check_refs(c):
    """引用路径还在不在。文件和目录都算，`:行号` 去掉再判。"""
    refs = [r for r in (c.get('refs') or []) if _looks_path(r)]
    if not refs:
        return None, tr('没有可核对的路径', 'no paths to check')
    missing = []
    for r in refs:
        p = Path(_strip_line(r))
        if not p.exists():
            missing.append(r)
    if missing:
        return False, tr(f'{len(missing)} 个引用路径不存在：{missing[0]}',
                         f'{len(missing)} referenced path(s) do not exist: {missing[0]}')
    return True, tr(f'{len(refs)} 个引用路径都在',
                    f'all {len(refs)} referenced paths exist')


def _first_ref(c):
    return next((_strip_line(r) for r in (c.get('refs') or []) if _looks_path(r)), '')


def _match_kind(c, t):
    """「同一件事」的判定，判重与判已处置共用一份口径。

    返回 'fp' / 'title' / 'ref+code' / ''。几条口径必须同源：一处认、一处不认，
    就会出现「判重说没有、判已处置说有」这种自相矛盾的结论。

    第一口径是 same_thing（建单时把身份四元写进 origin.fp）：标题改了措辞、
    证据文件从 3 个变 6 个，只要代码位或引用对得上就还是同一件事
    （2026-12-02 取消候选池后，这条是防「巡检每轮建一张新单」的主防线）。
    """
    if same_thing(c, _as_cand(t)):
        return 'fp'
    mine = _norm(c.get('title'))
    if mine and _norm(t.get('title')) == mine:
        return 'title'
    # 只有「同文件 + 同代码」才算重复：同一个文件里可以有不同的两个 bug，
    # 光凭「引用同一个文件」判重会把新问题挡在门外。
    first_ref = _first_ref(c)
    tref = _first_ref(t)
    ccode = (c.get('origin') or {}).get('code') or ''
    tcode = (t.get('origin') or {}).get('code') or t.get('code') or ''
    if first_ref and tref and first_ref == tref and ccode and tcode == ccode:
        return 'ref+code'
    return ''


def check_dup(c):
    """池子里有没有同题的**未结单**。同标题、或首条引用相同且同类。"""
    for t in T.load().get('tickets') or []:
        if t.get('state') in T.DONE_STATES:
            continue
        hit = _match_kind(c, t)
        if hit == 'title':
            return t['id'], tr(f'已有未结单 {t["id"]}：{t.get("title")}',
                               f'open ticket {t["id"]} already covers this: '
                               f'{t.get("title")}')
        if hit:
            return t['id'], tr(f'已有未结单 {t["id"]}（同一件事）：{t.get("title")}',
                               f'open ticket {t["id"]} already covers the same thing: '
                               f'{t.get("title")}')
    return None, tr('没有同题未结单', 'no open ticket on the same subject')


def ever_ticketed(c):
    """这个指纹建过单没有（含已关、不修）。返回 (单号, 状态)。

    自动建单的第三条门槛。关单是人说「这事完了」，机器不替人判「又犯了」：
    「已关但结论还在」的条目如果每轮自动重开，巡检每 30 分钟跑一次，
    池子会被自己的历史灌满。真复发要人手工 `ticket new --from`。
    """
    seen = set()
    rows = list(T.load().get('tickets') or []) + list(T.done_tickets())
    for t in rows:
        tid = t.get('id') or ''
        if tid in seen:
            continue
        seen.add(tid)
        if _match_kind(c, t):
            return tid, t.get('state') or ''
    return '', ''


def _ts(s):
    """时间只比到秒：'2026-12-01 12:23' 与 '2026-12-01T12:23:53' 要能同场比。"""
    return str(s or '').strip().replace(' ', 'T')[:19]


def _done_at(t):
    """单子「处置完」的时点，统一到秒。

    格式必须归一：巡检候选的发现时间是 `2026-12-01 12:23`（空格），关单时间是
    `2026-12-01T12:23:53`（T）。直接比字符串时 `'T' > ' '`，同一天的关单会
    一律被判成「晚于发现」——真复发被吞掉（2026-12-02 实证）。
    """
    st = t.get('state') or ''
    if st == 'closed':
        return _ts(t.get('closed_at'))
    if st == 'wontfix':
        # 2026-12-02 之前 wontfix 不落时间，老单只能退回 fix/verify 的时刻。
        return (_ts((t.get('wontfix') or {}).get('at'))
                or _ts((t.get('fix') or {}).get('at'))
                or _ts((t.get('verify') or {}).get('last_run'))
                or _ts(t.get('closed_at')))
    return _ts((t.get('fix') or {}).get('at') or (t.get('verify') or {}).get('last_run')
               or t.get('closed_at') or '')


def check_handled(c):
    """同题是否**已经处置过**，且处置发生在这条被发现之后。

    2026-12-01 用户令「删掉假问题」时查出来的真空：判重一直只看未结单，
    而手工立的单（ticket new／--pick）与候选池之间没有指纹桥——只有从候选
    admit 入册的两边才互相认得。于是 12-01 上午 12:18–13:37 已修完并关单的
    六件事，下午 14:56 巡检原样又捞回池，六条候选全假。

    判据不是「有没有同题单」，是「这件事是不是已经处置过」。只认已结单
    （closed／wontfix），且处置时点必须晚于本次发现：关单在前、发现在后
    ＝ 修完又复发，那是真候选，不能在这里吞掉（复发走 recur_note 那条路）。
    发现时点缺失时**不判**（返回 unknown）：宁可让人多看一眼，不替人认定已修。

    返回 (状态, 单号, 说明)，状态取 handled／open／unknown。
    """
    at = _ts((c.get('origin') or {}).get('at'))
    if not at:
        return 'unknown', '', tr('没有发现时间，判不了是否已处置',
                                 'no discovery time, so it cannot be judged as handled')
    hit = None
    # done_tickets 连 purge 出去的流水一起读：只认 load() 的话，例行 purge 之后
    # 这条判据就瞎了（见 tickets.done_tickets 的说明）。
    for t in T.done_tickets():
        if not _match_kind(c, t):
            continue
        done = _done_at(t)
        if done and done >= at:
            hit = (t, done)          # 后出现的覆盖先出现的：只报最后一次处置
    if not hit:
        return 'open', '', tr('没有同题已结单', 'no closed ticket on the same subject')
    t, done = hit
    return 'handled', t['id'], (
        tr(f'同题已处置：{t["id"]}', f'already handled by {t["id"]}')
        + tr(f'（{T.state_label(t.get("state"))} @ {done.replace("T", " ")}），'
             f'晚于本次发现 {at.replace("T", " ")}',
             f' ({T.state_label(t.get("state"))} @ {done.replace("T", " ")}), '
             f'later than this discovery at {at.replace("T", " ")}'))


def verify(c):
    """一次验真。返回 {'at','verdict','checks':[{name,ok,note}]}。

    verdict:
      pass  该核的都核过了，可以让人点头
      weak  有核不了的（没路径 / 没有最新一轮 / 没有发现时间），要人看
      stale 结论已消失或证据已不在 —— 不许入册
      dup   已有同题未结单 —— 不许重复立
      handled 同题已经处置过（关单晚于本次发现）—— 不用立，池子里也不留
    """
    checks = []
    kind = (c.get('origin') or {}).get('kind') or 'manual'

    if kind == 'patrol' and (c.get('origin') or {}).get('officer'):
        # 只有从最新一轮自动收上来的巡检条目才判得了「还在不在」。
        # 手记的巡检历史（没有 officer/code）拿最新一轮去比会判成「已不再报」——
        # 那些问题本来就已经从最新一轮消失了，正是要立单的理由，不能被当成过期。
        ok, note = check_still_reported(c)
        checks.append({'name': tr('结论仍在最新一轮', 'finding is still in the latest '
                                                    'round'), 'ok': ok, 'note': note})
    ok, note = check_refs(c)
    checks.append({'name': tr('引用路径存在', 'referenced paths exist'),
                   'ok': ok, 'note': note})
    dup_id, dup_note = check_dup(c)
    checks.append({'name': tr('没有同题未结单', 'no open ticket on the same subject'),
                   'ok': not dup_id, 'note': dup_note})
    h_state, h_id, h_note = check_handled(c)
    checks.append({'name': tr('同题未处置', 'not handled on the same subject'),
                   'ok': {'handled': False, 'open': True}.get(h_state),
                   'note': h_note})

    if dup_id:
        verdict = 'dup'
    elif h_state == 'handled':
        # 已处置排在 stale 前：check_handled 故意给 ok=False，先判成 handled，
        # 免得落到下面被当成「证据消失」。两者都是「别立单」，但理由不同，人要看得出来。
        verdict = 'handled'
    elif any(x['ok'] is False for x in checks):
        verdict = 'stale'
    elif any(x['ok'] is None for x in checks):
        verdict = 'weak'
    else:
        verdict = 'pass'
    return {'at': _now(), 'verdict': verdict, 'checks': checks,
            'dup_of': dup_id or '', 'handled_of': h_id if h_state == 'handled' else ''}


def check_summary(v):
    bad = [x for x in (v.get('checks') or []) if x.get('ok') is not True]
    if not bad:
        return '；'.join(x['note'] for x in v.get('checks') or [] if x.get('note'))
    return '；'.join(x['note'] for x in bad if x.get('note'))


# ---------------------------------------------------------------- 收单

def _skip(cand, tag, reason, ticket=''):
    """不建单，把理由写进记忆备查。返回跳过标签（dup/handled/stale/rejected/ticketed）。"""
    cand['state'] = 'skipped'
    cand['decided'] = {'by': 'system', 'at': _now(), 'why': reason, 'ticket': ticket}
    remember(cand)
    return tag


def _find(items, c):
    """在记忆里找同一件事的那一条（按 same_thing，不按元组相等）。"""
    hit = next((x for x in reversed(items or []) if same_thing(x, c)), None)
    return hit or {}


def take(cand, olds=None):
    """一条发现 → 建单或跳过。返回 ('added', 工单) 或 ('skip', 原因)。

    三条门槛，缺一条就会被自己的巡检灌满（每 30 分钟跑一次）：
      1 验真判 dup/handled/stale → 不建单，只把结论写进记忆备查；
      2 这个指纹建过单（含已关、不修）→ 不自动再建。
        关单是人说「这事完了」，机器不替人判「又犯了」；真复发要人手工
        `ticket new --from` 重开。不设这条，「已关但结论还在」每轮新建一张。
      3 同指纹在旧记忆里被驳回过 → 不动（取消候选池不等于翻旧账）。
    """
    if olds is None:
        olds = list(load_memory()['items'])
    cand['last_seen'] = _now()
    cand['verify'] = verify(cand)
    v = cand['verify']

    if v['verdict'] in ('dup', 'handled', 'stale'):
        return 'skip', _skip(cand, v['verdict'],
                             f'{VERDICT_ZH[v["verdict"]]}：{check_summary(v)}',
                             v.get('dup_of') or v.get('handled_of') or '')

    old = _find(olds, cand)
    if old.get('state') == 'rejected':
        return 'skip', _skip(cand, 'rejected', tr('人驳回过：', 'a person rejected it: ')
                             + ((old.get('decided') or {}).get('why') or ''))

    tid = (old.get('decided') or {}).get('ticket') or '' if old.get('state') == 'admitted' else ''
    if not tid:
        tid, st = ever_ticketed(cand)
        if tid:
            return 'skip', _skip(cand, 'ticketed',
                                 tr(f'同指纹建过单 {tid}（{T.state_label(st)}），不自动重开',
                                    f'the same fingerprint was ticketed as {tid} '
                                    f'({T.state_label(st)}), not reopened automatically'),
                                 tid)
    else:
        return 'skip', _skip(cand, 'ticketed',
                             tr(f'同指纹建过单 {tid}，不自动重开',
                                f'the same fingerprint was ticketed as {tid}, '
                                'not reopened automatically'), tid)

    o = cand.get('origin') or {}
    t = T.new(cand['title'], source=o.get('ref') or o.get('kind') or 'manual',
              code=o.get('code') or '', severity=cand.get('severity') or 'mid',
              refs=cand.get('refs') or [], detail=cand.get('detail') or '',
              by='intake', kind=cand.get('kind') or '', page=cand.get('page') or '',
              origin={
                  'kind': o.get('kind') or 'patrol',
                  'ref': o.get('ref') or '',
                  'label': o.get('label') or '',
                  'at': o.get('at') or '',
                  'officer': o.get('officer') or '',
                  'session': o.get('session') or '',
                  'quote': o.get('quote') or '',
                  'evidence': o.get('evidence') or '',
                  'verified': v,
                  # 指纹写进单里：下一轮巡检再报同一条，靠它认出来，
                  # 不用指望标题一字不差（数量一变标题就变）。
                  'fp': list(fp_key(cand)),
                  'auto': True,
              })
    cand['state'] = 'admitted'
    cand['decided'] = {'by': 'intake', 'at': _now(),
                       'why': tr('验真通过，自动建单（候选池已取消）',
                                 'verified, so the ticket was filed automatically '
                                 '(the candidate pool is gone)'),
                       'ticket': t['id']}
    remember(cand)
    return 'added', t


def collect_findings(only=('patrol', 'dialog')):
    """收集 + 验真 + 直接建单。返回本次结果，不返回池子——已经没有池子了。"""
    olds = list(load_memory()['items'])
    fresh = []
    if 'patrol' in only:
        fresh += collect_patrol()
    if 'dialog' in only:
        fresh += collect_dialog()

    seen = []
    added_ids, why = [], {}
    for cand in fresh:
        if any(same_thing(cand, x) for x in seen):
            continue                       # 同一轮里同一件事只建一张
        seen.append(cand)
        got, val = take(cand, olds)
        if got == 'added':
            added_ids.append(val['id'])
        else:
            why[val] = why.get(val, 0) + 1
    return {'added': len(added_ids), 'tickets': added_ids,
            'skipped': sum(why.values()), 'why': why}


# ---------------------------------------------------------------- 旧入口

def admit(cid, by, why=''):
    """已取消。候选池 2026-12-02 删除：发现即建单，不再有「点头入册」这一步。"""
    raise SystemExit(tr(
        '!! 候选池已取消（2026-12-02）：发现即建单，不再需要点头入册。\n'
        '   看工单：gov.py ticket list\n'
        '   手工补一条：gov.py ticket new -t "一句话"\n'
        '   已关的同题不会自动重开，确实复发就手工 new 一张',
        '!! The candidate pool is gone (2026-12-02): a finding becomes a ticket at once, '
        'there is no sign-off step any more.\n'
        '   See the tickets: gov.py ticket list\n'
        '   Add one by hand: gov.py ticket new -t "one sentence"\n'
        '   A closed ticket on the same subject is not reopened; if it really came back, '
        'file a new one by hand'))


def reject(cid, by, why):
    """已取消。要表达「不做」，落在工单上是 wontfix；误建的单直接删。"""
    raise SystemExit(tr(
        '!! 候选池已取消（2026-12-02），没有候选可驳回。\n'
        '   不修某张单：gov.py ticket wontfix T-0001 -m "为什么不做"\n'
        '   误建的单：gov.py ticket delete T-0001',
        '!! The candidate pool is gone (2026-12-02); there is nothing to reject.\n'
        '   To not fix a ticket: gov.py ticket wontfix T-0001 -m "why not"\n'
        '   To remove one filed by mistake: gov.py ticket delete T-0001'))


def purge(by='human', dry=False):
    """收拾桌面：工单池只留没结的。

    已关／不修的单真删，流水进 state/deleted_tickets.jsonl——删的是桌面上的
    旧纸，不是账本：单子的历史与回写流水都还在，查得到。
    候选池 2026-12-02 已取消，这一步不再管它；遗留的 state/intake.json 只做归档。
    """
    tk = T.load()
    done = [t for t in tk['tickets'] if t.get('state') in T.DONE_STATES]
    keep = [t for t in tk['tickets'] if t.get('state') not in T.DONE_STATES]
    if not done:
        print(tr('没可清的：工单池没有已关单。',
                 'Nothing to purge: the pool has no closed tickets.'))
        return 0

    print(tr(f'工单池：{len(tk["tickets"])} 行 → 保留 {len(keep)}（删已关 {len(done)}）',
             f'Pool: {len(tk["tickets"])} rows → keeping {len(keep)} '
             f'(removing {len(done)} closed)'))
    for t in done:
        print(f'  - {t["id"]} ［{T.STATE_ZH.get(t.get("state"), t.get("state"))}］'
              f'{str(t.get("title"))[:46]}')
    if dry:
        print(tr('\n--dry：什么都没写。去掉 --dry 才落盘。',
                 '\n--dry: nothing was written. Drop --dry to apply.'))
        return 0

    for t in done:
        T.hard_delete(tk, t['id'], by)
    T.save(tk)
    print(tr(f'\n已清：工单流水追加 {len(done)} 条'
             f'（{(C.STATE_DIR / "deleted_tickets.jsonl").as_posix()}）',
             f'\nPurged: {len(done)} record(s) appended to the ticket ledger '
             f'({(C.STATE_DIR / "deleted_tickets.jsonl").as_posix()})'))
    return 0


def note(title, detail='', refs=None, kind='', severity='mid', quote='',
         by='ai', session='', source='dialog', source_label=''):
    """写一条发现 → **当场建单**（候选池已取消，收件箱只留流水）。

    source 决定来源怎么记，不是装饰：对话里发现、翻巡检历史翻出来、
    复盘算出来的，三者在工单上要能分开，否则事后谁也说不清这条从哪来。
    """
    if not (title or '').strip():
        raise SystemExit(tr('!! 缺标题：-t "一句话说清"',
                            '!! no title: -t "one sentence"'))
    src = source if source in ('dialog', 'patrol', 'review') else 'dialog'
    refs = [str(x) for x in (refs or []) if x]
    if not refs:
        print(tr('！ 这条没有引用路径，验真只能标「存疑」。有文件/行号就加 -p。',
                 '! No referenced path, so verification can only say "in doubt". '
                 'Add -p if you have a file or line number.'))
    entry = {'at': _now(), 'by': by, 'kind': kind if kind in T.KINDS else '',
             'title': title.strip(), 'detail': (detail or '').strip(),
             'refs': refs, 'severity': severity, 'quote': (quote or '').strip(),
             'session': session, 'source': src,
             'source_label': (source_label or '').strip()}
    inbox_path().parent.mkdir(parents=True, exist_ok=True)
    with inbox_path().open('a', encoding='utf-8', newline='\n') as f:
        f.write(json.dumps(entry, ensure_ascii=False) + '\n')
    print(tr(f'已记流水：{title}（{inbox_path().as_posix()}）',
             f'Recorded in the inbox: {title} ({inbox_path().as_posix()})'))
    got, val = take(_cand_of(entry))
    if got == 'added':
        print(tr(f'已建单 {val["id"]}［{T.kind_label(val.get("kind"))}］：{val["title"]}',
                 f'Filed {val["id"]} [{T.kind_label(val.get("kind"))}]: {val["title"]}'))
        print(tr(f'  回归：gov.py ticket verify {val["id"]} --cmd "..." --run',
                 f'  regression: gov.py ticket verify {val["id"]} --cmd "..." --run'))
    else:
        print(tr(f'没有建单：{val}', f'No ticket filed: {val}'))
        print(tr('  确要立：gov.py ticket new -t "..."（手工立单不受这条限制）',
                 '  If it really should exist: gov.py ticket new -t "..." '
                 '(filing by hand is not subject to this rule)'))
    return entry


# ---------------------------------------------------------------- 命令行

def _print_collect(r):
    tag_zh = {'ticketed': tr('建过单', 'already ticketed'),
              'rejected': tr('人驳回过', 'rejected by a person')}
    line = tr(f'巡检收单：新建 {r["added"]} 张',
              f'Patrol intake: {r["added"]} filed')
    if r['skipped']:
        detail = '、'.join(
            f'{VERDICT_ZH.get(k) or tag_zh.get(k, k)} {v}'
            for k, v in sorted(r['why'].items()))
        line += tr(f' · 跳过 {r["skipped"]}（{detail}）',
                   f' · skipped {r["skipped"]} ({detail})')
    print(line)
    d = T.load()
    for tid in r['tickets'][:10]:
        t = T.get(d, tid) or {}
        print(f'  + {tid}［{T.KIND_ZH.get(t.get("kind"), "")}］'
              f'{str(t.get("title") or "")[:52]}')
    if len(r['tickets']) > 10:
        print(tr(f'  …另 {len(r["tickets"]) - 10} 张，看 gov.py ticket list',
                 f'  …and {len(r["tickets"]) - 10} more, see gov.py ticket list'))


def cli(args):
    """收单的命令行入口：intake 收巡检、note 记对话里发现的一条。"""
    action = args.action
    if action == 'note':
        return _cli_note(args) or 0
    if action == 'purge':
        return purge(by=getattr(args, 'by', '') or 'human',
                     dry=bool(getattr(args, 'dry', False)))
    if action == 'intake':
        only = [x.strip() for x in (getattr(args, 'only', '') or 'patrol,dialog').split(',')
                if x.strip() in ('patrol', 'dialog')]
        only = only or ['patrol', 'dialog']
        _print_collect(collect_findings(tuple(only)))
        return 0
    if action in ('candidates', 'cand', 'admit', 'reject'):
        raise SystemExit(tr(
            '!! 候选池已取消（2026-12-02）：巡检与对话的发现直接进工单池。\n'
            '   看工单：gov.py ticket list\n'
            '   收一轮巡检：gov.py ticket intake\n'
            '   手工记一条：gov.py ticket note -t "..." -p 路径',
            '!! The candidate pool is gone (2026-12-02): findings from patrols and '
            'dialog go straight into the ticket pool.\n'
            '   See the tickets: gov.py ticket list\n'
            '   Take a patrol round: gov.py ticket intake\n'
            '   Note one by hand: gov.py ticket note -t "..." -p path'))
    raise SystemExit(tr(f'!! 不认识的动作 {action}',
                        f'!! unknown action {action}'))


def _cli_note(args):
    note(args.title or '', detail=args.message or '', refs=args.path or [],
         kind=args.kind or '', severity=args.severity or 'mid',
         quote=getattr(args, 'quote', '') or '', by=args.by or 'ai',
         session=getattr(args, 'session', '') or '',
         source=getattr(args, 'source', '') or 'dialog',
         source_label=getattr(args, 'source_label', '') or '')
