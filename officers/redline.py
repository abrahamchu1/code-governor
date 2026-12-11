# -*- coding: utf-8 -*-
"""红线官。

两种判定，对应两种真实的坏情况：

  禁止型（deny）——同一个文件，哈希变了、基线对不上。这是「静默篡改」。
  配对型（pair）——同一份代码存在多处拷贝（源 / engines / 打包件），
                    改了一处没改其他处。这是「改了个寂寞」，比不改更危险：
                    preflight 会拒，或者跑的还是旧件。

口径：
  - 只读 redlines.json，不自行增删红线。发现该加红线的地方，写进 notes 报给人。
  - 无基线时不判失败，判 SKIP 并提示 gov.py init。第一次跑就红会让人关掉它。
  - 基线不存在于某文件（新加的红线项）判 WARN，不判 FAIL。
"""
from __future__ import annotations

import glob
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import common as C  # noqa: E402
from lib.i18n import tr  # noqa: E402


def _resolve(root, p):
    q = Path(p)
    return q if q.is_absolute() else Path(root) / p


def _expand(root, pattern):
    """一个红线条目路径 → {绝对posix: sha256}。

    支持三种写法：文件、目录、通配符。
    通配符是为「执法细则」这类红线加的：officers/ 目录下既有 8 个 py，
    也有几十兆的生成物（align 报告、cleaner 运行记录）。整目录纳入基线会
    把基线撑到几十兆，并且生成物一变就天天误报——那样的红线会被直接关掉。
    """
    q = Path(pattern)
    raw = (q if q.is_absolute() else Path(root) / pattern).as_posix()
    if any(ch in raw for ch in '*?['):
        hits = [Path(h) for h in glob.glob(raw, recursive=True)]
    else:
        hits = [Path(raw)]
    out = {}
    for h in hits:
        if h.is_file():
            out[h.as_posix()] = C.sha256_file(h)
        elif h.is_dir():
            for rel, sha in C.tree_hashes(h).items():
                out[f'{h.as_posix()}/{rel}'] = sha
    return out


def _expand_item(root, item):
    out = {}
    for p in item.get('paths') or []:
        out.update(_expand(root, p))
    return out


def _snapshot_group(group):
    """返回 (files{abs:sha}, missing[]) 。files 是这一组红线的全部文件。"""
    root = group.get('root') or C.REDLINES_PATH.parent.as_posix()
    files, missing = {}, []
    for item in group.get('deny') or []:
        got = _expand_item(root, item)
        files.update(got)
        if not got:
            missing += [p for p in item.get('paths') or []]
    for pair in group.get('pair') or []:
        for m in pair.get('members') or []:
            fp = Path(m)
            if fp.is_file():
                files[fp.as_posix()] = C.sha256_file(fp)
            else:
                missing.append(fp.as_posix())
    return files, missing


def build_baseline(ctx, keys=None):
    """落基线。gov.py init 调它。返回基线字典。

    keys 指定时只封这几组——导入新工程时只该封它自己，整份重封等于把
    其他工程此刻的样子当成基线，顺手洗掉它们的漂移。
    """
    base = {'sealed_at': C.now_iso(), 'deny': {}, 'pair': {}, 'files': {}}
    groups = (ctx.redlines or {}).get('groups') or {}
    if keys:
        groups = {k: v for k, v in groups.items() if k in keys}
    for gkey, group in groups.items():
        root = group.get('root') or C.REDLINES_PATH.parent.as_posix()
        for item in group.get('deny') or []:
            hashes = _expand_item(root, item)
            base['deny'][f'{gkey}/{item["id"]}'] = C.digest(hashes)
            base['files'].update(hashes)
        for pair in group.get('pair') or []:
            sig = []
            for m in pair.get('members') or []:
                fp = Path(m)
                sha = C.sha256_file(fp) if fp.is_file() else 'MISSING'
                sig.append(sha)
                if fp.is_file():
                    base['files'][fp.as_posix()] = sha
            base['pair'][f'{gkey}/{pair["id"]}'] = sig
    return base


