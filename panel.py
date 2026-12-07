#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""治理器 · 桌面面板（开源版）。

只认三样东西：本仓库的 gov.py、criteria/redlines、工单池。
不 import 任何为某个具体工程写的模块——那些属于内部版，公开出去是别人的噪声。

三页，按「人要知道什么」分，不按官员分：
    概览  —— 现在几分，六条线各几分，红线封了几个文件，工单池欠多少
    发现  —— 体检跑出来的一条条证据，点一行看它指向哪个文件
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
from PySide6.QtWidgets import (QApplication, QFrame, QGridLayout, QHBoxLayout,  # noqa: E402
                               QLabel, QMainWindow, QSplitter, QTabWidget,
                               QVBoxLayout, QWidget)

from panel_base import (_browser, _btn, _label, _pill_css, _plain,  # noqa: E402
                        _table, _vline, _card_css, BG, COLOR, FAINT, MUTE,
                        child_env)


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
    """主窗口。三页各自一个方法，控件引用都挂在 self 上。"""

    def __init__(self, root=None):
        super().__init__()
        self.root = str(Path(root or GOV).resolve())
        self.proc = None
        self._buf = b''
        self._err = b''
        self._findings = []
        self.report = None
        self.setWindowTitle(tr('治理器', 'code-governor'))
        self.resize(1180, 780)

        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(14, 12, 14, 10)
        outer.setSpacing(8)

        # ---- 顶栏：左边身份，右边动作。动作只有两个，其中一个实心。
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
        self.path_lb.setToolTip(self.root)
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
        outer.addLayout(top)

        split = QSplitter(Qt.Vertical)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._page_overview(), tr('概览', 'overview'))
        self.tabs.addTab(self._page_findings(), tr('发现', 'findings'))
        self.tabs.addTab(self._page_tickets(), tr('工单', 'tickets'))
        split.addWidget(self.tabs)

        # ---- 底部输出：子进程说了什么，原样落在这里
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
        split.setSizes([600, 130])
        outer.addWidget(split, 1)

        self.btn_check.clicked.connect(self.run_check)
        self.btn_html.clicked.connect(self.run_html)
        QShortcut(QKeySequence('F5'), self, activated=self.run_check)
        self.log.setHtml(f'<p style="color:{FAINT}">'
                         + tr('子进程的输出落在这里。面板不写任何文件。',
                              'subprocess output lands here. The panel writes no files.')
                         + '</p>')

        self.path_lb.setText(Path(self.root).name or self.root)
        self.refresh()

    # ------------------------------------------------------------------ 页
    def _page_overview(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(10)
        self.big = QLabel('—')
        bf = QFont('Microsoft YaHei', 34)
        bf.setBold(True)
        self.big.setFont(bf)
        self.big.setStyleSheet('color:#2C2C2A;')
        head.addWidget(self.big)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.grade = QLabel(tr('还没跑过体检', 'no check yet'))
        self.grade.setStyleSheet(f'font-size:13px;color:{MUTE};')
        self.age = QLabel(tr('点右上角「跑体检」', 'press “run check” at the top right'))
        self.age.setStyleSheet(f'font-size:11.5px;color:{FAINT};')
        col.addWidget(self.grade)
        col.addWidget(self.age)
        head.addLayout(col)
        head.addStretch(1)
        self.red_sum = _label('', MUTE, 12.5)
        self.red_sum.setWordWrap(False)       # 摘要换行就没人读了
        head.addWidget(self.red_sum)
        lay.addLayout(head)

        grid = QGridLayout()
        grid.setSpacing(10)
        self.cards = {}
        for i, sid in enumerate(('s1', 's2', 's3', 's4', 's5', 's6')):
            card = QFrame()
            card.setStyleSheet(_card_css('SKIP'))
            cl = QVBoxLayout(card)
            cl.setContentsMargins(14, 11, 14, 11)
            cl.setSpacing(4)
            hr = QHBoxLayout()
            hr.setSpacing(6)
            nm = QLabel('')
            nf = QFont('Microsoft YaHei', 12.5)
            nf.setBold(True)
            nm.setFont(nf)
            nm.setStyleSheet('border:0;background:transparent;color:#2C2C2A;')
            sc = QLabel('—')
            sc.setStyleSheet(_pill_css('SKIP'))
            hr.addWidget(nm)
            hr.addStretch(1)
            hr.addWidget(sc)
            cl.addLayout(hr)
            ln_lb = QLabel(tr('还没跑', 'not run yet'))
            ln_lb.setWordWrap(True)
            ln_lb.setStyleSheet(f'border:0;background:transparent;color:{MUTE};'
                                'font-size:12px;')
            cl.addWidget(ln_lb)
            cl.addStretch(1)
            card.setMinimumHeight(96)
            grid.addWidget(card, i // 3, i % 3)
            self.cards[sid] = {'name': nm, 'score': sc, 'line': ln_lb, 'card': card}
        lay.addLayout(grid)

        self.tk_sum = _label('', MUTE, 12.5)
        lay.addWidget(self.tk_sum)
        lay.addSpacing(6)
        # 空白处放两条最常被问的：体检会不会改文件、怎么把发现变成待办。
        lay.addWidget(_label(tr(
            '体检只读不写：它扫一遍、打个分，不改你任何一个字节。',
            'A check only reads: it scans, scores, and changes nothing.') + '\n' +
            tr('把发现落成工单：gov.py check <目录> --to-ticket；'
               '封一次基线：gov.py init。',
               'To file what it finds: gov.py check <dir> --to-ticket. '
               'To pin a baseline once: gov.py init.'), FAINT, 12))
        lay.addStretch(1)
        return page

    def _page_findings(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(6)

        tip = QLabel(tr('体检跑完，这里一条条列出证据。点一行看它指向哪个文件。',
                        'After a check every piece of evidence is listed here. '
                        'Click a row to see where it points.'))
        tip.setStyleSheet(f'color:{FAINT};font-size:11.5px;')
        lay.addWidget(tip)

        vs = QSplitter(Qt.Vertical)
        self.ftable = _table([tr('线', 'line'), tr('分', 'score'),
                              tr('证据', 'evidence'), tr('位置', 'where')],
                             [70, 56, 520, 240], stretch=2)
        vs.addWidget(self.ftable)
        self.fdetail = _browser()
        vs.addWidget(self.fdetail)
        vs.setSizes([420, 180])
        lay.addWidget(vs, 1)
        self.ftable.itemSelectionChanged.connect(self._show_finding)
        self.fdetail.setHtml(f'<p style="color:{FAINT}">'
                             + tr('点上面一行看详细。', 'Pick a row above.') + '</p>')
        return page

    def _page_tickets(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(6)

        self.tk_note = _label('', MUTE, 12.5)
        lay.addWidget(self.tk_note)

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
        return page

    # ------------------------------------------------------------- 取数
    def refresh(self):
        """重读工单池与红线。体检结果不跟着刷——那个要跑子进程。"""
        self._load_redlines()
        self._load_tickets()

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
            self.red_sum.setText(' · '.join(bits))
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
        self.tk_sum.setText(summary)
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
            it = _plain(tr('池子是空的：体检发现的问题可以 gov.py check --to-ticket 落单',
                           'empty: check --to-ticket files what it finds'))
            it.setTextAlignment(Qt.AlignCenter)
            self.ttable.setItem(0, 2, it)
            self.ttable.setRowHeight(0, 42)

    def _fill_report(self, rep):
        score = rep.get('score')
        self.big.setText('—' if score is None else str(score))
        self.big.setStyleSheet(f'color:{COLOR.get(band_of(score), MUTE)};')
        self.grade.setText('%s · %d %s' % (rep.get('grade') or '',
                                          len(rep.get('lines') or []),
                                          tr('条线', 'lines')))
        self.state.setText('')
        seen = set()
        for ln in rep.get('lines') or []:
            w = self.cards.get(ln.get('id'))
            if not w:
                continue
            seen.add(ln.get('id'))
            sc = ln.get('score')
            lv = band_of(sc)
            w['name'].setText('%s %s' % ((ln.get('id') or '').upper(), ln.get('name') or ''))
            w['score'].setText('—' if sc is None else str(sc))
            w['score'].setStyleSheet(_pill_css(lv))
            w['card'].setStyleSheet(_card_css(lv))
            w['line'].setText(ln.get('summary') or ln.get('ask') or '')
        # 缺一条线不是坏了：s4 要有目标才打分，s6 要有红线才有话说。
        # 空着卡片会让人以为面板少加载了一页，所以明说「这一轮没它的数据」。
        for sid, w in self.cards.items():
            if sid in seen:
                continue
            w['name'].setText(sid.upper())
            w['score'].setText(tr('不适用', 'n/a'))
            w['score'].setStyleSheet(_pill_css('SKIP'))
            w['card'].setStyleSheet(_card_css('SKIP'))
            w['line'].setText(tr('这一轮没有这条线的数据（缺目标，或这项对它不适用）。',
                                 'no data for this line this round (no goals set, '
                                 'or not applicable here).'))
        self._fill_findings(rep)

    def _fill_findings(self, rep):
        rows = []
        for ln in rep.get('lines') or []:
            for ev in ln.get('evidence') or []:
                rows.append((ln, ev))
        self._findings = rows
        self.ftable.setRowCount(len(rows))
        for i, (ln, ev) in enumerate(rows):
            where = ev.get('path') or ''
            if ev.get('line'):
                where = '%s:%s' % (where, ev['line'])
            for j, (text, col) in enumerate([
                    ((ln.get('id') or '').upper(), MUTE),
                    (str(ln.get('score') if ln.get('score') is not None else '—'),
                     COLOR.get(band_of(ln.get('score')), MUTE)),
                    (ev.get('text') or '', '#2C2C2A'),
                    (where, FAINT)]):
                it = _plain(text, col)
                it.setData(Qt.UserRole, i)
                self.ftable.setItem(i, j, it)
            self.ftable.setRowHeight(i, 28)
        if not rows:
            self.ftable.setRowCount(1)
            it = _plain(tr('这一轮没有证据条目。', 'no evidence this round.'))
            it.setTextAlignment(Qt.AlignCenter)
            self.ftable.setItem(0, 2, it)
            self.ftable.setRowHeight(0, 42)

    # ------------------------------------------------------------- 交互
    def _show_finding(self):
        row = self.ftable.currentRow()
        if row < 0 or row >= len(self._findings):
            return
        ln, ev = self._findings[row]
        bits = [f'<h3 style="margin:0 0 4px 0">{(ln.get("id") or "").upper()} '
                f'{ln.get("name") or ""} · {ln.get("score")}</h3>',
                f'<p style="color:{MUTE};margin:0 0 6px 0">{ev.get("text") or ""}</p>']
        if ev.get('path'):
            pos = f':{ev["line"]}' if ev.get('line') else ''
            bits.append(f'<p style="color:{FAINT};font-size:12px;margin:0 0 6px 0">'
                        f'{ev["path"]}{pos}</p>')
        for key, name in (('why', tr('为什么算问题', 'why')), ('fix', tr('怎么改', 'fix')),
                          ('hint', tr('提示', 'hint'))):
            if ev.get(key):
                bits.append(f'<p style="margin:3px 0">{name}：{ev[key]}</p>')
        self.fdetail.setHtml(''.join(bits))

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
                f'<span style="background:{BG.get("WARN")};color:{COLOR.get("WARN")};'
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

    # ------------------------------------------------------------- 子进程
    def _start(self, argv, tip):
        if self.proc:
            return False
        self.btn_check.setEnabled(False)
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
        err = C.decode_out(self._err).strip()
        if err:
            self.log.append('<pre style="color:#A32D2D;white-space:pre-wrap">%s</pre>'
                            % err.replace('<', '&lt;'))
        self._on_result(self._buf)
        self.proc = None

    def run_check(self):
        self._start(['gov.py', 'check', self.root, '--json'],
                    f'gov.py check {self.root} --json')

    def run_html(self):
        self._start(['gov.py', 'check', self.root, '--html'],
                    f'gov.py check {self.root} --html')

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
        self._fill_report(rep)
        self.tabs.setCurrentIndex(0)
        self.log.append(f'<p style="color:{MUTE}">'
                        + tr('体检完成：%d 分，%d 条证据。',
                             'done: %d points, %d evidence items.')
                        % (rep.get('score') or 0,
                           sum(len(x.get('evidence') or []) for x in rep.get('lines') or []))
                        + '</p>')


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
    # 第一次打开还没有数：自动跑一轮。否则六张空卡看起来像坏了。
    w.run_check()
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
