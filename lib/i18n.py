"""输出语言。

为什么不用 key 表（`t('s1.summary')`）：key 表会漂。改一句中文，key 忘了改，
英文照旧、中文变了，两份输出从此对不上，而没人会去比对它们。双参写法
`tr('中文', 'English')` 把两份文本放在同一行，改一句必须看见另一句——
漂不了，因为它在眼前。

代价是每个输出点都要多写一个参数。这是刻意的：翻译不是一次性的翻译工作，
是每次改文案时的持续义务，成本必须落在改文案的那一刻，不能挪到别处。

缺英文时回退中文，不抛错——半句中文比整段崩掉好，但 `tools/i18n_audit.py`
会把每一处漏掉的中文指出来，所以「回退」不会变成默认状态。
"""

import os

# zh / en。模块级变量，因为输出点散在六条线里，每个都传参不现实。
LANG = 'zh'

ZH = 'zh'
EN = 'en'
KNOWN = (ZH, EN)


def set_lang(lang):
    """设定语言。返回实际生效的值，非法值当没设。"""
    global LANG
    v = (lang or '').strip().lower()
    # en-US / en_US / EN 都认，人不会照着文档写
    v = v.replace('_', '-').split('-')[0]
    if v in KNOWN:
        LANG = v
    return LANG


def from_env():
    """命令行没指定时看环境变量。CI 里想固定英文，设 GOV_LANG=en 就行。"""
    return set_lang(os.environ.get('GOV_LANG'))


def is_en():
    return LANG == EN


def tr(zh, en=None):
    """按当前语言取模板。

    返回的是模板不是成品：调用方在后面接 `%` 或 `.format`，因为参数化方式
    各语言可以不同（中文「3 处长函数」、英文「3 long functions」），把参数
    拼进去再翻译就翻不动了。
    """
    if LANG == EN and en is not None:
        return en
    return zh


def pl(n, word, plural=None):
    """英文单复数。中文不需要，所以只在英文模板里用。"""
    if LANG != EN:
        return word
    if n == 1:
        return word
    return plural or (word + 's')
