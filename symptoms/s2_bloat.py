# -*- coding: utf-8 -*-
"""症状线 2 · 膨胀：比它该有的大了几倍。

这条线原来量的是「盘上多少 GB」，那个数会骗人。
实测过一个数据密集的工程：15 天从 2.98GB 涨到 6.96GB，听着像烂了四倍，
但这 4GB 里几乎全是采集数据、快照、历史归档——**代码可能只涨了几千行**。
拿总字节当膨胀指标，报告一追问就崩。

所以拆成两个数，各判各的：
  代码体积   .py 行数／文件数／单文件行数／行数÷功能数
  产物体积   数据、日志、缓存、打包产物——它们该被清理，不叫「代码膨胀」

「远高于实际功能需要」这句里的分母是**功能数**：入口点 + CLI 子命令 + 定时任务。
没有这个分母，膨胀这条线不成立，只能说「大」，说不出「大得不对」。

趋势要两次以上才有：每次跑往 state/check_history.jsonl 落一行，下次算斜率。
"""
from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import common as C          # noqa: E402
from lib.i18n import tr              # noqa: E402
from symptoms import common as S     # noqa: E402

# 规则默认值。真正的判据在 config.json 的 bloat 段——保洁页上看得见、改得动。
# 写在这里只是「配置文件丢了也能跑」，不是第二份真源：
# 运行时一律以 config 为准，缺哪个键才用这里的默认。
DEFAULT_RULES = {
    'fat_file_lines': 1500,     # 单文件行数上限
    'huge_file_lines': 3000,    # 到这个数基本等于「没人敢动」
    'lines_per_feature': 800,   # 每个功能点平均行数上限
    'artifact_ratio': 0.90,     # 产物占总字节上限
    'daily_add_lines': 500,     # 两次体检之间允许的日均净增行数
    'code_lines_budget': None,  # 总行数预算，None=不限
    # 死代码（2026-12-11 用户令「把检查死代码放在膨胀项下。定期检查」）。
    # 前三类是确定的（不可达语句／恒假条件／零引用定义），第 4 类恒假守卫只作证据。
    'dead_code_max': 0,         # 确定的死代码，超过就判违规
    'dead_guard_max': None,     # 疑似死守卫，None=只报证据不计违规
}


def _rules():
    """读 config.json 的 bloat 段。缺键补默认，多余键忽略。"""
    cfg = S.read_json(C.CONFIG_PATH, {}) or {}
    r = dict(DEFAULT_RULES)
    for k, v in (cfg.get('bloat') or {}).items():
        if not k.startswith('_') and k in DEFAULT_RULES:
            r[k] = v
    return r


def rules():
    """对外的一份：保洁页要显示「规则对实测」，读的必须是同一份。

    另抄一遍合并逻辑就等于第二份真源——改了 config 只生效一处的那种错，
    在这套东西里已经出过一次了。
    """
    return _rules()

RE_MAIN_GUARD = re.compile(r'^if[ \t]+__name__[ \t]*==[ \t]*[\'"]__main__[\'"]', re.M)
RE_ADD_PARSER = re.compile(r'\.add_parser\(')
RE_ROUTE = re.compile(r'@\w*\.(?:route|get|post|put|delete)\(', re.M)
RE_CRON = re.compile(r'(?:crontab|schedule|rrule|RRULE)', re.I)
# JS/TS 的入口与路由：口径与 Python 对齐，否则纯前端项目「功能点 0 个」，
# 每个功能点平均行数会除零。
RE_JS_MAIN = re.compile(r'require\.main\s*===?\s*module|import\.meta\.main', re.M)
RE_JS_ROUTE = re.compile(r'''\.(?:get|post|put|delete|patch)\s*\(\s*['"][/]''', re.M)


