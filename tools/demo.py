# -*- coding: utf-8 -*-
"""生成一个故意写烂的示例工程，跑一遍体检，让人十秒内看见它能抓到什么。

生成的工程写到 tmp/messy/，tmp 在扫描器的跳过名单里，也在 .gitignore 里，
所以它不会把仓库自己的分数拉低——一个自己都过不了体检的体检工具，没有说服力。

示例源码放在 tools/demo_src.json，不放在这个文件里，原因很实在：
那些源码里有 `# TODO` 和 `except: pass`，写成本文件的字符串字面量，
体检器会照着字面抓到自己身上（S5 直接归零）。检测器没错，是放错了地方。

用法：
    python tools/demo.py            # 生成并体检（中文输出）
    python tools/demo.py --en       # 同上，英文输出
    python tools/demo.py --keep     # 只生成，自己拿去看

每次跑都会清掉示例工程的体检历史：示例要可重复，第二次跑多出一行「上次」，
别人照着 README 跑就对不上了。
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import i18n as I18N  # noqa: E402
from lib.i18n import tr  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / 'tmp' / 'messy'
SRC = ROOT / 'tools' / 'demo_src.json'


def write_tree():
    """把示例工程写到 tmp/messy/，先清空再写。"""
    files = json.loads(SRC.read_text(encoding='utf-8'))
    if DEMO.exists():
        shutil.rmtree(DEMO)
    for name, text in files.items():
        p = DEMO / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding='utf-8', newline='\n')
    return files


def clear_history():
    """删掉示例工程在体检历史里的记录。

    不删的话第二次跑会带一行「上次 31（+0）」，而 README 里贴的是首跑输出，
    别人照着跑一次就对不上。示例要可重复，差一行也不行。
    """
    hist = ROOT / 'state' / 'check_history.jsonl'
    if not hist.exists():
        return 0
    keep, drop = [], 0
    for line in hist.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        if 'tmp/messy' in line.replace('\\', '/'):
            drop += 1
        else:
            keep.append(line)
    hist.write_text(''.join(l + '\n' for l in keep), encoding='utf-8', newline='\n')
    return drop


def main(argv):
    # 先把语言定下来：下面这些提示也要跟着 --lang 走
    if '--en' in argv:
        I18N.set_lang('en')
    files = write_tree()
    clear_history()
    print(tr('已生成 %d 个文件：%s', 'Wrote %d files: %s') % (len(files), DEMO))
    print(tr('里面有：整份复制的 utils_copy.py、同名不同义的 load()、六层嵌套的 process()、'
             '被吞掉的异常、三个 TODO、五个空壳变量名。',
             'Inside: a byte-identical copy of utils.py, a load() that means three '
             'different things, a six-level nested process(), swallowed exceptions, '
             'three TODOs, five empty names.'))
    print('')
    if '--keep' in argv:
        print(tr('自己看：%s', 'Look for yourself: %s') % DEMO)
        return 0
    lang = ['--lang', 'en'] if '--en' in argv else []
    return subprocess.call([sys.executable, str(ROOT / 'gov.py'), 'check',
                            str(DEMO)] + lang)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
