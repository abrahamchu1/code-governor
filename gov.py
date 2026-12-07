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
        print('红线清单是空的，没有可封的东西。')
        print(f'先编辑 {C.REDLINES_PATH.as_posix()}：加一组 groups，写清 root、paths、why。')
        print('空着也是对的——红线该由人定，工具不替你决定哪些文件不能动。')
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
        print(f'红线基线（只重封 {", ".join(only)}）：{len(base["deny"])} 个禁止项，'
              f'{len(base["pair"])} 个配对组，{len(base["files"])} 个文件；其余组原样保留')
    else:
        C.save_json(path, base)
        print(f'红线基线：{len(base["deny"])} 个禁止项，{len(base["pair"])} 个配对组，'
              f'{len(base["files"])} 个文件')

    print(f'\n基线落在 {C.BASELINE_DIR.as_posix()}')
    print('之后这些文件一变，gov.py check 的 S6 会指出来。')
    print('要改它们先 gov.py claim 登记——登记过的不算偷偷改。')
    return 0


def cmd_status(args):
    """一眼看完：红线封了什么、工单池什么样、上次体检多少分。"""
    base = C.load_json(C.BASELINE_DIR / 'redline.json', {}) or {}
    groups = (C.load_json(C.REDLINES_PATH, {}) or {}).get('groups') or {}
    print('红线')
    if not groups:
        print('  清单是空的——还没有任何文件受保护。')
    else:
        n_items = sum(len(g.get('deny') or []) for g in groups.values())
        n_files = len(base.get('files') or {})
        print(f'  {len(groups)} 组 · {n_items} 个禁止项 · {n_files} 个文件有指纹')
        for gk, g in groups.items():
            items = g.get('deny') or []
            names = '、'.join(i.get('label') or i.get('id') or '' for i in items[:3])
            print(f'    {g.get("label") or gk}：{len(items)} 项（{names}'
                  + ('…' if len(items) > 3 else '') + '）')
    if base.get('sealed_at'):
        print(f'  封于 {(base.get("sealed_at") or "")[:16].replace("T", " ")}')
    else:
        print('  还没封基线：gov.py init')

    print('\n工单')
    try:
        from lib import tickets as T
        st = T.stats(T.load())
        pend = T.pending_backlog()
        print(f'  待修 {st.get("fixing", 0)} · 待验 {st.get("verifying", 0)} · '
              f'已关 {st.get("closed", 0)} · 回写待并入 {len(pend)}')
    except Exception as exc:      # 工单池坏了不能把状态命令一起拖死
        print(f'  读不出（{exc}）')

    print('\n体检')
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
        print(f'  最近一次 {last.get("score")} 分 · {last.get("grade") or ""}'
              f'（{(last.get("at") or "")[:16].replace("T", " ")} · {last.get("root") or ""}）')
    else:
        print('  还没跑过：gov.py check .')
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
    raise SystemExit('!! 编号在同一分钟内撞满了 120 个，稍等再试')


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
                raise SystemExit(f'!! 拿不到登记锁（{lock}）：另一条 claim 正在写，'
                                 f'或者锁文件是上次崩溃留下的。确认没人写之后删掉它再试。')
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
        raise SystemExit('!! 至少给一个 -p 路径（这次改动落在哪个目录/文件）')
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
    miss = [zh for k, zh in (('note', '改了什么'), ('impact', '影响面'), ('ran', '实跑结果'))
            if not item[k]]
    print(f'已登记 {item["id"]}：{len(paths)} 个路径，{args.hours}h 内有效')
    if miss:
        print(f'  ! 缺 {("、".join(miss))} —— 守门官会把它算成「登记不全」。')
    return 0


