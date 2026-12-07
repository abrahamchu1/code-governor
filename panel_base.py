"""治理器 · 面板 · 共用底座：配色、表格样式与控件工厂。

面板的七页和三个对话框都从这里取同一套控件构造方式。放在一处是因为
「表格长什么样」一旦分叉，七页就会各长各的——改一次配色要翻七个文件。
"""
from __future__ import annotations

import sys
from pathlib import Path

GOV = Path(__file__).resolve().parent
sys.path.insert(0, str(GOV))
from lib import common as C  # noqa: E402

from PySide6.QtCore import QProcessEnvironment, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont  # noqa: E402
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QHeaderView,  # noqa: E402
                               QLabel, QPushButton, QTableWidget, QTableWidgetItem,
                               QTextBrowser)

ORDER = list(C.OFFICER_ORDER)

COLOR = {'OK': '#3B6D11', 'WARN': '#BA7517', 'FAIL': '#A32D2D',
         'SKIP': '#8A887F', '—': '#8A887F',
         'ALIGNED': '#3B6D11', 'DRIFT': '#A32D2D', 'DRIFT_FIXED': '#BA7517',
         'SUPERSEDED': '#8A887F'}
BG = {'OK': '#EAF3DE', 'WARN': '#FAEEDA', 'FAIL': '#FCEBEB', 'SKIP': '#F1EFE8',
      '—': '#F1EFE8'}
# 卡片在「有事」时的底色也微染：只靠右上角一个 11px 的字，扫视根本抓不到。
CARD_BG = {'OK': '#FFFFFF', 'WARN': '#FFFDF6', 'FAIL': '#FFF9F9',
           'SKIP': '#FFFFFF', '—': '#FFFFFF'}

INK = '#2C2C2A'
MUTE = '#5F5E5A'
FAINT = '#8A887F'
LINE = '#E4E1D7'
CARD = '#FFFFFF'

TABLE_CSS = (
    'QTableWidget{background:#fff;border:1px solid #E4E1D7;border-radius:9px;outline:0;'
    'alternate-background-color:#F7F6F0;}'
    'QHeaderView::section{background:#F0EEE7;border:none;border-bottom:1px solid #E4E1D7;'
    'padding:7px 8px;color:#5F5E5A;font-size:12px;font-weight:600;}'
    'QTableWidget::item{padding:6px 6px;border-bottom:1px solid #F4F3EE;}'
    # 选中行得给个底：不给就走系统默认，深色主题下会画成白底＋黑框，
    # 看着像原地进了编辑模式（对齐目录点一行就长出一个「空输入框」）。
    'QTableWidget::item:selected{background:#E8EEE6;color:#2C2C2A;}')
BROWSER_CSS = ('QTextBrowser{background:#fff;border:1px solid #E4E1D7;border-radius:9px;'
               'padding:10px 12px;font-size:12.5px;color:#2C2C2A;}'
               # 必须显式给 color：系统是深色主题时调色板的默认文字色是浅色，
               # 落在白底上就是白字白底——HTML 里没写颜色那部分会整段消失。
               # 只设控件色，不加 `*` 规则：那会把 <span style="color:..."> 的告警色一起压掉。
               )


def _table(cols, widths, stretch=-1):
    t = QTableWidget(0, len(cols))
    t.setHorizontalHeaderLabels(cols)
    t.verticalHeader().setVisible(False)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setShowGrid(False)
    # 斑马纹：十几行的表靠它才不用拿手指头横着追。
    t.setAlternatingRowColors(True)
    for i, w in enumerate(widths):
        t.setColumnWidth(i, w)
    # 伸缩列必须在设完宽度之后再设：先设会被后面的 setColumnWidth 顶回去，
    # 而 stretch 索引一般等于 widths 的长度，写在循环里就永远轮不到它。
    if 0 <= stretch < len(cols):
        t.horizontalHeader().setSectionResizeMode(stretch, QHeaderView.Stretch)
    t.setStyleSheet(TABLE_CSS)
    return t


