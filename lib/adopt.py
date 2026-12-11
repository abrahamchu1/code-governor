# -*- coding: utf-8 -*-
"""工程导入：把一个目录勘查成「可以被治理的样子」。

## 为什么勘查和登记要分开

勘查是自动的：数文件、找入口、找测试、找凭据风险。登记是人的动作——
把哪个目录纳入治理、它叫什么、它要做什么，这三件事没有一件能由机器决定。
所以 `adopt <目录>` 默认只出**草案**，`--apply` 才写进 config.json。

## 三条口径

1. **不替你写目标。** `goal` 留空而不是猜一句。「一句话说清这个工程要做什么」
   是人的判断，猜错了以后所有「目标达成度」都是拿错尺子量的。
2. **红线只起草，不封。** `--with-redline` 写进 redlines.json 的是草案：
   没有 `init` 就没有基线，没有登记就拦不住任何东西。红线是人的判断，
   工具不生成结论，只把「看起来该保护的东西」摆出来。
3. **勘查会看见凭据。** 发现 `.env`／密钥文件时只报文件名，**绝不打印内容**，
   也绝不把它们写进任何报告以外的位置。

## 登记之后做什么

```bash
gov.py adopt D:/myproj            # 看草案
gov.py adopt D:/myproj --apply    # 写进 config.targets
gov.py adopt D:/myproj --apply --with-redline   # 连红线草案一起写
gov.py init                       # 封基线（红线这时才开始生效）
gov.py brief --agents myproj      # 给这个工程写 AGENTS.md 入口
```
"""
from __future__ import annotations

import os
import re
import subprocess
from collections import Counter
from pathlib import Path

from lib import common as C
from lib.i18n import tr

# 入口候选：有这些文件，人一眼就知道怎么启动它。
_ENTRY_NAMES = ('main.py', 'app.py', 'run.py', 'run.bat', 'start.bat', '启动.bat',  # i18n: ok
                'index.html', 'package.json', 'pyproject.toml', 'requirements.txt',
                'setup.py', 'Makefile', 'dockerfile', 'docker-compose.yml')
# 凭据风险：**只按文件名判**，不读内容。读内容等于把密钥搬进内存和报告。
_SENS_NAMES = re.compile(
    r'(^\.env(\.|$)|\.pem$|\.key$|\.p12$|\.pfx$|credential|secret|token'
    r'|id_rsa|id_ed25519|\.npmrc$|\.netrc$)', re.I)
_SKIP = set(C.SKIP_DIRS) | {'dist', 'build', '_internal', 'tmp', '.temp',
                            'vendor', 'third_party', 'site-packages'}


def _skip_dir(name):
    return name in _SKIP or name.startswith('.')


def _human(n):
    for unit in ('B', 'K', 'M', 'G'):
        if n < 1024 or unit == 'G':
            return ('%d%s' % (n, unit)) if unit == 'B' else ('%.1f%s' % (n, unit))
        n /= 1024.0
    return '%dG' % n


def _slug(name):
    s = re.sub(r'[^0-9a-z_+-]+', '-', str(name).strip().lower()).strip('-')
    return s or 'project'


def _unique_key(base, cfg):
    taken = set((cfg.get('targets') or {}))
    if base not in taken:
        return base
    i = 2
    while '%s-%d' % (base, i) in taken:
        i += 1
    return '%s-%d' % (base, i)


def _git_info(root):
    try:
        p = subprocess.run(['git', '-C', str(root), 'rev-parse', '--abbrev-ref', 'HEAD'],
                           capture_output=True, timeout=15)
        if p.returncode != 0:
            return {}
        branch = C.decode_out(p.stdout).strip()
        p2 = subprocess.run(['git', '-C', str(root), 'log', '-1', '--format=%h %s %ci'],
                            capture_output=True, timeout=15)
        line = C.decode_out(p2.stdout).strip() if p2.returncode == 0 else ''
        return {'branch': branch, 'head': line}
    except (OSError, subprocess.SubprocessError):
        return {}


