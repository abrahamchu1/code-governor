"""i18n 审计：英文模式下还有没有中文跑出来。

为什么需要它：翻译最怕的不是漏，是漏了没人知道。半句中文混在英文报告里，
读的人会以为这工具只做了一半，而作者看到的是「我翻了 200 处」。
所以验收不能靠数数，得靠一条会失败的检查。

两个口径，分工不同：

  动态（闸门）  真跑 `--lang en`，看 stdout/stderr 里还有没有中文。
                退出码看这一条。它测的是「英文用户实际看到什么」，
                不测「我改了多少行」——后者是自我感动，前者才是事实。

  静态（定位）  AST 扫源码：含中文的字符串字面量，既不是文档字符串，
                也不是 tr() 的第一个参数。它抓的是动态跑不到的分支，
                比如某个只在异常路径上才拼出来的句子。只报告，不判分。

已知未覆盖：`officers/align/source_audit.py`（对齐官的独立工具，不是 gov.py
的子命令）。它不在下面的动态清单里，所以不会假装干净。

状态目录会挪到临时目录（GOV_STATE）再跑：工单标题、备注是人自己写的中文，
混进「英文输出里还有没有中文」的判定，量到的就不是工具的翻译，是别人数据的语言。
同理，criteria.json / redlines.json 里的规则条文也是人写的——命令把它原样念出来
不算没翻。这类行按「正文里含一条数据原文」识别并单列，不混进闸门的计数。

用法：
    python tools/i18n_audit.py              # 闸门 + 静态分布
    python tools/i18n_audit.py --static     # 只看静态明细，改代码时用
    python tools/i18n_audit.py --verbose    # 静态明细也打全

退出码：0 干净，1 有残留。
"""

import argparse
import ast
import collections
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ZH = re.compile(r'[\u4e00-\u9fff]')
# tests 与 tools 不进静态扫描：测试里的中文是断言与用例名，不是输出；
# tools 是开发工具，用户看不到。
SKIP_DIRS = {'.git', '__pycache__', 'tmp', 'state', 'reports', 'cases',
             '.governor', 'tools', 'tests'}

# 整行白名单：写在行尾，表示「这串不面向用户」。
# 用得越少越好——每加一处，就等于承认一处没翻。
OK = 'i18n: ok'


def _is_docstring(node, parents):
    p = parents.get(id(node))
    if not isinstance(p, ast.Expr):
        return False
    gp = parents.get(id(p))
    body = getattr(gp, 'body', None)
    return bool(body) and body[0] is p


def _stmt_of(node, parents):
    """向上找到包含这个字符串的那条语句（赋值、调用、return 等）。"""
    cur = node
    while True:
        p = parents.get(id(cur))
        if p is None:
            return cur
        if isinstance(p, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                          ast.ClassDef, ast.If, ast.For, ast.While, ast.Try,
                          ast.With)):
            return cur
        cur = p


def _exempt(node, parents, lines):
    """整条语句范围内出现 i18n: ok 就豁免。

    按语句而不是按行，是因为数据表天然是多行的：一张 LINES = {...} 拆成
    六行，逐行加标记等于把表弄脏，而「翻译在使用点做」这件事只需要说明一次。
    """
    st = _stmt_of(node, parents)
    a = getattr(st, 'lineno', 1)
    b = getattr(st, 'end_lineno', a)
    return any(OK in lines[i - 1] for i in range(a, min(b, len(lines)) + 1))


def _tr_arg_ids(tree):
    """tr() 实参子树里所有字面量的 id。

    不按「字面量的父节点是不是 tr」判，因为中文模板常常不是 tr 的直接参数：
    `tr('理由：%s' % why, ...)` 里它是 BinOp 的操作数，f-string 里它是 JoinedStr
    的片段，长句还会用 `+` 拼。逐个模式去穿是打不完的补丁。
    反过来做：先认出 tr() 调用，把它实参子树里的字面量全部收进来——这些一定
    是拿去翻译的，不管中间隔了几层括号。
    """
    ids = set()
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        name = getattr(n.func, 'attr', None) or getattr(n.func, 'id', None)
        if name != 'tr':
            continue
        for a in n.args:
            for c in ast.walk(a):
                ids.add(id(c))
    return ids


