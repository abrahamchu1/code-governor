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

已知未覆盖：ticket / gate / claim / case / init / backlog 这几个子命令
的输出仍是中文，第二批做。它们不在下面的动态清单里，所以不会假装干净。

用法：
    python tools/i18n_audit.py              # 闸门 + 静态分布
    python tools/i18n_audit.py --static     # 只看静态明细，改代码时用
    python tools/i18n_audit.py --verbose    # 静态明细也打全

退出码：0 干净，1 有残留。
"""

import argparse
import ast
import collections
import pathlib
import re
import subprocess
import sys

ZH = re.compile(r'[\u4e00-\u9fff]')
SKIP_DIRS = {'.git', '__pycache__', 'tmp', 'state', 'reports', 'cases', '.governor', 'tools'}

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


def _tr_wrapped(node, parents):
    p = parents.get(id(node))
    if not isinstance(p, ast.Call):
        return False
    f = p.func
    name = getattr(f, 'attr', None) or getattr(f, 'id', None)
    return name == 'tr' and p.args and p.args[0] is node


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
        for n in ast.walk(tree):
            if not isinstance(n, ast.Constant) or not isinstance(n.value, str):
                continue
            if not ZH.search(n.value):
                continue
            if _is_docstring(n, parents) or _tr_wrapped(n, parents):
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
]


def dynamic_scan(root, cases=None):
    py = sys.executable
    gov = root / 'gov.py'
    hits = []
    for label, tail in (cases or CASES):
        cmd = [py, str(gov)] + tail
        try:
            r = subprocess.run(cmd, cwd=str(root), capture_output=True,
                               text=True, encoding='utf-8', errors='replace',
                               timeout=300)
        except (subprocess.SubprocessError, OSError) as e:
            hits.append((label, 0, '跑不起来：%s' % e))
            continue
        for stream in (r.stdout, r.stderr):
            for i, line in enumerate((stream or '').splitlines(), 1):
                if ZH.search(line):
                    hits.append((label, i, line.strip()[:78]))
    return hits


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

    dy = dynamic_scan(root)
    print('')
    print('动态：%d 行输出里还有中文（%d 条命令）' % (len(dy), len(CASES)))
    seen = set()
    for label, ln, t in dy:
        print('  [%s] %s' % (label, t))
        seen.add(label)
    print('')
    print('结论：%s' % ('干净' if not dy else '%d 条命令还有中文' % len(seen)))
    return 0 if not dy else 1


if __name__ == '__main__':
    sys.exit(main())
