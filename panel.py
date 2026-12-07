#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""治理器 · 桌面面板（开源版）。

只认三样东西：本仓库的 gov.py、criteria/redlines、工单池。
不 import 任何为某个具体工程写的模块——那些属于内部版，公开出去是别人的噪声。

八页，一块一块分开：一份结论摊在自己那一页上，不在首页挤成一张卡——
卡片只能说一句话，而「为什么扣分、扣在哪一行、差多少才达标」三样都得摊开。
    项目  —— 选目录（就是导入）、总分、六条线各一句、红线摘要
    S1…S6 —— 每条线一页：分数、结论、差多少、逐条证据、为什么与怎么改
    工单  —— 池子里有什么，一条单从哪来、卡在哪

面板自己不写任何文件：体检交给 gov.py check --json，读盘只走 lib。
所以「面板看到的」和「命令行看到的」永远是同一份东西。

    python gov.py panel
    python panel.py --path D:/some/repo    对任意目录起面板
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

GOV = Path(__file__).resolve().parent
sys.path.insert(0, str(GOV))
from lib import common as C, tickets as T  # noqa: E402
from lib.i18n import tr  # noqa: E402

from PySide6.QtCore import QProcess, Qt  # noqa: E402
from PySide6.QtGui import QFont, QKeySequence, QShortcut  # noqa: E402
from PySide6.QtWidgets import (QApplication, QFileDialog, QHBoxLayout, QLabel,  # noqa: E402
                               QMainWindow, QSplitter, QTabWidget, QVBoxLayout, QWidget)

from panel_base import (_browser, _btn, _label, _pill_css, _plain,  # noqa: E402
                        _table, _vline, COLOR, FAINT, MUTE, child_env)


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
            'OK': tr('健康', 'healthy'), 'WARN': tr('还行，有该动的',
                                                    'fine, some work due'),
            'FAIL': tr('该有人管了', 'needs attention')}[band_of(score)]


# 六条线一页一条。s4 不打分（它是动作不是状态），但照样独占一页：
# 「下一处先动哪里」是这份体检里最常被问的一句，藏进别的页就没人找得到。
LINE_PAGES = (
    ('s1', tr('规范', 'Standard'), tr('重复、啰嗦、乱命名，三样都算',
                                      'clones, verbosity, meaningless names')),
    ('s2', tr('膨胀', 'Bloat'), tr('文件多肥、产物占多少、每天长多少行',
                                   'file size, artifacts, daily growth')),
    ('s3', tr('漂移', 'Drift'), tr('文档和代码还对不对得上，谁没人管',
                                   'docs vs code, orphan files')),
    ('s4', tr('调优', 'Tuning'), tr('离目标还差什么、先动哪一处',
                                    'what is missing, what to touch first')),
    ('s5', tr('缺陷', 'Defects'), tr('吞掉的异常、留着的 TODO、积压的单',
                                     'swallowed errors, TODO debt, backlog')),
    ('s6', tr('红线', 'Red lines'), tr('哪些文件锁着、有没有人绕过去',
                                       'pinned files and whether anyone went around')),
)

LINE_ASK = {sid: ask for sid, _name, ask in LINE_PAGES}
LINE_NAMES = {sid: name for sid, name, _ask in LINE_PAGES}
LINE_INDEX = {sid: i + 1 for i, (sid, _n, _a) in enumerate(LINE_PAGES)}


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


