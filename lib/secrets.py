# -*- coding: utf-8 -*-
"""凭据扫描与敏感资产判定。

事中门的 `send` 动作靠这一份判「这个文件能不能外发」。独立成模块是因为
它被两个地方用：门要拦，体检也该能查。写两遍的话，迟早一处认 `.env`
一处不认，然后同一份文件两处结论相反。

判据只有两条，都不许「登记就放行」：
  敏感资产   台账、授权书、凭据文件 —— 路径本身就说明不该出去
  内容含凭据 写进文件的值按已泄漏算 —— 一旦推上去，撤回也晚了

误报是这套东西最大的敌人。一条把 `password = "your_password_here"` 判成
泄漏的规则，会让人在第三天开始无视所有报告。所以占位符词表比密钥词表更
重要，`sk-` 这类宽前缀还要额外要求上文出现凭据语境词。
"""
from __future__ import annotations

import fnmatch
import re
from pathlib import Path

from lib.i18n import tr


# ---------------------------------------------------------------- 凭据形态

# 三元组：中文名、英文名、正则。中文名同时是 _NEEDS_CONTEXT 的键，
# 所以它不能换成英文——翻译只发生在显示层（kind_label）。
SECRET_PATTERNS = [  # i18n: ok —— 中文名是内部键（_NEEDS_CONTEXT 用它），英文在第二列
    ('私钥', 'private key', re.compile(r'-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----')),
    ('AWS 访问密钥', 'AWS access key', re.compile(r'\bAKIA[0-9A-Z]{16}\b')),
    ('GitHub 令牌', 'GitHub token', re.compile(r'\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}\b')),
    ('OpenAI 风格密钥', 'OpenAI-style key', re.compile(r'\bsk-[A-Za-z0-9_\-]{20,}\b')),
    ('Slack 令牌', 'Slack token', re.compile(r'\bxox[baprs]-[A-Za-z0-9\-]{10,}\b')),
    ('Google API 密钥', 'Google API key', re.compile(r'\bAIza[0-9A-Za-z_\-]{35}\b')),
    ('Telegram 机器人令牌', 'Telegram bot token', re.compile(r'\b\d{8,10}:AA[0-9A-Za-z_\-]{33}\b')),
    ('JWT', 'JWT', re.compile(r'\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\b')),
    # `default_key`/`openai_key`/`signing_key` 这类「前缀词 + _key」的赋值式变量名，
    # 上面那些具名 pattern 一个都不命中——真实的 key 就这么挂出去过。
    # 修法只放宽**上下文词**（见 _CRED_WORD），不往词表里塞 `*_key`：
    # 赋值式只判「词形 + 长值」，否则 `cache_key = "namespace:users:list"` 这种
    # 普通值会被判成凭据，报告一天就废了。密钥形态仍由具名 pattern 负责。
    ('赋值式凭据', 'assigned credential', re.compile(
        r'''(?i)\b(?:password|passwd|secret|api[_-]?key|access[_-]?token|'''
        r'''client[_-]?secret|corpsecret|appsecret)\b\s*[:=]\s*'''
        r'''['"]([^'"\s]{12,})['"]''')),
]

KIND_EN = {zh: en for zh, en, _ in SECRET_PATTERNS}


def kind_label(k):
    """凭据形态的显示名。词表里的中文名是内部键，不能换，翻译只在这一层做。"""
    return tr(k, KIND_EN.get(k, k))

# 占位符不算凭据。这一条决定了整套检查会不会被误报淹掉：
# 配置模板里写 password = "your_password_here" 是正常的，被判成泄漏就没人再看报告了。
_PLACEHOLDER = re.compile(
    r'(?i)xxx|\*\*\*|your[_\-]?|example|placeholder|change[_\-]?me|todo|'
    r'sample|dummy|fake|redacted|bad[_-]?key|invalid|notreal|not_a_real|'
    r'none|null|^\s*<|\$\{|\{|\}')

# sk- 前缀太松：Chrome 的 TTS 引擎文件里也有 "fileId": "sk-..."。
# 真密钥一定出现在凭据语境里（apiKey / token / Bearer / Authorization），
# 所以这一类要求上文 48 字内出现凭据词，否则不算。
_NEEDS_CONTEXT = {'OpenAI 风格密钥'}   # i18n: ok —— 内部键，不显示
_CRED_WORD = re.compile(r'(?i)(?:api[_-]?key|apikey|token|secret|bearer|'
                        r'authorization|credential|password|[a-z0-9]+[_-]key)\b')

