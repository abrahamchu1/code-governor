# -*- coding: utf-8 -*-
"""守门官。

和另外七个官员最大的区别：它是唯一在**改动落地之前**说话的。

判定只有一件事——「这个改动登记过吗」。
  命中红线 + 没登记  → FAIL，事故候选，转复盘官立案
  命中红线 + 登记了但没说影响面/没实跑 → WARN
  不命中红线 + 没登记 → WARN（不阻断，但记账）
  登记了且四件套齐全 → OK

四件套：改了什么（note）／影响面（impact）／实跑结果（ran）／涉及路径（paths）。
少一件都不算完整登记——这是 2026-11-21 定稿的口径，不是额外加的闸门。

登记：gov.py claim -m "改了什么" --impact "影响面" --ran "实跑结论" -p 路径1 -p 路径2
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import common as C  # noqa: E402
from lib.i18n import tr  # noqa: E402


def _walk_recent(root: Path, cutoff: float, ignore_globs, cap=20000):
    """只收 mtime 晚于 cutoff 的文件。cap 防止某些项目把目录撑爆。"""
    if not root.exists():
        return []
    hits = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in C.SKIP_DIRS]
        for name in filenames:
            if len(hits) >= cap:
                return hits
            p = Path(dirpath) / name
            try:
                st = p.stat()
            except OSError:
                continue
            if st.st_mtime < cutoff:
                continue
            if any(_glob_hit(p, g) for g in ignore_globs):
                continue
            hits.append((p.as_posix(), st.st_mtime, st.st_size))
    return hits


def _glob_hit(p: Path, pattern: str):
    try:
        if p.match(pattern):
            return True
        # 目录形态的 pattern，如 reports/*
        if '/' in pattern:
            head, _, tail = pattern.rpartition('/')
            return p.parent.as_posix().endswith(head) and p.match(tail or '*')
    except Exception:
        return False
    return False


def _missing_parts(claim):
    need = {'note': tr('改了什么', 'what changed'),
            'impact': tr('影响面', 'what it touches'),
            'ran': tr('实跑结果', 'what you actually ran')}
    return [zh for k, zh in need.items() if not (claim.get(k) or '').strip()]


def check(ctx):
    gcfg = ctx.cfg.get('guard') or {}
    hours = int(gcfg.get('lookback_hours', 24))
    ignore = gcfg.get('ignore_globs') or []
    registry = C.claims_registry(ctx.cfg)
    claims = registry
    cutoff = time.time() - hours * 3600
    now_ts = time.time()

    idx = C.redline_index(ctx.redlines)
    # mtime 不是证据。同步、复制、备份都会碰 mtime，但内容没动。
    # 只有内容指纹变了才算「改动」——这才是「静默篡改」的判据。
    base_files = (C.load_json(C.BASELINE_DIR / 'redline.json') or {}).get('files') or {}
    roots = []
    for key, t in (ctx.cfg.get('targets') or {}).items():
        r = Path(t.get('root') or '')
        if r.is_dir():
            roots.append((key, r))

    total = hit_red = registered = 0
    hit_rows, hint_rows, warn_rows = [], [], []

    for key, root in roots:
        rows = _walk_recent(root, cutoff, ignore)
        total += len(rows)
        for posix, mtime, size in rows:
            hits = [(lab, lv) for p, lab, kind, lv, _rid in idx if posix == p]
            claim = C.match_claim(posix, claims, now_ts)
            if claim:
                registered += 1
                miss = _missing_parts(claim)
                if miss and hits:
                    warn_rows.append((posix, hits[0][0],
                                      tr('登记不全：缺 ', 'incomplete claim, missing ')
                                      + tr('、', ', ').join(miss)))
                continue
            if hits:
                sha = C.sha256_file(posix)
                if base_files.get(posix) == sha:
                    continue
                # 只有 absolute 才算「违规改动」；advisory 是「值得知道」——把提示级
                # 也判失败，等于把两级又合回一级，人会把整页结论一起跳过。
                hard = [h for h in hits if h[1] == 'absolute']
                if hard:
                    hit_red += 1
                    hit_rows.append((posix, hard[0][0], size, mtime))
                else:
                    hint_rows.append((posix, hits[0][0]))

    ctx.metric(**{tr('近时段', 'window'): f'{hours}h',
                  tr('触碰文件', 'files touched'): total,
                  tr('已登记', 'claimed'): registered,
                  tr('未登记且内容真变', 'unclaimed with real change'): hit_red,
                  tr('提示级未登记', 'advisory unclaimed'): len(hint_rows)})
    if base_files:
        ctx.note(tr('mtime 被碰但内容未变的文件不计入失败——同步/复制会改 mtime，'
                    '那不是篡改。',
                    'Files whose mtime moved but whose content did not are not '
                    'counted: sync/copy touches mtime, that is not tampering.'))

    for posix, label, size, mtime in hit_rows[:20]:
        when = time.strftime('%m-%d %H:%M', time.localtime(mtime))
        ctx.fail('guard-redline',
                 tr('红线文件被改且未登记：%s', 'red-line file changed without a claim: %s')
                 % Path(posix).name,
                 tr('命中：%s\n时间：%s　大小：%dB\n路径：%s\n处理：若非本人所为，按事故立案；'
                    '若是本人所为，补登记后再跑一次。',
                    'hit: %s\ntime: %s  size: %dB\npath: %s\nnext: if this was not '
                    'you, open a case; if it was, record a claim and run again.')
                 % (label, when, size, posix),
                 refs=[posix])
    if len(hit_rows) > 20:
        ctx.warn('guard-more', tr('另有 %d 个未登记的违规改动未展开',
                                 '%d more unclaimed red-line changes not shown')
                 % (len(hit_rows) - 20))

    for posix, label, why in warn_rows[:10]:
        ctx.warn('guard-partial',
                 tr('登记不全：%s', 'incomplete claim: %s') % Path(posix).name,
                 tr('%s\n%s\n路径：%s', '%s\n%s\npath: %s') % (label, why, posix))

    # 提示级：只报不动。这一段的用处是「你知道自己碰了红线，也知道没登记」，
    # 不是「你犯了错」。混进失败行里，等于把两级判据又合并了。
    if hint_rows:
        shown = tr('、', ', ').join(
            (tr('%s（%s）', '%s (%s)') % (Path(p).name, lab))
            for p, lab in hint_rows[:5])
        ctx.warn('guard-advisory',
                 tr('提示级红线文件有改动未登记：%d 个',
                    '%d advisory red-line files changed without a claim')
                 % len(hint_rows),
                 tr('%s\n这类条目不影响结论，只提醒「改过且没留痕」。要留痕就补一条 claim。',
                    '%s\nThese do not change the verdict; they just say "touched, '
                    'not recorded". Record a claim to fix that.') % shown)

    if not claims and hit_red:
        ctx.warn('no-registry',
                 tr('登记簿是空的，但红线内容真的变了',
                    'no claims at all, yet red-line content really changed'),
                 tr('%d 小时内 %d 个红线文件内容变化，一条登记都没有。'
                    '守门官只能看出「没登记」，看不出「改了什么图什么」。',
                    '%d red-line files changed within %d hours and not one claim was '
                    'recorded. This officer sees "unclaimed"; it cannot see intent.')
                 % (hours, hit_red))
    elif not claims:
        ctx.note(tr('登记簿还是空的。等真出现红线改动时会在这里要求登记。',
                    'No claims recorded yet. When red-line content actually changes, '
                    'this is where a claim will be required.'))

    if hit_red == 0 and not warn_rows:
        ctx.ok('gate-clear', tr('近 %d 小时无未登记的绝对红线改动',
                                'no unclaimed absolute red-line change in the last %d hours')
               % hours)