def _overlap(posix, cfg):
    """这个目录是不是已经（或曾经）在别人的根里。同一批文件被扫两遍，
    入度会翻倍，看似精确的影响面其实是假的。"""
    p = Path(posix).as_posix().rstrip('/')
    for key, t in (cfg.get('targets') or {}).items():
        r = Path(t.get('root') or '').as_posix().rstrip('/')
        if not r:
            continue
        if p == r or p.startswith(r + '/'):
            return key, 'inside'
        if r.startswith(p + '/') and r != p:
            return key, 'contains'
    return None, ''


def probe(root, cfg=None):
    """扫一遍，返回勘查结果。只读，不写任何文件。"""
    root = Path(root).expanduser().resolve()
    cfg = cfg if cfg is not None else (C.load_json(C.CONFIG_PATH, {}) or {})
    out = {'root': root.as_posix(), 'exists': root.is_dir(),
           'files': 0, 'bytes': 0, 'by_ext': Counter(), 'entries': [],
           'tests': [], 'sensitive': [], 'big': [], 'git': {},
           'overlap': None, 'overlap_kind': '', 'cap_hit': False}
    if not out['exists']:
        return out

    cap = 40000
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not _skip_dir(d)]
        for name in filenames:
            if out['files'] >= cap:
                out['cap_hit'] = True
                break
            p = Path(dirpath) / name
            try:
                st = p.stat()
            except OSError:
                continue
            out['files'] += 1
            out['bytes'] += st.st_size
            ext = p.suffix.lower() or tr('（无扩展名）', '(no ext)')
            out['by_ext'][ext] += 1
            if name.lower() in _ENTRY_NAMES:
                out['entries'].append(p.relative_to(root).as_posix())
            if (_SENS_NAMES.search(name) and p.parent != root.parent
                    and '.git' not in p.parts):
                out['sensitive'].append(p.relative_to(root).as_posix())
            if re.match(r'^(test_.*\.py|.*_test\.py|.*\.test\.(js|ts)|.*\.spec\.(js|ts))$',
                        name):
                out['tests'].append(p.relative_to(root).as_posix())
            out['big'].append((st.st_size, p.relative_to(root).as_posix()))

    out['big'].sort(reverse=True)
    out['big'] = [{'bytes': n, 'path': r} for n, r in out['big'][:8]]
    out['entries'] = out['entries'][:20]
    out['tests'] = out['tests'][:20]
    out['sensitive'] = out['sensitive'][:20]
    out['git'] = _git_info(root)
    key, kind = _overlap(root.as_posix(), cfg)
    out['overlap'], out['overlap_kind'] = key, kind
    return out


def draft(pr, cfg=None, key=None, label=None, with_redline=False):
    """把勘查结果翻成登记草案。不写盘。"""
    cfg = cfg if cfg is not None else (C.load_json(C.CONFIG_PATH, {}) or {})
    root = pr['root']
    default_key = _slug(Path(root).name)
    key = key or _unique_key(default_key, cfg)
    label = label or Path(root).name
    target = {'label': label, 'root': root, 'also_roots': [],
              'goal': '', 'stage': 'onboarding'}
    red = None
    if with_redline and pr['sensitive']:
        red = {'root': root, 'label': tr('%s · 凭据文件', '%s · credential files') % label,
               'deny': [{'id': 'credentials',
                         'label': tr('凭据与环境变量', 'credentials and env'),
                         'paths': list(pr['sensitive']),
                         'level': 'absolute',
                         'why': tr('含凭据的文件不进版本库、不进报告、不贴进对话。',
                                   'Files holding credentials stay out of version '
                                   'control, out of reports, out of chat.')}]}
    return {'key': key, 'target': target, 'redline': red}