def static_scan(root):
    hits = []
    for p in sorted(root.rglob('*.py')):
        if any(d in p.parts for d in SKIP_DIRS):
            continue
        try:
            src = p.read_text(encoding='utf-8')
            tree = ast.parse(src)
        except (SyntaxError, UnicodeDecodeError) as e:
            hits.append((p, 0, '解析失败：%s' % e))
            continue
        lines = src.splitlines()
        parents = {}
        for n in ast.walk(tree):
            for c in ast.iter_child_nodes(n):
                parents[id(c)] = n
        tr_ids = _tr_arg_ids(tree)
        for n in ast.walk(tree):
            if not isinstance(n, ast.Constant) or not isinstance(n.value, str):
                continue
            if not ZH.search(n.value):
                continue
            if _is_docstring(n, parents) or id(n) in tr_ids:
                continue
            if _exempt(n, parents, lines):
                continue
            hits.append((p, n.lineno, n.value.strip().replace('\n', ' ')[:78]))
    return hits


# 动态清单：翻译到哪儿，就往这儿加一条。清单之外的子命令不假装干净。
CASES = [
    ('check', ['check', '--lang', 'en']),
    ('check --changed', ['check', '--changed', '--lang', 'en']),
    ('check --html', ['check', '--html', '--lang', 'en']),
    ('--help', ['--lang', 'en', '--help']),
    ('check --help', ['check', '--help', '--lang', 'en']),
    ('tune --help', ['tune', '--help', '--lang', 'en']),
    ('tune status', ['tune', 'status', '--lang', 'en']),
    ('tune brief', ['tune', 'brief', '--lang', 'en']),
    ('status', ['status', '--lang', 'en']),
    ('ticket --help', ['ticket', '--help', '--lang', 'en']),
    # 下面几条按顺序跑：new 建一张，后面的 show / close 才有对象。
    ('ticket new', ['ticket', 'new', '-t', 'demo', '--lang', 'en']),
    ('ticket list', ['ticket', 'list', '--lang', 'en']),
    ('ticket show', ['ticket', 'show', 'T-0001', '--lang', 'en']),
    ('ticket block', ['ticket', 'block', 'T-0001', '--as', 'ready',
                      '-m', 'x', '--lang', 'en']),
    ('ticket start', ['ticket', 'start', 'T-0001', '--lang', 'en']),
    ('ticket close', ['ticket', 'close', 'T-0001', '--rule', 'criteria',
                      '--lang', 'en']),
    ('ticket new 2', ['ticket', 'new', '-t', 'x', '--lang', 'en']),
    ('ticket wontfix', ['ticket', 'wontfix', 'T-0002', '-m', 'y', '--lang', 'en']),
    ('ticket verify', ['ticket', 'verify', 'T-0001', '--lang', 'en']),
    ('ticket submit', ['ticket', 'submit', 'T-0001', '--lang', 'en']),
    ('ticket audit', ['ticket', 'audit', '--lang', 'en']),
    ('ticket pick', ['ticket', 'pick', '--lang', 'en']),
    ('gate --help', ['gate', '--help', '--lang', 'en']),
    ('gate edit', ['gate', '--action', 'edit', '-p', 'gov.py', '--lang', 'en']),
    ('gate pack', ['gate', '--action', 'pack', '--lang', 'en']),
    ('gate send', ['gate', '--action', 'send', '-p', 'nope.zip', '--lang', 'en']),
    ('backlog', ['backlog', '--lang', 'en']),
    # 动手前的三条：简报、地图、签名。地图先 build 再问，否则每条都只报
    # 「还没有地图」——那行英文过了，真正的输出没被测到。
    ('map --help', ['map', '--help', '--lang', 'en']),
    ('map build', ['map', 'build', '-p', '.', '--lang', 'en']),
    ('map show', ['map', 'show', '--lang', 'en']),
    ('map show --tree', ['map', 'show', '--tree', '--lang', 'en']),
    ('map query', ['map', 'query', 'gov.py', '--lang', 'en']),
    ('map hubs', ['map', 'hubs', '--top', '3', '--lang', 'en']),
    ('map copies', ['map', 'copies', '--lang', 'en']),
    ('brief --help', ['brief', '--help', '--lang', 'en']),
    ('brief', ['brief', 'gov.py', '--lang', 'en']),
    ('brief json', ['brief', '--json', 'gov.py', '--lang', 'en']),
    ('redline', ['redline', '--lang', 'en']),
    ('criteria', ['criteria', '--lang', 'en']),
    ('run', ['run', '-q', '--lang', 'en']),
    ('hourly', ['hourly', '--lang', 'en']),
    ('align', ['align', '--lang', 'en']),
    ('align gaps', ['align', 'gaps', '--lang', 'en']),
    ('bloat', ['bloat', '--lang', 'en']),
    ('adopt', ['adopt', '--lang', 'en']),
    ('adopt survey', ['adopt', 'lib', '--lang', 'en']),
]


