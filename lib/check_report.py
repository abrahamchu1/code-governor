"""体检报告（独立 HTML）。

为什么要单独一份文件：终端里的六行是给「正在改代码的人」看的，报告是给
「不在这个仓库里的人」看的——合伙人、未来的自己、或者一个月后回来接手的人。
两者要的东西不一样：终端要短，报告要能自己站住（每个分数都带一句为什么）。

版式上只做三件事：
  1) 总分与档位放最上面，一眼知道该不该慌；
  2) 六条线按分数从低到高排，每条带结论、带最该看的几处；
  3) 附上「这次检出但还没人管的工单」，让人知道下一步该点哪里。

不自带 JS，不引外部字体与图标：一份报告要能在断网的机器上双击打开，
也要能在邮件里当附件发出去不被拦。

语言跟着 `--lang` 走。表格里的每句话都过 `tr()`，跟终端同一套——
报告是给别人看的，中英混排比全中文更难读。
"""
from __future__ import annotations

import html
from datetime import datetime

from lib.i18n import is_en, tr

LINE_ZH = {  # i18n: ok —— 与 LINE_EN 成对，在 render 里按语言取's1': '代码规范', 's2': '体积膨胀', 's3': '文档漂移',
           's4': '调优建议', 's5': '缺陷与积压', 's6': '红线覆盖'}
LINE_EN = {'s1': 'Standards', 's2': 'Bloat', 's3': 'Drift',
           's4': 'Tuning', 's5': 'Defects & backlog', 's6': 'Red line coverage'}
LINE_ASK = {  # i18n: ok —— 与 LINE_ASK_EN 成对
    's1': '有没有重复造轮子、啰嗦、乱命名',
    's2': '工程是不是比它实际做的事大',
    's3': '文档和代码还对得上吗',
    's4': '离目标还差什么、先动哪一处',
    's5': '已知的 bug 有没有人管',
    's6': '哪些文件被乱改会出事、有没有拦',
}
LINE_ASK_EN = {
    's1': 'duplicated wheels, verbosity, names that say nothing',
    's2': 'is the project bigger than the work it does',
    's3': 'do the docs and the code still agree',
    's4': 'what is still missing, and what to touch first',
    's5': 'does anyone own the known bugs',
    's6': 'which files break things if rewritten, and does anything block it',
}
# 档位：分数下限、中文名、前景色、背景色、英文名。
BAND = [  # i18n: ok —— 每行第五列是英文名(85, '健康', '#3B6D11', '#EAF3DE', 'healthy'),
        (70, '尚可', '#BA7517', '#FAEEDA', 'fair'),
        (55, '有病灶', '#BA7517', '#FAEEDA', 'showing symptoms'),
        (40, '病重', '#A32D2D', '#FCEBEB', 'badly off'),
        (0, '在烂', '#A32D2D', '#FCEBEB', 'falling apart')]


def band_of(score):
    # None 表示「这条线对当前仓库不成立」，不是 0 分。用 0 顶会把它染成红色
    # 「在烂」——3 个文件的小工具看到自己的红线一栏在烂，只会以为自己很糟。
    if score is None:
        return tr('不适用', 'not applicable'), '#888780', '#F1EFE8'
    for th, zh, fg, bg, en in BAND:
        if score >= th:
            return tr(zh, en), fg, bg
    return tr('在烂', 'falling apart'), '#A32D2D', '#FCEBEB'


def _e(s):
    return html.escape(str(s if s is not None else ''))


def _bar(score):
    """一条横条。分数越低条越短、越红——比只写数字更快看出「哪条塌了」。"""
    w = 0 if score is None else max(2, min(100, int(score)))
    _label, fg, _bg = band_of(score)
    return ('<div style="background:#F1EFE8;border-radius:4px;height:8px;width:100%%;'
            'overflow:hidden"><div style="width:%d%%;height:8px;background:%s"></div></div>'
            % (w, fg))