def render(pr, d):
    """人读的草案。每一节都回答一个「登记之前该知道的事」。"""
    L = []
    if not pr['exists']:
        L.append(tr('这个目录不存在：%s', 'No such directory: %s') % pr['root'])
        return '\n'.join(L)

    L.append(tr('## 勘查 · %s', '## Survey · %s') % pr['root'])
    L.append(tr('文件 %d 个 · %s', '%d files · %s')
               % (pr['files'], _human(pr['bytes']))
             + (tr('（超过 %d 个后停扫）', ' (stopped after %d)') % 40000
                if pr['cap_hit'] else ''))
    top = pr['by_ext'].most_common(6)
    if top:
        L.append(tr('  主要类型：%s', '  mostly: %s')
                 % tr('、', ', ').join('%s %d' % (e, n) for e, n in top))
    if pr['git']:
        L.append(tr('  git：%s　%s', '  git: %s  %s')
                 % (pr['git'].get('branch'), pr['git'].get('head')))
    else:
        L.append(tr('  git：不是仓库（治理器不要求它是，但基线只有 commit 才追得回来）',
                    '  git: not a repository (not required, but a baseline is only '
                    'recoverable with commits)'))
    L.append('')

    L.append(tr('入口候选：%s', 'Entry points: %s')
             % (tr('、', ', ').join(pr['entries']) if pr['entries']
                else tr('没找到（main.py / run.bat / package.json 这类）',
                        'none found (main.py / run.bat / package.json …)')))
    L.append(tr('测试：%s', 'Tests: %s')
             % (tr('%d 个 test_* 文件', '%d test_* files') % len(pr['tests'])
                if pr['tests'] else tr('没找到（没有测试，回归只能靠手跑）',
                                       'none (no tests; regressions are manual)')))
    if pr['sensitive']:
        L.append(tr('凭据风险：%d 个（只报文件名，不读内容）',
                    'Credential risk: %d (names only, contents never read)')
                 % len(pr['sensitive']))
        for s in pr['sensitive'][:8]:
            L.append('  - %s' % s)
    else:
        L.append(tr('凭据风险：没发现（按文件名判，不保证内容里没有）',
                    'Credential risk: none spotted (judged by file name; contents '
                    'were not scanned)'))
    if pr['big']:
        L.append(tr('最大的几个文件（先看这几个能不能读懂）：',
                    'Largest files (can you read these?):'))
        for b in pr['big'][:5]:
            L.append('  %8s  %s' % (_human(b['bytes']), b['path']))
    L.append('')

    if pr['overlap']:
        if pr['overlap_kind'] == 'inside':
            L.append(tr('⚠ 这个目录已经在 %s 的根里。同一个目录登记两次，'
                        '同一批文件会被扫两遍，影响面直接翻倍。',
                        '⚠ This directory already sits inside %s. Registering it '
                        'twice scans the same files twice and doubles every in-degree.')
                     % pr['overlap'])
        else:
            L.append(tr('⚠ 这个目录包含已登记的 %s。父工程与子工程都扫，'
                        '同一批文件会被算两遍。',
                        '⚠ This directory contains the registered %s. Scanning both '
                        'parent and child counts the same files twice.')
                     % pr['overlap'])
        L.append('')
        return '\n'.join(L)

    t = d['target']
    L.append(tr('## 登记草案', '## Registration draft'))
    L.append(tr('  key    %s', '  key    %s') % d['key'])
    L.append(tr('  label  %s', '  label  %s') % t['label'])
    L.append(tr('  root   %s', '  root   %s') % t['root'])
    L.append(tr('  goal   （空着。这句话只能由人写：它会被拿去核对文档和判「做完没有」。）',
                '  goal   (left empty. Only a human can write it: it becomes the '
                'ruler for "is this done".)'))
    if d.get('redline'):
        L.append(tr('  红线草案 %d 条凭据路径（absolute；要 init 之后才拦）',
                    '  red-line draft: %d credential paths (absolute; only bites '
                    'after init)') % len(d['redline']['deny'][0]['paths']))
    L.append('')
    L.append(tr('写进配置：gov.py adopt %s --apply%s',
                'write it: gov.py adopt %s --apply%s')
             % (pr['root'], tr(' --with-redline', ' --with-redline')
                if pr['sensitive'] else ''))
    L.append(tr('登记之后：gov.py init → gov.py brief --agents %s',
                'after registering: gov.py init → gov.py brief --agents %s')
             % d['key'])
    return '\n'.join(L)


