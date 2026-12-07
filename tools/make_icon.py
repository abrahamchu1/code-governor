#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""画治理器的图标，并打包成 Windows 用的 .ico。

为什么自己画：工程里没有任何品牌素材，快捷方式默认会显示一个白纸图标，
混在一堆桌面图标里认不出来。这里只依赖 PySide6（面板本来就要它），
不引入 Pillow 之类的新依赖。

图形取意「治理」——三根递进的柱子，底座齐平：规范、目标、对齐、保洁
四件事最终都要落到「有刻度、能对比、可追」。16px 下柱状仍然认得出来，
换成盾牌或汉字在 16px 会糊成一团。
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

GOV = Path(__file__).resolve().parent.parent
OUT = GOV / 'assets'
SIZES = (16, 24, 32, 48, 64, 128, 256)   # Windows 资源管理器实际会取的就是这几个

INK_TOP = (0x35, 0x47, 0x63)     # #354763
INK_BOTTOM = (0x18, 0x20, 0x2C)  # #18202C
WHITE = (0xFF, 0xFF, 0xFF)
AMBER = (0xE8, 0xA3, 0x3D)       # 最深那根立柱，唯一的暖色


def draw(size: int):
    """按目标像素尺寸直接画，不靠缩放——缩放出来的小图标边缘是糊的。"""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import (QColor, QImage, QLinearGradient, QPainter,
                               QPainterPath, QPen)

    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)

    # 底：全出血圆角方，角半径跟着尺寸走（Windows 11 的图标观感）
    r = size * 0.22
    g = QLinearGradient(QPointF(0, 0), QPointF(size * 0.7, size))
    g.setColorAt(0.0, QColor(*INK_TOP))
    g.setColorAt(1.0, QColor(*INK_BOTTOM))
    p.setBrush(g)
    p.drawRoundedRect(QRectF(0, 0, size, size), r, r)

    # 三根柱：底座齐平，高度递增，顶面半圆
    if size <= 20:          # 16/20px 太窄，比例单独放大，否则柱子只有 1px 宽
        widths, gaps, heights = 0.20, 0.10, (0.34, 0.52, 0.70)
        radius_factor = 0.35
    else:
        widths, gaps, heights = 0.155, 0.085, (0.30, 0.47, 0.64)
        radius_factor = 0.5

    bw = size * widths
    gap = size * gaps
    total = bw * 3 + gap * 2
    x0 = (size - total) / 2
    base = size * 0.775            # 柱底 y
    top_pad = size * 0.225         # 最高柱的顶留白

    for i, h in enumerate(heights):
        height = (base - top_pad) * (h / heights[-1])
        x = x0 + i * (bw + gap)
        y = base - height
        col = QColor(*(AMBER if i == 2 else WHITE))
        if i != 2:
            col.setAlpha(238)
        p.setBrush(col)
        rad = min(bw * radius_factor, height / 2)
        p.drawRoundedRect(QRectF(x, y, bw, height), rad, rad)

    p.end()
    return img


def _dib(img) -> bytes:
    """ICO 里的传统位图条目：BITMAPINFOHEADER + 自下而上的 BGRA + AND 掩码。

    小尺寸用 DIB 而不是 PNG，是为了兼容那些不认 PNG 压缩条目的老旧外壳
    （复制到 U 盘、装到别的机器上时不会突然变白纸）。
    """
    from PySide6.QtGui import QImage

    if img.format() != QImage.Format_ARGB32:
        img = img.convertToFormat(QImage.Format_ARGB32)
    w, h = img.width(), img.height()

    hdr = struct.pack('<IiiHHIIiiII', 40, w, h * 2, 1, 32, 0, w * h * 4, 0, 0, 0, 0)
    rows = []
    for y in range(h - 1, -1, -1):                       # bottom-up
        rows.append(bytes(img.constScanLine(y))[:w * 4])  # BGRA，与 ARGB32 内存序一致
    pixels = b''.join(rows)

    mask_row = ((w + 31) // 32) * 4                       # 32 位对齐
    mask = b'\x00' * (mask_row * h)                       # 全 0 = 每像素都不透明
    return hdr + pixels + mask


def _png(img) -> bytes:
    from PySide6.QtCore import QBuffer, QByteArray
    buf = QBuffer()
    buf.open(QBuffer.WriteOnly)
    img.save(buf, 'PNG')
    return bytes(QByteArray(buf.data()))


def write_ico(path: Path) -> Path:
    entries = []
    for size in SIZES:
        img = draw(size)
        payload = _png(img) if size >= 128 else _dib(img)
        entries.append((size, payload))
        img.save(str(OUT / f'gov-{size}.png'))   # 留一份 PNG，方便看效果/换壁纸时取用

    out = bytearray(struct.pack('<HHH', 0, 1, len(entries)))   # reserved, type=icon, count
    offset = 6 + 16 * len(entries)
    body = bytearray()
    for size, payload in entries:
        dim = 0 if size >= 256 else size                        # 256 记作 0
        out += struct.pack('<BBBBHHII', dim, dim, 0, 0, 1, 32, len(payload), offset)
        body += payload
        offset += len(payload)
    path.write_bytes(bytes(out) + bytes(body))
    return path


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    ico = write_ico(OUT / 'gov.ico')
    print(f'icon  {ico}  {ico.stat().st_size} bytes  sizes={SIZES}')
    for s in SIZES:
        print(f'  png {OUT / f"gov-{s}.png"}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
