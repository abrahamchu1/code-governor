# -*- coding: utf-8 -*-
"""工单的显示名：状态、卡点、类别、来源、官。

为什么单独一个模块：这些表是「同一个键有几种说法」的字典，和状态机本身
（谁能到谁、什么时候能关）没有关系。混在 tickets.py 里，加一个状态要翻
一千多行才找得到表；分出来以后，改显示和改流程不会互相踩。

表值统一写成 `('中文', 'English')`，两种语言放同一行。分成两张字典的话，
加一个键只改一张，另一张少一行不报错，只在页面上显示成裸键 `verifying`。
"""
from __future__ import annotations

from lib.i18n import is_en, tr  # noqa: F401  —— tr 给调用方转出

# 状态。'fixing' 叫「待修」，不是「修复中」：单子建出来就是这个态，
# 还没有人动手，说「修复中」会让人以为已经有人在改。
STATE_ZH = {  # i18n: ok —— 双列同表，取哪格由 _pick 决定
            'fixing': ('待修', 'open'),
            'verifying': ('待验', 'to verify'),
            'notaken': ('没接管', 'not taken'),
            'closed': ('已关', 'closed'),
            'wontfix': ('不修', 'wontfix')}

# 「卡在哪」。状态只说走到哪一步，说不出为什么停在那儿：
# 九张单一起显示「待修」时，「我现在就能动手」和「得等人去后台点一下」长得一样。
BLOCK_ZH = {  # i18n: ok —— 双列同表
            'ready': ('可动手', 'ready to start'),
            'review': ('等复核', 'awaiting review'),
            'external': ('等人', 'waiting on someone'),
            'rule': ('等口径', 'waiting on a ruling'),
            'record': ('等登记', 'waiting on a claim')}

# 两类工单分开看，因为处置代价不同：
#   bug  = 东西不对，不修就会出错（泄漏、漂移、假绿、未登记改动）
#   tune = 东西对但不够好（体积、可迁移性、文档、覆盖率）
KIND_ZH = {'bug': ('Bug', 'bug'), 'tune': ('调优', 'tuning')}  # i18n: ok

# 来源：每张单都必须说得清是从哪来的。
#   patrol 巡检（某官某轮）、dialog 对话（AI 助手记的）、manual 手记。
ORIGIN_ZH = {  # i18n: ok —— 双列同表
             'patrol': ('巡检', 'patrol'), 'dialog': ('对话', 'dialog'),
             'manual': ('手记', 'note'), 'review': ('复盘', 'review')}

# 官员的显示名。键是内部代号，不是给人看的。
OFFICER_ZH = {  # i18n: ok —— 双列同表
              'redline': ('红线官', 'red-line officer'),
              'guard': ('守门官', 'gate officer'),
              'security': ('信息安全官', 'security officer'),
              'tester': ('测试官', 'test officer'),
              'review': ('复盘官', 'review officer'),
              'cleaner': ('保洁官', 'cleaner'),
              'align': ('对齐官', 'alignment officer'),
              'product': ('产品官', 'product officer')}


def zh_of(pair):
    """取一对 `('中文', 'English')` 里的中文那格。

    落盘字段一律写中文：单子是长期的，语言是当下的。建单时是什么语言就写什么，
    半年后换个语言看，历史单的来源就成了半门外语。英文另存 label_en。
    """
    return pair[0] if isinstance(pair, tuple) else pair


def label_of(pair):
    """给一对 `('中文', 'English')` 取当前语言那格。已经在遍历表值时用它。"""
    if isinstance(pair, tuple):
        return pair[1] if is_en() else pair[0]
    return pair


def _pick(table, key, default=None):
    """按当前语言从双列的表里取一格。表里没有这个键就原样返回键本身。"""
    pair = table.get(key)
    if pair is None:
        return default if default is not None else key
    return label_of(pair)


def state_label(k):
    return _pick(STATE_ZH, k)


def block_label(k):
    return _pick(BLOCK_ZH, k)


def kind_label(k):
    return _pick(KIND_ZH, k)


def origin_kind_label(k):
    return _pick(ORIGIN_ZH, k)


def officer_label(k):
    return _pick(OFFICER_ZH, k or '')
