# -*- coding: utf-8 -*-
"""症状线 6 · 红线：你的红线救过你吗。

这条线最容易做错。直觉是「数红线有几条，多了就砍」——但 2026-11-22 收窄之后
全库只剩 4 条 deny，再喊「红线太多」就是睁眼说瞎话。

真正该问的是双向的：
  太多 → 装饰性红线：设了但从来没拦过东西（需要命中记账才判得出）
  太少 → 覆盖缺口：**改一次会波及几十个文件的枢纽文件，一条红线都没护**

所以这条线报的是三件事：
  1 边界有无      这个仓库有没有「不许改」的清单；外部仓库通常一条都没有
  2 覆盖缺口      被 import 最多的文件里，有多少没进红线
  3 有效性        每条红线命中过几次（读 state/gate_hits.jsonl；没记账就明说没数据，
                  不许把「没记账」写成「没拦过」——那是伪造结论）

评分按「缺口」算，不按「条数」算。
"""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import common as C          # noqa: E402
from lib.i18n import tr              # noqa: E402
from symptoms import common as S     # noqa: E402
from symptoms import thresholds as T  # noqa: E402

HUB_TOP = 10           # 兜底值；真源在 config.json 的 check.thresholds.s6.hub_top
# 少于这个文件数就不谈红线。红线保护的是「改一处波及几十个文件」的枢纽，
# 十个文件以下的项目每个文件都读得完，谈不上枢纽——没有清单不是缺陷。
MIN_FILES = 10


def _apply_cfg():
    """阈值从 config 来，取不到就保留默认。"""
    T.apply(globals(), 's6', {'hub_top': 'HUB_TOP', 'min_files': 'MIN_FILES'})


def _redline_path_for(root):
    """红线清单跟着工程走：先看被检查目录自己有没有，没有才用治理器自带的那份。

    只看 root 这一层，不往上找。往上找会把「父仓库的红线」安到子目录头上，
    而红线里的路径是相对父仓库根写的，对子目录一条都对不上——于是报「你有 3 条红线」
    却一条也没覆盖，S6 还因为找不到枢纽而得满分。一个永远满分的检查比没有更坏。
    """
    p = Path(root) / 'redlines.json'
    return p if p.exists() else C.REDLINES_PATH


def _find_group(root):
    """root 落在哪个红线组里。返回 (group_key, group, group_root)，找不到返回三个 None。"""
    rl = _redline_path_for(root)
    d = S.read_json(rl, {}) or {}
    groups = d.get('groups') or {}
    rp = Path(root).resolve()
    best, best_len = None, -1
    for k, g in groups.items():
        gr = g.get('root')
        if gr is None or str(gr).strip() in ('', '.', './'):
            # root 留空表示「就是这份红线清单自己所在的那个仓库」，不是「正在被检查的目录」。
            # 锚在清单文件的父目录上，clone 到哪儿都跟着走。
            grp = rl.parent.resolve()
        else:
            try:
                grp = Path(gr).resolve()
            except OSError:
                continue
        if rp == grp or grp in rp.parents:
            if len(str(grp)) > best_len:
                best, best_len = (k, g, grp), len(str(grp))
    return best if best else (None, None, None)


def _hub_files(root):
    """按 import 引用次数找枢纽文件。返回 [(rel, 被引用次数)] 降序。"""
    items, _ = S.collect_py(root)
    refs = S.import_graph(root, items)
    return sorted(refs.items(), key=lambda kv: (-kv[1], kv[0]))[:HUB_TOP]


def _hit_counts():
    """读闸门命中记账。没有文件就返回 (None, 0)——「没数据」不等于「零命中」。"""
    p = C.STATE_DIR / 'gate_hits.jsonl'
    if not p.exists():
        return None, 0
    cnt = Counter()
    n = 0
    try:
        for line in p.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if not line:
                continue
            n += 1
            try:
                import json
                rec = json.loads(line)
            except ValueError:
                continue
            for rid in rec.get('hits') or []:
                cnt[rid] += 1
    except OSError:
        return None, 0
    return cnt, n