def _data_strings(root):
    """人写在数据文件里的中文原文：这些被念出来不算「没翻」。

    收三处：两张签过字的清单，以及 .governor/ 下的调优目标与上一轮判断——
    后者是人和模型写的，命令只是把上一轮的读数原样念回来。
    长度门槛 6 是为了避免「红线」「规则」这种两字词把所有行都豁免掉。
    """
    out = []
    files = [root / 'criteria.json', root / 'redlines.json']
    files += sorted((root / '.governor').glob('*.json'))
    for p in files:
        if not p.exists():
            continue
        try:
            data = json.loads(p.read_text(encoding='utf-8'))
        except (ValueError, UnicodeDecodeError):
            continue
        stack = [data]
        while stack:
            cur = stack.pop()
            if isinstance(cur, dict):
                stack.extend(cur.values())
            elif isinstance(cur, list):
                stack.extend(cur)
            elif isinstance(cur, str) and len(cur) >= 6 and ZH.search(cur):
                out.append(cur)
    return out


def _is_echo(line, data):
    """这行里的中文是从数据文件原样念出来的，不是命令自己写的文案。

    两种念法都要认：全文照抄（`s in line`），以及为了版面截断过的——
    截断可能切在开头、结尾或两头，所以按几个长度取行的尾巴去数据里找。
    """
    t = line.rstrip()
    for s in data:
        if s in t:
            return True
        for n in (60, 40, 24):
            if len(t) >= n and t[-n:] in s:
                return True
    return False


def dynamic_scan(root, cases=None):
    py = sys.executable
    gov = root / 'gov.py'
    # 一份临时状态：工单与体检历史都写到这里，跑完就删。
    # 不这么做的话，审计会往真实 state/ 里塞测试工单，还会读到人写的标题。
    state = tempfile.mkdtemp(prefix='gov-i18n-')
    env = dict(os.environ)
    env['GOV_STATE'] = state
    try:
        return _scan(root, py, gov, state, env, cases)
    finally:
        shutil.rmtree(state, ignore_errors=True)


def _scan(root, py, gov, state, env, cases):
    hits = []
    data = _data_strings(root)
    echoed = 0
    for label, tail in (cases or CASES):
        cmd = [py, str(gov)] + tail
        try:
            r = subprocess.run(cmd, cwd=str(root), capture_output=True,
                               text=True, encoding='utf-8', errors='replace',
                               timeout=300, env=env)
        except (subprocess.SubprocessError, OSError) as e:
            hits.append((label, 0, '跑不起来：%s' % e))
            continue
        for stream in (r.stdout, r.stderr):
            for i, line in enumerate((stream or '').splitlines(), 1):
                if not ZH.search(line):
                    continue
                if _is_echo(line, data):
                    echoed += 1
                    continue
                hits.append((label, i, line.strip()[:78]))
    return hits, echoed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--static', action='store_true', help='只跑静态扫描')
    ap.add_argument('--verbose', action='store_true', help='静态明细全打')
    ap.add_argument('--root', default='.', help='仓库根（默认当前目录）')
    a = ap.parse_args()
    root = pathlib.Path(a.root).resolve()

    st = static_scan(root)
    print('静态：%d 处含中文的字符串没走 tr()（含尚未开始翻译的子命令）' % len(st))
    by_file = collections.Counter(str(p.relative_to(root).as_posix())
                                 for p, _, _ in st)
    for k, v in by_file.most_common(12):
        print('  %-30s %4d' % (k, v))
    if a.static or a.verbose:
        print('')
        for p, ln, t in st:
            print('  %s:%d  %s' % (p.relative_to(root).as_posix(), ln, t))
    if a.static:
        return 0

    dy, echoed = dynamic_scan(root)
    print('')
    print('动态：%d 行输出里还有中文（%d 条命令）' % (len(dy), len(CASES)))
    if echoed:
        print('  另有 %d 行是人写的数据原文（清单条文/调优记录），不计' % echoed)
    seen = set()
    for label, ln, t in dy:
        print('  [%s] %s' % (label, t))
        seen.add(label)
    print('')
    print('结论：%s' % ('干净' if not dy else '%d 条命令还有中文' % len(seen)))
    return 0 if not dy else 1


if __name__ == '__main__':
    sys.exit(main())