def apply_draft(d, cfg=None):
    """真写进 config.json（以及可选的红线草案）。返回写入了什么。"""
    cfg = cfg if cfg is not None else (C.load_json(C.CONFIG_PATH, {}) or {})
    targets = cfg.get('targets') or {}
    if d['key'] in targets:
        return {'ok': False,
                'why': tr('config.targets 里已经有 %s 了', '%s is already in config.targets')
                       % d['key']}
    targets[d['key']] = d['target']
    cfg['targets'] = targets
    # officers 那几段是「哪些官管哪些工程」的清单；不把新工程塞进去，
    # 官跑起来会看不见它——登记了却没被检查，比没登记更糟。
    for sec, keys in (('tester', 'scope'), ('product', 'scope'), ('security', 'scan')):
        block = cfg.get(sec) or {}
        if isinstance(block.get(keys), list) and d['key'] not in block[keys]:
            block[keys] = list(block[keys]) + [d['key']]
            cfg[sec] = block
    C.save_json(C.CONFIG_PATH, cfg)

    wrote_red = False
    if d.get('redline'):
        red = C.load_json(C.REDLINES_PATH, {}) or {}
        groups = red.get('groups') or {}
        gkey = d['key']
        if gkey not in groups:
            groups[gkey] = d['redline']
            red['groups'] = groups
            C.save_json(C.REDLINES_PATH, red)
            wrote_red = True
    return {'ok': True, 'key': d['key'], 'redline': wrote_red}


# ---------------------------------------------------------------- 命令行

def run(args):
    """工程导入：勘查 → 登记草案 → （--apply）写进配置。"""
    if not args.path:
        cfg = C.load_json(C.CONFIG_PATH, {}) or {}
        reg = cfg.get('targets') or {}
        if not reg:
            print(tr('还没有登记任何工程。登记一个：gov.py adopt <目录>',
                     'nothing registered yet. register one: gov.py adopt <dir>'))
            return 1
        print(tr('已登记 %d 个工程：', '%d projects registered:') % len(reg))
        for k, t in reg.items():
            print('  %-16s %s' % (k, t.get('root')))
        return 0

    pr = probe(args.path)
    if not pr['exists']:
        print(tr('这个目录不存在：%s', 'no such directory: %s') % pr['root'], file=sys.stderr)
        return 2
    if args.json and not args.apply:
        print(json.dumps(pr, ensure_ascii=False, indent=2, default=str))
        return 0

    d = draft(pr, key=args.key, label=args.label,
                with_redline=bool(args.with_redline))
    print(render(pr, d))
    if not args.apply:
        return 0
    if pr['overlap']:
        print(tr('\n没有写。先处理上面那条重叠：同一个目录扫两遍，数字会假。',
                 '\nNothing written. Resolve the overlap above first: scanning the '
                 'same directory twice makes the numbers lie.'), file=sys.stderr)
        return 2
    r = apply_draft(d)
    if not r.get('ok'):
        print(tr('\n没有写：%s', '\nnothing written: %s') % r.get('why'), file=sys.stderr)
        return 2
    print(tr('\n已登记 %s → config.targets', '\nregistered %s → config.targets')
          % r['key'])
    if r.get('redline'):
        print(tr('  红线草案已写进 redlines.json——注意：这会让既有签名摘要失效，'
                 '要重新 gov.py redline sign；且要 gov.py init 之后才拦得住。',
                 '  Red-line draft written into redlines.json — note: this '
                 'invalidates the existing signature digest (re-run '
                 'gov.py redline sign), and it only bites after gov.py init.'))
    print(tr('  下一步：gov.py init  →  gov.py brief --agents %s',
             '  next: gov.py init  →  gov.py brief --agents %s') % r['key'])
    return 0
