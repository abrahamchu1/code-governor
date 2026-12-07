# -*- coding: utf-8 -*-
"""治理器 · 面板 · 每一页长什么样。

只搭控件、不取数：数据在 panel.py 里填，因为填的时候要拿同一份报告。
一页一个方法，和本机那套治理器一样——一块一块分开，一页里把东西摊开。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QSplitter, QTabWidget,
                               QVBoxLayout, QWidget)

from lib.i18n import tr
from panel_base import _browser, _btn, _label, _table, FAINT, MUTE
from panel_meta import LINE_ASK


class PageMixin:
    """九页的构造。混进 Panel，不自带状态。"""

    def _page_project(self):
        """入口页：选目录就是导入，跑一次就是初次体检。"""
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(8)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        bar.addWidget(_label(tr('要体检哪个目录', 'which folder to check'), MUTE, 12))
        self.root_lb = QLabel('')
        self.root_lb.setStyleSheet(f'font-size:12px;color:{MUTE};')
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
        bf = QFont('Microsoft YaHei', 36)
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

        vs = QSplitter(Qt.Vertical)

        # 六条线一张总表：这一页给「哪条线有事」，每页给「具体在哪一行」。
        lw = QWidget()
        ll = QVBoxLayout(lw)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(4)
        ll.addWidget(_label(tr('六条线（双击一行进那一页）',
                               'the six lines (double-click a row)'), FAINT, 11.5, bold=True))
        self.ltable = _table([tr('线', 'line'), tr('分', 'score'),
                              tr('一句话', 'in one line'), tr('证据', 'evidence')],
                             [96, 56, 640, 70], stretch=2)
        self.ltable.doubleClicked.connect(self._goto_row)
        ll.addWidget(self.ltable, 1)
        vs.addWidget(lw)

        # 已登记的工程：config.json 的 targets。它不是「导入历史」，
        # 是「这台机器上治理器在看哪几个地方」——换目录不用再去翻配置。
        rw = QWidget()
        rl = QVBoxLayout(rw)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(4)
        rl.addWidget(_label(tr('已登记的工程（双击一行切过去）',
                               'registered projects (double-click to switch)'),
                            FAINT, 11.5, bold=True))
        self.reg_table = _table([tr('工程', 'project'), tr('根', 'root'),
                                 tr('阶段', 'stage'), tr('一句话目标', 'goal')],
                                [150, 320, 90, 300], stretch=3)
        self.reg_table.doubleClicked.connect(self._goto_registry)
        rl.addWidget(self.reg_table, 1)
        vs.addWidget(rw)

        vs.setSizes([330, 160])
        lay.addWidget(vs, 1)

        self.btn_pick.clicked.connect(self.pick_root)
        self.btn_first.clicked.connect(self.run_check)
        return page

    # ------------------------------------------------------------ 一条线一页
    def _page_line(self, sid, name):
        """一条症状线一页：分数头 + 结论 + 左「尺子」+ 中「证据」+ 右「差多少」。

        左中右的分法就是这一页的读法：先看标准是什么，再看这一轮查到什么，
        最后看离达标还差几个数。三样分开摆，比塞进一张卡里各说一句强。
        """
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(12)
        score = QLabel('—')
        sf = QFont('Microsoft YaHei', 28)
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
        extra = self._extra(sid)
        hs.addWidget(extra)

        mid = QWidget()
        ml = QVBoxLayout(mid)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(4)
        ev_label = _label(tr('建议：一条一行，点一行看依据与怎么验',
                             'suggestions: click one for why and how to verify')
                          if sid == 's4' else
                          tr('证据：一条一行，点一行看为什么与怎么改',
                             'evidence: one per row, click one for why and how'),
                          FAINT, 11.5, bold=True)
        ml.addWidget(ev_label)
        etable = _table([tr('证据', 'evidence'), tr('位置', 'where')], [360, 190], stretch=0)
        detail = _browser()
        detail.setHtml(f'<p style="color:{FAINT}">'
                       + tr('点上面一行看详细。', 'Pick a row above.') + '</p>')
        esplit = QSplitter(Qt.Vertical)
        esplit.addWidget(etable)
        esplit.addWidget(detail)
        esplit.setSizes([250, 180])
        ml.addWidget(esplit, 1)
        hs.addWidget(mid)

        gw = QWidget()
        gl = QVBoxLayout(gw)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.setSpacing(4)
        gl.addWidget(_label(tr('离达标还差多少', 'distance to target'), FAINT, 11.5, bold=True))
        gtable = _table([tr('指标', 'metric'), tr('现在', 'now'),
                         tr('目标', 'target'), tr('状态', 'state')],
                        [180, 52, 52, 50], stretch=0)
        gl.addWidget(gtable, 1)
        hs.addWidget(gw)
        hs.setSizes([470, 500, 336])
        lay.addWidget(hs, 1)

        etable.itemSelectionChanged.connect(lambda s=sid: self._show_evidence(s))
        self.lp[sid] = {'score': score, 'summary': summary, 'ev': etable,
                        'detail': detail, 'gap': gtable, 'title': title,
                        'extra': extra, 'ev_label': ev_label}
        return page

    def _extra(self, sid):
        """每条线左边那块「尺子」。它比表头里的分数更值得占地方：

        s1 规范是原文本身，s2 膨胀是规则对实测，s3 漂移是对齐目录，
        s4 调优是项目目标，s5 缺险是三类分开数，s6 红线是清单本身。
        """
        if sid == 's1':
            w = QWidget()
            lay = QVBoxLayout(w)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(4)
            lay.addWidget(_label(tr('尺子：规范原文与判据', 'the ruler: the text and the rules'),
                                 FAINT, 11.5, bold=True))
            tabs = QTabWidget()
            self.std_doc = _browser()
            self.std_prac = _browser()
            self.std_rules = _browser()
            tabs.addTab(self.std_doc, tr('规范原文', 'AGENTS.md'))
            tabs.addTab(self.std_prac, tr('五原则', 'practices'))
            tabs.addTab(self.std_rules, tr('总则与数', 'rules'))
            lay.addWidget(tabs, 1)
            return w
        if sid == 's2':
            w = QWidget()
            lay = QVBoxLayout(w)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(4)
            lay.addWidget(_label(tr('规则对实测：超标规则后面跟着实测数',
                                    'rules vs measured: the number behind each rule'),
                                 FAINT, 11.5, bold=True))
            self.bl_table = _table([tr('规则', 'rule'), tr('阈值', 'limit'),
                                    tr('实测', 'now'), tr('判决', 'verdict')],
                                   [130, 70, 120, 56], stretch=2)
            lay.addWidget(self.bl_table, 1)
            return w
        if sid == 's3':
            w = QWidget()
            lay = QVBoxLayout(w)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(4)
            self.al_note = _label(tr('对齐目录：一份说明管一个目录，跟同目录代码比谁新',
                                     'align directory: one doc per folder, older or newer than its code'),
                                  FAINT, 11.5, bold=True)
            lay.addWidget(self.al_note)
            self.al_table = _table([tr('说明文件', 'doc'), tr('管什么', 'what it covers'),
                                    tr('代码', 'code'), tr('改于', 'updated'), tr('判决', 'verdict')],
                                   [150, 172, 38, 62, 62], stretch=1)
            lay.addWidget(self.al_table, 1)
            self.al_table.itemSelectionChanged.connect(self._show_doc)
            return w
        if sid == 's4':
            w = QWidget()
            lay = QVBoxLayout(w)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(4)
            lay.addWidget(_label(tr('项目目标：使命、按线的目标分、按指标的目标值',
                                    'project goals: mission, per-line and per-metric targets'),
                                 FAINT, 11.5, bold=True))
            self.gl_box = _browser()
            lay.addWidget(self.gl_box, 1)
            return w
        if sid == 's5':
            w = QWidget()
            lay = QVBoxLayout(w)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(4)
            lay.addWidget(_label(tr('三类分开数：TODO、吞掉的异常、积压的单',
                                    'three kinds, counted apart: TODOs, swallowed errors, backlog'),
                                 FAINT, 11.5, bold=True))
            self.df_table = _table([tr('一类', 'kind'), tr('实测', 'now'),
                                    tr('达标线', 'target'), tr('判决', 'verdict')],
                                   [140, 152, 56, 48], stretch=0)
            lay.addWidget(self.df_table, 1)
            return w
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        lay.addWidget(_label(tr('红线清单：锁了哪些文件、哪条是硬拦（点一行看为什么）',
                                'the list itself: what is pinned and at which level'),
                             FAINT, 11.5, bold=True))
        self.rl_table = _table([tr('组', 'group'), tr('条目', 'item'),
                                tr('级别', 'level'), tr('文件', 'files')],
                               [104, 190, 60, 44], stretch=1)
        self.rl_detail = _browser()
        self.rl_detail.setHtml(f'<p style="color:{FAINT}">'
                               + tr('点一行看这条锁的是什么、为什么锁。', 'Pick a row.')
                               + '</p>')
        rv = QSplitter(Qt.Vertical)
        rv.addWidget(self.rl_table)
        rv.addWidget(self.rl_detail)
        rv.setSizes([240, 200])
        lay.addWidget(rv, 1)
        self.rl_table.itemSelectionChanged.connect(self._show_redline)
        return w

    # ------------------------------------------------------------ 工单页
    def _page_tickets(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(6)

        bar = QHBoxLayout()
        self.tk_note = _label('', MUTE, 12.5)
        self.tk_note.setWordWrap(False)   # 换行就没人读这行计数了
        bar.addWidget(self.tk_note)
        bar.addStretch(1)
        # 只放「一句话就能做完」的动作：提交待验要 claim、验证要回归命令、
        # 关单要回写规则——那三样得人一条条填，塞进一个输入框就成了形式。
        self.btn_tk_new = _btn(tr('新建…', 'new…'),
                               tr('gov.py ticket new：一条单，一句话说清要修什么',
                                  'gov.py ticket new: one ticket, one sentence'))
        self.btn_tk_no = _btn(tr('不修…', "won't fix…"),
                              tr('要写理由；写不出理由的「不修」等于没看见',
                                 'needs a reason; an unexplained skip is a blind spot'))
        self.btn_file = _btn(tr('把发现落成工单', 'file findings as tickets'),
                             tr('gov.py check <目录> --to-ticket：池里已有的同类不再建',
                                'gov.py check <dir> --to-ticket; duplicates stay out'))
        for b in (self.btn_tk_new, self.btn_tk_no, self.btn_file):
            bar.addWidget(b)
        lay.addLayout(bar)

        vs = QSplitter(Qt.Vertical)
        self.ttable = _table([tr('编号', 'id'), tr('类', 'kind'), tr('标题', 'title'),
                              tr('状态', 'state'), tr('严重度', 'severity'),
                              tr('开了多久', 'age')],
                             [76, 46, 440, 76, 66, 82], stretch=2)
        vs.addWidget(self.ttable)
        self.tdetail = _browser()
        vs.addWidget(self.tdetail)
        vs.setSizes([380, 220])
        lay.addWidget(vs, 1)
        self.ttable.itemSelectionChanged.connect(self._show_ticket)
        self.btn_file.clicked.connect(self.file_findings)
        self.btn_tk_new.clicked.connect(self.ticket_new)
        self.btn_tk_no.clicked.connect(self.ticket_wontfix)
        return page

    # ------------------------------------------------------------ 体检页
    def _page_check(self):
        """体检页：六条线一行一条 + 分数历史。

        和项目页那张总表的区别：项目页看「哪条线有事」，这一页看「比上次好没有」。
        趋势是唯一能回答「改了这么多，到底有没有用」的东西。
        """
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(6)

        bar = QHBoxLayout()
        self.ck_note = _label('', MUTE, 12.5)
        self.ck_note.setWordWrap(False)
        bar.addWidget(self.ck_note)
        bar.addStretch(1)
        self.btn_ck_run = _btn(tr('现在跑一遍', 'run now'),
                               tr('六条线全扫一遍，十几秒。跑完自动刷新本页',
                                  'all six lines, a few seconds; the page refreshes itself'))
        self.btn_ck_ticket = _btn(tr('落成工单', 'file as tickets'),
                                  tr('把这次检出、还没有单的问题建成工单',
                                     'file this round’s findings as tickets'))
        bar.addWidget(self.btn_ck_run)
        bar.addWidget(self.btn_ck_ticket)
        lay.addLayout(bar)

        hs = QSplitter(Qt.Horizontal)
        lw = QWidget()
        ll = QVBoxLayout(lw)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(4)
        self.ck_table = _table([tr('症状', 'line'), tr('分', 'score'),
                                tr('这一条在问什么', 'what it asks'), tr('结论', 'verdict')],
                               [92, 46, 190, 330], stretch=3)
        ll.addWidget(self.ck_table, 3)
        self.ck_trend = _table([tr('时间', 'when'), tr('总分', 'total')], [140, 56], stretch=1)
        ll.addWidget(_label(tr('历史（分数往上是变好）', 'history (up is better)'), FAINT, 11))
        ll.addWidget(self.ck_trend, 1)
        hs.addWidget(lw)
        self.ck_detail = _browser()
        hs.addWidget(self.ck_detail)
        hs.setSizes([760, 480])
        lay.addWidget(hs, 1)

        self.ck_table.itemSelectionChanged.connect(self._show_check_line)
        self.btn_ck_run.clicked.connect(self.run_check)
        self.btn_ck_ticket.clicked.connect(self.file_findings)
        return page