def _code_stats(root):
    items, partial = S.collect_src(root)
    files = len(items)          # 口径与其它线一致：收进来的都算，空文件行数记 0
    py_n = sum(1 for e in items if e.get('lang', 'py') == 'py')
    lines, entries, cmds, routes, crones = 0, 0, 0, 0, 0
    per_file = []
    for e in items:
        txt = S.read_text(e['abs'])
        if not txt:
            per_file.append((e['r'], 0))
            continue
        n = txt.count('\n') + 1
        lines += n
        per_file.append((e['r'], n))
        if e.get('lang', 'py') == 'py':
            if RE_MAIN_GUARD.search(txt):
                entries += 1
            cmds += len(RE_ADD_PARSER.findall(txt))
            routes += len(RE_ROUTE.findall(txt))
        else:
            if RE_JS_MAIN.search(txt):
                entries += 1
            routes += len(RE_JS_ROUTE.findall(txt))
        if RE_CRON.search(txt):
            crones += 1
    per_file.sort(key=lambda x: -x[1])
    return {
        'files': files, 'py_files': py_n, 'js_files': files - py_n,
        'lines': lines, 'partial': partial,
        'entries': entries, 'cli_cmds': cmds, 'routes': routes, 'cron_files': crones,
        'top': per_file[:8],
    }


def _artifact_stats(root):
    rows = S.collect_all(root)
    code_b = art_b = 0
    art_n = 0
    for _r, suf, size in rows:
        if suf in S.SRC_SUFFIX:          # py/js/ts 都算代码，不算产物
            code_b += size
        elif suf in S.ARTIFACT_SUFFIX:
            art_b += size
            art_n += 1
    return {'code_bytes': code_b, 'artifact_bytes': art_b, 'artifact_files': art_n,
            'total_files': len(rows)}


def _deps(root):
    n = 0
    req = Path(root) / 'requirements.txt'
    if req.exists():
        for ln in S.read_text(req).splitlines():
            ln = ln.strip()
            if ln and not ln.startswith('#'):
                n += 1
    pj = Path(root) / 'package.json'
    if pj.exists():
        d = S.read_json(pj, {}) or {}
        n += len(d.get('dependencies') or {}) + len(d.get('devDependencies') or {})
    pyproject = Path(root) / 'pyproject.toml'
    if pyproject.exists():
        txt = S.read_text(pyproject)
        n += len(re.findall(r'^\s*["\']?[a-zA-Z0-9_\-]+["\']?\s*[><=~]', txt, re.M))
    return n


def _prev_lines(root):
    """读同根目录上一条历史里的代码行数。**只读不写**。

    写历史统一在 lib/symptoms.py 的 run_all——两个地方各写一条，
    同一个根目录会出现「跑一次落两行」，趋势立刻变成自己跟自己比。

    兼容老格式：2026-12-07 之前的记录是 {"lines": 71489}（整数），
    之后是 {"lines": {"s1": 72}, "m": {"s2.code_lines": 71489}}。
    读的时候两种都认，不能因为格式换了就把历史全丢掉。
    """
    p = C.STATE_DIR / 'check_history.jsonl'
    key = str(Path(root).resolve()).replace('\\', '/')
    prev = None
    try:
        if p.exists():
            for ln in p.read_text(encoding='utf-8').splitlines():
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    import json
                    rec = json.loads(ln)
                except ValueError:
                    continue
                if rec.get('root') == key:
                    prev = rec
    except OSError:
        return None, None, None
    if not prev:
        return None, None, None
    old = (prev.get('m') or {}).get('s2.code_lines')
    if not isinstance(old, (int, float)):
        old = prev.get('lines') if isinstance(prev.get('lines'), (int, float)) else None
    if old is None:
        return None, None, None
    # 日均净增要按间隔折算：隔 15 天涨 5000 行和隔 1 天涨 5000 行是两回事，
    # 直接拿总差比「每日上限」会把长间隔的正常增长判成暴涨。
    try:
        days = (date.today() - date.fromisoformat(str(prev.get('at'))[:10])).days or 1
    except (ValueError, TypeError):
        days = None
    return old, prev.get('at', ''), days