def check(ctx):
    base = C.load_json(C.BASELINE_DIR / 'redline.json') or {}
    groups = (ctx.redlines or {}).get('groups') or {}
    if not groups:
        ctx.skip('no-config', tr('红线清单为空', 'the red-line list is empty'))
        return

    # signed-criteria 元规则：未签则本官的结论只是草案。此前这条规则没有任何
    # 执行者（全仓 py 里 0 处读 signed_by），2026-12-09 工单 T-0229 审计出来的。
    # 规则管的是两份文件，就得报两份——只报红线等于只执行了半条。
    from lib import rsign as RS
    st = RS.state(ctx.redlines)
    if not st['ok']:
        ctx.warn('unsigned',
                 tr('红线清单未签（草案）：%s', 'red-line list unsigned (draft): %s')
                 % st['why'],
                 tr('signed-criteria 元规则要求判据表与红线清单都签过字才算生效。'
                    '未签期间本官输出一律按草案读，不得当作「规则已生效」的依据。'
                    '签一条命令：gov.py redline sign --by <名字>。'
                    '（代码不代签：替人签名等于伪造出处。）',
                    'The signed-criteria meta-rule needs both the criteria table and '
                    'the red-line list signed before either counts as in force. '
                    'While unsigned, this officer\'s output is a draft, not evidence '
                    'that the rule applies. One command: '
                    'gov.py redline sign --by <name>. (Code never signs for you: a '
                    'forged attribution is worse than no signature.)'))
    cs = RS.criteria_state()
    if not cs['ok']:
        how = (tr('补录的摘要只锚定此后不再改动，签名当时那份内容与今天这份是否一致'
                  '凭摘要证明不了；重签一次才算生效。',
                  'A backfilled digest only anchors from that moment; it cannot prove '
                  'the signed content equals today\'s. Sign again to make it count.')
               if cs.get('backfilled') else '')
        ctx.warn('criteria-unsigned',
                 tr('判据表未生效（草案）：%s', 'criteria not in force (draft): %s')
                 % cs['why'],
                 tr('signed-criteria 元规则的另一半。判据表是宪法，它没生效时所有'
                    '「按判据判」的结论都只是草案。',
                    'The other half of the signed-criteria meta-rule. The criteria '
                    'table is the constitution: while it is not in force, every '
                    '"judged by the criteria" verdict is only a draft.')
                 + how
                 + tr('签：gov.py criteria sign --by <名字>。',
                      'Sign: gov.py criteria sign --by <name>.'))

    if not base.get('deny') and not base.get('pair'):
        ctx.skip('no-baseline', tr('红线基线还没落', 'no red-line baseline sealed'),
                 tr('先跑一次 gov.py init 把当前状态封成基线，之后任何变化都会被这个基线照出来。',
                    'Run gov.py init once to seal the current state as the baseline; '
                    'any later change will show up against it.'))
        ctx.note(tr('没基线时红线官不判失败——第一次就红会被人直接关掉。',
                    'With no baseline this officer does not fail: going red on the '
                    'first run gets it switched off.'))
        return

    old_files = base.get('files') or {}
    changed_total = 0

    for gkey, group in groups.items():
        label = C.data_label(group, gkey)
        root = group.get('root') or C.REDLINES_PATH.parent.as_posix()

        # ---- 禁止型
        for item in group.get('deny') or []:
            key = f'{gkey}/{item["id"]}'
            hashes = _expand_item(root, item)
            if not hashes:
                ctx.warn('deny-missing',
                         tr('%s · %s：文件找不到', '%s · %s: files not found')
                         % (label, C.data_label(item, item.get('id'))),
                         tr('红线指向的路径全部不存在，依据：%s',
                            'every path this red line points at is missing; '
                            'declared: %s') % item.get('paths'))
                continue

            want = base['deny'].get(key)
            if want is None:
                ctx.warn('deny-new',
                         tr('%s · %s：基线里没有这一项',
                            '%s · %s: not in the baseline')
                         % (label, C.data_label(item, item.get('id'))),
                         tr('新增的红线项，跑 gov.py init 补基线后才开始比对',
                            'A newly added red line; run gov.py init to seal it '
                            'before comparison starts.'))
                continue

            got = C.digest(hashes)
            if got == want:
                continue

            diffs = [p for p, sha in hashes.items() if old_files.get(p) != sha]
            added = [p for p in hashes if p not in old_files]
            # 通配符条目没法判「消失」，只判内容变化。
            gone = [p for p in item.get('paths') or []
                    if not any(ch in p for ch in '*?[') and _resolve(root, p).exists() is False]
            detail = [tr('变了 %d 个文件：', '%d files changed:') % len(diffs)]
            detail += [f'  - {Path(p).name}' for p in diffs[:8]]
            if len(diffs) > 8:
                detail.append(tr('  - 还有 %d 个', '  - %d more') % (len(diffs) - 8))
            if added:
                detail.append(tr('新增 %d 个文件', '%d files added') % len(added))
            if gone:
                detail.append(tr('消失 %d 个路径', '%d paths gone') % len(gone))
            detail.append(tr('原因：%s', 'why: %s') % item.get('why', ''))
            # 两级：absolute 是「改了就是事故」，advisory 是「改了要知道」。
            # 提示级也判 FAIL 的话，首页会天天挂着几条没人打算处理的失败，
            # 真出事那天就没人看了。
            if (item.get('level') or 'advisory') == 'absolute':
                ctx.fail('deny-hit',
                         tr('%s · %s：被改动，基线对不上',
                            '%s · %s: changed, does not match the baseline')
                         % (label, C.data_label(item, item.get('id'))),
                         '\n'.join(detail), refs=[h for h in item.get('paths') or []])
            else:
                ctx.warn('deny-hint',
                         tr('%s · %s：改了且没留痕（提示级）',
                            '%s · %s: changed with no trace (advisory)')
                         % (label, C.data_label(item, item.get('id'))),
                         '\n'.join(detail), refs=[h for h in item.get('paths') or []])
            changed_total += 1

        # ---- 配对型
        for pair in group.get('pair') or []:
            key = f'{gkey}/{pair["id"]}'
            members = pair.get('members') or []
            shas = {}
            for m in members:
                fp = Path(m)
                shas[m] = C.sha256_file(fp) if fp.is_file() else 'MISSING'
            old = base['pair'].get(key)
            if old is None:
                ctx.warn('pair-new',
                         tr('%s · %s：基线里没有这一组', '%s · %s: group not in the baseline')
                         % (label, C.data_label(pair, pair.get('id'))))
                continue

            now_changed = [m for m in members if shas[m] != (old[members.index(m)] if members.index(m) < len(old) else None)]
            if not now_changed:
                continue

            if len(now_changed) < len(members):
                lack = [Path(m).name + f'（{Path(m).parent.as_posix()}）'
                        for m in members if m not in now_changed]
                emit = ctx.fail if (pair.get('level') or 'advisory') == 'absolute' else ctx.warn
                emit('pair-half',
                     tr('%s · %s：只改了一半', '%s · %s: only half changed')
                     % (label, C.data_label(pair, pair.get('id'))),
                     tr('已改：', 'changed: ') + tr('、', ', ').join(
                         Path(m).name for m in now_changed)
                     + tr('\n没改：', '\nuntouched: ') + tr('、', ', ').join(lack)
                     + tr('\n原因：%s', '\nwhy: %s') % pair.get('why', ''),
                     refs=members)
                changed_total += 1
            else:
                uniq = {s for s in shas.values()}
                if len(uniq) > 1:
                    emit = ctx.fail if (pair.get('level') or 'advisory') == 'absolute' else ctx.warn
                    emit('pair-drift',
                         tr('%s · %s：都改了但内容不一致',
                            '%s · %s: all changed, but they disagree')
                         % (label, C.data_label(pair, pair.get('id'))),
                         tr('多份拷贝哈希不同，说明改了源码没重新打包，或打包完又动了源码。',
                            'The copies hash differently: either the source changed '
                            'without a rebuild, or the source moved after the build.')
                         + tr('\n原因：%s', '\nwhy: %s') % pair.get('why', ''),
                         refs=members)
                    changed_total += 1
                else:
                    ctx.warn('pair-synced',
                             tr('%s · %s：成组改动已同步', '%s · %s: changed together, in sync')
                             % (label, C.data_label(pair, pair.get('id'))),
                             tr('两处内容一致，但没有登记。建议补一次 gov.py claim，'
                                '否则守门官下次会把它当未登记改动。',
                                'Both sides match, but nothing was claimed. Record a '
                                'gov.py claim, or the next gate run treats this as an '
                                'unclaimed change.'), refs=members)

    ctx.metric(**{tr('红线组数', 'red-line groups'): len(groups),
                  tr('被动过的组', 'groups touched'): changed_total,
                  tr('基线时间', 'baseline sealed'): (base.get('sealed_at') or '—')[:16]})
    if changed_total == 0:
        ctx.ok('all-clean', tr('全部红线未动', 'no red line moved'))
