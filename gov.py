#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""治理器 · 主控。八个子命令，够用就这八个。

体检（最常用的一条，不需要配置文件）：
    gov.py check [目录]         六条症状线打分 + 先做哪三件
    gov.py check [目录] --json  完整数据
    gov.py check [目录] --html  另存一份独立 HTML 报告
    gov.py check [目录] --to-ticket   检出的问题落成工单

基线（想追「标准有没有被悄悄改过」才需要）：
    gov.py init                 落基线（红线 + 断言）。第一次必须跑。
    gov.py init --only key      只重封某个工程的基线，不碰其他工程
    gov.py status               看基线封在什么时候、哪些文件被保护

工单池（发现 → 处置 → 关单）：
    gov.py ticket new -t ...    立一张单
    gov.py ticket list          看板（--block ready 只看现在能动手的）
    gov.py ticket note -t ... -p 路径   从对话里记一条
    gov.py ticket block T-0001 --as ready -m "卡在哪"
    gov.py ticket start T-0001
    gov.py ticket submit T-0001 --claim cXXXXXX
    gov.py ticket verify T-0001 --cmd "..." --run
    gov.py ticket close T-0001 --rule criteria|redlines|none
    gov.py ticket wontfix T-0001 -m "为什么不修"
    gov.py backlog              看哪条回写还没真进判据

变更登记与事故：
    gov.py claim -m ... -p ...  登记一次变更（事中门认这个）
    gov.py case -t ...          立事故案

事中门（退出码 0 放行 / 1 拒绝，可直接接在脚本后面）：
    gov.py gate --action edit -p 路径
    gov.py gate --action pack
    gov.py gate --action send -p 文件

三条不许破的规矩（来自 criteria.total_rules）：
  治理器不得自行加规则；不得宣布自己合格；发现了问题只出单，不替人决定修不修。