# 预筛：先用便宜的字符串包含过一道，命不中就不跑正则。
# 上万文件 × 9 条正则要两分钟；加了预筛只剩几百个真需要细看。
_SECRET_HINTS = ('sk-', 'AKIA', 'ghp_', 'gho_', 'ghs_', 'xox', 'AIza', 'eyJ',
                 'PRIVATE KEY', 'password', 'passwd', 'secret', 'api_key',
                 'apikey', 'access_token', 'client_secret', 'corpsecret', 'appsecret')

# 这些后缀的「文件名像密钥」不算数：CA 证书包也叫 cacert.pem。
# 判内容里有没有 PRIVATE KEY，而不是判扩展名。
_CERT_SUFFIX = {'.pem', '.key', '.crt'}


def _mask(val):
    """凭据只显示前四位和长度。完整值绝不进报告、不进日志、不进面板。"""
    v = str(val)
    n = len(v)
    tail = tr(f'（{n} 位）', f' ({n} chars)')
    if n <= 8:
        return '…' + tail
    return f'{v[:4]}…{tail}'


def _line_of(text, idx):
    return text.count('\n', 0, idx) + 1


def _near_cred_word(text, idx, window=48):
    return bool(_CRED_WORD.search(text[max(0, idx - window):idx]))


def scan_secrets(text, cap=4):
    """在一段文本里找凭据。返回 [{kind, line, masked}]，掩码过，可以直接进报告。"""
    if not any(h in text for h in _SECRET_HINTS):
        return []
    hits = []
    for label, label_en, pat in SECRET_PATTERNS:
        for m in pat.finditer(text):
            val = m.group(1) if m.groups() else m.group(0)
            if _PLACEHOLDER.search(val):
                continue
            if label in _NEEDS_CONTEXT and not _near_cred_word(text, m.start()):
                continue
            hits.append({'kind': label, 'line': _line_of(text, m.start()),
                         'masked': _mask(val)})
            if len(hits) >= cap:
                return hits
    return hits


def read_text(path):
    """读文本文件。二进制返回 None——不扫二进制，扫了全是噪声。"""
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return None
    if b'\x00' in raw[:2048]:
        return None
    return raw.decode('utf-8', 'replace')


# ---------------------------------------------------------------- 敏感资产

def sensitive_reason(path, sensitive, allow_export=None):
    """这个路径是不是禁止外发的资产。返回原因字符串，不是就返回 None。"""
    posix = Path(path).as_posix()
    low = posix.lower()
    for a in allow_export or []:
        aa = str(a).replace('\\', '/').rstrip('/').lower()
        if low == aa or low.startswith(aa + '/'):
            return None
    for p in (sensitive or {}).get('paths') or []:
        if low == str(p).replace('\\', '/').lower():
            return tr('敏感清单里的显式路径', 'listed explicitly as sensitive')
    name = Path(posix).name.lower()
    for g in (sensitive or {}).get('name_globs') or []:
        if fnmatch.fnmatch(name, str(g).lower()):
            return tr(f'文件名匹配 {g}', f'file name matches {g}')
    for d in (sensitive or {}).get('dirs') or []:
        dd = str(d).replace('\\', '/').rstrip('/').lower()
        if low == dd or low.startswith(dd + '/'):
            return tr('位于受保护目录', 'sits inside a protected directory')
    return None


def sensitive_file_reason(path, sensitive):
    """发行包里这个文件算不算敏感。

    证书包与私钥必须分开判：CA 证书包也叫 cacert.pem，按扩展名一刀切会天天误报，
    而误报多了以后，真的那份私钥也会被一起忽略。
    """
    why = sensitive_reason(path, sensitive, (sensitive or {}).get('allow_export'))
    if not why or Path(path).suffix.lower() not in _CERT_SUFFIX:
        return why
    try:
        head = Path(path).read_bytes()[:4096]
    except OSError:
        return why
    return why if b'PRIVATE KEY' in head else None
