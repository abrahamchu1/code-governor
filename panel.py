#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""治理器 · 桌面面板（开源版）。

读法和本机那套治理器一致：一块一页，页里把东西摊开。卡片只能放一句话，
而「凭什么这么判、尺子在哪、离目标还差多少」三样都得看得见。

    项目  选目录（就是导入）、总分、六条线各一句、已登记的工程
    规范  左边是尺子本身（AGENTS.md／五原则／总则与数），右边是这一轮量出来的结果
    膨胀  规则对实测：每一条超标规则后面跟着实测数，不是只有一句「胖了」
    漂移  对齐目录：一份说明管一个目录，跟同目录代码比谁新，点一行看指向它的证据
    调优  项目目标（.governor/goals.json 的使命、按线的目标分、按指标的目标值）
    缺陷  TODO／吞异常／积压单三类分开数，逐条证据在下面
    红线  清单本身（锁了哪些文件、哪条是硬拦），加上没被保护的枢纽
    工单  池子里有什么、一条单从哪来、卡在哪
    体检  六条线一行一条、分数历史、导出报告

面板自己不写任何文件：体检交给 gov.py check --json，读盘只走 lib。
唯一例外是记一行「上次看的是哪个目录」——不给这个，重开面板就回到自己身上。

    python gov.py panel
    python panel.py --path D:/some/repo    对任意目录起面板
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

GOV = Path(__file__).resolve().parent
sys.path.insert(0, str(GOV))
from lib import common as C, tickets as T  # noqa: E402
from lib import symptoms as SY  # noqa: E402
from lib.i18n import is_en, tr  # noqa: E402
from symptoms import s2_bloat as BLOAT  # noqa: E402
from symptoms import thresholds as TH  # noqa: E402

from PySide6.QtCore import QProcess, Qt  # noqa: E402
from PySide6.QtGui import QFont, QKeySequence, QShortcut  # noqa: E402
from PySide6.QtWidgets import (QApplication, QFileDialog, QHBoxLayout,  # noqa: E402
                               QInputDialog, QLabel,
                               QMainWindow, QSplitter, QTabWidget, QVBoxLayout, QWidget)

from panel_base import (_browser, _btn, _label, _plain, _table, _vline,  # noqa: E402
                        COLOR, FAINT, MUTE, child_env)
from panel_meta import (LINE_ASK, LINE_INDEX, LINE_PAGES, _docs_under,  # noqa: E402
                        _fmt_gap, _read_last_root, _write_last_root,
                        band_of, grade_zh, kind_label, state_label)
from panel_pages import PageMixin  # noqa: E402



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



