# -*- coding: utf-8 -*-
"""红线清单签名：`signed-criteria` 元规则的执行者。

判据表里那条元规则（criteria.json · total_rules[id=signed-criteria]）原文：

    判据表和红线清单必须是签过字的版本才生效。
    signed_by / signed_at 为空 → 所有官员输出降级为草案，不得作为阻断依据

2026-12-09 审计（工单 T-0229）实测：判据表签了（褚潇 2026-11-22T00:03:02），
红线清单 signed_by / signed_at 都是空，而全仓 py 里 **0 处**读这两个字段——
这条规则此前只是一行文本，没有执行者。本模块给它一个。

口径三条：
  1 **不代签。** 签是人做的事：`gov.py redline sign --by 名字`。代码只负责
    判断签没签、签完有没有再改过——替人签等于伪造出处，比没签更坏。
  2 **签名不是图章。** signed_digest 是对 `groups` + `sensitive` 的规范 json
    取的 sha256；签完又动清单 → 摘要对不上 → 判失效、要求重签。
    `rulings`（登记流水）不进摘要：加一条历史记录不该让签名作废。
  3 **只贴标签，不改拦截。** 未签时给输出打「草案」，但不放松任何 absolute 拦截。
    放松拦截是减少保护，属铁律七范围，不由代码自作主张。这条比元规则的字面
    更严（元规则说「不得作为阻断依据」），刻意取严的一侧：宁可多拦一次，不可
    因为一张没签字的纸把该拦的放过去。
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import common as C  # noqa: E402
from lib.i18n import tr  # noqa: E402

FIELDS = ('groups', 'sensitive')


def digest(redlines):
    """签名摘要：只覆盖判据内容（groups／sensitive），不覆盖 rulings。

    键序用 sort_keys 固定，免得同一份内容因为 json 写法不同算出两个摘要；
    中文不转义（ensure_ascii=False）——转义与否会改变字节，摘要得跟人看到的
    那份内容对齐。
    """
    body = {k: (redlines or {}).get(k) for k in FIELDS}
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True,
                     separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()[:16]


def state(redlines=None, path=None):
    """{ok, by, at, why, digest}。ok=False 时 why 说清缺什么、该怎么办。"""
    doc = redlines if redlines is not None else (C.load_json(path or C.REDLINES_PATH, {}) or {})
    by = (doc.get('signed_by') or '').strip()
    at = (doc.get('signed_at') or '').strip()
    want = (doc.get('signed_digest') or '').strip()
    now = digest(doc)
    if not by or not at:
        return {'ok': False, 'by': by, 'at': at, 'digest': now, 'signed_digest': want,
                'why': tr('未签名（signed_by／signed_at 为空）',
                          'unsigned (signed_by / signed_at empty)')}
    if not want:
        return {'ok': False, 'by': by, 'at': at, 'digest': now, 'signed_digest': want,
                'why': tr('签名没有摘要（老格式），判断不了签完之后有没有再改过',
                          'signed but no digest (old format); cannot tell whether '
                          'the file changed after signing')}
    if want != now:
        return {'ok': False, 'by': by, 'at': at, 'digest': now, 'signed_digest': want,
                'why': tr('签名后清单改过（摘要 %s → %s）',
                          'edited after signing (digest %s → %s)') % (want, now)}
    return {'ok': True, 'by': by, 'at': at, 'digest': now, 'signed_digest': want,
            'why': tr('已签，摘要对得上', 'signed, digest matches')}


def sign(by, path=None):
    """把当前清单签上字。by 必填——签谁的名是事实，不是默认值。"""
    by = (by or '').strip()
    if not by:
        raise SystemExit(tr('!! 签名要写名字：gov.py redline sign --by <你的名字>',
                            '!! signing needs a name: gov.py redline sign --by <your name>'))
    p = Path(path or C.REDLINES_PATH)
    doc = C.load_json(p, {}) or {}
    doc['signed_by'] = by
    doc['signed_at'] = C.now_iso()
    doc['signed_digest'] = digest(doc)
    C.save_json(p, doc)
    return {'ok': True, 'by': by, 'at': doc['signed_at'], 'digest': doc['signed_digest']}


# ---------------------------------------------------------------- 判据表

# 判据表（criteria.json）与红线清单结构不同：它没有 groups/sensitive，宪法正文在
# rules + total_rules（元规则）+ practices + officers 里。摘要必须覆盖这四块，
# 否则「签完又加了一条判据」这件事照样看不出来——而判据表的改动频率远高于红线。
CRITERIA_FIELDS = ('rules', 'total_rules', 'practices', 'officers')
# 条目上的记账字段：谁加的、哪天加的，属流水不属判据。改它不该动签名。
CRITERIA_LEDGER = ('at', 'by')


def _body_of(items):
    """剥掉条目里的记账字段，只留判据正文。非 dict 条目原样保留。"""
    out = []
    for it in items or []:
        if isinstance(it, dict):
            out.append({k: v for k, v in it.items() if k not in CRITERIA_LEDGER})
        else:
            out.append(it)
    return out


def criteria_digest(doc):
    """判据表摘要：覆盖 rules／total_rules／practices／officers 的正文。"""
    doc = doc or {}
    body = {
        'rules': _body_of(doc.get('rules')),
        'total_rules': _body_of(doc.get('total_rules')),
        'practices': doc.get('practices'),
        'officers': doc.get('officers'),
    }
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True,
                     separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()[:16]


def criteria_state(doc=None, path=None):
    """判据表签名状态：{ok, by, at, why, digest, signed_digest, backfilled}。

    `backfilled=True` 是 2026-12-09 补录的产物：判据表 2026-11-22 签过字，但当时
    没写摘要；今天补上摘要只能**向前锚定**（从此之后改动可抓），不能回溯证明
    11-22 的签名覆盖了今天这 36 条判据——事实上覆盖不了：11-25 起陆续入库了
    36 条。所以后补的一律判不生效，要人重签一次。这不是保守，是这张表此刻
    的真实状态。
    """
    doc = doc if doc is not None else (C.load_json(path or C.CRITERIA_PATH, {}) or {})
    by = (doc.get('signed_by') or '').strip()
    at = (doc.get('signed_at') or '').strip()
    want = (doc.get('signed_digest') or '').strip()
    stamp = (doc.get('signed_digest_at') or '').strip()
    now = criteria_digest(doc)
    base = {'by': by, 'at': at, 'digest': now, 'signed_digest': want,
            'signed_digest_at': stamp, 'backfilled': False}
    if not by or not at:
        return dict(base, ok=False,
                    why=tr('未签名（signed_by／signed_at 为空）',
                            'unsigned (signed_by / signed_at empty)'))
    if not want:
        return dict(base, ok=False,
                    why=tr('签名没有摘要（老格式），判断不了签完之后有没有再改过',
                            'signed but no digest (old format); cannot tell whether '
                            'the file changed after signing'))
    if want != now:
        return dict(base, ok=False,
                    why=tr('签名后判据改过（摘要 %s → %s）',
                            'criteria edited after signing (digest %s → %s)')
                        % (want, now))
    if stamp and stamp > at:
        return dict(base, ok=False, backfilled=True,
                    why=tr('摘要 %s 是后补的（签名 %s，摘要补录 %s），只能证明此后未改动；'
                           '签名与当前判据是否一致不可证',
                           'digest %s was backfilled (signed %s, digest added %s); it '
                           'only proves nothing changed since then, not that the '
                           'signature covered today\'s criteria')
                        % (want, at, stamp))
    return dict(base, ok=True, why=tr('已签，摘要对得上', 'signed, digest matches'))


def criteria_sign(by, path=None):
    """给判据表签字：by 必填，道理同 sign()。签名时间与摘要时间同一刻。"""
    by = (by or '').strip()
    if not by:
        raise SystemExit(tr('!! 签名要写名字：gov.py criteria sign --by <你的名字>',
                            '!! signing needs a name: gov.py criteria sign --by <your name>'))
    p = Path(path or C.CRITERIA_PATH)
    doc = C.load_json(p, {}) or {}
    now = C.now_iso()
    doc['signed_by'] = by
    doc['signed_at'] = now
    doc['signed_digest'] = criteria_digest(doc)
    doc['signed_digest_at'] = now
    C.save_json(p, doc)
    return {'ok': True, 'by': by, 'at': now, 'digest': doc['signed_digest']}


def banner(st=None, cmd='gov.py redline sign --by <name>'):
    """草案提示；两份清单都签好返回空串（调用方直接 print，不用判空两次）。

    signed-criteria 元规则管的是**两份**文件：判据表和红线清单。只报红线等于
    只执行了半条规则——判据表签过字、之后再改了几十条，没人看得出来。

    只要有一份不生效，**两份都点名**（已签的那份报「已签」）。只把未签的那份
    拼进横幅，读者就无从知道元规则覆盖了哪些文件。已签不是噪音：说「这份已签」
    才叫执行了整条规则。
    """
    st = st if st is not None else state()
    try:
        cs = criteria_state()
    except Exception:                                   # noqa: BLE001
        cs = None
    if st.get('ok') and cs is not None and cs.get('ok'):
        return ''
    join = tr('；', '; ')
    part_rl = (tr('红线清单已签，摘要对得上', 'red-line list signed, digest matches')
               if st.get('ok')
               else tr('红线清单%s（签：%s）', 'red-line list %s (sign: %s)')
                    % (st.get('why') or tr('未签', 'unsigned'), cmd))
    if cs is None:
        part_cr = tr('判据表状态读不出（签：gov.py criteria sign --by <name>）',
                     'criteria state unreadable '
                     '(sign: gov.py criteria sign --by <name>)')
    elif cs.get('ok'):
        part_cr = tr('判据表已签，摘要对得上', 'criteria signed, digest matches')
    else:
        part_cr = tr('判据表%s（签：gov.py criteria sign --by <name>）',
                     'criteria %s (sign: gov.py criteria sign --by <name>)') % cs.get('why')
    return (tr('草案 · ', 'draft · ') + join.join((part_rl, part_cr))
            + tr('　→ 本趟结论不作为「已签规则」的依据',
                 '  → this run\'s verdicts are not evidence of a signed rule'))