APP_QSS = """
/* Every color here is required, not redundant: on a dark system theme Qt's
   palette text color is near-white, so any widget whose background we repaint
   light without setting its text color ends up white-on-white. */
QWidget{font-family:"Microsoft YaHei";font-size:13px;color:#2C2C2A;}
QMainWindow,QDialog{background:#F5F4EF;}
QLabel{background:transparent;color:#2C2C2A;}

QTabWidget::pane{border:1px solid #E4E1D7;background:#F5F4EF;top:-1px;}
QTabBar{background:transparent;}
QTabBar::tab{background:#EDEBE3;color:#6B6960;border:1px solid #E0DDD3;
             border-bottom:none;padding:7px 16px;margin-right:3px;
             border-top:2px solid transparent;
             border-top-left-radius:7px;border-top-right-radius:7px;}
QTabBar::tab:selected{background:#F5F4EF;color:#2C2C2A;
             border-top:2px solid #2C2C2A;border-bottom-color:#F5F4EF;}
QTabBar::tab:hover:!selected{background:#F2F0E9;color:#2C2C2A;}

QPushButton{background:#fff;color:#2C2C2A;border:1px solid #D9D6CB;
            border-radius:7px;padding:5px 13px;}
QPushButton:hover{background:#FBFAF6;border-color:#BDB9AE;}
QPushButton:pressed{background:#EFEDE5;}
QPushButton:disabled{background:#F4F2EC;color:#B7B4AA;border-color:#E4E1D7;}
QPushButton#primary{background:#2C2C2A;color:#FBFAF7;border:1px solid #2C2C2A;font-weight:600;}
QPushButton#primary:hover{background:#3D3D38;border-color:#3D3D38;}
QPushButton#primary:disabled{background:#C9C6BE;border-color:#C9C6BE;color:#F7F6F2;}

QLineEdit,QComboBox,QPlainTextEdit,QTextEdit{background:#fff;color:#2C2C2A;
            border:1px solid #D9D6CB;border-radius:7px;padding:4px 8px;}
QComboBox::drop-down{width:18px;border:none;}
QComboBox QAbstractItemView{background:#fff;color:#2C2C2A;border:1px solid #D9D6CB;
            selection-background-color:#EFEEE7;selection-color:#2C2C2A;}

QHeaderView::section{background:#F0EEE7;color:#5F5E5A;border:none;
            border-bottom:1px solid #E4E1D7;padding:7px 8px;
            font-size:12px;font-weight:600;}
QTableWidget{background:#fff;color:#2C2C2A;gridline-color:#F1F0EA;
            alternate-background-color:#F7F6F0;}
QTableWidget::item{selection-background-color:#E8EEE6;selection-color:#2C2C2A;}

QToolTip{background:#fff;color:#2C2C2A;border:1px solid #D9D6CB;padding:5px;}
QSplitter::handle{background:#EDEBE3;}
QSplitter::handle:hover{background:#D3D1C7;}
QScrollBar:vertical{background:#F4F2EC;width:10px;margin:0;}
QScrollBar::handle:vertical{background:#D3D1C7;border-radius:5px;min-height:24px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}
QScrollBar:horizontal{background:#F4F2EC;height:10px;margin:0;}
QScrollBar::handle:horizontal{background:#D3D1C7;border-radius:5px;min-width:24px;}
QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal{width:0;}
"""


def apply_theme(app):
    app.setStyleSheet(APP_QSS)
    # 不装 Qt 自带的中文翻译包，中文界面里会蹦出 Cancel 和 OK。
    try:
        from PySide6.QtCore import QLibraryInfo, QTranslator
        tz = QTranslator(app)
        base = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
        if tz.load('qtbase_zh_CN', base):
            app.installTranslator(tz)
            app._gov_translator = tz      # 保住引用，否则被回收翻译就失效
    except Exception:                   # 有意忽略：没有翻译照样能用，只是按钮英文
        pass