class Panel(PageMixin, QMainWindow):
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
        self._docs = []           # 对齐目录的行
        self.setWindowTitle(tr('治理器', 'code-governor'))
        self.resize(1340, 860)

        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(14, 12, 14, 10)
        outer.setSpacing(8)
        outer.addLayout(self._top_bar())
        outer.addWidget(self._body(), 1)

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
        self.btn_check.clicked.connect(self.run_check)
        self.btn_html.clicked.connect(self.run_html)
        return top

    def _body(self):
        split = QSplitter(Qt.Vertical)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._page_project(), tr('项目', 'project'))
        for sid, name, _ask in LINE_PAGES:
            self.tabs.addTab(self._page_line(sid, name), name)
        self.tabs.addTab(self._page_tickets(), tr('工单', 'tickets'))
        self.tabs.addTab(self._page_check(), tr('体检', 'check'))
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
        split.setSizes([690, 110])
        return split

    # -------------------------------------------------------------- 项目页

    # ------------------------------------------------------------- 取数
    def refresh(self):
        """重读工单池、红线、规范原文与对齐目录。体检结果不跟着刷——那个要跑子进程。"""
        self._load_redlines()
        self._fill_tickets()
        self._load_registry()
        self._fill_standard()
        self._docs = _docs_under(self.root)
        self._fill_docs()
        if self.report:
            self._fill_check(self.report)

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
        self._fill_redline(groups)

    def _load_registry(self):
        """config.json 的 targets：这台机器上治理器在看哪几个地方。"""
        cfg = C.load_json(C.CONFIG_PATH, {}) or {}
        targets = cfg.get('targets') or {}
        rows = [(v.get('label') or k, v.get('root') or '', v.get('stage') or '—',
                 v.get('goal') or '') for k, v in targets.items()]
        t = self.reg_table
        t.clearSpans()
        t.setRowCount(max(len(rows), 1))
        if not rows:
            it = _plain(tr('没有 config.json：这一页只管上面那一个目录。'
                           '要登记多个工程，抄 config.example.json 成 config.json 再改 targets。',
                           'no config.json: this page only covers the folder above. '
                           'Copy config.example.json to config.json and edit targets.'))
            t.setItem(0, 0, it)
            t.setSpan(0, 0, 1, 4)
            t.setRowHeight(0, 40)
            return
        for i, (label, root, stage, goal) in enumerate(rows):
            cells = [(label, '#2C2C2A'), (root, MUTE), (stage, FAINT), (goal, MUTE)]
            for j, (text, col) in enumerate(cells):
                it = _plain(text, col)
                it.setData(Qt.UserRole, root)
                it.setToolTip(root)
                t.setItem(i, j, it)
            t.setRowHeight(i, 30)

    def _fill_standard(self):
        """规范页左边：原文、五原则、总则与数。三样都是「尺子」，不是结论。"""
        base = Path(self.root)
        pref = ('AGENTS.md', 'AGENTS.zh-CN.md') if is_en() else ('AGENTS.zh-CN.md', 'AGENTS.md')
        doc = next((base / n for n in pref if (base / n).is_file()), None)
        if doc:
            try:
                self.std_doc.setMarkdown(doc.read_text(encoding='utf-8', errors='replace'))
                self.std_doc.setToolTip(
                    str(doc).replace('\\', '/') + '　·　'
                    + datetime.fromtimestamp(doc.stat().st_mtime).strftime('%Y-%m-%d %H:%M'))
            except OSError:
                self.std_doc.setPlainText(tr('这份 AGENTS.md 读不出来。',
                                             'this AGENTS.md cannot be read.'))
        else:
            self.std_doc.setHtml(
                f'<p style="color:{COLOR["FAIL"]}">'
                + tr('这个目录下没有 AGENTS.md。',
                     'no AGENTS.md under this folder.') + '</p>'
                f'<p style="color:{MUTE}">'
                + tr('规范原文是给人看的，工具不替它生成。要一份起点：<code>gov.py brief --agents</code>。',
                     'The standard text is written by a person; the tool does not invent it. '
                     'For a starting point: <code>gov.py brief --agents</code>.')
                + '</p>')

        crit = C.load_json(C.CRITERIA_PATH, {}) or {}
        prac = ((crit.get('practices') or {}).get('items') or [])
        parts = ['<p style="color:%s;margin:0 0 8px 0">%s</p>'
                 % (MUTE, tr('工程规范。五条做事方式，审计按这五条看代码，不按个人喜好。',
                             'Engineering practices: five ways of working. Audits read code '
                             'against these, not against taste.'))]
        for i, it in enumerate(prac, 1):
            parts.append(f'<p style="margin:8px 0 2px 0"><b>{i}. {it.get("name") or ""}</b>'
                         f'　<span style="color:{MUTE}">{it.get("text") or ""}</span></p>')
            if it.get('how'):
                parts.append(f'<p style="color:{FAINT};font-size:11.5px;margin:0 0 0 14px">'
                             + tr('怎么算做到：', 'how it is met: ')
                             + f'{it["how"]}</p>')
        if not prac:
            parts.append(f'<p style="color:{COLOR["WARN"]}">'
                         + tr('criteria.json 里没有 practices 段：规范还没写。',
                              'no practices section in criteria.json: the standard is unwritten.')
                         + '</p>')
        self.std_prac.setHtml(''.join(parts))

        rules = crit.get('total_rules') or []
        parts = ['<p style="color:%s;margin:0 0 8px 0">%s</p>'
                 % (MUTE, tr('总则：治理器自己不越过的那几条。判据不给官员出结论，只是底线。',
                             'The ground rules the governor will not cross. '
                             'Criteria do not make decisions; they are the floor.'))]
        for r in rules:
            parts.append(f'<p style="margin:8px 0 2px 0"><b>{r.get("id") or ""}</b>'
                         f'　{r.get("text") or ""}</p>')
            if r.get('how'):
                parts.append(f'<p style="color:{FAINT};font-size:11.5px;margin:0 0 0 14px">'
                             + tr('怎么判：', 'how it is judged: ') + f'{r["how"]}</p>')
        parts.append(f'<p style="margin:14px 0 4px 0"><b>'
                     + tr('数字尺子（达标线 → 0 分线）', 'the numbers (target → zero)')
                     + '</b></p>')
        parts.append('<table cellspacing="0" cellpadding="4" width="100%" '
                     'style="font-size:12px">')
        for key, label in (('s1_dup', tr('重复率', 'duplication')),
                           ('s1_style', tr('简洁问题／千行', 'style issues per 1k lines')),
                           ('s1_name', tr('有命名问题的文件占比', 'files with naming issues')),
                           ('s3_cover', tr('文档覆盖率', 'doc coverage')),
                           ('s3_orphan', tr('孤儿文件占比', 'orphan ratio')),
                           ('s5_todo', tr('TODO／千行', 'TODOs per 1k lines'))):
            tgt, floor = TH.curve(key)
            parts.append(f'<tr><td style="border-bottom:1px solid #F1EFE8">{label}</td>'
                         f'<td width="70" style="border-bottom:1px solid #F1EFE8;'
                         f'color:{COLOR["OK"]}">{tgt:g}</td>'
                         f'<td width="70" style="border-bottom:1px solid #F1EFE8;'
                         f'color:{COLOR["FAIL"]}">{floor:g}</td></tr>')
        parts.append('</table>')
        self.std_rules.setHtml(''.join(parts))

    # ------------------------------------------------------------ 填表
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
        self._fill_check(rep)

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
                if j == 2:
                    it.setToolTip(text)
                self.ltable.setItem(i, j, it)
            self.ltable.setRowHeight(i, 30)
            self._line_rows.append(sid)

    def _goto_row(self, index):
        row = index.row()
        rows = getattr(self, '_line_rows', [])
        if 0 <= row < len(rows):
            self.goto_page(rows[row])

    def _goto_registry(self, index):
        it = self.reg_table.item(index.row(), 0)
        root = it.data(Qt.UserRole) if it else ''
        if not root:
            return
        # 登记过的目录不在盘上时说一句：静默什么都不做，人会以为双击坏了。
        if not Path(root).is_dir():
            self.log.append(f'<p style="color:{COLOR["FAIL"]}">'
                            + tr('%s 不在盘上，切不过去。', '%s is not on disk.')
                            % root.replace('<', '&lt;') + '</p>')
            return
        if Path(root).resolve() != Path(self.root).resolve():
            self.set_root(root)
            self.run_check()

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
        self._fill_extra(ln)
        w['ev_label'].setText(
            tr('建议：一条一行，点一行看依据与怎么验', 'suggestions: click one for why and how')
            if ln.get('id') == 's4' else
            tr('证据：一条一行，点一行看为什么与怎么改', 'evidence: click one for why and how'))

    def _fill_extra(self, ln):
        sid = ln.get('id')
        if sid == 's2':
            self._fill_bloat(ln)
        elif sid == 's3':
            self._fill_docs()
        elif sid == 's5':
            self._fill_defects(ln)
        elif sid == 's6':
            self._fill_redline(C.load_json(C.REDLINES_PATH, {}).get('groups') or {})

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
        rows = [e for e in (ln.get('evidence') or []) if isinstance(e, dict)]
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
                # 列宽有限，长句会被省略号吃掉；鼠标停上去要能看到整句。
                it.setToolTip(text if j == 0 else where)
                table.setItem(i, j, it)
            table.setRowHeight(i, 28)
        if not rows:
            table.setRowCount(1)
            it = _plain(tr('这条线这一轮没有证据条目。',
                           'no evidence for this line this round.'))
            it.setTextAlignment(Qt.AlignCenter)
            table.setItem(0, 0, it)
            table.setRowHeight(0, 40)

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

    # ------------------------------------------------------- 每条线左边那块
    def _fill_bloat(self, ln):
        """膨胀：每条规则后面跟着实测数。只报「胖了」等于没说胖在哪。"""
        m = ln.get('metrics') or {}
        rules = BLOAT.rules()
        rows = []
        if 'fat_files' in m:
            rows.append((tr('单文件行数上限', 'file size cap'), rules.get('fat_file_lines'),
                         tr('%d 个文件超标', '%d over') % m['fat_files'],
                         not m['fat_files']))
        if 'huge_files' in m:
            rows.append((tr('特大数据文件', 'huge files'), rules.get('huge_file_lines'),
                         tr('%d 个', '%d') % m['huge_files'], not m['huge_files']))
        if m.get('lines_per_feature') is not None:
            lim = rules.get('lines_per_feature')
            rows.append((tr('每功能行数', 'lines per feature'), lim,
                         _fmt_gap(m['lines_per_feature']),
                         lim is None or m['lines_per_feature'] <= lim))
        if m.get('artifact_ratio') is not None:
            lim = rules.get('artifact_ratio')
            rows.append((tr('产物占比', 'artifact ratio'), lim,
                         _fmt_gap(m['artifact_ratio']),
                         lim is None or m['artifact_ratio'] <= lim))
        if m.get('per_day') is not None:
            lim = rules.get('daily_add_lines')
            rows.append((tr('每天净增行', 'lines added per day'), lim,
                         '%+.0f' % m['per_day'],
                         lim is None or m['per_day'] <= lim))
        if 'code_lines' in m:
            rows.append((tr('代码总量', 'code volume'), tr('不限', 'no cap'),
                         tr('%d 行 / %d 个文件', '%d lines / %d files')
                         % (m['code_lines'], m.get('code_files') or 0), True))
        t = self.bl_table
        t.clearSpans()
        t.setRowCount(max(len(rows), 1))
        if not rows:
            t.setItem(0, 0, _plain(tr('这一轮没有膨胀数据。', 'no bloat numbers this round.')))
            t.setSpan(0, 0, 1, 4)
            t.setRowHeight(0, 40)
            return
        for i, (rule, lim, now, ok) in enumerate(rows):
            cells = [(rule, '#2C2C2A'), (_fmt_gap(lim), MUTE), (now, '#2C2C2A'),
                     (tr('达标', 'ok') if ok else tr('超标', 'over'),
                      COLOR.get('OK' if ok else 'FAIL', MUTE))]
            for j, (text, col) in enumerate(cells):
                t.setItem(i, j, _plain(text, col))
            t.setRowHeight(i, 28)

    def _fill_docs(self):
        """对齐目录：每份说明一行，判决只看「说明是不是比同目录代码旧」。"""
        t = self.al_table
        docs = self._docs
        stale = [d for d in docs if d['stale']]
        nod = [d for d in docs if d['kind'] == 'dir']
        self.al_note.setText(
            tr('对齐目录：%d 份说明，%d 份比同目录代码旧；另外 %d 个代码目录没有说明',
               'align directory: %d docs, %d older than their code; '
               '%d code folders have none')
            % (len(docs) - len(nod), len(stale), len(nod)))
        t.clearSpans()
        t.setRowCount(max(len(docs), 1))
        if not docs:
            it = _plain(tr('这个目录里没有 .md 说明，也没有代码目录可对。',
                           'no .md and no code folder to compare here.'))
            t.setItem(0, 0, it)
            t.setSpan(0, 0, 1, 5)
            t.setRowHeight(0, 40)
            return
        for i, d in enumerate(docs):
            if d['kind'] == 'dir':
                lv = 'WARN'
                verdict = tr('缺说明', 'no doc')
            else:
                lv = 'FAIL' if d['stale'] else ('SKIP' if not d['code'] else 'OK')
                verdict = (tr('没跟上', 'behind') if d['stale']
                           else (tr('只说明', 'doc only') if not d['code']
                                 else tr('一致', 'in step')))
            cells = [(d['rel'], '#2C2C2A'), (d['purpose'] or d['title'], MUTE),
                     (str(d['code']), FAINT), (d['short'], FAINT),
                     (verdict, COLOR.get(lv, FAINT))]
            for j, (text, col) in enumerate(cells):
                it = _plain(text, col)
                it.setData(Qt.UserRole, i)
                it.setToolTip(d['rel'])
                t.setItem(i, j, it)
            t.setRowHeight(i, 28)
        if t.currentRow() < 0 and docs:
            t.selectRow(0)
            self._show_doc()

    def _show_doc(self):
        row = self.al_table.currentRow()
        if row < 0 or row >= len(self._docs):
            return
        d = self._docs[row]
        ev = [e for e in (self._ev.get('s3') or [])
              if (e.get('path') or '').rsplit('/', 1)[0] == d['dir']]
        head = d['rel']
        parts = [f'<p style="font-size:14px;font-weight:600;margin:0 0 2px 0">{head}</p>',
                 f'<p style="color:{MUTE};margin:0 0 6px 0">{d["title"]}'
                 + (f'　·　{d["at"]}' if d['kind'] == 'doc' else '')
                 + '　·　' + tr('%d 个代码文件', '%d code files') % d['code'] + '</p>']
        if d['kind'] == 'dir':
            parts.append(f'<p style="color:{COLOR["WARN"]};margin:0 0 8px 0">'
                         + tr('这个目录有代码、没有说明。一份说明管一个目录，'
                              '缺的那份就是漂移线在扣的那一分。',
                              'this folder has code but no doc. One doc per folder; '
                              'the missing one is what drift charges for.')
                         + '</p>')
        if d['purpose']:
            parts.append(f'<p style="margin:0 0 8px 0">{d["purpose"]}</p>')
        if ev:
            parts.append(f'<p style="font-weight:600;margin:8px 0 4px 0">'
                         + tr('这一轮指向这个目录的证据', 'evidence pointing at this folder')
                         + f'（{len(ev)}）</p>')
            for e in ev[:8]:
                parts.append(f'<p style="margin:0 0 4px 0;font-size:12px">· {e.get("text") or ""}'
                             f'<span style="color:{FAINT}">　{e.get("path") or ""}</span></p>')
        else:
            parts.append(f'<p style="color:{COLOR["OK"]};margin:8px 0 0 0">'
                         + tr('漂移线这一轮没有指向这个目录的条目。',
                              'drift found nothing in this folder this round.')
                         + '</p>')
        self.lp['s3']['detail'].setHtml(''.join(parts))

    def _fill_defects(self, ln):
        """缺陷：三类分开数。混成一个「缺陷数」，看的人不知道该先修哪一种。"""
        m = ln.get('metrics') or {}
        tgt = {'todo': TH.curve('s5_todo')[0], 'swallow': TH.curve('s5_swallow')[0],
               'debt': TH.curve('s5_debt')[0]}
        rows = [
            (tr('TODO／千行', 'TODOs per 1k lines'), _fmt_gap(m.get('todo_density')),
             '%g' % tgt['todo'], (m.get('todo_density') or 0) <= tgt['todo']),
            (tr('吞掉的异常／千行', 'swallowed per 1k lines'), _fmt_gap(m.get('swallow_density')),
             '%g' % tgt['swallow'], (m.get('swallow_density') or 0) <= tgt['swallow']),
            (tr('积压的单（超期加权）', 'backlog (stale-weighted)'), str(m.get('stale', 0)),
             '%g' % tgt['debt'], (m.get('stale') or 0) <= tgt['debt']),
            (tr('未结单总数', 'open tickets'),
             tr('%d 条 · Bug %d／调优 %d', '%d · bug %d / tune %d')
             % (m.get('open', 0), m.get('bug_open', 0), m.get('tune_open', 0)),
             '—', None),
            (tr('最老的 TODO', 'oldest TODO'),
             tr('%d 天', '%d days') % (m.get('todo_oldest_days') or 0), '—', None),
        ]
        t = self.df_table
        t.setRowCount(len(rows))
        for i, (kind, now, target, ok) in enumerate(rows):
            verdict = ('—' if ok is None else (tr('达标', 'ok') if ok else tr('超标', 'over')))
            col = FAINT if ok is None else COLOR.get('OK' if ok else 'FAIL', MUTE)
            cells = [(kind, '#2C2C2A'), (now, MUTE), (target, FAINT), (verdict, col)]
            for j, (text, tone) in enumerate(cells):
                t.setItem(i, j, _plain(text, tone))
            t.setRowHeight(i, 30)

    def _fill_redline(self, groups):
        """红线清单本身：锁了哪些文件、哪条是硬拦。清单空着不是「无需保护」，是「还没锁」。"""
        rows = []
        for key, g in groups.items():
            for d in (g.get('deny') or []):
                rows.append({'group': g.get('label') or key,
                             'item': d.get('label') or d.get('id') or '',
                             'level': d.get('level') or 'advisory',
                             'paths': d.get('paths') or [], 'why': d.get('why') or ''})
        self._rl_rows = rows
        t = self.rl_table
        t.clearSpans()
        t.setRowCount(max(len(rows), 1))
        if not rows:
            it = _plain(tr('清单是空的。空着不是「无需保护」，是「还没锁」——'
                           '先跑 gov.py init 封基线，再 redline add 加条目。',
                           'the list is empty. Empty means unpinned, not safe: '
                           'run gov.py init, then redline add.'))
            t.setItem(0, 0, it)
            t.setSpan(0, 0, 1, 4)
            t.setRowHeight(0, 40)
            self.rl_detail.setHtml(f'<p style="color:{FAINT}">'
                                   + tr('清单空着，这一页就没有可看的条目。',
                                        'the list is empty; nothing to show here.')
                                   + '</p>')
            return
        prev = None
        for i, r in enumerate(rows):
            hard = r['level'] == 'absolute'
            # 同一组的名字只在第一行写一次：七行都印「治理器核心」等于七行都一样。
            group = r['group'] if r['group'] != prev else ''
            prev = r['group']
            cells = [(group, MUTE), (r['item'], '#2C2C2A'),
                     (tr('硬拦', 'hard') if hard else tr('只报', 'advisory'),
                      COLOR['FAIL'] if hard else '#BA7517'),
                     (str(len(r['paths'])), FAINT)]
            for j, (text, col) in enumerate(cells):
                it = _plain(text, col)
                it.setToolTip('\n'.join(r['paths']))
                t.setItem(i, j, it)
            t.setRowHeight(i, 28)
        if t.currentRow() < 0:
            t.selectRow(0)
            self._show_redline()

    def _show_redline(self):
        row = self.rl_table.currentRow()
        rows = getattr(self, '_rl_rows', [])
        if row < 0 or row >= len(rows):
            return
        r = rows[row]
        hard = r['level'] == 'absolute'
        parts = [f'<p style="font-size:14px;font-weight:600;margin:0 0 2px 0">{r["item"]}</p>',
                 f'<p style="color:{MUTE};margin:0 0 6px 0">{r["group"]}　·　'
                 + (tr('绝对：改动即停', 'absolute: a change stops the line') if hard
                    else tr('只报不拦', 'advisory: reported, not blocked'))
                 + f'　·　{len(r["paths"])} ' + tr('个文件', 'files') + '</p>']
        if r['why']:
            parts.append(f'<p style="margin:0 0 8px 0">'
                         + tr('为什么锁：', 'why it is pinned: ') + f'{r["why"]}</p>')
        for p in r['paths'][:12]:
            parts.append(f'<p style="margin:0 0 2px 0;font-size:12px;color:{FAINT}">· {p}</p>')
        self.rl_detail.setHtml(''.join(parts))

    def _fill_goal(self, tune):
        """调优页左边：项目目标。没有目标就先说没有，再给写法——不替它编一个。"""
        g = tune.get('goal_view') or {}
        raw = SY.load_goals(self.root) or {}
        rows = g.get('lines') or []
        parts = []
        if g.get('mission'):
            parts.append(f'<p style="font-size:13.5px;font-weight:600;margin:0 0 6px 0">'
                         + tr('使命：', 'mission: ') + f'{g["mission"]}</p>')
        if rows:
            parts.append(f'<p style="color:{MUTE};margin:0 0 4px 0">'
                         + tr('按线的目标分：%d 条给了目标，%d 条达标',
                              'per-line targets: %d set, %d met') % (g.get('total') or 0,
                                                                    g.get('hit') or 0)
                         + '</p><table cellspacing="0" cellpadding="4" width="100%" '
                           'style="font-size:12px">')
            for r in rows:
                col = COLOR['OK'] if r.get('hit') else COLOR['WARN']
                parts.append(f'<tr><td style="border-bottom:1px solid #F1EFE8">'
                             f'{r.get("line", "").upper()} {r.get("name") or ""}</td>'
                             f'<td width="56" align="right" style="border-bottom:1px solid '
                             f'#F1EFE8">{_fmt_gap(r.get("now"))}</td>'
                             f'<td width="56" align="right" style="border-bottom:1px solid '
                             f'#F1EFE8">{_fmt_gap(r.get("target"))}</td>'
                             f'<td width="64" style="border-bottom:1px solid #F1EFE8;'
                             f'color:{col}">'
                             + (tr('差 %g', '%g short') % (r.get('gap') or 0)
                                if not r.get('hit') else tr('达标', 'met'))
                             + '</td></tr>')
            parts.append('</table>')
        items = raw.get('items') or {}
        if isinstance(items, dict) and items:
            parts.append(f'<p style="color:{MUTE};margin:10px 0 4px 0">'
                         + tr('按指标的目标值：', 'per-metric targets: ') + '</p>')
            for k, v in list(items.items())[:10]:
                parts.append(f'<p style="margin:0 0 2px 0;font-size:12px">· {k}'
                             f'<b style="color:{COLOR["WARN"]}"> {v}</b></p>')
        if not rows and not g.get('mission'):
            parts.append(f'<p style="color:{COLOR["WARN"]};margin:0 0 6px 0">'
                         + tr('这个工程还没写目标。目标是人写的，工具不替它编。',
                              'this project has no goals. Goals are written by a person; '
                              'the tool does not invent them.')
                         + '</p>')
            parts.append(f'<p style="color:{MUTE};margin:0 0 4px 0">'
                         + tr('写在这里（跟项目走，不跟工具走）：',
                              'write it here (it travels with the project): ')
                         + f'<code>{self.root}/.governor/goals.json</code></p>')
            sample = ('{"mission": "...",\n "scores": {"s1": 90, "s6": 85},\n'
                      ' "items": {"%s": 80}}' % tr('文档覆盖率', 'doc coverage'))
            parts.append('<pre style="color:#5F5E5A;font-size:11.5px;background:#FCFCF9;'
                         'border:1px solid #E4E1D7;border-radius:6px;padding:8px">'
                         + sample + '</pre>')
        self.gl_box.setHtml(''.join(parts))

    def _fill_tune(self, tune):
        """s4：建议一条一行，动作、成本、做完怎么验。"""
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
        gaps = [gp for gp in (tune.get('gaps') or []) if not gp.get('reached')]
        self._fill_gaps(w['gap'], {'gaps': gaps[:20]})
        self._fill_goal(tune)

    def _fill_tickets(self):
        d = T.load()
        rows = d.get('tickets') or []
        cnt = {'fixing': 0, 'verifying': 0, 'notaken': 0, 'closed': 0, 'wontfix': 0}
        for t in rows:
            s = t.get('state') or 'fixing'
            cnt[s] = cnt.get(s, 0) + 1
        self.tk_note.setText(
            tr('工单池：待修 %d　待验 %d　没接管 %d　已结 %d',
               'tickets: open %d　verifying %d　unclaimed %d　closed %d') % (
                cnt['fixing'], cnt['verifying'], cnt['notaken'],
                cnt['closed'] + cnt['wontfix']))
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

    def _fill_check(self, rep):
        """体检页：六条线一张表 + 历史。数据来自这一轮的报告，没有就读上一次落盘的。"""
        rep = rep or {}
        lines = [dict(x) for x in (rep.get('lines') or [])]
        if not lines:
            last = (C.load_json(C.STATE_DIR / 'check_last.json', {}) or {})
            snap = last.get(str(Path(self.root).resolve()).replace('\\', '/')) or {}
            lines = [dict(x) for x in (snap.get('lines') or [])]
        # s4 不在 lines 里（它是动作不是状态），但这一页要六行齐：
        # 少了它，人翻到体检页会以为「调优」这一块没有数。
        if lines and not any(x.get('id') == 's4' for x in lines):
            sug = len((rep.get('tune') or {}).get('suggestions') or [])
            lines.insert(3, {'id': 's4', 'name': tr('调优', 'Tuning'), 'score': None,
                             'summary': tr('%d 条建议：先动哪一处，那一页写着。',
                                           '%d suggestions, on its own page.') % sug})
        t = self.ck_table
        self._ck_rows = lines
        t.setRowCount(len(lines))
        for i, ln in enumerate(lines):
            sc = ln.get('score')
            cells = [(f'{ln.get("id", "").upper()} {ln.get("name") or ""}', '#2C2C2A'),
                     ('—' if sc is None else str(sc), COLOR.get(band_of(sc), FAINT)),
                     (LINE_ASK.get(ln.get('id'), ''), MUTE),
                     (ln.get('summary') or '', '#2C2C2A')]
            for j, (text, col) in enumerate(cells):
                t.setItem(i, j, _plain(text, col))
            t.setRowHeight(i, 30)
        at = (rep.get('at') or '')[:16].replace('T', ' ')
        self.ck_note.setText(
            tr('上次体检 %s　·　总分 %s', 'last check %s　·　total %s')
            % (at or '—', rep.get('score') if rep.get('score') is not None else '—'))
        hist = self._history()
        self.ck_trend.setRowCount(len(hist))
        for i, h in enumerate(hist[-14:]):
            self.ck_trend.setItem(i, 0, _plain(str(h.get('at'))[:16].replace('T', ' '), MUTE))
            self.ck_trend.setItem(i, 1, _plain(str(h.get('score')), '#2C2C2A'))
            self.ck_trend.setRowHeight(i, 26)
        if t.currentRow() < 0 and lines:
            t.selectRow(0)
            self._show_check_line()

    def _history(self):
        """这个目录的分数历史。只读，不改任何东西。"""
        p = C.STATE_DIR / 'check_history.jsonl'
        key = str(Path(self.root).resolve()).replace('\\', '/')
        out = []
        try:
            for ln in p.read_text(encoding='utf-8').splitlines():
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    rec = json.loads(ln)
                except ValueError:
                    continue
                if rec.get('root') == key:
                    out.append(rec)
        except OSError:
            return []
        return out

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

    def _show_check_line(self):
        row = self.ck_table.currentRow()
        rows = getattr(self, '_ck_rows', [])
        if row < 0 or row >= len(rows):
            self.ck_detail.setHtml(f'<p style="color:{FAINT}">'
                                   + tr('点上面一行看这一轮查到了什么。', 'Pick a line above.')
                                   + '</p>')
            return
        ln = rows[row]
        sc = ln.get('score')
        parts = [f'<p style="font-size:14px;font-weight:600;margin:0 0 4px 0">'
                 f'{ln.get("id", "").upper()} {ln.get("name") or ""}　'
                 f'<span style="color:{COLOR.get(band_of(sc), FAINT)}">'
                 + (tr('没跑', 'not run') if sc is None
                    else tr('%d 分', '%d pts') % sc)
                 + '</span></p>',
                 f'<p style="color:{MUTE};margin:0 0 10px 0">'
                 f'{ln.get("summary") or ""}</p>']
        ev = ln.get('evidence') or []
        if ev:
            parts.append(f'<p style="font-weight:600;margin:8px 0 6px 0">'
                         + tr('最该先看的几处', 'the first few to look at') + '</p>')
            for e in ev[:8]:
                parts.append(f'<p style="margin:0 0 6px 0;font-size:12.5px">· {e.get("text") or ""}'
                             f'<span style="color:{FAINT}">　{e.get("path") or ""}</span></p>')
        else:
            parts.append(f'<p style="color:{COLOR["OK"]};margin:8px 0 0 0">'
                         + tr('这一条这一轮没有具体条目。', 'nothing for this line this round.')
                         + '</p>')
        self.ck_detail.setHtml(''.join(parts))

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
        self._docs = _docs_under(self.root)
        self._fill_standard()
        self._fill_docs()

    # ------------------------------------------------------------- 子进程
    def _start(self, argv, tip):
        if self.proc:
            return False
        for b in (self.btn_check, self.btn_pick, self.btn_first):
            b.setEnabled(False)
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
        for b in (self.btn_check, self.btn_pick, self.btn_first):
            b.setEnabled(True)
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

    def _sel_tid(self):
        row = self.ttable.currentRow()
        it = self.ttable.item(row, 0) if row >= 0 else None
        return it.data(Qt.UserRole) if it else None

    def ticket_new(self):
        """新建一条单。只用一句话开头——剩下的（来源、路径、验收）落在命令行补。"""
        if self.proc:
            return
        title, ok = QInputDialog.getText(
            self, tr('新建工单', 'new ticket'),
            tr('一句话说清要修什么（编号会自动排）：',
               'one sentence: what needs fixing (the id is assigned for you):'))
        title = (title or '').strip()
        if not ok or not title:
            return
        self._start(['gov.py', 'ticket', 'new', '-t', title, '--by', 'panel'],
                    f'gov.py ticket new -t {title[:24]}')

    def ticket_wontfix(self):
        """不修：必须写理由。没有理由的「不修」和没看见是一回事。"""
        tid = self._sel_tid()
        if not tid:
            self.log.append(f'<p style="color:{MUTE}">'
                            + tr('先在表里点一行，再点「不修」。',
                                 'pick a row first, then press won’t fix.') + '</p>')
            return
        if self.proc:
            return
        why, ok = QInputDialog.getText(
            self, tr('不修 · %s', "won't fix · %s") % tid,
            tr('为什么不修（会记进这张单，下一轮体检还会提到它）：',
               'why not (recorded on the ticket; the next check will still mention it):'))
        why = (why or '').strip()
        if not ok or not why:
            return
        self._start(['gov.py', 'ticket', 'wontfix', tid, '-m', why, '--by', 'panel'],
                    f'gov.py ticket wontfix {tid}')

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
        self._fill_tickets()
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
    # 第一次打开还没有数：自动跑一轮。否则六页空着看起来像坏了。
    w.run_check()
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())