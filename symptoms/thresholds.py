# -*- coding: utf-8 -*-
"""六条症状线 · 阈值与权重的唯一读取口。

为什么单开一层：
  2026-12-07 之前，同一个「可调数字」有两种活法——膨胀规则进了 config.json，
  其余全写死在各自的 py 里（GRADE 分档、WEIGHTS 权重、line_score 的 good/bad、
  长函数 80 行、深嵌套 4 层……）。同一件事两套做法，调一次要改代码、
  改完还得记得重打包，实际上等于不能调。

  现在一律走这里：DEFAULTS 是「配置丢了也能跑」的兜底，不是第二份真源。
  运行时以 config.json 的 check 段为准，缺哪个键才用兜底值。

分层原则：
  weights    六条线在总分里占多少 —— 团队口径，改一次要开会
  grade      分数怎么翻译成人话 —— 展示口径
  curve      指标怎么压成 0..100 —— 打分曲线，good 给 100、bad 给 0
  thresholds 具体判多少算超标 —— 日常旋钮，最常动
  ticket     出单与复活的规则

  bloat 段不在这里：它在保洁页有 UI、有流水，单独一套（config.json 的 bloat）。
"""
from __future__ import annotations

import json
from pathlib import Path

from lib.i18n import tr

CONFIG_PATH = Path(__file__).resolve().parent.parent / 'config.json'

# 档位名的英文。不放进 config 的 grade 里，是因为老的 config 只有两列，
# 加第三列会让所有人手上的配置文件突然变成「格式不对」；查表则新旧都能跑，
# 而且 config 里想改英文时，第三列仍然优先。
GRADE_EN = {  # i18n: ok —— 中文档位名到英文的映射，反向查表用
    '健康': 'healthy',
    '尚可': 'fair',
    '有病灶': 'showing symptoms',
    '病重': 'badly off',
    '在烂': 'falling apart',
}

DEFAULTS = {
    'weights': {'s1': 0.28, 's3': 0.28, 's2': 0.17, 's6': 0.17, 's5': 0.10},
    # i18n: ok —— 档位中文名，英文查 GRADE_EN
    'grade': [[85, '健康'], [70, '尚可'], [55, '有病灶'], [40, '病重'], [0, '在烂']],

    # 打分曲线：target 是「到这个值就该给满分」，floor 是「到这个值就是 0 分」。
    # 越高越好的指标（覆盖率）和越低越好的指标（问题数）用同一组字段表达，
    # 由调用方决定方向——不在配置里写方向，写了必然有人填反。
    'curve': {
        's1_dup':      {'target': 0.03, 'floor': 0.30},   # 重复率
        's1_style':    {'target': 2.0,  'floor': 25.0},   # 每千行简洁问题数
        's1_name':     {'target': 0.05, 'floor': 0.50},   # 有命名问题的文件占比
        's1_parts':    {'dup': 0.45, 'style': 0.35, 'name': 0.20},
        's2_rules':    {'target': 0,    'floor': 5},      # 超标规则条数
        's3_cover':    {'target': 0.60, 'floor': 0.10},   # 文档覆盖率
        's3_orphan':   {'target': 0.02, 'floor': 0.30},   # 孤儿占比
        # 「对不齐」到 60% 就该是 0 分：文档漂移过半的工程，文档已经不是参考物了。
        # 原来定 1.0，等于「全工程一个说明都没有才扣光」，这条线永远给不出警告。
        's3_mismatch': {'target': 0.08, 'floor': 0.60},
        's3_parts':    {'cover': 0.40, 'orphan': 0.25, 'mismatch': 0.35},
        's5_todo':     {'target': 1.0,  'floor': 12.0},   # TODO 密度／千行
        's5_swallow':  {'target': 0.5,  'floor': 8.0},    # 静默吞异常密度／千行
        's5_parts':    {'todo': 0.5, 'swallow': 0.5},
        's5_debt':     {'target': 0,    'floor': 10},      # 超期单加权
        's6_hub':      {'target': 0,    'floor': 15},      # 无保护枢纽数
    },

    'thresholds': {
        's1': {
            'long_func': 80,          # 单函数行数
            'deep_nest': 4,           # 嵌套层数
            'many_args': 7,           # 参数个数
            'long_line': 120,         # 单行字符
            'min_long_lines': 3,      # 超长行少于此数不报
            'min_shared': 3,          # 同源异名：共享函数数
            # 同名不同义：函数体最小行数。
            # 定 25 行不是为了让分好看：一个 6 行的 `jload`／`rel` 在各模块各写一份，
            # 读者不会以为它们是同一个概念，也不存在「改一处漏三处」的风险。
            # 25 行以上才有「名字一样、意思完全两样」的杀伤力（如 377 行的 collect）。
            'min_collide_lines': 25,
            'min_meaningless': 2,     # 同一空壳名出现次数
            'max_per_line': 3,        # 每条线最多出几张单
        },
        's3': {
            'silent_days': 90,
            'min_orphan_lines': 30,
            'stale_doc_days': 30,
            'min_doc_func_lines': 8,
            'cover_target': 0.60,
            'docstring_target': 0.80,
            'doc_context_chars': 24,  # 覆盖判定：文件名附近要有多少字符的描述
            'min_files': 5,           # 少于这个数只要求「有文档」，不要求逐个文件被提到
        },
        's5': {'stale_days': 30, 'todo_zero_score': 85},
        's6': {'hub_top': 10, 'min_files': 10},
        'common': {
            'max_files': 20000,
            'max_file_bytes': 2097152,
        },
    },

    'ticket': {
        'max_per_line': 3,
        # 否决过的建议：问题数涨到当时的这个倍数以上才允许复活。
        # 1.2 的意思是「多了两成」——同一个病恶化了两成，值得再看一眼；
        # 只是抖了两处，不该再弹一次。
        'reject_revive_ratio': 1.2,
    },
}


