#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""桌面快捷方式的入口（只做启动，不做业务）。

快捷方式指到 pythonw.exe 跑这个文件，而不是再套一层 .bat：
  · 走 .bat —— cmd 对 LF 换行和 CJK 路径都不稳，之前双击「没反应也没提示」就是这样
  · 直接指 panel.py —— pythonw 没有控制台，脚本一炸就静默退出，用户只看到「点了没动静」

所以这里把异常全兜住：写 state/launch-error.log，再弹一个窗把错误摆到脸上。
失败要能被看见，这是启动器唯一的职责。

    pythonw  tools\\launch.py            正常开面板
    python     tools\\launch.py --check  离屏自检（不开窗，给脚本用）
"""
from __future__ import annotations

import os
import runpy
import sys
import traceback
from pathlib import Path

GOV = Path(__file__).resolve().parent.parent
LOG_DIR = GOV / 'state'


def _bind_stdio():
    """pythonw 下 sys.stdout/stderr 是 None，裸 print 会 AttributeError 直接死掉。

    接到文件上，Qt 的警告和任何意外输出都有地方落。
    """
    if sys.stdout is not None and sys.stderr is not None:
        return
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    f = open(LOG_DIR / 'panel.log', 'a', encoding='utf-8', buffering=1)
    if sys.stdout is None:
        sys.stdout = f
    if sys.stderr is None:
        sys.stderr = f


def _report(err: str):
    """没有控制台的时候，错误唯一的出口。"""
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_DIR / 'launch-error.log', 'a', encoding='utf-8') as f:
            f.write(f'\n===== {__import__("datetime").datetime.now().isoformat(timespec="seconds")} =====\n')
            f.write(err)
    except Exception:                # 有意忽略：写日志都失败了，再抛也没地方接
        pass
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
        app = QApplication.instance() or QApplication([])
        box = QMessageBox()
        box.setIcon(QMessageBox.Critical)
        box.setWindowTitle('治理器没能启动')
        box.setText('面板启动失败。完整回溯已写入：')
        box.setInformativeText(str(LOG_DIR / 'launch-error.log'))
        box.setDetailedText(err[-2000:])
        box.exec()
    except Exception:                # 有意忽略：弹窗起不来时只剩 stderr，不能二次崩
        pass


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    _bind_stdio()
    os.chdir(GOV)
    if str(GOV) not in sys.path:
        sys.path.insert(0, str(GOV))

    if '--check' in argv:
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        import panel
        app = QApplication.instance() or QApplication([])
        w = panel.Panel()
        msg = (f'ok tabs={w.tabs.count()} home={w.home_tabs.count()} '
               f'redline={w.rl_table.rowCount()} goal={w.sg_table.rowCount()} '
               f'align_src={w.al_src.rowCount()} clean={w.cl_obj.rowCount()} '
               f'tickets={w.tk_table.rowCount()} check={w.ck_table.rowCount()}')
        w.deleteLater()
        app.processEvents()
        # 落一份标记：从快捷方式/shell 起来时没有控制台，stdout 未必接得住，
        # 光靠 print 无法判断「双击到底有没有真的跑起来」。
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            stamp = __import__('datetime').datetime.now().isoformat(timespec='seconds')
            (LOG_DIR / 'check-ok.txt').write_text(f'{stamp}  {msg}\n', encoding='utf-8')
        except Exception:            # 有意忽略：自检标记写不下去不该让自检本身失败
            pass
        print(msg)
        return 0

    try:
        runpy.run_path(str(GOV / 'panel.py'), run_name='__main__')
    except SystemExit as e:                     # panel 正常退出走这里
        return int(e.code or 0)
    except BaseException:
        _report(traceback.format_exc())
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