def run(root):
    """跑体积膨胀这条线：代码体积与产物体积分开算。"""
    root = Path(root).resolve()
    rules = _rules()
    code = _code_stats(root)
    art = _artifact_stats(root)
    deps = _deps(root)
    features = max(1, code['entries'] + code['cli_cmds'] + code['routes'])
    lpf = code['lines'] / float(features)

    fat_limit = rules['fat_file_lines'] or 1500
    fat = [r for r, n in code['top'] if n >= fat_limit]
    huge = [r for r, n in code['top'] if n >= (rules['huge_file_lines'] or 3000)]
    prev_lines, since, days = _prev_lines(root)
    delta_lines = (code['lines'] - prev_lines) if prev_lines is not None else None

    # 产物体积占比：这个数越高，「膨胀」越不是代码问题。
    tot = art['code_bytes'] + art['artifact_bytes']
    art_ratio = (art['artifact_bytes'] / float(tot)) if tot else 0.0
    per_day = (delta_lines / float(days)) if (delta_lines is not None and days) else None

    # ---- 逐条规则判。违反的进 violations，既是证据也是工单来源。
    violations = []

    def hit(rule, now, limit, label, unit='', weight=1.0, path=''):
        violations.append({'rule': rule, 'now': now, 'limit': limit,
                           'label': label, 'unit': unit, 'weight': weight, 'path': path})

    if fat:
        hit('fat_file_lines', len(fat), fat_limit,
            tr('超行数上限的文件', 'files over the line limit'),
            tr('个', ' files'), weight=len(fat))
    if rules.get('lines_per_feature') and lpf > rules['lines_per_feature']:
        hit('lines_per_feature', round(lpf, 1), rules['lines_per_feature'],
            tr('每个功能点平均行数', 'lines per feature'),
            tr('行', ' lines'), weight=lpf / 200.0)
    if rules.get('artifact_ratio') is not None and art_ratio > rules['artifact_ratio']:
        hit('artifact_ratio', round(art_ratio, 3), rules['artifact_ratio'],
            tr('产物占总体积', 'artifacts share of total size'), '', weight=art_ratio * 2)
    if rules.get('daily_add_lines') and per_day and per_day > rules['daily_add_lines']:
        hit('daily_add_lines', round(per_day), rules['daily_add_lines'],
            tr('日均净增行数', 'net lines added per day'),
            tr('行', ' lines'), weight=per_day / 100.0)
    if rules.get('code_lines_budget') and code['lines'] > rules['code_lines_budget']:
        hit('code_lines_budget', code['lines'], rules['code_lines_budget'],
            tr('代码总行数', 'total code lines'),
            tr('行', ' lines'), weight=code['lines'] / 10000.0)

    # 死代码：写得出来、永远不会执行的那部分（2026-12-11 用户令）。
    # s2_deadcode 自己判不了「该不该留」，只判「跑不跑得到」；
    # 疑似死守卫（D 类）默认只作证据，因为「全仓没有产出这个值」有时是
    # 外部系统送进来的（券商回报的 status 之类），机器分不清。
    from symptoms import s2_deadcode as DC
    dc = DC.scan(root)
    dc_n, dc_ev = DC.summarize(root, dc)
    dc_total = dc_n['unreachable'] + dc_n['const_false'] + dc_n['dead_defs']
    if rules.get('dead_code_max') is not None and dc_total > rules['dead_code_max']:
        hit('dead_code_max', dc_total, rules['dead_code_max'],
            tr('死代码', 'dead code'), tr(' 处', ' places'), weight=dc_total / 5.0)
    if rules.get('dead_guard_max') is not None and dc_n['dead_guard'] > rules['dead_guard_max']:
        hit('dead_guard_max', dc_n['dead_guard'], rules['dead_guard_max'],
            tr('疑似恒假守卫', 'guards that are probably never true'),
            tr(' 处', ' places'), weight=dc_n['dead_guard'] / 10.0)

    # 评分：超标规则条数是主项。曲线从 thresholds 读，不写死 0/5。
    from symptoms import thresholds as T
    t_rule, f_rule = T.curve('s2_rules')
    score = S.line_score(len(violations), t_rule, f_rule)

    ev = []
    for r, n in code['top'][:5]:
        if n >= fat_limit:
            ev.append(S.ev(tr('单文件 %d 行（上限 %d）', 'single file %d lines (limit %d)') % (n, fat_limit),
                           path=r, kind='fat_file', weight=n / 1000.0))
    for v in violations:
        if v['rule'] == 'fat_file_lines':
            continue                      # 上面已按文件逐条报过
        ev.append(S.ev(tr('%s %s%s 超过规则上限 %s%s',
                          '%s: %s%s over the limit of %s%s')
                       % (v['label'], v['now'], v['unit'], v['limit'], v['unit']),
                       path=v['path'], kind='rule_violation', weight=v['weight']))
    if art_ratio > 0.8:
        ev.append(S.ev(tr('产物体积占 %.0f%%，膨胀主要不是代码问题（%s）',
                          'artifacts are %.0f%% of total size — the bloat is not in the code (%s)')
                       % (art_ratio * 100, _mb(art['artifact_bytes'])),
                       kind='artifact_dominant', weight=art_ratio))
    ev.extend(dc_ev)

    summary = tr(
        '代码 %d 个源文件（py %d／js·ts %d）／%d 行，'
        '功能点 %d 个（入口 %d＋子命令 %d＋路由 %d），'
        '平均每个功能 %.0f 行；依赖 %d 个；产物 %s 占总体积 %.0f%%',
        '%d source files (py %d / js·ts %d), %d lines; '
        '%d features (%d entry points + %d subcommands + %d routes), '
        '%.0f lines per feature; %d dependencies; artifacts %s, %.0f%% of total size'
    ) % (code['files'], code['py_files'], code['js_files'], code['lines'],
         features, code['entries'],
         code['cli_cmds'], code['routes'], lpf, deps,
         _mb(art['artifact_bytes']), art_ratio * 100)
    if delta_lines is not None:
        summary += tr('；较 %s 增加 %+d 行', '; since %s, %+d lines') % (since, delta_lines)
        if per_day is not None:
            summary += tr('（日均 %+.0f 行）', ' (%+.0f/day)') % per_day
    summary += tr('；规则 %d 条，超标 %d 条', '; %d rules, %d over the limit') % (len([k for k in rules if rules[k] is not None]), len(violations))
    if fat:
        summary += tr('；%d 个文件超过 %d 行', '; %d files over %d lines') % (len(fat), fat_limit)
    if dc_total:
        summary += tr('；死代码 %d 处（不可达 %d／恒假条件 %d／零引用定义 %d）',
                      '; %d places of dead code (unreachable %d / always-false %d / '
                      'zero-reference defs %d)') % (
            dc_total, dc_n['unreachable'], dc_n['const_false'], dc_n['dead_defs'])
    if dc_n['dead_guard']:
        summary += tr('；疑似恒假守卫 %d 处待人工确认',
                      '; %d guards that are probably never true, awaiting a human') % \
            dc_n['dead_guard']

    return S.result(
        's2', tr('膨胀', 'Bloat'),
        tr('比它该有的大了几倍', 'several times bigger than it should be'), score, summary,
        metrics={
            'code_files': code['files'], 'code_lines': code['lines'],
            'py_files': code['py_files'], 'js_files': code['js_files'],
            'features': features, 'lines_per_feature': round(lpf, 1),
            'deps': deps, 'fat_files': len(fat), 'huge_files': len(huge),
            'artifact_bytes': art['artifact_bytes'], 'code_bytes': art['code_bytes'],
            'artifact_ratio': round(art_ratio, 3),
            'delta_lines': delta_lines, 'per_day': per_day,
            'rule_violations': len(violations), 'partial': code['partial'],
            'dead_code': dc_total, 'dead_unreachable': dc_n['unreachable'],
            'dead_const_false': dc_n['const_false'], 'dead_defs': dc_n['dead_defs'],
            'dead_guard': dc_n['dead_guard'],
        },
        evidence=ev,
        # fat_file 的 now 是「几个文件」、limit 是「多少行」，两者不同量纲，
        # 直接并排会写成「3 > 1500」。这类规则的目标是 0 个超标文件。
        gaps=[({'metric': v['rule'], 'now': v['now'], 'target': 0,
                'label': v['label'] + tr('（上限 %d 行）', ' (limit %d lines)') % v['limit']}
               if v['rule'] == 'fat_file_lines' else
               {'metric': v['rule'], 'now': v['now'], 'target': v['limit'],
                'label': v['label']}) for v in violations])


def _mb(n):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return '%.1f%s' % (n, unit) if unit != 'B' else '%d%s' % (n, unit)
        n /= 1024.0
    return '%d B' % n
