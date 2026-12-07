# -*- coding: utf-8 -*-
"""六条症状线 · 聚合、总分、趋势。

对外只有一个入口：check <路径>。它做四件事：
  跑五条检测线 → 按权重算一个总分 → 跟上次比 → 出一份建议单

为什么权重这么分：
  规范 28、漂移 28 —— 这两条是「工程腐烂」的本体，也是最容易被感知的
  膨胀 17、红线 17 —— 一个说「太大了」，一个说「边界没了」
  缺陷 10         —— 重要，但它的证据最依赖人工登记，自动化能给的有限
  调优（s4）不进总分 —— 它是动作，不是状态。把建议数量算进健康分，
  会诱导「多提建议 = 分高」这种反向激励。

总分只做一件事：让人一眼看出「该不该现在动手」。它不替代证据——
报告里分数永远排在证据后面。

权重、档位、打分曲线、各项阈值全部走 symptoms/thresholds.py，不写死在这里。

趋势（2026-12-07 加）：
  每张体检单的验收都写着「重跑 check：XX 下降」，可此前 check 根本不跟上次比——
  历史只记了行数和文件数，改完到底好没好，只能靠人回忆。
  现在每次跑完落一条完整记录（总分／各线分／关键指标），下次读同根目录的
  上一条算差，直接出「克隆 36→34（−2）」。没有对比对象就明说，不装作有趋势。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import common as C          # noqa: E402
from symptoms import common as S     # noqa: E402
from symptoms import thresholds as T  # noqa: E402

# 趋势里值得比对的指标：太细的（各类命中的分项）不比，比了只会在报告里刷屏。
# 第四列是方向：1 = 越大越好，-1 = 越小越好。
TREND_KEYS = (
    ('s1', 'clone_groups', '克隆组数', -1),
    ('s1', 'name_collisions', '同名不同义', -1),
    ('s1', 'style_issues', '简洁问题', -1),
    ('s1', 'name_files', '命名问题文件', -1),
    ('s2', 'code_lines', '代码行数', -1),
    ('s2', 'fat_files', '超预算文件', -1),
    ('s2', 'artifact_ratio', '产物占比', -1),
    ('s3', 'cover_rate', '文档覆盖率', 1),
    ('s3', 'orphans', '孤儿文件', -1),
    ('s3', 'no_docstring', '缺说明函数', -1),
    ('s3', 'stale_docs', '文档过期', -1),
    ('s5', 'swallow_total', '静默吞异常', -1),
    ('s5', 'todo_total', 'TODO 债务', -1),
    ('s6', 'coverage_rate', '红线覆盖率', 1),
)

HISTORY = C.STATE_DIR / 'check_history.jsonl'


def _lines():
    from symptoms import s1_standard, s2_bloat, s3_drift, s5_bug, s6_redline
    return [s1_standard, s2_bloat, s3_drift, s5_bug, s6_redline]


def _root_key(root):
    return str(Path(root).resolve()).replace('\\', '/')


def _read_history(key):
    """读同一根目录的历史记录，返回最后一条（最新）。"""
    if not HISTORY.exists():
        return None
    last = None
    try:
        for ln in HISTORY.read_text(encoding='utf-8').splitlines():
            ln = ln.strip()
            if not ln:
                continue
            try:
                rec = json.loads(ln)
            except ValueError:
                continue
            if rec.get('root') == key:
                last = rec
    except OSError:
        return None
    return last


def _append_history(rec):
    """落一条历史。

    10 分钟内对同一根目录重复跑，**替换**最后一条而不是追加：
    调试期连跑三次会在趋势里留下三条「自己跟自己比」的记录，
    第二天看趋势全是 0 变化，真实变化被淹掉。
    日常一天一次，走追加分支。
    """
    try:
        C.STATE_DIR.mkdir(parents=True, exist_ok=True)
        rows = []
        if HISTORY.exists():
            for ln in HISTORY.read_text(encoding='utf-8').splitlines():
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    rows.append(json.loads(ln))
                except ValueError:
                    continue
        for i in range(len(rows) - 1, -1, -1):
            if rows[i].get('root') != rec['root']:
                continue
            try:
                from datetime import datetime
                gap = (datetime.fromisoformat(rec['at'])
                       - datetime.fromisoformat(str(rows[i].get('at')))).total_seconds()
            except (ValueError, TypeError):
                gap = None
            if gap is not None and 0 <= gap < 600:
                rows[i] = rec
                with open(HISTORY, 'w', encoding='utf-8', newline='\n') as f:
                    for r in rows:
                        f.write(json.dumps(r, ensure_ascii=False) + '\n')
                return
            break
        with open(HISTORY, 'a', encoding='utf-8', newline='\n') as f:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')
    except OSError:
        pass


def _flat_metrics(results):
    """把各线 metrics 摊成一张表，供趋势比对。键带线号，避免同名互盖。"""
    out = {}
    for r in results:
        sid = r.get('id')
        for k, v in (r.get('metrics') or {}).items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out['%s.%s' % (sid, k)] = v
    return out


def _diff(prev, cur):
    """算与上一条的差。返回只含「变了」的条目，没变的不占版面。"""
    if not prev:
        return []
    out = []
    prev_m = prev.get('m') or {}
    cur_m = cur.get('m') or {}
    for sid, key, label, better in TREND_KEYS:
        k = '%s.%s' % (sid, key)
        a, b = prev_m.get(k), cur_m.get(k)
        if a is None or b is None or a == b:
            continue
        delta = b - a
        if isinstance(a, float) or isinstance(b, float):
            if abs(delta) < 0.005:      # 浮点抖动不算变化
                continue
            was, now = round(a, 3), round(b, 3)
        else:
            was, now = int(a), int(b)
        out.append({'key': k, 'label': label, 'was': was, 'now': now,
                    'delta': round(delta, 3),
                    'good': (delta * better) > 0})
    prev_l = prev.get('lines') if isinstance(prev.get('lines'), dict) else {}
    cur_l = cur.get('lines') if isinstance(cur.get('lines'), dict) else {}
    for sid in ('s1', 's2', 's3', 's5', 's6'):
        a, b = prev_l.get(sid), cur_l.get(sid)
        if a is None or b is None or a == b:
            continue
        out.append({'key': '%s.score' % sid, 'label': '%s 得分' % sid.upper(),
                    'was': a, 'now': b, 'delta': b - a, 'good': b > a})
    return out


def load_goals(root):
    """项目的目标线：`<root>/.governor/goals.json`。

    跟项目走，不跟工具走——同一个 gov.py 检查十个仓库，目标不能是同一份。
    读不到、读坏了都返回 None，退回六条线的内建目标线：没有目标的仓库
    照样能体检，只是「先做这三件」按内建阈值排序。

    目标文件长这样（人写，不是工具生成）：
        {"mission": "这个仓库三个月内要能交给别人接手",
         "scores": {"s1": 90, "s3": 95},
         "items": {"静默吞异常": 0, "docstring覆盖率": 95}}
    """
    try:
        p = Path(root).resolve() / '.governor' / 'goals.json'
        d = C.load_json(p, None)
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def run_all(root, with_suggest=True, record=True, goals=None):
    """跑六条症状线：聚合、算总分、落历史、算与上次的差。"""
    root = Path(root).resolve()
    results = []
    for m in _lines():
        try:
            results.append(m.run(root))
        except Exception as e:                       # 一条线崩了不能拖垮整份报告
            sid = getattr(m, '__name__', '?').split('.')[-1][:2]
            results.append(S.result(sid, sid, '', 0,
                                    '这条线跑挂了：%s' % str(e)[:120],
                                    metrics={'error': str(e)[:200]}))

    # 不适用的线（score is None）整条剔除，剩余权重归一化。
    # 权重表是按「六条都成立」定的，少一条还按原分母算，等于把「不归它管」
    # 当成「它考了 0 分」——3 个文件的小工具会因此永远上不了 70。
    w = T.weights()
    scored = [r for r in results if r.get('score') is not None]
    total = sum(w.get(r['id'], 0) * r['score'] for r in scored)
    wsum = sum(w.get(r['id'], 0) for r in scored) or 1
    total = round(total / wsum)
    grade = T.grade_of(total)

    out = {'root': str(root), 'score': total, 'grade': grade, 'lines': results,
           'at': C.now_iso()}

    # 趋势：先读上一条再落本条，顺序反了就成了「自己跟自己比」。
    key = _root_key(root)
    prev = _read_history(key)
    cur_rec = {
        'at': out['at'], 'root': key, 'score': total, 'grade': grade,
        'lines': {r['id']: r['score'] for r in results},
        'files': max([(r.get('metrics') or {}).get('files', 0) or 0
                      for r in results] or [0]),
        'm': _flat_metrics(results),
    }
    out['prev'] = ({'at': prev.get('at'), 'score': prev.get('score')}
                   if prev else None)
    out['changes'] = _diff(prev, cur_rec)
    if record:
        _append_history(cur_rec)

    # 落一份最新结果给面板读：保洁页要显示「规则 vs 实测」，
    # 总不能为了显示四个数再扫一遍 351 个文件。
    try:
        p = C.STATE_DIR / 'check_last.json'
        d = S.read_json(p, {}) or {}
        d[key] = {
            'at': out['at'], 'score': total, 'grade': grade,
            'changes': out['changes'],
            'lines': [{'id': r['id'], 'name': r['name'], 'score': r['score'],
                       'summary': r['summary'], 'metrics': r['metrics']}
                      for r in results],
        }
        C.STATE_DIR.mkdir(parents=True, exist_ok=True)
        with open(p, 'w', encoding='utf-8', newline='\n') as f:
            f.write(json.dumps(d, ensure_ascii=False, indent=1))
    except OSError:
        pass
    if with_suggest:
        try:
            from symptoms import s4_tune
            g = goals if goals is not None else load_goals(root)
            out['tune'] = s4_tune.run(root, lines=results, goals=g)
        except Exception as e:
            out['tune'] = {'suggestions': [], 'pool_size': 0, 'gaps': [],
                           'error': str(e)[:120]}
    return out


def git_changed(root):
    """git 里改动的 .py（已改未提交 + 未跟踪），相对路径。

    pre-commit 与「改完顺手查一下」用。拿不到 git 就返回空——不能因为
    仓库没初始化就把整份体检拖崩。
    """
    import subprocess
    try:
        p = subprocess.run(
            ['git', '-C', str(root), 'ls-files', '-m', '-o', '--exclude-standard'],
            capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return []
    if p.returncode != 0:
        return []
    return [x.strip().replace('\\', '/') for x in p.stdout.splitlines()
            if x.strip().lower().endswith('.py')]


# 这几类是「会扩散」的问题：克隆和撞名放着不管，下个月会分叉成两份不同的实现。
# 其余（超长行、无用 import、空壳名）只报不拦——pre-commit 拦得太狠，
# 人第一件事就是学会 --no-verify，然后连该拦的也一起跳过。
BLOCKING_KINDS = ('clone', 'collision', 'shadow')


def run_changed(root, paths=None):
    """只查改动文件的规范线（S1）。

    为什么只跑 S1：S2 膨胀、S3 漂移、S6 红线都是全仓指标，增量算没有意义；
    S5 缺陷要读工单池，也不是单文件能判的。改动阶段只该问一件事——
    「你这次动的东西，有没有把重复和撞名又加了一遍」。
    """
    from symptoms import s1_standard
    root = Path(root).resolve()
    paths = git_changed(root) if paths is None else paths
    py = [p for p in paths if str(p).lower().endswith('.py')]
    if not py:
        return {'paths': [], 'lines': [], 'score': 100, 'blocking': [],
                'note': '没有改动的 .py'}
    r = s1_standard.run(root, paths=py)
    blocking = [e for e in (r.get('evidence') or [])
                if e.get('kind') in BLOCKING_KINDS]
    return {'paths': py, 'lines': [r], 'score': r['score'],
            'blocking': blocking, 'note': ''}


def render_changed(rep):
    """增量体检（只查改动文件）的终端输出。"""
    o = ['']
    if not rep.get('paths'):
        o.append('  改动检查：%s' % (rep.get('note') or '没有改动的 .py'))
        o.append('')
        return '\n'.join(o)
    r = (rep.get('lines') or [{}])[0]
    o.append('  改动检查：%d 个文件，规范分 %d' % (len(rep['paths']), r.get('score', 0)))
    o.append('  ' + '-' * 76)
    for p in rep['paths'][:20]:
        o.append('    · %s' % p)
    if len(rep['paths']) > 20:
        o.append('    · …还有 %d 个' % (len(rep['paths']) - 20))
    for e in (r.get('evidence') or [])[:8]:
        o.append('  %s%s' % (e['text'][:50],
                             ('  ' + e['path']) if e.get('path') else ''))
    if rep.get('blocking'):
        o.append('')
        o.append('  !! 这几处会扩散，提交前先处理：')
        for e in rep['blocking'][:5]:
            o.append('     %s  %s' % (e['text'][:44], e.get('path') or ''))
    o.append('')
    return '\n'.join(o)


def render(report):
    """终端表格。宽度按 78 列，Windows 默认控制台不会折行。"""
    o = []
    o.append('')
    o.append('  体检 %s' % report['root'])
    o.append('  总分 %d ／ 100 · %s' % (report['score'], report['grade']))
    prev = report.get('prev')
    if prev and prev.get('score') is not None:
        delta = report['score'] - prev['score']
        o.append('  上次 %s：%d 分（%+d）' % (prev.get('at', '')[:16],
                                            prev['score'], delta))
    elif prev:
        # 老记录只记了行数和文件数，没有总分。不装作有对比，也不拿 0 顶。
        o.append('  上次 %s：当时没记总分，这次起开始记' % prev.get('at', '')[:16])
    o.append('')
    o.append('  %-4s %-6s %5s  %s' % ('', '症状', '得分', '结论'))
    o.append('  ' + '-' * 76)
    # 不适用的排最后：它没有分数，混在低分堆里会被当成「最差的一条」。
    for r in sorted(report['lines'],
                    key=lambda x: (x['score'] is None, x['score'] or 0)):
        o.append('  %-4s %-6s %5s  %s'
                 % (r['id'].upper(), r['name'],
                    '—' if r['score'] is None else r['score'],
                    _wrap(r['summary'], 54)))
        for e in (r.get('evidence') or [])[:3]:
            o.append('       · %s%s' % (_wrap(e['text'], 56),
                                        ('  ' + e['path']) if e.get('path') else ''))

    ch = report.get('changes') or []
    if ch:
        o.append('')
        o.append('  比上次')
        o.append('  ' + '-' * 76)
        for c in ch:
            mark = '改善' if c['good'] else '变差'
            o.append('  %-14s %s → %s（%+g）  %s'
                     % (c['label'], c['was'], c['now'], c['delta'], mark))
    elif prev:
        o.append('')
        o.append('  比上次：没有可比的指标变化。')

    tune = report.get('tune') or {}

    # 目标进度摆在建议前面：先看「离目标多远」，再看「先做哪件」。
    # 顺序反过来，人读到的是一堆动作，却不知道这些动作是为了什么。
    gv = tune.get('goal_view')
    if gv and gv.get('lines'):
        o.append('')
        o.append('  目标：%s' % (gv.get('mission') or '（没写 mission）'))
        o.append('  ' + '-' * 76)
        for r in gv['lines']:
            if r['now'] is None:
                now, tail = '—', '不适用'
            else:
                now = '%g' % r['now']
                tail = '达标' if r['hit'] else '还差 %g' % r['gap']
            o.append('  %-3s %-4s 现在 %-4s 目标 %-4s %s'
                     % (r['line'].upper(), r['name'], now, '%g' % r['target'], tail))
        o.append('  %d／%d 达标' % (gv['hit'], gv['total']))

    sugs = tune.get('suggestions') or []
    if sugs:
        o.append('')
        o.append('  先做这三件')
        o.append('  ' + '-' * 76)
        for i, s in enumerate(sugs, 1):
            o.append('  %d. %s' % (i, _wrap(s['action'], 70)))
            o.append('     为什么：%s' % _wrap(s['why'], 66))
            o.append('     验收：%s' % _wrap(s['accept'], 66))
            for e in s['evidence'][:2]:
                if e.get('path'):
                    o.append('     坐标：%s%s' % (e['path'],
                                                (':%d' % e['line']) if e.get('line') else ''))
    o.append('')
    return '\n'.join(o)


def _wrap(s, width):
    """按显示宽度折行：中文算 2 列。只在超宽时折一次，不做花式排版。"""
    if not s:
        return ''
    w = 0
    for i, ch in enumerate(s):
        w += 2 if ord(ch) > 127 else 1
        if w > width:
            return s[:i] + '…'
    return s