def cmd_case(args):
    """案卷：一条判据的来龙去脉——谁提的、为什么、改了哪次。"""
    C.ensure_dirs()
    if not args.title:
        raise SystemExit('!! 缺标题：-t "一句话说清这次事故"')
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
    print(f'已立案 {cid}：{args.title}')
    if not args.regress:
        print('  ! 没给回归命令。复盘官不会让它结案——结案的标准是「以后再现会自动报警」。')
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
            raise SystemExit('!! 复核要指定工单号：gov.py ticket review T-0187 --accept')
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
        print('回写流水还空着。工单关单时会自动记一笔。')
        return 0
    none_n = sum(1 for r in all_rows if r.get('target') == 'none')
    print(f'回写流水 {len(all_rows)} 条（其中决定不加规则 {none_n} 条）· 待并入判据 {len(rows)} 条')
    for r in rows:
        print(f'  {r["ticket"]}  → {r["target"]}  （{r["at"][:16].replace("T", " ")}）')
        print(f'     {r["entry"]}')
    if rows:
        print('\n并入方式：把 entry 原句照抄进它声称去的那份文件——')
        print('  判据（target=criteria）→ criteria.json 的 rules；')
        print('  红线（target=redlines）→ redlines.json 的 rulings（只记裁定，不动 groups.deny）。')
        print('entry 原句一出现，这条就自动从未并入列表消失。')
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
                print('  写不了 %s：%s' % (p, e))
                return 1
            print('  任务书：%s' % p)
            print('')
            print('  下一步：把这份交给模型读，让它按第七节格式交回 JSON，然后')
            print('    python gov.py tune apply <它交回来的.json> --path %s' % root)
        else:
            print(text)
        return 0

    if act == 'apply':
        src = getattr(args, 'plan', None)
        if not src:
            print('  要指定模型交回来的 JSON：gov.py tune apply plan.json')
            return 1
        p = Path(src)
        if not p.exists():
            print('  找不到 %s' % p)
            return 1
        try:
            plan = C.load_json(p, None)
        except (OSError, ValueError) as e:
            print('  读不了 %s：%s' % (p, e))
            return 1
        if not isinstance(plan, dict):
            print('  这份不是 JSON 对象，收不了。')
            return 1
        TP.save_plan(plan, root)
        made, skipped, bad = TP.apply(plan, root, by=args.by)
        reading = (plan.get('reading') or '').strip()
        if reading:
            print('')
            print('  这一轮的判断：%s' % reading)
        print('')
        if made:
            print('  建单 %d 张（都挂「等复核」）：%s' % (len(made), '、'.join(made)))
        else:
            print('  没有建单。')
        for s in skipped:
            print('  跳过：%s' % s)
        for b in bad:
            print('  打回：%s' % b)
        wh = plan.get('withheld') or []
        if wh:
            print('')
            print('  模型看到了但建议先不做的 %d 件：' % len(wh))
            for w in wh[:6]:
                if isinstance(w, dict) and w.get('title'):
                    print('    · %s —— %s' % (w['title'][:50], (w.get('why') or '')[:60]))
        cn = plan.get('criteria_notes') or []
        if cn:
            print('')
            print('  判据意见（要不要改由人定，工具不动）：')
            for c in cn[:6]:
                if isinstance(c, dict):
                    print('    · %s：%s' % (c.get('line') or '?', (c.get('note') or '')[:70]))
        if made:
            print('')
            print('  人看完把 block 改成 ready 才算接下：gov.py ticket block %s --as ready'
                  % made[0])
        return 0

    if act == 'status':
        plan = TP.last_plan(root)
        rep = SY.run_all(root, with_suggest=True, record=False)
        m = TP.gather(root, report=rep)
        gv = (rep.get('tune') or {}).get('goal_view')
        print('')
        print('  项目 %s · 总分 %s' % (m['name'], rep.get('score')))
        if gv and gv.get('lines'):
            print('  目标 %s' % (gv.get('mission') or '（没写使命）'))
            for r in gv['lines']:
                now = '不适用' if r['now'] is None else '%g' % r['now']
                tgt = '%g' % r['target']
                print('    %-3s %-4s 现在 %-4s 目标 %-4s %s'
                      % (r['line'].upper(), r['name'], now, tgt,
                         '达标' if r['hit'] else '还差 %g' % r['gap']))
            print('  %d／%d 达标' % (gv['hit'], gv['total']))
        else:
            print('  这个项目还没设目标：写 .governor/goals.json，'
                  '或先用 --goal "s1=90" 试。')
        print('  未结工单 %d 张 · 驳回记忆 %d 条'
              % (len(m['open_tickets']), len(m['rejected'])))
        if plan:
            print('  上一轮判断：%s' % ((plan.get('reading') or '')[:90] or '（没写）'))
            print('  上一轮给了 %d 件建议' % len(plan.get('items') or []))
        else:
            print('  还没跑过调优会话。第一步：gov.py tune brief')
        print('')
        return 0

    print('  用法：gov.py tune brief｜apply <plan.json>｜status')
    return 1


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
            '体检-%s.html' % Path(root).resolve().name)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(CR.render(rep), encoding='utf-8', newline='\n')
        print('')
        print('  报告：%s' % out)

    if getattr(args, 'to_ticket', False):
        from symptoms import to_ticket
        plans = to_ticket.plan(rep['lines'], root)
        made, skipped = to_ticket.create(plans, root, by=args.by)
        print('')
        if made:
            print('  建单 %d 张：%s' % (len(made), '、'.join(made)))
        for t in skipped:
            print('  跳过（池里已有同类未结单）：%s' % t)
        if not made and not skipped:
            print('  没有需要建单的发现。')
        print('  下一步：gov.py ticket list --block ready')
        print('')
    return 0