class Panel(QMainWindow):
    """主窗口。一页一个方法，控件引用都挂在 self 上。"""

    def __init__(self, root=None):
        super().__init__()
        self.root = str(Path(root or _read_last_root() or GOV).resolve())
        self.proc = None
        self._buf = b''
        self._err = b''
        self.report = None
        # 每条线的证据原始条目：表格里放的是文本，点一行要回到 why/fix。
        self._ev = {}
        self.lp = {}
        self.setWindowTitle(tr('治理器', 'code-governor'))
        self.resize(1240, 820)

        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(14, 12, 14, 10)
        outer.setSpacing(8)
        outer.addLayout(self._top_bar())
        outer.addWidget(self._body(), 1)

        self.btn_check.clicked.connect(self.run_check)
        self.btn_html.clicked.connect(self.run_html)
        QShortcut(QKeySequence('F5'), self, activated=self.run_check)
        self.log.setHtml(f'<p style="color:{FAINT}">'
                         + tr('子进程的输出落在这里。面板不写任何文件。',
                              'subprocess output lands here. The panel writes no files.')
                         + '</p>')
        self._show_root()
        self.refresh()

    # -------------------------------------------------------------- 骨架
    def _top_bar(self):
        """顶栏：左边身份，右边动作。动作只有两个，其中一个实心。"""
        top = QHBoxLayout()
        top.setSpacing(6)
        title = QLabel(tr('治理器', 'code-governor'))
        f = QFont('Microsoft YaHei', 16)
        f.setBold(True)
        title.setFont(f)
        top.addWidget(title)
        self.state = QLabel('')
        self.state.setStyleSheet(f'font-size:12px;color:{MUTE};')
        top.addWidget(self.state)
        top.addStretch(1)
        top.addWidget(_label(tr('仓库', 'repo'), FAINT, 12))
        self.path_lb = QLabel('')
        self.path_lb.setStyleSheet(f'font-size:12px;color:{MUTE};')
        top.addWidget(self.path_lb)
        top.addWidget(_vline())
        self.btn_check = _btn(tr('跑体检', 'run check'),
                              tr('gov.py check --json：六条线全扫一遍，几秒',
                                 'gov.py check --json: all six lines, a few seconds'))
        self.btn_check.setObjectName('primary')
        self.btn_html = _btn(tr('导出报告', 'export report'),
                             tr('gov.py check --html：另存一份能独立打开的 HTML',
                                'gov.py check --html: a standalone HTML report'))
        top.addWidget(self.btn_check)
        top.addWidget(self.btn_html)
        return top

    def _body(self):
        split = QSplitter(Qt.Vertical)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._page_project(), tr('项目', 'project'))
        for sid, name, _ask in LINE_PAGES:
            self.tabs.addTab(self._page_line(sid, name), name)
        self.tabs.addTab(self._page_tickets(), tr('工单', 'tickets'))
        split.addWidget(self.tabs)

        # 底部输出：子进程说了什么，原样落在这里
        logwrap = QWidget()
        lv = QVBoxLayout(logwrap)
        lv.setContentsMargins(0, 4, 0, 0)
        lv.setSpacing(4)
        lv.addWidget(_label(tr('运行输出', 'output'), FAINT, 11.5, bold=True))
        self.log = _browser()
        self.log.setStyleSheet(
            'QTextBrowser{background:#FCFCF9;border:1px solid #E4E1D7;border-radius:9px;'
            'padding:9px 11px;font-family:"Cascadia Mono","Consolas",monospace;'
            'font-size:12px;color:#2C2C2A;}')
        lv.addWidget(self.log, 1)
        split.addWidget(logwrap)
        split.setSizes([620, 130])
        return split

    # -------------------------------------------------------------- 项目页
    def _page_project(self):
        """入口页：选目录就是导入，跑一次就是初次体检。"""
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(10)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        bar.addWidget(_label(tr('要体检哪个目录', 'which folder to check'), MUTE, 12))
        self.root_lb = QLabel('')
        self.root_lb.setStyleSheet(f'font-size:12px;color:{MUTE};')
        self.root_lb.setWordWrap(False)
        self.root_lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
        bar.addWidget(self.root_lb, 1)
        self.btn_pick = _btn(tr('选择目录…', 'choose folder…'),
                             tr('选一个目录就是把它导进来：选完立刻跑一次初次体检',
                                'picking a folder is importing it: a first check runs right away'))
        self.btn_first = _btn(tr('初次体检', 'first check'),
                              tr('对上面这个目录跑六条症状线。只读。',
                                 'run all six lines on that folder. Read-only.'))
        self.btn_first.setObjectName('primary')
        bar.addWidget(self.btn_pick)
        bar.addWidget(self.btn_first)
        lay.addLayout(bar)

        head = QHBoxLayout()
        head.setSpacing(12)
        self.big = QLabel('—')
        bf = QFont('Microsoft YaHei', 38)
        bf.setBold(True)
        self.big.setFont(bf)
        head.addWidget(self.big)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.grade = QLabel(tr('还没跑过体检', 'no check yet'))
        self.grade.setStyleSheet('font-size:14px;color:#2C2C2A;font-weight:600;')
        self.age = QLabel(tr('点右上角「跑体检」，或这一页的「初次体检」',
                             'press “run check” at the top right, or “first check” here'))
        self.age.setStyleSheet(f'font-size:11.5px;color:{FAINT};')
        col.addWidget(self.grade)
        col.addWidget(self.age)
        head.addLayout(col)
        head.addStretch(1)
        self.red_sum = _label('', MUTE, 12.5)
        self.red_sum.setWordWrap(False)       # 摘要换行就没人读了
        head.addWidget(self.red_sum)
        lay.addLayout(head)

        # 六条线一行一条站这里，点名字进那一页；这一页不再重复它们的正文。
        self.line_nav = QLabel('')
        self.line_nav.setTextFormat(Qt.RichText)
        self.line_nav.linkActivated.connect(self.goto_page)
        self.line_nav.setStyleSheet(f'font-size:13px;color:{MUTE};')
        lay.addWidget(self.line_nav)

        self.proj_note = QLabel('')
        self.proj_note.setWordWrap(True)
        self.proj_note.setStyleSheet(f'font-size:12px;color:{MUTE};')
        lay.addWidget(self.proj_note)

        # 六条线一张总表：这一页给「哪条线有事」，每页给「具体在哪一行」。
        # 双击一行进那条线的页——比在标签条上数第几页快。
        lay.addWidget(_label(tr('六条线（双击一行进那一页）', 'the six lines (double-click a row)'),
                             FAINT, 11.5, bold=True))
        self.ltable = _table([tr('线', 'line'), tr('分', 'score'),
                              tr('一句话', 'in one line'), tr('证据', 'evidence')],
                             [96, 56, 620, 70], stretch=2)
        self.ltable.doubleClicked.connect(self._goto_row)
        lay.addWidget(self.ltable, 1)

        lay.addWidget(_label(tr(
            '体检只读不写：它扫一遍、打个分，不改你任何一个字节。\n'
            '一条线一页：分数、结论、差多少、逐条证据，还有「为什么算问题／怎么改」。',
            'A check only reads: it scans, scores, and changes nothing.\n'
            'One line per page: the score, the verdict, the gap, the evidence, '
            'and why it counts plus how to fix it.'), FAINT, 12))
        self.btn_pick.clicked.connect(self.pick_root)
        self.btn_first.clicked.connect(self.run_check)
        return page

    # ------------------------------------------------------------ 一条线一页
    def _page_line(self, sid, name):
        """一条症状线一页：分数头 + 结论 + 证据（左） + 差距（右）。"""
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(12)
        score = QLabel('—')
        sf = QFont('Microsoft YaHei', 30)
        sf.setBold(True)
        score.setFont(sf)
        score.setStyleSheet('color:#8A887F;')
        head.addWidget(score)
        col = QVBoxLayout()
        col.setSpacing(1)
        title = QLabel(f'{sid.upper()} {name}')
        tf = QFont('Microsoft YaHei', 14)
        tf.setBold(True)
        title.setFont(tf)
        ask = _label(LINE_ASK[sid], FAINT, 11.5)
        ask.setWordWrap(False)        # 一句副标题折成两行就不像副标题了
        col.addWidget(title)
        col.addWidget(ask)
        head.addLayout(col)
        head.addStretch(1)
        lay.addLayout(head)

        summary = QLabel(tr('这一轮还没跑。点右上角「跑体检」。',
                            'not run yet. Press “run check” at the top right.'))
        summary.setWordWrap(True)
        summary.setStyleSheet('font-size:12.5px;color:#2C2C2A;')
        lay.addWidget(summary)

        hs = QSplitter(Qt.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(6)
        ll.addWidget(_label(
            tr('建议：一条一行，点一行看依据与怎么验', 'suggestions: click one for why and how to verify')
            if sid == 's4' else
            tr('证据：一条一行，点一行看为什么与怎么改',
               'evidence: one per row, click one for why and how'),
            FAINT, 11.5, bold=True))
        etable = _table([tr('证据', 'evidence'), tr('位置', 'where')], [430, 220],
                        stretch=0)
        ll.addWidget(etable, 2)
        detail = _browser()
        detail.setHtml(f'<p style="color:{FAINT}">'
                       + tr('点上面一行看详细。', 'Pick a row above.') + '</p>')
        ll.addWidget(detail, 1)
        hs.addWidget(left)

        gw = QWidget()
        gl = QVBoxLayout(gw)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.setSpacing(6)
        gl.addWidget(_label(tr('离达标还差多少', 'distance to target'), FAINT, 11.5, bold=True))
        gtable = _table([tr('指标', 'metric'), tr('现在', 'now'),
                         tr('目标', 'target'), tr('状态', 'state')],
                        [150, 78, 78, 60], stretch=0)
        gl.addWidget(gtable, 1)
        hs.addWidget(gw)
        hs.setSizes([700, 400])
        lay.addWidget(hs, 1)

        etable.itemSelectionChanged.connect(lambda s=sid: self._show_evidence(s))
        self.lp[sid] = {'score': score, 'summary': summary, 'ev': etable,
                        'detail': detail, 'gap': gtable, 'title': title}
        return page

    # ------------------------------------------------------------ 工单页
    def _page_tickets(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(6)

        bar = QHBoxLayout()
        self.tk_note = _label('', MUTE, 12.5)
        bar.addWidget(self.tk_note)
        bar.addStretch(1)
        self.btn_file = _btn(tr('把发现落成工单', 'file findings as tickets'),
                             tr('gov.py check <目录> --to-ticket：池里已有的同类不再建',
                                'gov.py check <dir> --to-ticket; duplicates stay out'))
        bar.addWidget(self.btn_file)
        lay.addLayout(bar)

        vs = QSplitter(Qt.Vertical)
        self.ttable = _table([tr('编号', 'id'), tr('类', 'kind'), tr('标题', 'title'),
                              tr('状态', 'state'), tr('严重度', 'severity'),
                              tr('开了多久', 'age')],
                             [76, 46, 420, 76, 66, 82], stretch=2)
        vs.addWidget(self.ttable)
        self.tdetail = _browser()
        vs.addWidget(self.tdetail)
        vs.setSizes([380, 220])
        lay.addWidget(vs, 1)
        self.ttable.itemSelectionChanged.connect(self._show_ticket)
        self.btn_file.clicked.connect(self.file_findings)
        return page

    # ------------------------------------------------------------- 取数
    def refresh(self):
        """重读工单池与红线。体检结果不跟着刷——那个要跑子进程。"""
        self._load_redlines()
        self._load_tickets()

    def _show_root(self):
        self.path_lb.setText(Path(self.root).name or self.root)
        self.path_lb.setToolTip(self.root)
        self.root_lb.setText(self.root)

    def _load_redlines(self):
        base = C.load_json(C.BASELINE_DIR / 'redline.json', {}) or {}
        groups = (C.load_json(C.REDLINES_PATH, {}) or {}).get('groups') or {}
        items = sum(len(g.get('deny') or []) for g in groups.values())
        files = len(base.get('files') or {})
        sealed = (base.get('sealed_at') or '')[:16].replace('T', ' ')
        if groups:
            # 一行装得下才算摘要：换行的右对齐小字没人读。文件数只在有指纹时提。
            bits = [tr('%d 组', '%d groups') % len(groups),
                    tr('%d 项', '%d entries') % items]
            if files:
                bits.append(tr('%d 文件有指纹', '%d pinned') % files)
            bits.append(sealed or tr('未封基线', 'not sealed'))
            self.red_sum.setText(tr('红线：', 'red lines: ') + ' · '.join(bits))
        else:
            self.red_sum.setText(tr('红线清单是空的：gov.py redline add 先加几条',
                                    'the red-line list is empty: gov.py redline add'))

    def _load_tickets(self):
        d = T.load()
        rows = d.get('tickets') or []
        cnt = {'fixing': 0, 'verifying': 0, 'notaken': 0, 'closed': 0, 'wontfix': 0}
        for t in rows:
            s = t.get('state') or 'fixing'
            cnt[s] = cnt.get(s, 0) + 1
        summary = tr('工单池：待修 %d　待验 %d　没接管 %d　已结 %d',
                     'tickets: open %d　verifying %d　unclaimed %d　closed %d') % (
            cnt['fixing'], cnt['verifying'], cnt['notaken'],
            cnt['closed'] + cnt['wontfix'])
        self.tk_note.setText(summary)
        self.ttable.setRowCount(len(rows))
        for i, t in enumerate(rows):
            cells = [(t.get('id') or '', '#2C2C2A'),
                     (kind_label(t.get('kind') or ''), MUTE),
                     (t.get('title') or '', '#2C2C2A'),
                     (state_label(t.get('state') or ''), MUTE),
                     (t.get('severity') or '', MUTE),
                     ((t.get('opened_at') or '')[:10], FAINT)]
            for j, (text, col) in enumerate(cells):
                it = _plain(text, col)
                if j == 0:
                    it.setData(Qt.UserRole, t.get('id'))
                self.ttable.setItem(i, j, it)
            self.ttable.setRowHeight(i, 30)
        if not rows:
            self.ttable.setRowCount(1)
            it = _plain(tr('池子是空的：体检发现的问题可以「把发现落成工单」',
                           'empty: use “file findings as tickets”'))
            it.setTextAlignment(Qt.AlignCenter)
            self.ttable.setItem(0, 2, it)
            self.ttable.setRowHeight(0, 42)

    def _fill_project(self, rep):
        score = rep.get('score')
        lv = band_of(score)
        self.big.setText('—' if score is None else str(score))
        self.big.setStyleSheet(f'color:{COLOR.get(lv, FAINT)};')
        at = (rep.get('at') or '')[:16].replace('T', ' ')
        prev = rep.get('prev') or {}
        trend = ''
        if prev.get('score') is not None and score is not None:
            d = score - prev['score']
            if d:
                trend = tr('（上次 %d，%+d）', ' (was %d, %+d)') % (prev['score'], d)
        self.grade.setText(f'{grade_zh(score)}　·　'
                           + tr('%d 条线', '%d lines') % len(rep.get('lines') or []))
        self.age.setText(f'{at}{trend}')
        self.state.setText(f'{grade_zh(score)}　{score if score is not None else "—"}'
                           f'　·　{at}')
        self.proj_note.setText(self._changes_text(rep.get('changes') or []))

    def _changes_text(self, changes):
        """和上次比变了什么。没变就明说「没变」，不留一片空白让人猜是不是没跑。"""
        if not changes:
            return tr('与上一次相比没有变化。', 'nothing changed since the last check.')
        bits = []
        for c in changes[:6]:
            col = COLOR.get('OK' if c.get('good') else 'FAIL', MUTE)
            bits.append(f'<span style="color:{col}">{c.get("label")} '
                        f'{c.get("was")} → {c.get("now")}</span>')
        more = ('　…' if len(changes) > 6 else '')
        return tr('与上次相比：', 'vs last time: ') + '　'.join(bits) + more

    def _fill_lines(self, rep):
        seen = {}
        for ln in rep.get('lines') or []:
            sid = ln.get('id')
            seen[sid] = ln
            self._fill_line(ln)
        for sid, name, _ask in LINE_PAGES:
            if sid in seen or sid == 's4':
                continue
            self._fill_line({'id': sid, 'name': name, 'score': None,
                             'summary': tr('这一轮没有这条线的数据（缺目标，或这项对它不适用）。',
                                           'no data for this line this round '
                                           '(no goals set, or not applicable here).'),
                             'evidence': [], 'gaps': []})
        self._fill_nav(seen)
        self._fill_line_table(seen, rep.get('tune') or {})

    def _fill_line_table(self, seen, tune):
        """项目页的总表：六行，一行一条线。s4 没有分数，用建议条数代替。"""
        self.ltable.setRowCount(len(LINE_PAGES))
        self._line_rows = []
        for i, (sid, name, _ask) in enumerate(LINE_PAGES):
            ln = seen.get(sid) or {}
            num = ln.get('score')
            if sid == 's4':
                num = len(tune.get('suggestions') or [])
                lv = 'WARN' if num else 'OK'
            else:
                lv = band_of(num)
            text = ln.get('summary') or tr('这一轮没有它的数据。', 'no data this round.')
            if sid == 's4':
                text = (tr('%d 条建议：先动哪一处，这一页写着。',
                           '%d suggestions: what to touch first, on its own page.') % num)
            cells = [(f'{sid.upper()} {name}' if sid != 's4' else name, '#2C2C2A'),
                     ('—' if num is None else str(num), COLOR.get(lv, FAINT)),
                     (text, MUTE),
                     (tr('%d 条', '%d') % len(ln.get('evidence') or []), FAINT)]
            for j, (val, col) in enumerate(cells):
                it = _plain(val, col)
                it.setData(Qt.UserRole, sid)
                self.ltable.setItem(i, j, it)
            self.ltable.setRowHeight(i, 30)
            self._line_rows.append(sid)

    def _goto_row(self, index):
        row = index.row()
        rows = getattr(self, '_line_rows', [])
        if 0 <= row < len(rows):
            self.goto_page(rows[row])

    def _fill_line(self, ln):
        w = self.lp.get(ln.get('id'))
        if not w:
            return
        sc = ln.get('score')
        lv = band_of(sc)
        w['score'].setText('—' if sc is None else str(sc))
        w['score'].setStyleSheet(f'color:{COLOR.get(lv, FAINT)};')
        w['summary'].setText(ln.get('summary') or ln.get('ask') or '')
        self._fill_gaps(w['gap'], ln)
        self._fill_evidence(w['ev'], ln)

    def _fill_gaps(self, table, ln):
        gaps = ln.get('gaps') or []
        table.setRowCount(len(gaps))
        for i, g in enumerate(gaps):
            reached = g.get('reached')
            for j, (text, col) in enumerate([
                    (g.get('label') or g.get('metric') or '', '#2C2C2A'),
                    (_fmt_gap(g.get('now')), MUTE),
                    (_fmt_gap(g.get('target')), MUTE),
                    (tr('达标', 'reached') if reached else tr('还差', 'short'),
                     COLOR.get('OK' if reached else 'WARN', MUTE))]):
                table.setItem(i, j, _plain(text, col))
            table.setRowHeight(i, 28)
        if not gaps:
            table.setRowCount(1)
            it = _plain(tr('这条线没有可比的指标。', 'no metric to compare here.'))
            it.setTextAlignment(Qt.AlignCenter)
            table.setItem(0, 0, it)
            table.setRowHeight(0, 40)

    def _fill_evidence(self, table, ln):
        rows = self._ev_all(ln.get('evidence') or [])
        self._ev[ln.get('id')] = rows
        table.setRowCount(len(rows))
        for i, ev in enumerate(rows):
            where = ev.get('path') or ''
            if ev.get('line'):
                where = f'{where}:{ev["line"]}'
            for j, (text, col) in enumerate([(ev.get('text') or '', '#2C2C2A'),
                                             (where, FAINT)]):
                it = _plain(text, col)
                it.setData(Qt.UserRole, i)
                table.setItem(i, j, it)
            table.setRowHeight(i, 28)
        if not rows:
            table.setRowCount(1)
            it = _plain(tr('这条线这一轮没有证据条目。',
                           'no evidence for this line this round.'))
            it.setTextAlignment(Qt.AlignCenter)
            table.setItem(0, 0, it)
            table.setRowHeight(0, 40)

    @staticmethod
    def _ev_all(items):
        return [e for e in items if isinstance(e, dict)]

    def _fill_nav(self, seen):
        """六条线一行一条：名字 + 分数，点了进那一页。没跑过的也列出来。"""
        segs = []
        for sid, name, _ask in LINE_PAGES:
            ln = seen.get(sid) or {}
            sc = ln.get('score')
            lv = band_of(sc)
            text = '—' if sc is None else str(sc)
            if sid == 's4':
                text = tr('建议 %d 条', '%d tips') % len(
                    (self.report or {}).get('tune', {}).get('suggestions') or [])
            segs.append(f'<a href="{sid}" style="color:{COLOR.get(lv, FAINT)};'
                        f'text-decoration:none">{name} {text}</a>')
        self.line_nav.setText('<span style="color:#C4C0B4">　·　</span>'.join(segs))

    def _fill_tune(self, tune):
        """s4 那一页：建议一条一行。动作、成本、做完怎么验。"""
        w = self.lp.get('s4')
        if not w:
            return
        sug = tune.get('suggestions') or []
        w['score'].setText(str(len(sug)))
        w['score'].setStyleSheet(f'color:{COLOR.get("WARN" if sug else "OK", FAINT)};')
        if tune.get('error'):
            w['summary'].setText(tr('调优建议这一轮没算出来：', 'tuning did not run: ')
                                 + str(tune['error']))
        elif sug:
            w['summary'].setText(tr(
                '这一轮有 %d 条建议。它不打分——建议是动作，不是状态；'
                '每一条都写了「做完怎么验」。',
                '%d suggestions this round. They carry no score: advice is an action, '
                'not a state. Each one says how to verify it worked.') % len(sug))
        else:
            w['summary'].setText(tr(
                '这一轮没有建议：六条线都没到该动的地方。',
                'no suggestions: none of the six lines needs work right now.'))
        table = w['ev']
        table.setRowCount(len(sug))
        for i, s in enumerate(sug):
            for j, (text, col) in enumerate([
                    (s.get('action') or '', '#2C2C2A'),
                    ('%s · %s' % (s.get('cost') or '—', (s.get('line') or '').upper()), FAINT)]):
                it = _plain(text, col)
                it.setData(Qt.UserRole, i)
                table.setItem(i, j, it)
            table.setRowHeight(i, 30)
        if not sug:
            table.setRowCount(1)
            it = _plain(tr('没有建议。', 'nothing to suggest.'))
            it.setTextAlignment(Qt.AlignCenter)
            table.setItem(0, 0, it)
            table.setRowHeight(0, 40)
        self._ev['s4'] = sug
        gaps = [g for g in (tune.get('gaps') or []) if not g.get('reached')]
        self._fill_gaps(w['gap'], {'gaps': gaps[:20]})

    # ------------------------------------------------------------- 交互
    def goto_page(self, key):
        """链接上的 key 就是线号（s1…s6）；「项目」页是 0。"""
        if key == 'project':
            self.tabs.setCurrentIndex(0)
            return
        if key in LINE_INDEX:
            self.tabs.setCurrentIndex(LINE_INDEX[key])

    def _show_evidence(self, sid):
        w = self.lp.get(sid)
        if not w:
            return
        row = w['ev'].currentRow()
        rows = self._ev.get(sid) or []
        if row < 0 or row >= len(rows):
            return
        item = rows[row]
        if sid == 's4':
            bits = [f'<h3 style="margin:0 0 4px 0">{item.get("action") or ""}</h3>',
                    f'<p style="color:{MUTE};margin:0 0 6px 0">{item.get("why") or ""}</p>']
            if item.get('accept'):
                bits.append(f'<p style="margin:3px 0">'
                            + tr('做完怎么验', 'how to verify') + '：'
                            + str(item['accept']) + '</p>')
            evs = item.get('evidence') or []
        else:
            bits = [f'<p style="color:{MUTE};margin:0 0 6px 0">'
                    f'{item.get("text") or ""}</p>']
            if item.get('path'):
                pos = f':{item["line"]}' if item.get('line') else ''
                bits.append(f'<p style="color:{FAINT};font-size:12px;margin:0 0 6px 0">'
                            f'{item["path"]}{pos}</p>')
            for key, name in (('why', tr('为什么算问题', 'why')), ('fix', tr('怎么改', 'fix')),
                              ('hint', tr('提示', 'hint'))):
                if item.get(key):
                    bits.append(f'<p style="margin:3px 0">{name}：{item[key]}</p>')
            evs = []
        for e in evs[:6]:
            bits.append(f'<p style="color:{MUTE};font-size:12px;margin:2px 0">· '
                        f'{e.get("text") or ""}　<span style="color:{FAINT}">'
                        f'{e.get("path") or ""}</span></p>')
        w['detail'].setHtml(''.join(bits))

    def _show_ticket(self):
        row = self.ttable.currentRow()
        it = self.ttable.item(row, 0) if row >= 0 else None
        tid = it.data(Qt.UserRole) if it else None
        if not tid:
            self.tdetail.setHtml(f'<p style="color:{FAINT}">'
                                 + tr('点一行看这张单的来龙去脉。', 'Pick a row.')
                                 + '</p>')
            return
        t = T.get(T.load(), tid) or {}
        o = T.origin_of(t)
        bits = [f'<h3 style="margin:0 0 4px 0">{t.get("id", "")}　{t.get("title", "")}'
                f'<span style="background:#FAEEDA;color:{COLOR.get("WARN")};'
                f'font-size:12px;font-weight:600;padding:2px 10px;margin-left:10px">'
                f'{state_label(t.get("state") or "")}</span></h3>',
                f'<p style="color:{MUTE};margin:0 0 6px 0">'
                f'{tr("来源", "source")}：{o.get("label") or "—"}　·　'
                f'{tr("开启", "opened")} {(t.get("opened_at") or "")[:16].replace("T", " ")}</p>']
        if t.get('detail'):
            for line in str(t['detail']).splitlines()[:12]:
                bits.append(f'<p style="margin:0 0 3px 0">{line}</p>')
        for r in (t.get('refs') or [])[:6]:
            bits.append(f'<p style="color:{FAINT};font-size:12px;margin:0">{r}</p>')
        self.tdetail.setHtml(''.join(bits))

    def pick_root(self):
        """选目录 = 导入。选完立刻体检，不用再点第二次。"""
        d = QFileDialog.getExistingDirectory(self, tr('选择要体检的目录', 'pick a folder'),
                                             self.root)
        if not d:
            return
        self.set_root(d)
        self.run_check()

    def set_root(self, root):
        self.root = str(Path(root).resolve())
        _write_last_root(self.root)
        self._show_root()
        self.log.append(f'<p style="color:{MUTE}">$ cd {self.root}</p>')

    # ------------------------------------------------------------- 子进程
    def _start(self, argv, tip):
        if self.proc:
            return False
        self.btn_check.setEnabled(False)
        self.btn_first.setEnabled(False)
        self.log.append(f'<p style="color:{MUTE}">$ {tip}</p>')
        self._buf = b''
        self._err = b''
        self.proc = QProcess(self)
        self.proc.setWorkingDirectory(str(GOV))
        child_env(self.proc)          # 不给这两条，中文按 cp936 吐回来就是乱码
        self.proc.setProcessChannelMode(QProcess.SeparateChannels)
        self.proc.readyReadStandardOutput.connect(self._read_out)
        self.proc.readyReadStandardError.connect(self._read_err)
        self.proc.finished.connect(self._done)
        self.proc.start(sys.executable, argv)
        return True

    def _read_out(self):
        self._buf += bytes(self.proc.readAllStandardOutput())

    def _read_err(self):
        self._err += bytes(self.proc.readAllStandardError())

    def _done(self, code, _status):
        self.btn_check.setEnabled(True)
        self.btn_first.setEnabled(True)
        err = C.decode_out(self._err).strip()
        if err:
            self.log.append('<pre style="color:#A32D2D;white-space:pre-wrap">%s</pre>'
                            % err.replace('<', '&lt;'))
        self._on_result(self._buf)
        self.proc = None
        self.refresh()

    def run_check(self):
        self._start(['gov.py', 'check', self.root, '--json'],
                    f'gov.py check {self.root} --json')

    def run_html(self):
        self._start(['gov.py', 'check', self.root, '--html'],
                    f'gov.py check {self.root} --html')

    def file_findings(self):
        self._start(['gov.py', 'check', self.root, '--to-ticket'],
                    f'gov.py check {self.root} --to-ticket')

    def _on_result(self, buf):
        text = C.decode_out(buf).strip()
        if not text:
            return
        try:
            rep = json.loads(text)
        except json.JSONDecodeError:
            # --html 那趟不吐 json，输出本身已经是给人看的报告，不再解析。
            self.log.append('<pre style="white-space:pre-wrap">%s</pre>'
                            % text[:4000].replace('<', '&lt;'))
            return
        self.report = rep
        self._fill_project(rep)
        self._fill_lines(rep)
        self._fill_tune(rep.get('tune') or {})
        self.log.append(f'<p style="color:{MUTE}">'
                        + tr('体检完成：%d 分，%d 条证据。',
                             'done: %d points, %d evidence items.')
                        % (rep.get('score') or 0,
                           sum(len(x.get('evidence') or []) for x in rep.get('lines') or []))
                        + '</p>')


def _fmt_gap(v):
    """差距表的数：比例给两位小数，整数照原样，空着给破折号。"""
    if v is None:
        return '—'
    if isinstance(v, float):
        return ('%.2f' % v) if abs(v) < 10 else ('%.1f' % v)
    return str(v)


def main():
    C.ensure_dirs()
    root = None
    if '--path' in sys.argv:
        i = sys.argv.index('--path')
        root = sys.argv[i + 1] if i + 1 < len(sys.argv) else None
    app = QApplication(sys.argv)
    apply_theme(app)
    w = Panel(root)
    w.show()
    # 第一次打开还没有数：自动跑一轮。否则六页空着看起来像坏了。
    w.run_check()
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
