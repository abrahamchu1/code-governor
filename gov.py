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


BLOAT_RULE_KEYS = ('fat_file_lines', 'huge_file_lines', 'lines_per_feature',
                   'artifact_ratio', 'daily_add_lines', 'code_lines_budget')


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