"""
from __future__ import annotations

import argparse
import glob
import importlib.util
import json
import os
import subprocess
import sys
import time
import traceback
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

GOV_HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(GOV_HOME))
from lib import common as C  # noqa: E402
from lib import i18n as I18N  # noqa: E402
from lib.i18n import tr  # noqa: E402



# ---------------------------------------------------------------- 工具


def _dw(s):
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in str(s))


def _pad(s, n):
    s = str(s)
    return s + ' ' * max(0, n - _dw(s))


def _clip(s, n):
    s = str(s).replace('\n', ' ')
    return s if _dw(s) <= n else s[: max(1, n // 2 - 1)] + '…'


# ---------------------------------------------------------------- 子命令

def _expand_paths(root, pattern):
    """一条红线路径 → {绝对 posix: sha256}。文件、目录、通配符都认。

    通配符不是锦上添花：整目录纳入基线会把生成物也带进去，基线一撑到几十兆，
    生成物一变就天天误报——那样的红线最后一定会被人关掉。
    """
    q = Path(pattern)
    raw = (q if q.is_absolute() else Path(root) / pattern).as_posix()
    hits = ([Path(h) for h in glob.glob(raw, recursive=True)]
            if any(c in raw for c in '*?[') else [Path(raw)])
    out = {}
    for h in hits:
        if h.is_file():
            out[h.as_posix()] = C.sha256_file(h)
        elif h.is_dir():
            for rel, sha in C.tree_hashes(h).items():
                out[f'{h.as_posix()}/{rel}'] = sha
    return out


def cmd_init(args):
    """封红线基线：把受保护文件此刻的指纹记下来。

    没有基线，红线清单只是一份愿望清单——写着「这个文件不能动」，但没人知道
    它原来长什么样。封了之后才谈得上「标准有没有被悄悄改过」。
    """
    C.ensure_dirs()
    only = [k.strip() for k in (getattr(args, 'only', None) or '').split(',')
            if k.strip()] or None
    groups = (C.load_json(C.REDLINES_PATH, {}) or {}).get('groups') or {}
    if only:
        groups = {k: v for k, v in groups.items() if k in only}
    if not groups:
        print(tr('红线清单是空的，没有可封的东西。',
                 'The red line list is empty, so there is nothing to seal.'))
        print(tr('先编辑 %s：加一组 groups，写清 root、paths、why。',
                 'Edit %s first: add a group under groups with root, paths and why.')
              % C.REDLINES_PATH.as_posix())
        print(tr('空着也是对的——红线该由人定，工具不替你决定哪些文件不能动。',
                 'Leaving it empty is also fine — red lines are the human\'s call; '
                 'the tool does not decide which files are off limits.'))
        return 1

    base = {'sealed_at': C.now_iso(), 'deny': {}, 'pair': {}, 'files': {}}
    for gkey, group in groups.items():
        # root 留空 = 这份清单自己所在的仓库。锚在清单文件的父目录上，
        # clone 到哪儿都跟着走，不会因为换了目录就整组静默失效。
        root = group.get('root') or C.REDLINES_PATH.parent.as_posix()
        for item in group.get('deny') or []:
            hashes = {}
            for pat in item.get('paths') or []:
                hashes.update(_expand_paths(root, pat))
            base['deny'][f'{gkey}/{item["id"]}'] = C.digest(hashes)
            base['files'].update(hashes)
        for pair in group.get('pair') or []:
            sig = []
            for m in pair.get('members') or []:
                fp = Path(m)
                sig.append(C.sha256_file(fp) if fp.is_file() else 'MISSING')
                if fp.is_file():
                    base['files'][fp.as_posix()] = C.sha256_file(fp)
            base['pair'][f'{gkey}/{pair["id"]}'] = sig

    path = C.BASELINE_DIR / 'redline.json'
    if only:
        # 只为某几组重封时不能整份覆盖：整份重封等于把其他工程「此刻的样子」
        # 当成基线，顺手把它们的漂移洗白。
        merged = C.load_json(path) or {}
        for sec in ('deny', 'pair', 'files'):
            merged.setdefault(sec, {})
        for sec in ('deny', 'pair'):
            for k in [k for k in merged[sec] if k.split('/')[0] in only]:
                merged[sec].pop(k, None)
        merged['deny'].update(base['deny'])
        merged['pair'].update(base['pair'])
        merged['files'].update(base['files'])
        merged['sealed_at'] = base['sealed_at']
        merged['scoped_at'] = {**(merged.get('scoped_at') or {}),
                               **{k: base['sealed_at'] for k in only}}
        C.save_json(path, merged)
        print(tr('红线基线（只重封 %s）：%d 个禁止项，%d 个配对组，%d 个文件；其余组原样保留',
                 'Red line baseline (re-sealed %s only): %d entries, %d pairings, '
                 '%d files fingerprinted; other groups untouched')
              % (', '.join(only), len(base['deny']), len(base['pair']),
                 len(base['files'])))
    else:
        C.save_json(path, base)
        print(tr('红线基线：%d 个禁止项，%d 个配对组，%d 个文件',
                 'Red line baseline: %d entries, %d pairings, %d files fingerprinted')
              % (len(base['deny']), len(base['pair']), len(base['files'])))

    print(tr('\n基线落在 %s', '\nBaseline written to %s')
          % C.BASELINE_DIR.as_posix())
    print(tr('之后这些文件一变，gov.py check 的 S6 会指出来。',
             'From now on, if these files change, S6 in gov.py check will say so.'))
    print(tr('要改它们先 gov.py claim 登记——登记过的不算偷偷改。',
             'Record the change with gov.py claim first — a registered change '
             'is not a quiet one.'))
    return 0


def ilabel(item):
    """红线项显示名，口径同 glabel：英文模式优先 label_en，其次 id。"""
    if I18N.is_en():
        return item.get('label_en') or item.get('id') or ''
    return item.get('label') or item.get('id') or ''


def glabel(group, key):
    """红线组显示名。英文模式下没写 label_en 就退回组名（键）。

    不硬翻那个中文标签：它是人写的，翻错了比不翻更糟，而且下次改标签的人
    不会想到还有一份英文在别处。组名是 redlines.json 里真实存在的键，
    英文读者照着它去文件里找，找得到；中文标签找得到字，找不到位置。
    """
    if I18N.is_en():
        return group.get('label_en') or key
    return group.get('label') or key


def cmd_align(args):
    """锚点对账：行号追上 md 改动；报「改了却没账本管」的缺口（实现在 lib/align.py）。"""
    from lib import align as A
    return A.run(args)


# ---------------------------------------------------------------- 官员

# 官 → 实现文件名。只列有实现的：`run` 会跳过缺失的那几个并说明原因，
# 不抛异常——一个人只装了其中两个官，不该连跑都跑不起来。
MOD_MAP = {k: k for k in C.OFFICER_ORDER}
MARK = {'OK': 'OK  ', 'WARN': 'WARN', 'FAIL': 'FAIL', 'SKIP': 'SKIP'}


def _mod(key):
    name = MOD_MAP.get(key)
    if not name:
        raise SystemExit(tr('!! 没有这个官：%s（可选：%s）',
                            '!! no such officer: %s (available: %s)')
                         % (key, ', '.join(MOD_MAP)))
    path = C.OFFICERS_DIR / f'{name}.py'
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location(f'gov_{name}', path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _officer_name(key):
    """官员显示名。英文模式优先 name_en，没写就退回 key——不硬翻人写的中文名。"""
    meta = ((C.load_json(C.CRITERIA_PATH, {}) or {}).get('officers')
            or {}).get(key, {})
    if I18N.is_en():
        return meta.get('name_en') or key
    return meta.get('name') or key


def run_one(key, dry=True):
    """跑一个官：落盘结果、记流水，返回它的判定等级。"""
    ctx = C.Ctx(dry_run=dry)
    t0 = C.now_iso()
    started = time.time()
    mod = _mod(key)
    if mod is None:
        ctx.skip('no-impl', tr('这个官还没有实现：officers/%s.py',
                               'this officer has no implementation yet: '
                               'officers/%s.py') % key)
    elif not ((ctx.cfg.get('officers') or {}).get(key) or {}).get('enabled', True):
        ctx.skip('disabled', tr('已停用', 'disabled in config'))
    else:
        try:
            mod.check(ctx)
        except Exception:
            ctx.fail('officer-crash', tr('%s 官员自己崩了', 'the %s officer crashed') % key,
                     traceback.format_exc()[-1500:])
    findings = ctx.take()
    return C.write_result(key, _officer_name(key), findings, ctx.metrics, ctx.notes,
                          t0, time.time() - started, dry)


def cmd_run(args):
    """跑一遍所有官（或指定的几个），默认预演，--live 才落盘。"""
    keys = (list(C.OFFICER_ORDER)
            if (not args.officer or args.officer == 'all')
            else [k.strip() for k in args.officer.split(',') if k.strip()])
    dry = not args.live
    results = []
    for k in keys:
        r = run_one(k, dry=dry)
        results.append(r)
        if not args.quiet:
            print('[%s] %s %s' % (MARK.get(r['status'], r['status']).strip(),
                                  _pad(r['name'], 10), r['summary']))
            if args.verbose:
                for f in r['to_human']:
                    print('        - %s' % f['title'])
    if args.json:
        print(json.dumps([{k: r[k] for k in ('officer', 'name', 'status', 'summary',
                                             'counts', 'to_human', 'metrics')}
                          for r in results], ensure_ascii=False, indent=2))
    if dry and not args.json:
        print(tr('\n（预演：没写历史、没出日报。真落盘加 --live）',
                 '\n(dry run: nothing written. Add --live to persist.)'))
    if not args.json and not args.quiet:
        from lib import rsign as RS
        b = RS.banner()
        if b:
            print(tr('\n（%s）', '\n(%s)') % b)
    if not dry and not args.json:
        # 日报刷不刷不看 quiet：-q 只是少打几行，不该让日报停在上一轮。
        try:
            out = write_summary(silent=True)
            if out and not args.quiet:
                data = C.all_latest()
                nf = sum(1 for d in data.values() if d['status'] == 'FAIL')
                nw = sum(1 for d in data.values() if d['status'] == 'WARN')
                print(tr('\n日报已刷新：%s（%d 失败 / %d 警告）',
                         '\nDaily digest refreshed: %s (%d fail / %d warn)')
                      % (out.name, nf, nw))
        except Exception as exc:                                # noqa: BLE001
            print(tr('\n日报没写成（%s）', '\ndigest not written (%s)') % exc)
    bad = [r for r in results if r['status'] == 'FAIL']
    return 2 if bad else 0


def write_summary(silent=False):
    """把各官最新结论写成 reports/<日期>-summary.md。

    抽出来给 run 收尾也调用：否则会留下「上午已全 OK、汇总还写着凌晨的 2 项失败」
    两份彼此矛盾的结论，人读日报可能拿到已经作废的那份。
    """
    data = C.all_latest()
    if not data:
        return None
    fails = [(k, d) for k, d in data.items() if d['status'] == 'FAIL']
    warns = [(k, d) for k, d in data.items() if d['status'] == 'WARN']
    n_ok = len([k for k in data if data[k]['status'] == 'OK'])
    lines = [tr('# 治理器日报 · %s', '# Governor daily digest · %s') % C.today_str(), '',
             tr('检查里 **%d 项失败、%d 项警告、%d 个通过**。',
                'This run: **%d failed, %d warned, %d passed**.')
             % (len(fails), len(warns), n_ok), '',
             tr('> 写于 %s（每次 run --live 收尾自动刷新）',
                '> written %s (refreshed at the end of every run --live)')
             % C.now_iso()[:16].replace('T', ' '), '']
    if fails:
        lines += [tr('## 要你决策的（按失败优先）', '## Needs your decision (failures first)'), '']
        n = 0
        for k, d in fails + warns:
            for f in d.get('to_human') or []:
                n += 1
                lines.append('%d. **%s** · %s' % (n, d['name'], f['title']))
                if f.get('detail'):
                    lines += ['   ' + ln for ln in str(f['detail']).splitlines()[:4]]
        if n > 5:
            lines += ['', tr('> 超过 5 条。按总则，超出部分是噪声——先修规则，不是先修问题。',
                             '> More than 5. By the standing rules the excess is noise: '
                             'fix the rule before the problem.')]
    else:
        lines += [tr('## 无失败', '## No failures'), '',
                  tr('全部通过。注意：全绿不等于没问题，等于这几条判据没抓到问题。',
                     'All clear. Note: all green does not mean no problems — it means '
                     'these criteria found none.')]
    lines += ['', tr('## 各官摘要', '## Per-officer summary'), '']
    for k in C.OFFICER_ORDER:
        d = data.get(k)
        if d:
            lines.append('- **%s**（%s）：%s' % (d['name'], d['status'], d['summary'])
                         if not I18N.is_en()
                         else '- **%s** (%s): %s' % (d['name'], d['status'], d['summary']))
    out = C.REPORTS_DIR / (  # i18n: ok
        '%s-summary.md' % C.today_str() if I18N.is_en() else '%s-汇总.md' % C.today_str())
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
    if not silent:
        print('\n'.join(lines))
    return out


def cmd_report(args):
    data = C.all_latest()
    if not data:
        print(tr('没有可汇总的结果，先跑 gov.py run --live',
                 'nothing to summarise; run gov.py run --live first'))
        return 1
    out = write_summary()
    print(tr('\n已写：%s', '\nwritten: %s') % out.as_posix())
    return 0


def cmd_hourly(args):
    """每小时只做两件事：看红线有没有动，看改动有没有登记。多跑一件都是噪声。"""
    rows = []
    bad = False
    for k in ('redline', 'guard'):
        r = run_one(k, dry=False)
        rows.append(r)
        bad = bad or r['status'] == 'FAIL'
    stamp = datetime.now().strftime('%m-%d %H:%M')
    if not bad:
        print('[%s] %s %s' % (
            stamp,
            tr('红线未动，改动已登记。', 'red lines unmoved, changes claimed.'),
            ' / '.join('%s %s' % (r['name'], r['status']) for r in rows)))
        return 0
    print('[%s] %s' % (stamp, tr('有失败项，需要人看：', 'failures need a human:')))
    for r in rows:
        if r['status'] != 'OK':
            print('  [%s] %s %s' % (MARK.get(r['status'], r['status']).strip(),
                                    r['name'], r['summary']))
    return 2


def cmd_status(args):
    """一眼看完：红线封了什么、工单池什么样、上次体检多少分。"""
    base = C.load_json(C.BASELINE_DIR / 'redline.json', {}) or {}
    groups = (C.load_json(C.REDLINES_PATH, {}) or {}).get('groups') or {}
    print(tr('红线', 'Red lines'))
    if not groups:
        print(tr('  清单是空的——还没有任何文件受保护。',
                 '  the list is empty — nothing is protected yet.'))
    else:
        n_items = sum(len(g.get('deny') or []) for g in groups.values())
        n_files = len(base.get('files') or {})
        print(tr('  %d 组 · %d 个禁止项 · %d 个文件有指纹',
                 '  %d groups · %d entries · %d files fingerprinted')
              % (len(groups), n_items, n_files))
        for gk, g in groups.items():
            items = g.get('deny') or []
            names = tr('、', ', ').join(ilabel(i) for i in items[:3])
            print(tr('    %s：%d 项（%s%s）', '    %s: %d entries (%s%s)')
                  % (glabel(g, gk), len(items), names,
                     '…' if len(items) > 3 else ''))
    if base.get('sealed_at'):
        print(tr('  封于 %s', '  sealed %s')
              % (base.get('sealed_at') or '')[:16].replace('T', ' '))
    else:
        print(tr('  还没封基线：gov.py init', '  no baseline yet: gov.py init'))

    print(tr('\n工单', '\nTickets'))
    try:
        from lib import tickets as T
        st = T.stats(T.load())
        pend = T.pending_backlog()
        print(tr('  待修 %d · 待验 %d · 已关 %d · 回写待并入 %d',
                 '  to fix %d · to verify %d · closed %d · write-backs pending %d')
              % (st.get('fixing', 0), st.get('verifying', 0),
                 st.get('closed', 0), len(pend)))
    except Exception as exc:      # 工单池坏了不能把状态命令一起拖死
        print(tr('  读不出（%s）', '  unreadable (%s)') % exc)

    print(tr('\n体检', '\nLast check'))
    hist = C.STATE_DIR / 'check_history.jsonl'
    last = None
    if hist.exists():
        try:
            for line in hist.read_text(encoding='utf-8').splitlines():
                if line.strip():
                    last = json.loads(line)
        except (OSError, ValueError):
            last = None
    if last:
        # 历史里的 grade 是当时按中文写下的。英文模式直接读它会出中文，
        # 所以按分数现查一次档位——同一份分数，两种语言说法。
        from symptoms import thresholds as TH
        g = last.get('grade') or ''
        print(tr('  最近一次 %s 分 · %s（%s · %s）',
                 '  last %s · %s (%s · %s)')
              % (last.get('score'),
                 tr(g, TH.GRADE_EN.get(g, g)) if g else '',
                 (last.get('at') or '')[:16].replace('T', ' '),
                 last.get('root') or ''))
    else:
        print(tr('  还没跑过：gov.py check .', '  never run: gov.py check .'))
    return 0


def _claim_id(now, taken: set[str]) -> str:
    """登记编号：`c` + 秒级时间戳；同一秒再登记就顺延，直到不撞已有编号。

    为什么不是毫秒：编号是人手抄进 `ticket submit --claim cXXXX` 的一串数字，位数一变，
    抄错和认不出的机会跟着涨。顺延一位既保住既有形状，又保证唯一。

    为什么要唯一：`ticket submit` 与 `ticket close` 都按编号反查登记，重号时取到的是
    先写的那条——内容其实都在文件里，但工单挂错登记，事后对不上账。2026-11-30 连发
    两条撞过一次（同秒），当时靠人工错秒绕开，不该让人去记这件事。

    顺延的代价：id 里的秒数可能比 `at` 晚几秒。没有一条判据靠编号反解时间，
    `at` 才是真实时刻。
    """
    base = int(now.timestamp())
    for bump in range(120):
        cid = f'c{base + bump}'
        if cid not in taken:
            return cid
    raise SystemExit(tr('!! 编号在同一分钟内撞满了 120 个，稍等再试',
                        '!! 120 ids collided within the same minute; try again in a moment'))


FILE_LOCK_TIMEOUT = 15.0   # 等锁上限：拿不到就报错退出，不无限等
FILE_LOCK_STALE = 60.0     # 锁文件超过这么久必是上次崩溃留下的，直接收回


@contextmanager
def _registry_lock(reg_path: Path):
    """登记表写锁：两个进程同一刻写 changes.json，后写的不会把先写的整份盖掉。

    为什么锁文件而不是只顺延编号：`claim` 是「读 → 算编号 → 追加 → 写回」四步，
    两个进程都读到同一份 taken 时，顺延各自算出同一个编号，而且写回是整份覆盖——
    先写那条连内容一起没了。编号唯一只解决同一进程连发，跨进程得靠互斥。

    收回门槛（FILE_LOCK_STALE）必须远大于等锁上限（FILE_LOCK_TIMEOUT）：两者相等时，
    等着的一方会把对方手里那把正经锁当成遗留垃圾删掉，互斥当场失效。
    """
    lock = reg_path.with_name(reg_path.name + '.lock')
    lock.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + FILE_LOCK_TIMEOUT
    fd = None
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > FILE_LOCK_STALE:
                    lock.unlink()
                    continue
            except FileNotFoundError:
                continue
            if time.monotonic() > deadline:
                raise SystemExit(tr(
                    '!! 拿不到登记锁（%s）：另一条 claim 正在写，'
                    '或者锁文件是上次崩溃留下的。确认没人写之后删掉它再试。',
                    '!! cannot take the registry lock (%s): another claim is '
                    'writing, or the lock file was left by a crash. Make sure '
                    'nobody is writing, delete it, and try again.') % lock)
            time.sleep(0.05)
    try:
        os.write(fd, f'{os.getpid()} {datetime.now().isoformat(timespec="seconds")}'.encode())
        os.close(fd)
        fd = None
        yield
    finally:
        if fd is not None:
            os.close(fd)
        try:
            lock.unlink()
        except FileNotFoundError:
            pass


def cmd_claim(args):
    """认领一条判据的修改：登记谁要改哪一条，改完再封基线。"""
    reg_path = C.GOV_HOME / ((C.load_json(C.CONFIG_PATH, {}) or {}).get('guard') or {}).get(
        'registry', 'state/changes.json')
    now = datetime.now()
    paths = []
    for p in args.path or []:
        q = Path(p)
        if q.is_absolute():
            paths.append(q.as_posix())
        else:
            paths.append((Path.cwd() / q).resolve().as_posix())
    if not paths:
        raise SystemExit(tr('!! 至少给一个 -p 路径（这次改动落在哪个目录/文件）',
                            '!! give at least one -p path (what this change touches)'))
    with _registry_lock(reg_path):
        reg = C.load_json(reg_path) or {'claims': []}
        taken = {c.get('id') for c in reg.get('claims') or [] if c.get('id')}
        item = {
            'id': _claim_id(now, taken),
            'at': now.isoformat(timespec='seconds'),
            'by': args.by or os.environ.get('USERNAME') or 'unknown',
            'note': args.message or '',
            'impact': args.impact or '',
            'ran': args.ran or '',
            'paths': paths,
            'expires_at': (now + timedelta(hours=args.hours)).isoformat(timespec='seconds'),
        }
        reg.setdefault('claims', []).append(item)
        C.save_json(reg_path, reg)
    miss = [zh for k, zh in (('note', tr('改了什么', 'what changed')),
                             ('impact', tr('影响面', 'what it touches')),
                             ('ran', tr('实跑结果', 'what you actually ran')))
            if not item[k]]
    print(tr('已登记 %s：%d 个路径，%dh 内有效',
             'Recorded %s: %d paths, valid for %dh')
          % (item['id'], len(paths), args.hours))
    if miss:
        print(tr('  ! 缺 %s —— 守门官会把它算成「登记不全」。',
                 '  ! missing %s — the gate will count this as an incomplete record.')
              % tr('、', ', ').join(miss))

    return 0


def cmd_case(args):
    """案卷：一条判据的来龙去脉——谁提的、为什么、改了哪次。"""
    C.ensure_dirs()
    if not args.title:
        raise SystemExit(tr('!! 缺标题：-t "一句话说清这次事故"',
                            '!! no title: -t "one sentence on what went wrong"'))
    now = datetime.now()
    cid = args.id or f'{now.strftime("%Y%m%d")}-{len(list(C.CASES_DIR.glob("*.json"))) + 1:02d}'
    case = {
        'id': cid,
        'title': args.title,
        'opened_at': now.isoformat(timespec='seconds'),
        'severity': args.severity,
        'what': args.message or '',
        'status': 'open',
        'regression': {'cmd': args.regress or '', 'last_run': None, 'last_result': None},
    }
    C.save_json(C.CASES_DIR / f'{cid}.json', case)
    print(tr('已立案 %s：%s', 'Case opened %s: %s') % (cid, args.title))
    if not args.regress:
        print(tr('  ! 没给回归命令。复盘官不会让它结案——结案的标准是「以后再现会自动报警」。',
                 '  ! no regression command. This case cannot be closed without one '
                 '— the bar is "if it happens again, something alarms on its own".'))
    return 0


def cmd_ticket(args):
    """工单池的命令行入口，收单与手记转给 intake。"""
    from lib import tickets as T
    # 收巡检与手记走 intake，不经过工单状态机；候选池 2026-12-02 已取消，
    # 采集结果直接建单，所以只剩「收」和「记」两个动作。
    if args.action in ('intake', 'note', 'purge', 'candidates', 'cand', 'admit', 'reject'):
        from lib import intake as I
        return I.cli(args)
    # 复核：体检自动建的单挂着「等复核」，这里是人给结论的地方。
    # 单独走一个函数，因为它要落复核流水 + 否决记忆，不是简单改个标签。
    if args.action == 'review':
        verdict = 'accept' if getattr(args, 'accept', False) else (
            'reject' if getattr(args, 'reject', False) else '')
        if not args.tid:
            raise SystemExit(tr('!! 复核要指定工单号：gov.py ticket review T-0187 --accept',
                                '!! review needs a ticket id: '
                                'gov.py ticket review T-0187 --accept'))
        return T.review_ticket(args.tid, verdict,
                               why=(args.message or args.reason or ''),
                               by=args.by or 'human')
    return T.cmd(args.action, args.tid,
                 state=args.state, title=args.title, source=args.source,
                 code=args.code, severity=args.severity, path=args.path,
                 message=args.message, by=args.by, claim=args.claim,
                 cmd=args.cmd, run=args.run, rule=args.rule,
                 entry=args.entry, reason=args.reason, pick=args.pick,
                 block=(args.block or getattr(args, 'block_as', None)),
                 kind=getattr(args, 'kind', None),
                 page=getattr(args, 'page', None),
                 force=getattr(args, 'force', False))


def cmd_backlog(args):
    """看关单回写：哪一条声称进了判据、实际还没进。"""
    from lib import tickets as T
    all_rows = T.read_backlog()
    rows = T.pending_backlog()
    if getattr(args, 'json', False):
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    if not all_rows:
        print(tr('回写流水还空着。工单关单时会自动记一笔。',
                 'The write-back ledger is still empty. Closing a ticket adds a line here.'))
        return 0
    none_n = sum(1 for r in all_rows if r.get('target') == 'none')
    print(tr('回写流水 %d 条（其中决定不加规则 %d 条）· 待并入判据 %d 条',
             '%d rulings recorded (%d decided no new rule) · %d still not in the criteria')
          % (len(all_rows), none_n, len(rows)))
    for r in rows:
        print(f'  {r["ticket"]}  → {r["target"]}  （{r["at"][:16].replace("T", " ")}）')
        print(f'     {r["entry"]}')
    if rows:
        print(tr('\n并入方式：把 entry 原句照抄进它声称去的那份文件——',
                 '\nHow to merge: copy the entry sentence verbatim into the file it claims to belong to —'))
        print(tr('  判据（target=criteria）→ criteria.json 的 rules；',
                 '  criteria (target=criteria) → the rules list in criteria.json;'))
        print(tr('  红线（target=redlines）→ redlines.json 的 rulings（只记裁定，不动 groups.deny）。',
                 '  red lines (target=redlines) → rulings in redlines.json '
                 '(records the ruling only, never touches groups.deny).'))
        print(tr('entry 原句一出现，这条就自动从未并入列表消失。',
                 'Once that sentence appears there, the item drops off this list by itself.'))
    return 0


def cmd_gate(args):
    from lib import gate as G
    return G.run(args.action, paths=args.path, only=args.group,
                 as_json=args.json, quiet=args.quiet)


def _parse_goal(text):
    """`--goal "s1=90,s3=95"` → {'scores': {'s1': 90, 's3': 95}}。

    临时给目标用，不落盘。要长期生效就写进项目的 `.governor/goals.json`——
    目标是项目的属性，不是命令行的属性。
    """
    if not text:
        return None
    sc = {}
    for part in str(text).replace('；', ',').replace(';', ',').split(','):
        part = part.strip()
        if not part or '=' not in part:
            continue
        k, v = part.split('=', 1)
        k = k.strip().lower()
        try:
            sc[k] = float(v.strip().rstrip('%'))
        except ValueError:
            continue
    return {'scores': sc} if sc else None


def cmd_tune(args):
    """调优会话：出任务书 → 模型判断 → 收回来落工单。

    这是整个工具里唯一需要模型的地方，也是唯一不该由阈值决定的地方。
    「先做哪三件」不是算出来的：同样是差 10 分，一处是 40 行重复代码，
    一处是缺一句 docstring，杠杆差十倍，而杠杆取决于这个项目想变成什么。

    三段分工，谁都不越位：
      目标 人写（.governor/goals.json）· 诊断 模型做（读 brief 出 plan）
      判据 人签字才动（模型只能提议，写在 criteria_notes 里）
    """
    from lib import symptoms as SY
    from lib import tune_plan as TP
    root = args.path or '.'
    act = getattr(args, 'action', 'brief') or 'brief'

    if act == 'brief':
        # record=False：看一次简报不该落一条历史，否则趋势里全是「我自己在看」
        rep = SY.run_all(root, with_suggest=True, record=False)
        text = TP.brief(TP.gather(root, report=rep))
        out = getattr(args, 'out', None)
        if out:
            p = Path(out)
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text, encoding='utf-8', newline='\n')
            except OSError as e:
                print(tr('  写不了 %s：%s', '  cannot write %s: %s') % (p, e))
                return 1
            print(tr('  任务书：%s', '  Task sheet: %s') % p)
            print('')
            print(tr('  下一步：把这份交给模型读，让它按第七节格式交回 JSON，然后',
                     '  Next: hand this to the model, let it return JSON in the '
                     'shape described in section seven, then'))
            print(tr('    python gov.py tune apply <它交回来的.json> --path %s',
                     '    python gov.py tune apply <the-json-it-returned> --path %s') % root)
        else:
            print(text)
        return 0

    if act == 'apply':
        src = getattr(args, 'plan', None)
        if not src:
            print(tr('  要指定模型交回来的 JSON：gov.py tune apply plan.json',
                     '  Name the JSON the model returned: gov.py tune apply plan.json'))
            return 1
        p = Path(src)
        if not p.exists():
            print(tr('  找不到 %s', '  not found: %s') % p)
            return 1
        try:
            plan = C.load_json(p, None)
        except (OSError, ValueError) as e:
            print(tr('  读不了 %s：%s', '  cannot read %s: %s') % (p, e))
            return 1
        if not isinstance(plan, dict):
            print(tr('  这份不是 JSON 对象，收不了。',
                     '  This is not a JSON object; it cannot be accepted.'))
            return 1
        TP.save_plan(plan, root)
        made, skipped, bad = TP.apply(plan, root, by=args.by)
        reading = (plan.get('reading') or '').strip()
        if reading:
            print('')
            print(tr('  这一轮的判断：%s', '  This round\'s reading: %s') % reading)
        print('')
        if made:
            print(tr('  建单 %d 张（都挂「等复核」）：%s',
                     '  %d tickets filed (all awaiting review): %s')
                  % (len(made), tr('、', ', ').join(made)))
        else:
            print(tr('  没有建单。', '  No tickets filed.'))
        for s in skipped:
            print(tr('  跳过：%s', '  skipped: %s') % s)
        for b in bad:
            print(tr('  打回：%s', '  rejected: %s') % b)
        wh = plan.get('withheld') or []
        if wh:
            print('')
            print(tr('  模型看到了但建议先不做的 %d 件：',
                     '  %d things it saw and decided to hold back:') % len(wh))
            for w in wh[:6]:
                if isinstance(w, dict) and w.get('title'):
                    print('    · %s —— %s' % (w['title'][:50], (w.get('why') or '')[:60]))
        cn = plan.get('criteria_notes') or []
        if cn:
            print('')
            print(tr('  判据意见（要不要改由人定，工具不动）：',
                     '  Notes on the criteria (whether to change them is your call; '
                     'the tool will not touch them):'))
            for c in cn[:6]:
                if isinstance(c, dict):
                    print('    · %s：%s' % (c.get('line') or '?', (c.get('note') or '')[:70]))
        if made:
            print('')
            print(tr('  人看完把 block 改成 ready 才算接下：gov.py ticket block %s --as ready',
                     '  Nothing is accepted until you change block to ready: '
                     'gov.py ticket block %s --as ready') % made[0])
        return 0

    if act == 'status':
        plan = TP.last_plan(root)
        rep = SY.run_all(root, with_suggest=True, record=False)
        m = TP.gather(root, report=rep)
        gv = (rep.get('tune') or {}).get('goal_view')
        print('')
        print(tr('  项目 %s · 总分 %s', '  project %s · score %s')
              % (m['name'], rep.get('score')))
        if gv and gv.get('lines'):
            print(tr('  目标 %s', '  goals %s')
                  % (gv.get('mission') or tr('（没写使命）', '(no mission written)')))
            for r in gv['lines']:
                now = tr('不适用', 'n/a') if r['now'] is None else '%g' % r['now']
                tgt = '%g' % r['target']
                print(tr('    %-3s %-9s 现在 %-4s 目标 %-4s %s',
                         '    %-3s %-9s now %-4s goal %-4s %s')
                      % (r['line'].upper(), r['name'], now, tgt,
                         tr('达标', 'met') if r['hit']
                         else tr('还差 %g', '%g to go') % r['gap']))
            print(tr('  %d／%d 达标', '  %d of %d met')
                  % (gv['hit'], gv['total']))
        else:
            print(tr('  这个项目还没设目标：写 .governor/goals.json，'
                     '或先用 --goal "s1=90" 试。',
                     '  No goals set for this project yet: write '
                     '.governor/goals.json, or try --goal "s1=90" first.'))
        print(tr('  未结工单 %d 张 · 驳回记忆 %d 条',
                 '  %d open tickets · %d rejected suggestions remembered')
              % (len(m['open_tickets']), len(m['rejected'])))
        if plan:
            print(tr('  上一轮判断：%s', '  Last round\'s reading: %s')
                  % ((plan.get('reading') or '')[:90]
                     or tr('（没写）', '(not written)')))
            print(tr('  上一轮给了 %d 件建议', '  Last round proposed %d items')
                  % len(plan.get('items') or []))
        else:
            print(tr('  还没跑过调优会话。第一步：gov.py tune brief',
                     '  No tuning session yet. Start with: gov.py tune brief'))
        print('')
        return 0

    print(tr('  用法：gov.py tune brief｜apply <plan.json>｜status',
             '  usage: gov.py tune brief | apply <plan.json> | status'))
    return 1


def cmd_panel(args):
    """起桌面面板。面板要 PySide6；没装就直说，别让人对着 import 回溯猜。"""
    try:
        import PySide6  # noqa: F401
    except ImportError:
        print(tr('面板要 PySide6：pip install pyside6',
                 'the panel needs PySide6: pip install pyside6'))
        return 1
    return subprocess.call([sys.executable, str(C.GOV_HOME / 'panel.py')])


def cmd_check(args):
    """六条症状线体检：对任意仓库出一条命令的报告。

    与八官的区别：八官按「检查方法」分（哈希/扫描/测试/对齐），跑的是治理器自己
    管的工程；这里按「病症」分（规范/膨胀/漂移/缺陷/红线/调优），能对任何目录跑。
    只读，不写基线、不改判据、不碰红线。
    """
    from lib import symptoms as SY
    root = args.path or '.'
    if getattr(args, 'changed', False):
        # 只查改动文件：pre-commit 和「改完顺手看一下」用。
        rep = SY.run_changed(root)
        if args.json:
            print(json.dumps(rep, ensure_ascii=False, indent=2, default=str))
        else:
            print(SY.render_changed(rep))
        # 有会扩散的问题（克隆/撞名/影子文件）就非零退出，让 git 拦住这次提交。
        # 其余问题只报不拦：拦太狠等于教人 --no-verify。
        if getattr(args, 'strict', False) and rep.get('blocking'):
            return 1
        return 0
    rep = SY.run_all(root, with_suggest=not args.no_suggest,
                     goals=_parse_goal(getattr(args, 'goal', None)))
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print(SY.render(rep))

    if getattr(args, 'html', False):
        # 独立报告：给不在这个仓库里的人看。终端那六行要短，这份要能自己站住。
        from lib import check_report as CR
        out = C.STATE_DIR.parent / 'reports' / (
            tr('体检-%s.html', 'check-%s.html') % Path(root).resolve().name)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(CR.render(rep), encoding='utf-8', newline='\n')
        print('')
        print(tr('  报告：%s', '  report: %s') % out)

    if getattr(args, 'to_ticket', False):
        from symptoms import to_ticket
        plans = to_ticket.plan(rep['lines'], root)
        made, skipped = to_ticket.create(plans, root, by=args.by)
        print('')
        if made:
            print(tr('  建单 %d 张：%s', '  %d tickets filed: %s')
                  % (len(made), tr('、', ', ').join(made)))
        for t in skipped:
            print(tr('  跳过（池里已有同类未结单）：%s',
                     '  skipped (an open ticket of the same kind already exists): %s') % t)
        if not made and not skipped:
            print(tr('  没有需要建单的发现。', '  Nothing worth filing.'))
        print(tr('  下一步：gov.py ticket list --block ready',
                 '  next: gov.py ticket list --block ready'))
        print('')
    return 0


def cmd_redline(args):
    """红线清单：看签名状态、签字。

    只有这一个动作需要人做（签字），其余全是只读。代码不代签——`by` 必须写在
    命令行上，谁签的字是要能追到人的事实。
    """
    from lib import rsign as RS
    if (args.action or 'show') == 'sign':
        r = RS.sign(args.by)
        print(tr('已签：%s　%s　摘要 %s', 'signed: %s  %s  digest %s')
              % (r['by'], r['at'], r['digest']))
        print(tr('  此后清单再改，摘要就对不上，签名自动作废、要求重签。',
                 '  any later edit to the list breaks the digest; the signature '
                 'lapses and has to be redone.'))
        return 0
    st = RS.state()
    if args.json:
        print(json.dumps(st, ensure_ascii=False, indent=2))
        return 0
    print(tr('红线清单　%s', 'Red-line list  %s') % C.REDLINES_PATH.as_posix())
    if st['ok']:
        print(tr('  状态：已签', '  state : signed'))
        print(tr('  签名：%s　%s', '  by    : %s  %s') % (st['by'], st['at']))
        print(tr('  摘要：%s（与清单一致）', '  digest: %s (matches the list)')
              % st['digest'])
    else:
        print(tr('  状态：草案 —— %s', '  state : draft — %s') % st['why'])
        print(tr('  当前摘要：%s', '  digest now: %s') % st['digest'])
        if st.get('signed_digest'):
            print(tr('  签名摘要：%s（对不上）',
                     '  signed digest: %s (does not match)') % st['signed_digest'])
        print(tr('  签：gov.py redline sign --by <名字>',
                 '  sign: gov.py redline sign --by <name>'))
        print(tr('  signed-criteria 元规则：未签期间，官员输出按草案读，'
                 '不得当作规则已生效的依据。',
                 '  signed-criteria meta-rule: while unsigned, officer output reads '
                 'as a draft and is not evidence that the rule is in force.'))
    return 0


def cmd_criteria(args):
    """判据表：看签名状态、签字。

    与 redline 同一个元规则的另半边。判据表可能签过字但没写摘要，之后又陆续
    入了新判据——没有摘要就没人能证明「签完之后改没改」。摘要可以后补，但补录
    只能向前锚定，所以补完仍判不生效，要人重签一次。
    """
    from lib import rsign as RS
    if (args.action or 'show') == 'sign':
        r = RS.criteria_sign(args.by)
        print(tr('已签：%s　%s　摘要 %s', 'signed: %s  %s  digest %s')
              % (r['by'], r['at'], r['digest']))
        print(tr('  此后判据表再改（增删改任何一条 rules／total_rules／practices／officers），'
                 '摘要就对不上，签名自动作废、要求重签。',
                 '  any later edit to rules / total_rules / practices / officers breaks '
                 'the digest; the signature lapses and has to be redone.'))
        return 0
    st = RS.criteria_state()
    doc = C.load_verdicts(C.CRITERIA_PATH)
    if args.json:
        print(json.dumps(st, ensure_ascii=False, indent=2))
        return 0
    n_rules = len(doc.get('rules') or [])
    n_meta = len(doc.get('total_rules') or [])
    n_prac = len((doc.get('practices') or {}).get('items') or [])
    n_off = len(doc.get('officers') or {})
    print(tr('判据表　%s', 'Criteria  %s') % C.CRITERIA_PATH.as_posix())
    print(tr('  覆盖：rules %d 条 · 元规则 %d 条 · 工程规范 %d 条 · 官员 %d 个',
             '  covers: %d rules · %d meta-rules · %d practices · %d officers')
          % (n_rules, n_meta, n_prac, n_off))
    if st['ok']:
        print(tr('  状态：已签', '  state : signed'))
        print(tr('  签名：%s　%s', '  by    : %s  %s') % (st['by'], st['at']))
        print(tr('  摘要：%s（与判据一致）', '  digest: %s (matches the criteria)')
              % st['digest'])
        return 0
    print(tr('  状态：草案 —— %s', '  state : draft — %s')
          % (tr('摘要后补，签名与当前判据是否一致不可证',
                'digest backfilled; the signature cannot be shown to cover the '
                'current criteria')
             if st.get('backfilled') else st['why']))
    print(tr('  当前摘要：%s', '  digest now: %s') % st['digest'])
    if st.get('signed_digest') and st['signed_digest'] != st['digest']:
        print(tr('  记录摘要：%s（对不上）',
                 '  recorded digest: %s (does not match)') % st['signed_digest'])
    if st.get('backfilled'):
        print(tr('  说明：摘要 %s 于 %s 补录，签名在 %s。补录只能锚定此后不再改动——',
                 '  note: digest %s was backfilled at %s, the signature is from %s; a '
                 'backfill only anchors from then on —')
              % (st.get('signed_digest'), (st.get('signed_digest_at') or '')[:19],
                 (st.get('at') or '')[:19]))
        print(tr('        签名当时那份内容与今天这份是否一致，凭摘要证明不了。',
                 '        it cannot prove the signed content equals today\'s.'))
        print(tr('        要生效只有一条路：重签一次，从此往后改动才抓得住。',
                 '        the only way to make it count: sign again, so later edits '
                 'are caught.'))
    print(tr('  签：gov.py criteria sign --by <名字>',
             '  sign: gov.py criteria sign --by <name>'))
    print(tr('  signed-criteria 元规则：未生效期间，官员输出按草案读，'
             '不得当作规则已生效的依据。',
             '  signed-criteria meta-rule: while unsigned, officer output reads as a '
             'draft and is not evidence that the rule is in force.'))
    return 0


def cmd_brief(args):
    """动手前简报：给一组路径，看撞了哪条红线、总则哪几条适用。"""
    from lib import brief as B

    if args.agents:
        cfg = C.load_json(C.CONFIG_PATH, {}) or {}
        keys = (list((cfg.get('targets') or {})) if args.agents == 'all'
                else [k.strip() for k in args.agents.split(',') if k.strip()])
        rc = 0
        for k in keys:
            if args.dry_run:
                md = B.agents_md(k, cfg=cfg)
                if md is None:
                    print(tr('[跳过] 没有登记这个工程：%s',
                             '[skip] no such project registered: %s') % k)
                    rc = 1
                    continue
                print(f'===== {k} =====')
                print(md)
                continue
            r = B.write_agents(k, cfg=cfg, force=args.force)
            print((tr('[写入] ', '[written] ') if r.get('ok')
                   else tr('[未写] ', '[skipped] '))
                  + '%s　%s' % (r.get('path') or k, r.get('why')))
            if not r.get('ok'):
                rc = 1
        return rc

    paths = args.path or []
    if not paths:
        print(tr('给一条路径：gov.py brief <路径> [更多路径...]',
                 'give a path: gov.py brief <path> [more paths...]'), file=sys.stderr)
        print(tr('或生成入口文件：gov.py brief --agents all',
                 'or write the entry file: gov.py brief --agents all'), file=sys.stderr)
        return 2
    print(B.as_json(paths) if args.json else B.render(paths))
    return 0


# ---------------------------------------------------------------- 系统地图

def cmd_adopt(args):
    """工程导入：勘查 → 登记草案 → （--apply）写进配置（实现在 lib/adopt.py）。"""
    from lib import adopt as A
    return A.run(args)


def cmd_bloat(args):
    """膨胀治理规则：看、改（实现在 lib/bloat.py）。"""
    from lib import bloat as BL
    return BL.run(args)


def cmd_map(args):
    """系统地图：把「谁引用谁」变成可查的事实（实现在 lib/map.py）。"""
    from lib import map as MAP
    return MAP.run(args)


# ---------------------------------------------------------------- 入口

def build_parser():
    """搭命令行解析器。所有子命令都挂在这里。"""
    ap = argparse.ArgumentParser(prog='gov.py', description=tr('治理器 · 主控', 'code-governor · main entry'))
    sub = ap.add_subparsers(dest='cmd')

    p = sub.add_parser('init', help=tr('封红线基线：记下受保护文件此刻的指纹',
                                'seal the red line baseline: fingerprint the protected files as they are now'))
    p.add_argument('--only', help=tr('只重封这几组（逗号分隔的组名），其余保留原基线',
                            're-seal only these groups (comma separated); the rest keep their baseline'))
    p.set_defaults(func=cmd_init)

    p = sub.add_parser('run', help=tr('跑官员：每条判据跑一遍，默认预演',
                                      'run the officers: every criterion once, '
                                      'dry by default'))
    p.add_argument('-o', '--officer', default='all',
                   help=tr('逗号分隔，或 all（可选：%s）', 'comma separated, or all (%s)')
                   % ', '.join(C.OFFICER_ORDER))
    p.add_argument('--live', action='store_true', help=tr('真落盘（默认预演）', 'actually write (default: dry)'))
    p.add_argument('--json', action='store_true')
    p.add_argument('-q', '--quiet', action='store_true')
    p.add_argument('-v', '--verbose', action='store_true')
    p.set_defaults(func=cmd_run)

    p = sub.add_parser('report', help=tr('合并日报：把各官最新结论写进 reports/',
                                        'daily digest: write the latest officer '
                                        'verdicts into reports/'))
    p.set_defaults(func=cmd_report)

    p = sub.add_parser('hourly', help=tr('每小时循环：只看红线与登记两件事',
                                        'hourly loop: red lines and claims only'))
    p.set_defaults(func=cmd_hourly)

    p = sub.add_parser('status', help=tr('一眼看完：红线、工单、上次体检',
                              'one screen: red lines, tickets, last check'))
    p.set_defaults(func=cmd_status)

    p = sub.add_parser('claim', help=tr('登记一次变更', 'record a change'))
    p.add_argument('-m', '--message', help=tr('改了什么', 'what changed'))
    p.add_argument('--impact', help=tr('影响面', 'what it touches'))
    p.add_argument('--ran', help=tr('实跑结果', 'what you actually ran'))
    p.add_argument('-p', '--path', action='append', help=tr('涉及路径，可多次', 'paths involved, repeatable'))
    p.add_argument('--by', help=tr('谁登的', 'who recorded it'))
    p.add_argument('--hours', type=int, default=24, help=tr('有效期，默认 24 小时', 'valid for this many hours, default 24'))
    p.set_defaults(func=cmd_claim)

    p = sub.add_parser('case', help=tr('立事故案', 'open an incident case'))
    p.add_argument('-t', '--title')
    p.add_argument('-s', '--severity', default='mid', choices=['high', 'mid', 'low'])
    p.add_argument('-m', '--message', help=tr('现象 / 根因 / 损失', 'symptom / root cause / damage'))
    p.add_argument('--regress', help=tr('回归命令', 'regression command'))
    p.add_argument('--id')
    p.set_defaults(func=cmd_case)

    # 主名 retro：review 同时是「复盘官」（事故结案）的名字，
    # 两个 review 撞在一起，run_page 里 `-o review` 与 `review` 分不清，已经错过一次。
    p = sub.add_parser('ticket', help=tr('工单池（巡检与对话的发现直接进这里）',
                              'the ticket pool (findings from checks and conversations land here)'))
    p.add_argument("action",
                   help=tr("new/pick/list/show/audit/block/start/run/submit/verify/close"
                           "/notaken/wontfix/delete；复核：review --accept|--reject；"
                           "收与记：intake（收巡检+对话，验真通过直接建单）"
                           "/note（对话里发现一条，当场建单）/purge（清已关单）",
                           "new/pick/list/show/audit/block/start/run/submit/verify/close"
                           "/notaken/wontfix/delete; review: review --accept|--reject; "
                           "intake: take findings from checks and conversations; "
                           "/note: one finding from a conversation; /purge: drop closed"))
    p.add_argument('tid', nargs='?', help=tr('工单编号，如 T-0001', 'ticket id, e.g. T-0001'))
    p.add_argument('-t', '--title')
    p.add_argument('--from', dest='source', help=tr('哪个官报的', 'which check reported it'))
    p.add_argument('--code', help=tr('发现代码', 'where it was found'))
    p.add_argument('-s', '--severity', default='mid', choices=['high', 'mid', 'low'])
    p.add_argument('-p', '--path', action='append')
    p.add_argument('-m', '--message')
    p.add_argument('--by')
    p.add_argument('--claim', help=tr('submit 用：claim 编号，必须真在登记簿里且没过期',
                            'for submit: the claim id; it must exist in the register and not be expired'))
    p.add_argument('--cmd', help=tr('verify 用：回归命令。python x.py／x.py／pytest／'
                                    'pytest -q／x.bat 都认，不必只写 python 脚本',
                                    'for verify: the regression command. '
                                    'python x.py / x.py / pytest / pytest -q / '
                                    'x.bat all work; it need not be a python script'))
    p.add_argument('--run', action='store_true')
    p.add_argument('--rule', choices=['criteria', 'redlines', 'none'])
    p.add_argument('--entry')
    p.add_argument('--reason')
    p.add_argument('--state')
    p.add_argument('--block', dest='block',
                   choices=['ready', 'review', 'external', 'rule', 'record'],
                   help=tr('卡在哪：ready 可动手／external 等人／rule 等口径／record 等登记。'
                           'list 时当过滤条件，block 动作时是标注值',
                           'where it is stuck: ready / external / rule / record. '
                           'A filter for list, a value for block'))
    p.add_argument('--as', dest='block_as',
                   choices=['ready', 'review', 'external', 'rule', 'record'],
                   help=tr('同 --block，block 动作用这个写法更像人话：ticket block T-1 --as ready',
                            'same as --block; reads better on block: ticket block T-1 --as ready'))
    p.add_argument('--accept', action='store_true',
                   help=tr('review 用：接下这条建议（卡点改可动手）',
                            'for review: accept this advice (moves it to ready)'))
    p.add_argument('--reject', action='store_true',
                   help=tr('review 用：驳回这条建议（必须配 -m 写理由，进否决记忆）',
                            'for review: reject this advice (needs -m with a reason; '
                            'the reason goes into rejection memory)'))
    p.add_argument('--kind', choices=['bug', 'tune'],
                   help=tr('bug=东西不对（不修会出错）／tune=东西对但不够好（体积/迁移/文档）',
                            'bug = wrong (will break) / tune = right but not good enough '
                            '(size / migration / docs)'))
    p.add_argument('--pick', type=int, help=tr('从 gov.py ticket pick 的编号里挑一条立单',
                            'pick one id from gov.py ticket pick and file it'))
    p.add_argument('--page',
                   help=tr('从哪一页立起来的（standard/redline/goal/align/bloat/tickets）',
                            'which page it came from (standard/redline/goal/align/bloat/tickets)'))
    p.add_argument('--force', action='store_true',
                   help=tr('关单时用：结论还在也放行。只放开这一条，登记/回归/回写仍然要齐',
                            'for close: let it through even though findings remain. '
                            'Only this gate opens; claim / regression / write-back still required'))
    p.add_argument('--only', default='patrol,dialog',
                   help=tr('intake 用：只收哪几个来源（patrol,dialog），默认都收',
                            'for intake: which sources to take (patrol,dialog); all by default'))
    p.add_argument('--all', action='store_true', help=tr('（已废：候选池已取消）', '(removed: the candidate pool is gone)'))
    p.add_argument('--json', action='store_true', help=tr('list 用：输出原始 JSON', 'for list: print raw JSON'))
    p.add_argument('--dry', action='store_true',
                   help=tr('purge 用：只算不写，先看会删哪几条',
                            'for purge: report only, see what would be deleted'))
    p.add_argument('--quote', help=tr('note 用：对话里的原话（证据）',
                            'for note: the exact words from the conversation (evidence)'))
    p.add_argument('--session', help=tr('note 用：会话号/日期标识，便于回查',
                            'for note: session id or date, so it can be found again'))
    p.add_argument('--source', default='dialog', choices=['dialog', 'patrol', 'review'],
                   help=tr('note 用：这条从哪来。dialog 对话发现／patrol 巡检历史／review 复盘建议',
                            'for note: where it came from. dialog / patrol / review'))
    p.add_argument('--source-label', help=tr('note 用：来源的一句话，如「复盘 · 2026-11-22 架构轴」',
                            'for note: one line on the source'))
    p.set_defaults(func=cmd_ticket)

    p = sub.add_parser('backlog', help=tr('关单回写：哪条还没进判据',
                              'write-back: which rulings never made it into the criteria'))
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_backlog)

    p = sub.add_parser('gate', help=tr('事中门', 'the in-flight gate'))
    p.add_argument('--action', required=True, choices=['edit', 'pack', 'send'])
    p.add_argument('-p', '--path', action='append')
    p.add_argument('--group', help=tr('只校验某一组配对，如 core/scoring',
                            'check only one pairing, e.g. core/scoring'))
    p.add_argument('--json', action='store_true')
    p.add_argument('-q', '--quiet', action='store_true')
    p.set_defaults(func=cmd_gate)

    p = sub.add_parser('check',
                       help=tr('六条症状线体检：规范/膨胀/漂移/缺陷/红线 + 调优建议',
                              'health check over six symptom lines, plus tuning advice'))
    p.add_argument('path', nargs='?', default='.', help=tr('要体检的仓库根目录（默认当前目录）',
                            'repo root to check (default: current directory)'))
    p.add_argument('--json', action='store_true', help=tr('输出完整 json', 'print the full JSON'))
    p.add_argument('--no-suggest', action='store_true', help=tr('只出检测结果，不生成建议单',
                            'findings only, no advice list'))
    p.add_argument('--to-ticket', action='store_true',
                   help=tr('把检测发现落成工单（走工单闭环；红线不出单，那是人的判断）',
                            'file the findings as tickets (red lines never produce '
                            'tickets — that is the human\'s call)'))
    p.add_argument('--html', action='store_true',
                   help=tr('另存一份独立 HTML 报告到 reports/，给不在这个仓库里的人看',
                            'also write a standalone HTML report to reports/, '
                            'for people who are not in this repo'))
    p.add_argument('--by', default='check', help=tr('建单署名（默认 check）', 'who files the tickets (default: check)'))
    p.add_argument('--goal', default=None,
                   help=tr('临时给目标，如 "s1=90,s3=95"；不给就读 <目录>/.governor/goals.json',
                            'ad-hoc goals, e.g. "s1=90,s3=95"; otherwise reads '
                            '<dir>/.governor/goals.json'))
    p.add_argument('--changed', action='store_true',
                   help=tr('只查 git 改动的 .py（pre-commit 用；不跑全仓 S2/S3/S6）',
                            'only .py files changed in git (for pre-commit; '
                            'skips repo-wide S2/S3/S6)'))
    p.add_argument('--strict', action='store_true',
                   help=tr('配 --changed：出现会扩散的问题（克隆/撞名/影子文件）时非零退出',
                            'with --changed: exit non-zero on findings that spread '
                            '(clones / collisions / shadow files)'))
    p.set_defaults(func=cmd_check)

    p = sub.add_parser('align', help=tr('判据对齐：文档锚点自愈、缺口报告',
                                        'criteria alignment: heal document '
                                        'anchors, report gaps'))
    sub_al = p.add_subparsers(dest='what')
    q = sub_al.add_parser('check', help=tr('只核对，不写盘', 'verify only, write nothing'))
    q = sub_al.add_parser('heal', help=tr('对账并（--write）自愈行号',
                                          'reconcile and (with --write) heal line numbers'))
    q = sub_al.add_parser('gaps', help=tr('报了却没锚点管、疑似判据文档整份无锚点',
                                          'docs full of rules but with no anchors'))
    for q in (sub_al.choices.values()):
        q.add_argument('--facts', default=None,
                       help=tr('锚点账本（默认 .governor/facts.json）',
                               'anchored ledger (default .governor/facts.json)'))
        q.add_argument('--scope', default=None,
                       help=tr('变量表与扫描范围（可选；没有变量就当普通路径）',
                               'variable table and scan scope (optional)'))
        q.add_argument('--write', action='store_true',
                       help=tr('heal／check：把修正后的行号写回账本',
                               'heal / check: write corrected line numbers back'))
        q.add_argument('--init', action='store_true',
                       help=tr('heal：首次给没有锚点的断言补锚',
                               'heal: give anchors to entries that have none'))
        q.add_argument('-v', '--verbose', action='store_true')
    p.set_defaults(func=cmd_align, what='heal')

    p = sub.add_parser('redline', help=tr('红线清单：看签名状态、签字'
                                          '（signed-criteria 元规则）',
                                          'red-line list: signature state, and signing '
                                          '(the signed-criteria meta-rule)'))
    p.add_argument('action', nargs='?', default='show', choices=['show', 'sign'])
    p.add_argument('--by', help=tr('sign 用：谁签的字（必填，不代签）',
                                   'for sign: whose signature (required, never '
                                   'signed on someone\'s behalf)'))
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_redline)

    p = sub.add_parser('criteria', help=tr('判据表：看签名状态、签字'
                                           '（signed-criteria 元规则）',
                                           'criteria table: signature state, and '
                                           'signing (the signed-criteria meta-rule)'))
    p.add_argument('action', nargs='?', default='show', choices=['show', 'sign'])
    p.add_argument('--by', help=tr('sign 用：谁签的字（必填，不代签）',
                                   'for sign: whose signature (required, never '
                                   'signed on someone\'s behalf)'))
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_criteria)

    p = sub.add_parser('brief', help=tr('动手前简报：给路径，出这次要注意的红线与总则',
                                        'before-you-touch-it brief: which red lines '
                                        'and standing rules this path hits'))
    p.add_argument('path', nargs='*', help=tr('要改的路径，可以多条（目录也行）',
                                              'paths about to change (directories work too)'))
    p.add_argument('--json', action='store_true', help=tr('输出完整数据', 'full data as JSON'))
    p.add_argument('--agents', metavar='KEY|all',
                   help=tr('生成/更新被治工程根的 AGENTS.md（入口文件），key 见 config.targets',
                            'write/refresh AGENTS.md at the root of a governed project '
                            '(key from config.targets)'))
    p.add_argument('--dry-run', action='store_true',
                   help=tr('配合 --agents：只打印，不写文件',
                            'with --agents: print only, write nothing'))
    p.add_argument('--force', action='store_true',
                   help=tr('配合 --agents：覆盖已存在但不是治理器生成的 AGENTS.md',
                            'with --agents: overwrite an AGENTS.md that the governor '
                            'did not generate'))
    p.set_defaults(func=cmd_brief)

    p = sub.add_parser('adopt', help=tr('工程导入：勘查一个目录，登记进 config.targets',
                                        'adopt a project: survey a directory and '
                                        'register it in config.targets'))
    p.add_argument('path', nargs='?', help=tr('要导入的目录（不给就列已登记的）',
                                              'directory to adopt (omit to list what '
                                              'is registered)'))
    p.add_argument('--apply', action='store_true',
                   help=tr('真写进 config.json（不给只出草案）',
                           'actually write into config.json (default: draft only)'))
    p.add_argument('--with-redline', action='store_true',
                   help=tr('同时写凭据文件的红线草案（要 init 之后才拦）',
                           'also write a red-line draft for credential files '
                           '(only bites after init)'))
    p.add_argument('--key', help=tr('工程标识，默认取目录名',
                                    'project key, default: directory name'))
    p.add_argument('--label', '-l', help=tr('显示名，默认取目录名',
                                            'display name, default: directory name'))
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_adopt)

    p = sub.add_parser('bloat', help=tr('膨胀治理规则：看、改（S2 那张表的真源）',
                                        'bloat rules: look, change (the source S2 '
                                        'judges by)'))
    p.add_argument('--set', action='append',
                   help=tr('改一条：名字=值（可多次）；值写 none 表示不限',
                           'change one: name=value (repeatable); none means no limit'))
    p.add_argument('--by', help=tr('谁改的（写进流水）', 'who changed it (logged)'))
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_bloat)

    p = sub.add_parser('map', help=tr('系统地图：谁引用谁（依赖图，只报不拦）',
                                      'system map: who imports whom (a dependency '
                                      'graph; reports only, never blocks)'))
    sub_map = p.add_subparsers(dest='what')
    q = sub_map.add_parser('build', help=tr('扫一遍落盘到 state/map-<target>.json',
                                            'scan once and write state/map-<target>.json'))
    q.add_argument('--target', help=tr('只扫这个工程（config.targets 的 key）',
                                       'scan this project only (a key in config.targets)'))
    q.add_argument('-p', '--path', help=tr('直接扫这个目录（没有 config 也能用）',
                                           'scan this directory directly (works without config)'))
    q = sub_map.add_parser('show', help=tr('人读概览：枢纽、副本、分裂、歧义',
                                           'human summary: hubs, copies, diverged, ambiguous'))
    q.add_argument('--target', help=tr('读哪个工程的地图', 'which project map to read'))
    q.add_argument('--top', type=int, default=12, help=tr('每节最多几条，默认 12', 'rows per section, default 12'))
    q.add_argument('--tree', action='store_true',
                   help=tr('改看结构图：分成哪几块、谁压在谁身上',
                           'show the structure instead: which blocks, stacked how'))
    q = sub_map.add_parser('query', help=tr('查一个文件的影响面',
                                            'the blast radius of one file'))
    q.add_argument('path', nargs='*', help=tr('文件路径（相对或绝对都行）', 'file path (relative or absolute)'))
    q.add_argument('--target', help=tr('读哪个工程的地图', 'which project map to read'))
    q = sub_map.add_parser('copies', help=tr('副本清单：同源、打包、分裂、异物、双处维护',
                                             'copy inventory: identical, packaging, '
                                             'diverged, namesake, twins'))
    q.add_argument('--target', help=tr('读哪个工程的地图', 'which project map to read'))
    q = sub_map.add_parser('hubs', help=tr('入度最高的一批', 'the most-referenced files'))
    q.add_argument('--target', help=tr('读哪个工程的地图', 'which project map to read'))
    q.add_argument('--top', type=int, default=15, help=tr('多少条，默认 15', 'how many, default 15'))
    p.set_defaults(func=cmd_map, what='show', top=12)

    p = sub.add_parser('panel', help=tr('起桌面面板（要 PySide6）',
                                        'open the desktop panel (needs PySide6)'))
    p.set_defaults(func=cmd_panel)

    p = sub.add_parser('tune',
                       help=tr('调优会话：出任务书给模型 → 收它的判断 → 落工单',
                              'tuning session: brief for the model → take its '
                              'judgement → file tickets'))
    p.add_argument('action', nargs='?', default='brief',
                   choices=['brief', 'apply', 'status'],
                   help=tr('brief=出任务书／apply=收模型交回的 JSON／status=看目标与上一轮',
                            'brief = write the task sheet / apply = take the JSON '
                            'back / status = goals and last round'))
    p.add_argument('plan', nargs='?', default=None,
                   help=tr('apply 用：模型交回来的 JSON 路径',
                            'for apply: path to the JSON the model returned'))
    p.add_argument('--path', default='.', help=tr('项目根目录（默认当前目录）', 'project root (default: current directory)'))
    p.add_argument('--out', default=None,
                   help=tr('brief 用：写到文件而不是打印（建议 .governor/brief.md）',
                            'for brief: write to a file instead of stdout '
                            '(.governor/brief.md works well)'))
    p.add_argument('--by', default='tune', help=tr('建单署名', 'who files the tickets'))
    p.set_defaults(func=cmd_tune)

    return ap


def _take_lang(argv):
    """把 `--lang xx` 从参数里摘出来，放在哪儿都认。

    为什么不用 argparse 的全局参数：argparse 里全局参数得写在子命令前面
    （`gov.py --lang en check`），但没人这么写，所有人都会写
    `gov.py check --lang en`。与其教育用户，不如两种都收。
    """
    out, lang = [], None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == '--lang' and i + 1 < len(argv):
            lang = argv[i + 1]
            i += 2
            continue
        if a.startswith('--lang='):
            lang = a.split('=', 1)[1]
            i += 1
            continue
        out.append(a)
        i += 1
    return out, lang


def main():
    argv, lang = _take_lang(sys.argv[1:])
    # 命令行 > 环境变量 > 中文。CI 里设 GOV_LANG=en 就能固定英文。
    if lang is not None:
        I18N.set_lang(lang)
    else:
        I18N.from_env()
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, 'func', None):
        ap.print_help()
        return 0
    C.ensure_dirs()
    return args.func(args) or 0


if __name__ == '__main__':
    sys.exit(main())
