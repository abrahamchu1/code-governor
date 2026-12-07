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
        box.setWindowTitle('code-governor could not start')
        box.setText('The panel failed to start. Full traceback:')
        box.setInformativeText(str(LOG_DIR / 'launch-error.log'))
        box.setDetailedText(err[-2000:])
        box.exec()
    except Exception:                # 有意忽略：弹窗起不来时只剩 stderr，不能二次崩
        pass


def _has_qt() -> bool:
    """这个解释器有没有 PySide6。起面板第一件事就是问这个。"""
    try:
        import PySide6  # noqa: F401
    except Exception:
        return False
    return True


def _relaunch_with_qt() -> bool:
    """当前解释器没有 PySide6 就换一个有的重开自己。

    为什么要有这一步：Windows 的 PATH 里，pythonw 常常被商店版别名占着
    （WindowsApps 下那个 pythonw.exe）。那是个壳，双击它什么都不跑也不报错，
    用户看到的就是「点了没反应」。绑到正确解释器的快捷方式不会中招，但双击
    .bat、或者从别的环境 `py tools\\launch.py` 会。换得成就换，换不成再报错。

    返回 True 只在 exec 失败时——成功的话这个进程已经被新进程替换，不返回。
    """
    if os.environ.get('GOV_RELAUNCHED'):
        return False                     # 只换一次，换过去也没有就认了
    try:
        tools = str(GOV / 'tools')
        if tools not in sys.path:
            sys.path.insert(0, tools)
        import make_shortcut as ms       # 复用同一套探测，不写第二份
        exe = ms.find_pythonw()
    except Exception:                    # 探测本身出错就别折腾，让下面正常报错
        return False
    if not exe or Path(exe).resolve() == Path(sys.executable).resolve():
        return False
    if not ms.can_import(ms.python_for(Path(exe))):
        return False                     # 找到的也没有，换过去只会换个地方报错
    env = dict(os.environ, GOV_RELAUNCHED='1')
    argv = [str(exe), str(Path(__file__).resolve())] + list(sys.argv[1:])
    try:
        os.execve(str(exe), argv, env)
    except OSError:
        return False
    return True


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    _bind_stdio()
    os.chdir(GOV)
    if str(GOV) not in sys.path:
        sys.path.insert(0, str(GOV))

    if not _has_qt():
        _relaunch_with_qt()

    if '--check' in argv:
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        import panel
        app = QApplication.instance() or QApplication([])
        w = panel.Panel()
        msg = (f'ok tabs={w.tabs.count()} lines={len(w.lp)} '
               f'line_rows={w.ltable.rowCount()} tickets={w.ttable.rowCount()} '
               f'docs={len(w._docs)} ck_rows={w.ck_table.rowCount()}')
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
