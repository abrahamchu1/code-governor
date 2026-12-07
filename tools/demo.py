# -*- coding: utf-8 -*-
"""生成一个故意写烂的示例工程，跑一遍体检，让人十秒内看见它能抓到什么。

生成的工程写到 tmp/messy/，tmp 在扫描器的跳过名单里，也在 .gitignore 里，
所以它不会把仓库自己的分数拉低——一个自己都过不了体检的体检工具，没有说服力。

示例源码放在 tools/demo_src.json，不放在这个文件里，原因很实在：
那些源码里有 `# TODO` 和 `except: pass`，写成本文件的字符串字面量，
体检器会照着字面抓到自己身上（S5 直接归零）。检测器没错，是放错了地方。

用法：
    python tools/demo.py            # 生成并体检
    python tools/demo.py --keep     # 只生成，自己拿去看
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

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


def main(argv):
    files = write_tree()
    print('已生成 %d 个文件：%s' % (len(files), DEMO))
    print('里面有：整份复制的 utils_copy.py、同名不同义的 load()、六层嵌套的 process()、'
          '被吞掉的异常、三个 TODO、五个空壳变量名。')
    print('')
    if '--keep' in argv:
        print('自己看：%s' % DEMO)
        return 0
    return subprocess.call([sys.executable, str(ROOT / 'gov.py'), 'check', str(DEMO)])


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