BLOAT_RULE_KEYS = ('fat_file_lines', 'huge_file_lines', 'lines_per_feature',
                   'artifact_ratio', 'daily_add_lines', 'code_lines_budget')


# ---------------------------------------------------------------- 入口

def build_parser():
    """搭命令行解析器。所有子命令都挂在这里。"""
    ap = argparse.ArgumentParser(prog='gov.py', description='治理器 · 主控')
    sub = ap.add_subparsers(dest='cmd')

    p = sub.add_parser('init', help='封红线基线：记下受保护文件此刻的指纹')
    p.add_argument('--only', help='只重封这几组（逗号分隔的组名），其余保留原基线')
    p.set_defaults(func=cmd_init)

    p = sub.add_parser('status', help='一眼看完：红线、工单、上次体检')
    p.set_defaults(func=cmd_status)

    p = sub.add_parser('claim', help='登记一次变更')
    p.add_argument('-m', '--message', help='改了什么')
    p.add_argument('--impact', help='影响面')
    p.add_argument('--ran', help='实跑结果')
    p.add_argument('-p', '--path', action='append', help='涉及路径，可多次')
    p.add_argument('--by', help='谁登的')
    p.add_argument('--hours', type=int, default=24, help='有效期，默认 24 小时')
    p.set_defaults(func=cmd_claim)

    p = sub.add_parser('case', help='立事故案')
    p.add_argument('-t', '--title')
    p.add_argument('-s', '--severity', default='mid', choices=['high', 'mid', 'low'])
    p.add_argument('-m', '--message', help='现象 / 根因 / 损失')
    p.add_argument('--regress', help='回归命令')
    p.add_argument('--id')
    p.set_defaults(func=cmd_case)

    # 主名 retro：review 同时是「复盘官」（事故结案）的名字，
    # 两个 review 撞在一起，run_page 里 `-o review` 与 `review` 分不清，已经错过一次。
    p = sub.add_parser('ticket', help='工单池（巡检与对话的发现直接进这里）')
    p.add_argument("action",
                   help="new/pick/list/show/audit/block/start/run/submit/verify/close"
                        "/notaken/wontfix/delete；复核：review --accept|--reject；"
                        "收与记：intake（收巡检+对话，验真通过直接建单）"
                        "/note（对话里发现一条，当场建单）/purge（清已关单）")
    p.add_argument('tid', nargs='?', help='工单编号，如 T-0001')
    p.add_argument('-t', '--title')
    p.add_argument('--from', dest='source', help='哪个官报的')
    p.add_argument('--code', help='发现代码')
    p.add_argument('-s', '--severity', default='mid', choices=['high', 'mid', 'low'])
    p.add_argument('-p', '--path', action='append')
    p.add_argument('-m', '--message')
    p.add_argument('--by')
    p.add_argument('--claim', help='submit 用：claim 编号，必须真在登记簿里且没过期')
    p.add_argument('--cmd', help='verify 用：回归命令。python x.py／x.py／pytest／'
                                 'pytest -q／x.bat 都认，不必只写 python 脚本')
    p.add_argument('--run', action='store_true')
    p.add_argument('--rule', choices=['criteria', 'redlines', 'none'])
    p.add_argument('--entry')
    p.add_argument('--reason')
    p.add_argument('--state')
    p.add_argument('--block', dest='block',
                   choices=['ready', 'review', 'external', 'rule', 'record'],
                   help='卡在哪：ready 可动手／external 等人／rule 等口径／record 等登记。'
                        'list 时当过滤条件，block 动作时是标注值')
    p.add_argument('--as', dest='block_as',
                   choices=['ready', 'review', 'external', 'rule', 'record'],
                   help='同 --block，block 动作用这个写法更像人话：ticket block T-1 --as ready')
    p.add_argument('--accept', action='store_true',
                   help='review 用：接下这条建议（卡点改可动手）')
    p.add_argument('--reject', action='store_true',
                   help='review 用：驳回这条建议（必须配 -m 写理由，进否决记忆）')
    p.add_argument('--kind', choices=['bug', 'tune'],
                   help='bug=东西不对（不修会出错）／tune=东西对但不够好（体积/迁移/文档）')
    p.add_argument('--pick', type=int, help='从 gov.py ticket pick 的编号里挑一条立单')
    p.add_argument('--page',
                   help='从哪一页立起来的（standard/redline/goal/align/bloat/tickets）')
    p.add_argument('--force', action='store_true',
                   help='关单时用：结论还在也放行。只放开这一条，登记/回归/回写仍然要齐')
    p.add_argument('--only', default='patrol,dialog',
                   help='intake 用：只收哪几个来源（patrol,dialog），默认都收')
    p.add_argument('--all', action='store_true', help='（已废：候选池已取消）')
    p.add_argument('--json', action='store_true', help='list 用：输出原始 JSON')
    p.add_argument('--dry', action='store_true',
                   help='purge 用：只算不写，先看会删哪几条')
    p.add_argument('--quote', help='note 用：对话里的原话（证据）')
    p.add_argument('--session', help='note 用：会话号/日期标识，便于回查')
    p.add_argument('--source', default='dialog', choices=['dialog', 'patrol', 'review'],
                   help='note 用：这条从哪来。dialog 对话发现／patrol 巡检历史／review 复盘建议')
    p.add_argument('--source-label', help='note 用：来源的一句话，如「复盘 · 2026-11-22 架构轴」')
    p.set_defaults(func=cmd_ticket)

    p = sub.add_parser('backlog', help='关单回写：哪条还没进判据')
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_backlog)

    p = sub.add_parser('gate', help='事中门')
    p.add_argument('--action', required=True, choices=['edit', 'pack', 'send'])
    p.add_argument('-p', '--path', action='append')
    p.add_argument('--group', help='只校验某一组配对，如 core/scoring')
    p.add_argument('--json', action='store_true')
    p.add_argument('-q', '--quiet', action='store_true')
    p.set_defaults(func=cmd_gate)

    p = sub.add_parser('check',
                       help='六条症状线体检：规范/膨胀/漂移/缺陷/红线 + 调优建议')
    p.add_argument('path', nargs='?', default='.', help='要体检的仓库根目录（默认当前目录）')
    p.add_argument('--json', action='store_true', help='输出完整 json')
    p.add_argument('--no-suggest', action='store_true', help='只出检测结果，不生成建议单')
    p.add_argument('--to-ticket', action='store_true',
                   help='把检测发现落成工单（走工单闭环；红线不出单，那是人的判断）')
    p.add_argument('--html', action='store_true',
                   help='另存一份独立 HTML 报告到 reports/，给不在这个仓库里的人看')
    p.add_argument('--by', default='check', help='建单署名（默认 check）')
    p.add_argument('--goal', default=None,
                   help='临时给目标，如 "s1=90,s3=95"；不给就读 <目录>/.governor/goals.json')
    p.add_argument('--changed', action='store_true',
                   help='只查 git 改动的 .py（pre-commit 用；不跑全仓 S2/S3/S6）')
    p.add_argument('--strict', action='store_true',
                   help='配 --changed：出现会扩散的问题（克隆/撞名/影子文件）时非零退出')
    p.set_defaults(func=cmd_check)

    p = sub.add_parser('tune',
                       help='调优会话：出任务书给模型 → 收它的判断 → 落工单')
    p.add_argument('action', nargs='?', default='brief',
                   choices=['brief', 'apply', 'status'],
                   help='brief=出任务书／apply=收模型交回的 JSON／status=看目标与上一轮')
    p.add_argument('plan', nargs='?', default=None,
                   help='apply 用：模型交回来的 JSON 路径')
    p.add_argument('--path', default='.', help='项目根目录（默认当前目录）')
    p.add_argument('--out', default=None,
                   help='brief 用：写到文件而不是打印（建议 .governor/brief.md）')
    p.add_argument('--by', default='tune', help='建单署名')
    p.set_defaults(func=cmd_tune)

    return ap


def main():
    ap = build_parser()
    args = ap.parse_args()
    if not getattr(args, 'func', None):
        ap.print_help()
        return 0
    C.ensure_dirs()
    return args.func(args) or 0


if __name__ == '__main__':
    sys.exit(main())