_cache = {'mtime': None, 'data': None}


def _deep_merge(base, over):
    """over 覆盖 base，只覆盖双方都有的键；over 里的未知键丢弃。

    为什么不整段替换：配置文件里少写一个键（比如只写了 s1.long_func）
    不该让同段其它阈值全丢回默认——那样一次手误就静默改了十个判据。
    """
    out = dict(base)
    for k, v in (over or {}).items():
        if k not in base:
            continue
        if isinstance(base[k], dict) and isinstance(v, dict):
            out[k] = _deep_merge(base[k], v)
        else:
            out[k] = v
    return out


def cfg():
    """合并后的配置。按 config.json 的 mtime 缓存，改完立刻生效。"""
    try:
        mt = CONFIG_PATH.stat().st_mtime
    except OSError:
        return DEFAULTS
    if _cache['mtime'] == mt and _cache['data'] is not None:
        return _cache['data']
    raw = {}
    try:
        with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
            raw = json.load(f) or {}
    except (OSError, ValueError):
        raw = {}
    data = _deep_merge(DEFAULTS, raw.get('check') or {})
    _cache['mtime'], _cache['data'] = mt, data
    return data


def get(path, default=None):
    """点路径取值：get('thresholds.s1.long_func')。取不到返回 default。"""
    cur = cfg()
    for part in path.split('.'):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def curve(name):
    """返回 (target, floor)，供 line_score 用。缺项时退化成「永远满分」。"""
    c = (cfg().get('curve') or {}).get(name) or {}
    return c.get('target', 0), c.get('floor', 0)


def weights():
    return dict(cfg().get('weights') or {})


def grade_of(score):
    """总分 → 档位。分档表从配置来，改档不重启也能生效。"""
    for row in sorted(cfg().get('grade') or [], key=lambda x: -x[0]):
        th, zh = row[0], row[1]
        # 第三列是给英文留的：config 里写了就用，没写就查内建表。
        en = row[2] if len(row) > 2 else GRADE_EN.get(zh)
        if score >= th:
            return tr(zh, en)
    return tr('在烂', GRADE_EN['在烂'])  # i18n: ok —— 查表兜底


def apply(namespace, section, mapping):
    """把 config 的 thresholds.<section>.<key> 写进 namespace 里的全局名。

    四条症状线各自在函数体里直接引用 LONG_FUNC／STALE_DAYS 这类名字，逐个改成
    参数传递只会让调用链更长、更容易漏传；配置是进程级一份，写全局最省。
    取不到或值不合法（非正整数）就保留默认——配置写坏了不能让整条线停摆。

    mapping 是 {配置键: 模块全局名}，例如 {'long_func': 'LONG_FUNC'}。
    """
    for key, name in mapping.items():
        v = get('thresholds.%s.%s' % (section, key))
        if isinstance(v, int) and not isinstance(v, bool) and v > 0:
            namespace[name] = v