def render(rep, tickets=None, extra_note=''):
    """把一次体检结果渲染成完整 HTML 文本。

    rep 是 lib.symptoms.run_all() 的返回值；tickets 是这次检出对应的工单号列表
    （可空）；extra_note 是「本次说明」，比如「只查了改动文件」。
    """
    root = rep.get('root', '')
    total = rep.get('score')
    label, fg, bg = band_of(total)
    at = str(rep.get('at') or datetime.now().isoformat(timespec='seconds'))
    # 不适用的排最后：它没有分数，混在低分堆里会被当成「塌得最厉害的一条」。
    lines = sorted(rep.get('lines') or [],
                   key=lambda x: (x.get('score') is None, x.get('score') or 0))

    rows = []
    for l in lines:
        sid = l.get('id', '')
        sc = l.get('score')
        b_label, b_fg, b_bg = band_of(sc)
        ev = (l.get('evidence') or [])[:6]
        ev_html = ''.join(
            '<li style="margin:2px 0">%s<span style="color:#888780">　%s</span></li>'
            % (_e(e.get('text')), _e(e.get('path'))) for e in ev)
        rows.append(
            '<tr>'
            '<td style="padding:12px 10px;border-bottom:1px solid #F1EFE8;vertical-align:top">'
            '<div style="font-weight:600">%s %s</div>'
            '<div style="color:#888780;font-size:12px">%s</div></td>'
            '<td style="padding:12px 10px;border-bottom:1px solid #F1EFE8;'
            'vertical-align:top;width:74px;text-align:center">'
            '<div style="font-size:19px;font-weight:600;color:%s">%s</div>'
            '<div style="font-size:11px;color:%s">%s</div></td>'
            '<td style="padding:12px 10px;border-bottom:1px solid #F1EFE8;width:120px;'
            'vertical-align:top">%s</td>'
            '<td style="padding:12px 10px;border-bottom:1px solid #F1EFE8;'
            'vertical-align:top;font-size:13px">%s%s</td>'
            '</tr>'
            % (_e(sid.upper()),
               _e(tr(LINE_ZH.get(sid, l.get('name', '')),
                     LINE_EN.get(sid))),
               _e(tr(LINE_ASK.get(sid, ''), LINE_ASK_EN.get(sid, ''))), b_fg,
               '—' if sc is None else _e(sc), b_fg, _e(b_label),
               _bar(sc), _e(l.get('summary', '')),
               ('<ul style="margin:8px 0 0 0;padding-left:18px;font-size:12px;'
                'color:#5F5E5A">%s</ul>' % ev_html) if ev_html else ''))

    tk_html = ''
    if tickets:
        tk_html = (
            '<h2 style="font-size:15px;margin:26px 0 8px 0">%s</h2>'
            '<p style="color:#5F5E5A;font-size:13px;margin:0 0 8px 0">%s</p>'
            '<ul style="margin:0;padding-left:20px;font-size:13px">%s</ul>'
            % (_e(tr('这次检出、等人点头的单',
                     'found this time, waiting for a human to nod')),
               _e(tr('体检只负责说清「检测到了什么」，修不修是人点头的事。'
                     '这些单都挂在「等复核」，不会自己动手。',
                     'A check only says what it detected; whether to fix it is '
                     'the human\'s call. These tickets all sit in "awaiting '
                     'review" and will not act on their own.')),
               ''.join('<li style="margin:3px 0">%s</li>' % _e(t) for t in tickets)))

    note = ('<p style="color:#888780;font-size:12px;margin:0 0 14px 0">%s</p>'
            % _e(extra_note)) if extra_note else ''

    return '''<!DOCTYPE html>
<html lang="%(lang)s"><head><meta charset="utf-8">
<title>%(title)s · %(root)s</title>
<style>
body{margin:0;padding:32px 24px;background:#FBFAF7;
     font-family:"Microsoft YaHei","PingFang SC",system-ui,sans-serif;color:#2C2C2A;}
.wrap{max-width:940px;margin:0 auto;background:#fff;border:1px solid #E3E1D9;
      border-radius:12px;padding:30px 32px 36px;}
h1{font-size:20px;margin:0 0 4px 0;}
.sub{color:#888780;font-size:12.5px;margin:0 0 22px 0;}
.total{display:flex;align-items:center;gap:16px;padding:18px 20px;border-radius:10px;
       background:%(bg)s;margin:0 0 22px 0;}
.total .n{font-size:38px;font-weight:700;color:%(fg)s;line-height:1;}
.total .t{font-size:13px;color:#5F5E5A;line-height:1.7;}
table{border-collapse:collapse;width:100%%;}
th{text-align:left;font-size:12px;color:#888780;font-weight:500;
   padding:0 10px 8px 10px;border-bottom:1px solid #E3E1D9;}
</style></head><body><div class="wrap">
<h1>%(title)s · %(root)s</h1>
<p class="sub">%(at)s %(generated)s</p>
%(note)s
<div class="total"><div class="n">%(total)s</div>
<div class="t"><b style="color:%(fg)s;font-size:15px">%(label)s</b><br>
%(totalnote)s</div></div>
<table><thead><tr><th>%(th_line)s</th><th>%(th_score)s</th><th></th><th>%(th_verdict)s</th></tr></thead>
<tbody>%(rows)s</tbody></table>
%(tk)s
<p style="color:#B4B2A9;font-size:11.5px;margin:28px 0 0 0">
%(footer)s</p>
</div></body></html>
''' % {
        'lang': 'en' if is_en() else 'zh-CN',
        'title': _e(tr('体检报告', 'Health check report')),
        'root': _e(root),
        'at': _e(at.replace('T', ' ')[:19]),
        'generated': _e(tr('生成　·　六条症状线，按分数从低到高排——先看最烂的那条，不看平均分',
                           'generated · six symptom lines, lowest score first — '
                           'read the worst line, not the average')),
        'note': note,
        'total': '—' if total is None else _e(total),
        'label': _e(label),
        'totalnote': _e(tr(
            '总分是六条线的加权平均，一条塌了会被其余五条拉平；'
            '真正该看的是下面分数最低的那一行。',
            'The total is a weighted average of the six lines, so one collapsed '
            'line gets averaged away by the other five. What matters is the '
            'lowest row below.')),
        'th_line': _e(tr('症状', 'line')),
        'th_score': _e(tr('分', 'score')),
        'th_verdict': _e(tr('结论', 'verdict')),
        'footer': _e(tr(
            '本报告由治理器体检生成，只读：不写基线、不改判据、不碰红线。',
            'Generated by the code-governor health check. Read-only: no baselines '
            'written, no criteria changed, no red lines touched.')),
        'fg': fg, 'bg': bg, 'rows': ''.join(rows), 'tk': tk_html}
