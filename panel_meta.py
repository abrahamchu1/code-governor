# -*- coding: utf-8 -*-
"""治理器 · 面板 · 分页标签、分数档与对齐目录的取数。

三样东西放一处，因为它们被三处共用：分页（panel.py 的标签条）、每条线
（分数带）、漂移页（对齐目录）。分开写就会出现「同一个分数两种颜色」
「同一份说明在目录里叫这个名字、在详情里叫那个名字」。
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from lib import common as C
from lib.i18n import tr


def state_label(s):
    return {'fixing': tr('待修', 'open'),
            'verifying': tr('待验', 'verifying'),
            'notaken': tr('没接管', 'unclaimed'),
            'closed': tr('已结', 'closed'),
            'wontfix': tr('不修', "won't fix")}.get(s, s)


def kind_label(k):
    return {'bug': 'Bug', 'tune': tr('调优', 'tune')}.get(k, k)


def band_of(score):
    """分数带：85 以上算好，70 是及格线，70 以下就该有人管了。"""
    if score is None:
        return 'SKIP'
    if score >= 85:
        return 'OK'
    return 'WARN' if score >= 70 else 'FAIL'


def grade_zh(score):
    return {None: tr('还没跑', 'not run yet'), 'SKIP': tr('不适用', 'n/a'),
            'OK': tr('健康', 'healthy'), 'WARN': tr('还行，有该动的', 'fine, some work due'),
            'FAIL': tr('该有人管了', 'needs attention')}[band_of(score)]


# 六条线一页一条。s4 不打分（它是动作不是状态），但照样独占一页：
# 「下一处先动哪里」是这份体检里最常被问的一句，藏进别的页就没人找得到。
LINE_PAGES = (
    ('s1', tr('规范', 'Standard'), tr('重复、啰嗦、乱命名，三样都算',
                                      'clones, verbosity, meaningless names')),
    ('s2', tr('膨胀', 'Bloat'), tr('文件多肥、产物占多少、每天长多少行',
                                   'file size, artifacts, daily growth')),
    ('s3', tr('漂移', 'Drift'), tr('说明和代码还对不对得上，谁没人管',
                                   'docs vs code, orphan files')),
    ('s4', tr('调优', 'Tuning'), tr('离目标还差什么、先动哪一处',
                                    'what is missing, what to touch first')),
    ('s5', tr('缺陷', 'Defects'), tr('吞掉的异常、留着的 TODO、积压的单',
                                     'swallowed errors, TODO debt, backlog')),
    ('s6', tr('红线', 'Red lines'), tr('哪些文件锁着、有没有人绕过去',
                                       'pinned files and whether anyone went around')),
)

LINE_ASK = {sid: ask for sid, _name, ask in LINE_PAGES}
LINE_INDEX = {sid: i + 1 for i, (sid, _n, _a) in enumerate(LINE_PAGES)}

# 对齐目录不扫这些：生成物、发行包、别人的依赖、运行态——它们不是「说明」。
DOC_SKIP = {'.git', 'node_modules', '.venv', 'venv', 'dist', 'build', 'vendor',
            '__pycache__', 'state', 'reports', 'cases', 'tmp', 'assets', '.github'}


def _rel(path, root):
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except (ValueError, OSError):
        return str(path)


def _md_title(text, fallback):
    for ln in text.splitlines()[:80]:
        s = ln.strip()
        if s.startswith('# '):
            return s[2:].strip()[:60]
    return Path(fallback).stem


def _md_purpose(text):
    """第二行那句人话：说明文件自己写的「管什么」。"""
    seen_title = False
    for ln in text.splitlines()[:80]:
        s = ln.strip()
        if not s:
            continue
        if s.startswith('#'):
            seen_title = True
            continue
        if not seen_title:
            continue
        if s.startswith(('```', '|', '---', '===')):
            break
        return s.strip('#->*　 ')[:96]
    return ''


def _docs_under(root, limit=240):
    """对齐目录的数据：每个目录的说明文件，跟同目录代码比谁新。

    两件事分开记：有说明的目录一行一份说明；有代码但一份说明都没有的目录
    也占一行，判决写「缺说明」——不列它，这一页就会显得「全都对上了」，
    而漂移线那边明明报了「改了代码，说明没跟着动」。
    """
    out = []
    base = Path(root)
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in DOC_SKIP and not d.startswith('.')]
        if len(Path(dirpath).relative_to(base).parts) >= 3:
            dirnames[:] = []
        code = [f for f in filenames if f.lower().endswith(('.py', '.js', '.ts'))]
        newest = max((os.path.getmtime(os.path.join(dirpath, f)) for f in code), default=0)
        rel_dir = _rel(dirpath, root)
        mds = sorted(f for f in filenames if f.lower().endswith('.md'))
        if not mds:
            if code:
                out.append({'kind': 'dir', 'rel': (rel_dir + '/') if rel_dir != '.' else './',
                            'dir': rel_dir, 'title': tr('（这个目录没有说明）',
                                                        '(no doc in this folder)'),
                            'purpose': '', 'at': '—', 'short': '—',
                            'code': len(code), 'code_at': newest, 'stale': False})
            continue
        for name in mds:
            p = Path(dirpath) / name
            try:
                st = p.stat()
                head = p.read_text(encoding='utf-8', errors='replace')[:4000]
            except OSError:
                continue
            out.append({'kind': 'doc', 'rel': _rel(p, root), 'dir': rel_dir,
                        'title': _md_title(head, name), 'purpose': _md_purpose(head),
                        'at': datetime.fromtimestamp(st.st_mtime).strftime('%Y-%m-%d'),
                        'short': datetime.fromtimestamp(st.st_mtime).strftime('%m-%d'),
                        'code': len(code), 'code_at': newest,
                        'stale': bool(newest and newest - st.st_mtime > 7 * 86400)})
        if len(out) >= limit:
            return out
    return out


def _fmt_gap(v):
    """差距表的数：比例给两位小数，整数照原样，空着给破折号。"""
    if v is None:
        return '—'
    if isinstance(v, float):
        return ('%.2f' % v) if abs(v) < 10 else ('%.1f' % v)
    return str(v)


def _last_root_path():
    return C.STATE_DIR / 'panel_last_root.txt'


def _read_last_root():
    """上次用哪个目录。不给的话面板每次都回到自己身上，和打开一份别人的仓库没两样。"""
    try:
        return _last_root_path().read_text(encoding='utf-8').strip()
    except OSError:
        return ''


def _write_last_root(root):
    try:
        _last_root_path().parent.mkdir(parents=True, exist_ok=True)
        _last_root_path().write_text(root, encoding='utf-8', newline='\n')
    except OSError:
        pass