def run(root):
    """跑红线覆盖这条线：哪些枢纽无保护、哪些红线零命中。"""
    root = Path(root).resolve()
    _apply_cfg()
    items, partial = S.collect_py(root)
    total_py = len(items)

    gkey, group, group_root = _find_group(root)
    deny = (group or {}).get('deny') or []

    protected = set()
    for e in deny:
        for p in e.get('paths') or []:
            protected.add(p.replace('\\', '/').strip('/'))

    covered = len([p for p in protected if (root / p).exists()])
    coverage = (covered / float(total_py)) if total_py else 0.0

    if group is not None and covered == 0 and root != group_root:
        # 组是按它自己的仓库根写的，而这个目录不是那个根，一条路径都对不上。
        # 这种情况多见于「体检一个被治理仓库的子目录」：父仓库有红线，这里一条没有。
        # 说「你有 N 条红线」是假的，而且枢纽也没找到，S6 会得 100 分。
        gkey, group, deny, protected = '', None, [], set()

    hubs = _hub_files(root)
    hub_unprotected = [(r, n) for r, n in hubs if r not in protected]

    hits, hit_records = _hit_counts()
    zero_hit = []
    if hits is not None:
        for e in deny:
            rid = e.get('id', '')
            if hits.get(rid, 0) == 0:
                zero_hit.append(e.get('label') or rid)

    ev = []
    for r, n in hub_unprotected[:6]:
        ev.append(S.ev(tr('被 %d 个文件 import，但不在红线清单里',
                          'imported by %d files but not on the red line list') % n,
                       path=r, kind='hub_unprotected', weight=n))
    for lab in zero_hit[:4]:
        ev.append(S.ev(tr('红线「%s」自记账以来命中 0 次',
                          'red line "%s" has never blocked anything since it was written') % lab, kind='zero_hit', weight=1))

    if group is None and total_py < MIN_FILES:
        # 小项目不判这条线。给它 25 分等于说「你做得很差」，给它 100 分等于说
        # 「你做得很好」——两句话都是假的。事实是这件事对它不成立。
        # 返回 None 让聚合跳过并把剩余权重归一化，界面上显示「—」。
        summary = tr(
            '这个项目只有 %d 个 .py，还谈不上「改一处波及一片」；'
            '红线清单到 %d 个模块之后再建才有意义。这条线本次不参与打分。',
            'this project has only %d .py files — too small for one change to '
            'spread everywhere. A red line list starts to mean something at %d '
            'modules. Not scored this time.'
        ) % (total_py, MIN_FILES)
        score = None
    elif group is None:
        summary = tr(
            '这个仓库没有任何红线清单：%d 个 .py 全都可以被随意改写。'
            '被引用最多的文件是 %s（%d 处引用）。',
            'this repo has no red line list at all: all %d .py files can be '
            'rewritten at will. The most imported file is %s (%d references).'
        ) % (total_py, hubs[0][0] if hubs else '—', hubs[0][1] if hubs else 0)
        score = 25
    else:
        n_abs = len([e for e in deny if e.get('level') == 'absolute'])
        summary = tr(
            '红线 %d 条（绝对 %d）／覆盖 %d 个文件／工程 %d 个 .py，'
            '覆盖率 %.1f%%；被 import 最多的 %d 个枢纽里 %d 个无保护',
            '%d red lines (%d absolute), %d files covered out of %d .py '
            '(%.1f%%); of the %d most-imported hubs, %d are unprotected'
        ) % (len(deny), n_abs, covered, total_py,
             coverage * 100, len(hubs), len(hub_unprotected))
        if hits is None:
            summary += tr('；命中次数未记账，有效性不可判',
                      '; blocks are not recorded, so whether these lines work '
                      'cannot be judged')
        # 评分：缺口占主因。枢纽无保护每多一个扣分，上限从配置读。
        score = S.line_score(len(hub_unprotected), *T.curve('s6_hub'))

    metrics = {
        'total_py': total_py, 'redline_group': gkey or '',
        'redline_count': len(deny),
        'absolute_count': len([e for e in deny if e.get('level') == 'absolute']),
        'protected_files': covered, 'coverage_rate': round(coverage, 4),
        'hub_total': len(hubs), 'hub_unprotected': len(hub_unprotected),
        'hit_records': hit_records, 'hits_recorded': hits is not None,
        'zero_hit_count': len(zero_hit), 'partial': partial,
    }

    # 不适用的线不出 gap：S4 会照着 gap 生成「先做这三件」，
    # 一条不成立的判据不该变成待办。
    gaps = [] if score is None else [
        {'metric': 'hub_unprotected', 'now': len(hub_unprotected),
         'target': 0, 'label': tr('无保护枢纽文件', 'unprotected hub files')}]

    return S.result('s6', tr('红线', 'Red lines'),
                    tr('你的红线救过你吗', 'have your red lines ever saved you'), score, summary,
                    metrics=metrics, evidence=ev, gaps=gaps)
