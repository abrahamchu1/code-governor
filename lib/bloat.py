# -*- coding: utf-8 -*-
"""膨胀治理规则：看、改。

## 为什么单独一个模块

规则存在 `config.json` 的 `bloat` 段，不在判据表里：判据是「这条规则对不对」，
这里是「这个工程允许多大」。前者改一次要重封基线，后者是要随手调的旋钮——
项目在长，上限得跟着长，不该每次都走判据变更流程。

## 流水

改规则写 `state/config_log.jsonl`：谁在什么时候把哪条从多少改到多少。
没有这条流水，三个月后没人知道「为什么上限是 1200」。
"""
from __future__ import annotations

import json
import sys

from lib import common as C
from lib.i18n import tr

# S2 那张表读的就是这几个键。多一个少一个都会让「改规则」改到别处去。
KEYS = ('fat_file_lines', 'huge_file_lines', 'lines_per_feature',
        'artifact_ratio', 'daily_add_lines', 'code_lines_budget')

DEFAULTS = {'fat_file_lines': 1500, 'huge_file_lines': 3000,
            'lines_per_feature': 800, 'artifact_ratio': 0.90,
            'daily_add_lines': 500, 'code_lines_budget': None}


def load(cfg=None):
    """当前规则。config 里没有这一段就返回默认值（不写盘——看的时候不该改文件）。"""
    cfg = cfg if cfg is not None else (C.load_json(C.CONFIG_PATH, {}) or {})
    bloat = cfg.get('bloat') or {}
    return dict(DEFAULTS, **bloat)


def parse_set(item):
    """`名字=值` → (键, 值)。值写 none/不限/空 表示不限。

    返回 (键, 值, 错误)。类型按规则名定：artifact_ratio 是比例，其余是整数。
    """
    if '=' not in str(item):
        return None, None, tr('格式不对：%s（要 名字=值）', 'bad format: %s (want name=value)') % item
    k, v = str(item).split('=', 1)
    k, v = k.strip(), v.strip()
    if k not in KEYS:
        return None, None, (tr('没有这条规则：%s（可选：%s）', 'no such rule: %s (choose from: %s)')
                            % (k, tr('、', ', ').join(KEYS)))
    if v.lower() in ('none', 'null', '不限', ''):  # i18n: ok
        return k, None, None
    if k == 'artifact_ratio':
        try:
            new = float(v)
        except ValueError:
            return None, None, tr('artifact_ratio 要数字：%s',
                                  'artifact_ratio needs a number: %s') % v
        if new > 1:
            new = round(new / 100.0, 4)          # 90 → 0.9，允许按百分数填
        return k, new, None
    try:
        return k, int(float(v)), None
    except ValueError:
        return None, None, tr('%s 要整数：%s', '%s needs an integer: %s') % (k, v)


def save(changes, by=None, cfg=None):
    """把改动写进 config.json 并记流水。changes = [{rule, from, to}]。"""
    cfg = cfg if cfg is not None else (C.load_json(C.CONFIG_PATH, {}) or {})
    bloat = dict(load(cfg))
    for c in changes:
        bloat[c['rule']] = c['to']
    cfg['bloat'] = bloat
    C.save_json(C.CONFIG_PATH, cfg)
    try:
        C.STATE_DIR.mkdir(parents=True, exist_ok=True)
        with open(C.STATE_DIR / 'config_log.jsonl', 'a',
                  encoding='utf-8', newline='\n') as f:
            f.write(json.dumps({'at': C.now_iso(), 'by': by or 'human',
                                'section': 'bloat', 'changes': changes},
                               ensure_ascii=False) + '\n')
    except OSError:
        pass
    return bloat


def run(args):
    """`gov.py bloat`：不给 --set 就看，给了就改。"""
    cfg = C.load_json(C.CONFIG_PATH, {}) or {}
    fresh = not (cfg.get('bloat') or {})
    # 只看不改：读的时候不写盘。一个查询命令顺手改了配置文件，
    # 下次「为什么 config 里多了这一段」就没人说得清。
    cur = load(cfg)

    if not args.set:
        rows = [(k, tr('不限', 'no limit') if cur.get(k) is None else str(cur.get(k)))
                for k in KEYS]
        if args.json:
            print(json.dumps({'rules': dict(rows)}, ensure_ascii=False, indent=2))
            return 0
        print('')
        print(tr('  膨胀治理规则（config.json · bloat）',
                 '  Bloat rules (config.json · bloat)'))
        print('  ' + '-' * 56)
        for k, v in rows:
            print('  %-22s %s' % (k, v))
        print('')
        print(tr('  改：gov.py bloat --set fat_file_lines=1200',
                 '  change: gov.py bloat --set fat_file_lines=1200'))
        print(tr('  不限：--set code_lines_budget=none',
                 '  no limit: --set code_lines_budget=none'))
        if fresh:
            print(tr('  （config.json 里还没有 bloat 段——上面是默认值，'
                     '下次 --set 才会写进去。）',
                     '  (No bloat section in config.json yet — those are the '
                     'defaults; the next --set writes them in.)'))
        print('')
        return 0

    changes = []
    for item in args.set:
        k, v, err = parse_set(item)
        if err:
            print(err, file=sys.stderr)
            return 2
        changes.append({'rule': k, 'from': cur.get(k), 'to': v})
    save(changes, by=getattr(args, 'by', None), cfg=cfg)
    for c in changes:
        print(tr('  %s：%s → %s', '  %s: %s → %s')
              % (c['rule'],
                 tr('不限', 'no limit') if c['from'] is None else c['from'],
                 tr('不限', 'no limit') if c['to'] is None else c['to']))
    print(tr('  已写入 config.json。下次体检按新规则判。',
             '  Written to config.json. The next check judges by the new rules.'))
    return 0