def _combo():
    """项目下拉。Qt 不继承主题色，深色字必须显式给，否则白底白字。"""
    c = QComboBox()
    c.setMinimumWidth(150)
    c.setStyleSheet('QComboBox{background:#fff;color:#2C2C2A;border:1px solid #D8D5CC;'
                    'border-radius:6px;padding:3px 8px;font-size:12px;}'
                    'QComboBox QAbstractItemView{background:#fff;color:#2C2C2A;'
                    'selection-background-color:#EFEDE5;selection-color:#2C2C2A;}')
    return c


def _browser():
    b = QTextBrowser()
    b.setOpenExternalLinks(True)
    b.setStyleSheet(BROWSER_CSS)
    return b


def _btn(text, tip=''):
    # 不在这里设 padding：控件级样式表一旦存在，就更容易和 APP_QSS 打架。
    # 统一由 APP_QSS 管按钮的外观，这里只保证高度和提示。
    b = QPushButton(text)
    b.setMinimumHeight(30)
    b.setCursor(Qt.PointingHandCursor)
    if tip:
        b.setToolTip(tip)
    return b


def _label(text, color='#5F5E5A', size=12, bold=False):
    lb = QLabel(text)
    lb.setWordWrap(True)
    fnt = QFont('Microsoft YaHei', size)
    fnt.setBold(bold)
    lb.setFont(fnt)
    lb.setStyleSheet(f'color:{color};font-size:{size}px;')
    return lb


def _plain(text, color=FAINT):
    """占位行用。QTableWidgetItem 不给颜色就取调色板默认色，深色主题下是浅色，
    白底上等于没写字。所以凡是不走 _reload_* 里那套显式配色路径的单元格都得经过这里。"""
    it = QTableWidgetItem(text)
    it.setForeground(QColor(color))
    return it


def child_env(proc):
    """给 QProcess 补两个环境变量，让它吐 UTF-8。

    这不是可选项：Windows 下子进程的 stdout 是管道（不是控制台）时，Python 按
    「本地代码页」编码——中文系统就是 cp936。面板一律按 utf-8 解，于是整屏中文
    变成替换符。命令行那边没这个病，是因为 lib/common._exec 自己补了这两条；
    QProcess 是面板自己起的，环境得自己补，否则同一个 gov.py 在两个地方
    说两种编码。
    """
    env = QProcessEnvironment.systemEnvironment()
    env.insert('PYTHONUTF8', '1')
    env.insert('PYTHONIOENCODING', 'utf-8')
    proc.setProcessEnvironment(env)


def _vline():
    """顶栏里的一条竖线。按钮分成三组，只靠间距分不开「这几个是一伙的」。"""
    ln = QFrame()
    ln.setFrameShape(QFrame.VLine)
    ln.setFixedWidth(1)
    ln.setMinimumHeight(20)
    ln.setStyleSheet('background:#DEDBD1;border:none;')
    return ln


def _card_css(level='SKIP'):
    """首页卡片：白底、细边、左侧一条 3px 状态色。

    六张卡片横着摆，右下角的状态字要定眼看；左边一条色带用余光就能
    分出「有事 / 有提醒 / 正常 / 没跑」，这是这张页面最该被一眼读到的东西。
    「有事」的卡片连底色也微染，否则红字落在纯白上还是不够扎。
    """
    return ('QFrame{background:%s;border:1px solid %s;'
            'border-left:3px solid %s;border-radius:9px;}'
            % (CARD_BG.get(level, '#FFFFFF'), LINE,
               COLOR.get(level, '#C9C6BE')))


def _pill_css(level='SKIP'):
    """状态小胶囊：浅底＋深字。同色系的 BG/COLOR 两张表配出来的对比度刚好，
    不用另调一套颜色——多一套就该有人问「这个绿和那个绿有什么区别」了。"""
    return ('border:0;background:%s;color:%s;border-radius:9px;'
            'padding:1px 8px;font-size:11px;font-weight:600;'
            % (BG.get(level, '#F1EFE8'), COLOR.get(level, '#6B6960')))
