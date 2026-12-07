#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""在桌面建「治理器」快捷方式（.lnk），带图标。

为什么要自己生成而不是找现成工具：
  · WScript.Shell（造快捷方式最省事的那条路）在本机被执行层按「COM 可执行任意代码」拦掉
  · .bat 没图标、会闪黑窗，而且 cmd 对 LF 换行和 CJK 路径都不稳（之前双击没反应就是这么来的）

为什么会带一份 pylnk3：.lnk 里真正让 shell 认的是 IDList（一长串 shell item 二进制），
手搓极易错位——我自己写的纯 LinkInfo 版本能被读回字段，但 pylnk3 一解析就错位，
说明结构不对。这种文件坏了的表现是「双击毫无反应」，排查成本远高于多带一个纯 Python
单文件模块（tools/vendor/pylnk3.py，MIT，无第三方依赖）。

    py tools/make_shortcut.py --dry-run   只打印将写入的内容
    py tools/make_shortcut.py             建/更新桌面上的 治理器.lnk
"""
from __future__ import annotations

import sys
from pathlib import Path

GOV = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GOV / 'tools' / 'vendor'))
import pylnk3  # noqa: E402

ICON = GOV / 'assets' / 'gov.ico'
LAUNCH = GOV / 'tools' / 'launch.py'


def can_import(exe, mod='PySide6'):
    """跑一次 import 再说行不行。目录名新不代表这个解释器装了 GUI 库。"""
    import subprocess

    try:
        return subprocess.run([str(exe), '-c', f'import {mod}'],
                              capture_output=True, timeout=90).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def find_pythonw():
    """找带 pythonw.exe 且真能 import PySide6 的解释器。

    以前这里写死 C:\\Users\\<名>\\AppData\\Roaming\\uv\\python\\...：
    换机器、换用户名、升 Python 版本都会指到不存在的路径，快捷方式双击就
    变成「什么都没发生」。

    只按版本号取最新的也不行：本机 3.12 有解释器但没装 PySide6，
    挑它就等于造一个点开就报 ImportError 的快捷方式。所以判据是
    「跑一次 import」，不是「目录名看起来新」。
    """
    import os
    import subprocess

    env = os.environ.get('GOV_PYTHONW')
    if env and Path(env).is_file():
        return Path(env)

    # 最可靠的一条：跑这个脚本的解释器自己就能 import PySide6，就绑它。
    # 理由不是偷懒——Windows 的商店版 Python 跑在 AppContainer 里，它 spawn
    # 出去的子进程看不到别人 user site 下的包。于是「用商店版 3.10 去探 uv 的
    # 3.11」会得出「3.11 没有 PySide6」的假结论（2026-12-08 实测），快捷方式
    # 于是绑到一个点开就报 ModuleNotFoundError 的解释器上。父进程自己行，就用父进程。
    here_pw = Path(sys.executable).with_name('pythonw.exe')
    if here_pw.is_file() and can_import(sys.executable):
        return here_pw

    cands = _candidates()

    fallback = None
    # 判据是「跑一次 import」，不是「目录名看起来新」。
    # 2026-12-08 修：原来只探 `PySide6 + QtWebEngineWidgets`。本机没有一个解释器
    # 两样都齐——3.11 有 PySide6 没 WebEngine，3.12 两样都没有——于是整个循环
    # 全失败，最后 fallback 落到「目录名最新」的 3.12 上，快捷方式点开就是
    # ModuleNotFoundError。面板只用 QtWidgets，WebEngine 是个加分项，不是门槛。
    better = 'import PySide6.QtWebEngineWidgets'
    good = []
    for pw in cands:
        if not pw.is_file():
            continue
        exe = python_for(pw)
        if can_import(exe):
            good.append((pw, exe))
        else:
            fallback = fallback or pw
    # 有两个都能跑时，优先那个还带 WebEngine 的（将来页面要用它不该突然崩）。
    for pw, exe in good:
        try:
            if subprocess.run([str(exe), '-c', better],
                              capture_output=True, timeout=90).returncode == 0:
                return pw
        except (OSError, subprocess.SubprocessError):
            continue
    if good:
        return good[0][0]
    # 一个都没有 PySide6：仍然返回一个存在的，让报错发生在明处而不是「双击没反应」。
    return fallback or Path(sys.executable)


def _candidates():
    """所有可能带 pythonw 的位置，目录名新的排前面。

    目录名新只用来排序，不用来判定——判定永远是「跑一次 import」。
    """
    import os

    roots = []
    for var in ('APPDATA', 'LOCALAPPDATA'):
        base = os.environ.get(var)
        if base:
            roots.append(Path(base) / 'uv' / 'python')
    local = os.environ.get('LOCALAPPDATA')
    if local:
        roots.append(Path(local) / 'Programs' / 'Python')
    cands = []
    for root in roots:
        if not root.is_dir():
            continue
        cands += sorted(root.glob('cpython-*/pythonw.exe'), reverse=True)
        cands += sorted(root.glob('Python3*/pythonw.exe'), reverse=True)
    here = Path(sys.executable).with_name('pythonw.exe')
    if here.is_file():
        cands.append(here)
    return cands


def python_for(pw: Path) -> Path:
    """pythonw 旁边没有 python.exe 时就把 pythonw 当解释器用（-c 也能跑）。"""
    exe = pw.with_name('python.exe')
    return exe if exe.is_file() else pw


_TARGET = None


def target() -> Path:
    """The interpreter the shortcut should bind to.

    Probed on first call, not at import: the probe really spawns interpreters and
    runs `import PySide6` in each, and tools/launch.py imports this module to
    reuse the same probe -- scanning the whole machine at import time would make
    every launch slow.
    """
    global _TARGET
    if _TARGET is None:
        _TARGET = find_pythonw()
    return _TARGET


LINK_NAME = 'code-governor.lnk'
DESC = 'code-governor - desktop panel'
ARGS = f'"{LAUNCH}"'


def desktop_dir() -> Path:
    """SHGetFolderPath 拿真正的桌面：可能被 OneDrive 重定向，%USERPROFILE%\\Desktop 未必是。"""
    import ctypes
    CSIDL_DESKTOPDIRECTORY = 0x0010
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, CSIDL_DESKTOPDIRECTORY, None, 0, buf)
    return Path(buf.value)


def build(dest: Path) -> Path:
    pylnk3.for_file(
        str(target()), str(dest),
        arguments=ARGS, description=DESC,
        icon_file=str(ICON), icon_index=0,
        work_dir=str(GOV), window_mode=pylnk3.WINDOW_NORMAL,
    )
    return dest


def verify(dest: Path) -> list[str]:
    """回读并逐字段比对。

    快捷方式坏了不会报错，只会「双击没反应」——那是最难查的一类故障，
    所以在写完之后必须自己读一遍，把能查的都查掉。
    """
    bad = []
    try:
        lnk = pylnk3.parse(str(dest))
    except Exception as e:                     # 结构错位会在这里炸出来
        return [f'解析失败：{type(e).__name__}: {e}']

    def want(label, got, expected, ci=False):
        g = (got or '').strip()
        e = (expected or '').strip()
        ok = g.lower() == e.lower() if ci else g == e
        if not ok:
            bad.append(f'{label}：期望 {e!r} 实际 {g!r}')

    want('目标', lnk.path, str(target()), ci=True)
    want('参数', lnk.arguments, ARGS)
    want('工作目录', lnk.work_dir, str(GOV))
    want('图标', lnk.icon, str(ICON))
    want('描述', lnk.description, DESC)
    if lnk.window_mode != pylnk3.WINDOW_NORMAL:
        bad.append(f'窗口模式：期望 normal 实际 {lnk.window_mode}')
    if not lnk.shell_item_id_list:
        bad.append('缺 IDList（shell 打不开的就是这种）')
    return bad


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    missing = [p for p in (target(), LAUNCH, ICON) if not p.exists()]
    if missing:
        for p in missing:
            print(f'缺件：{p}')
        return 1

    dest = desktop_dir() / LINK_NAME
    if '--dry-run' in argv:
        print(f'落点   {dest}')
        print(f'目标   {target()}')
        print(f'参数   {ARGS}')
        print(f'工作目录 {GOV}')
        print(f'图标   {ICON}')
        return 0

    build(dest)
    bad = verify(dest)
    if bad:
        print(f'已写 {dest}，但回读有问题：')
        for b in bad:
            print('  -', b)
        return 2
    lnk = pylnk3.parse(str(dest))
    print(f'已写 {dest}  {dest.stat().st_size} bytes  回读全部一致')
    print(f'  → {lnk.path} {lnk.arguments}')
    print(f'  → 工作目录 {lnk.work_dir}　图标 {Path(lnk.icon).name}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
