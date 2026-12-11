# -*- coding: utf-8 -*-
"""治理器 · 公共层。

只做五件事：路径、读判据、算指纹、装 findings、落盘。
不依赖第三方库（PySide6 只有面板用）。

设计口径（2026-11-21 立）：
  - 判据是数据（criteria.json / redlines.json），官员只是执行器。
  - 官员不得自行增删判据。红线增删只在人在对话里确认后写入。
  - 每个官员的输出上限由 config.limits.to_human_max 卡住：超了就只交前 N 条，
    其余归入 folded，计入噪声账。淹没人比漏报更容易让治理器死掉。
"""
from __future__ import annotations

import fnmatch
import glob
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from lib.i18n import tr

GOV_HOME = Path(__file__).resolve().parent.parent
OFFICERS_DIR = GOV_HOME / 'officers'
CASES_DIR = GOV_HOME / 'cases'
REPORTS_DIR = GOV_HOME / 'reports'
# 状态目录可以用 GOV_STATE 挪走。为什么需要：审计要量「英文模式下还有没有中文」，
# 而工单标题、备注是人自己写的——把它们混进判定，量到的就不是工具的翻译质量，
# 而是别人数据的语言。挪到一份空状态上，量到的才是界面本身。
STATE_DIR = Path(os.environ.get('GOV_STATE') or (GOV_HOME / 'state')).expanduser()
LATEST_DIR = STATE_DIR / 'latest'
BASELINE_DIR = STATE_DIR / 'baseline'

CONFIG_PATH = GOV_HOME / 'config.json'
CRITERIA_PATH = GOV_HOME / 'criteria.json'
REDLINES_PATH = GOV_HOME / 'redlines.json'

OK, WARN, FAIL, SKIP = 'OK', 'WARN', 'FAIL', 'SKIP'
_LEVEL_RANK = {OK: 0, SKIP: 0, WARN: 1, FAIL: 2}

SKIP_DIRS = {'__pycache__', '.git', '.workbuddy', 'node_modules', '.venv', 'venv'}
SKIP_SUFFIX = {'.pyc', '.pyo', '.lock'}

# 固定展示与执行顺序：红线 → 守门 → 安全 → 测试 → 复盘 → 保洁 → 对齐 → 产品。
# 先看拦住的东西，再看卫生和文档。gov.py 与面板共用这一份，避免两处顺序不一致。
OFFICER_ORDER = ['redline', 'guard', 'security', 'tester', 'review',
                 'cleaner', 'align', 'product']


# ---------------------------------------------------------------- 读写

def load_json(path, default=None):
    """读 JSON；文件不在就返回 default，读坏了照抛——坏的配置要当场炸，不能静默当空。"""
    p = Path(path)
    try:
        return json.loads(p.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return default
    except Exception as exc:                      # 坏文件不当崩溃，交给调用方判
        if default is not None:
            return default
        raise SystemExit(tr(f'!! 读不了 {p}: {exc}', f'!! cannot read {p}: {exc}'))


def load_verdicts(path):
    """判据层（criteria／redlines／config）专用读法：缺文件算空，**读坏了当场炸**。

    为什么不能沿用 `load_json(path, {})`：那个 default 会把「文件坏了」翻成
    「清单是空的」，于是门拿到空清单就判「不在红线内」直接放行——一次手误的
    逗号就能让全部绝对红线静默失效，而门还会打 green。实测过一次：红线清单写坏
    一个 `{` 之后，`gate --action edit` 返回 ok=True，退出码 0。
    """
    return load_json(path) or {}


def save_json(path, obj):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + '.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2),
                   encoding='utf-8', newline='\n')
    tmp.replace(p)


def now_iso():
    return datetime.now().isoformat(timespec='seconds')


def today_str():
    return date.today().isoformat()


# ---------------------------------------------------------------- 指纹

def sha256_text(s: str):
    return hashlib.sha256(s.encode('utf-8')).hexdigest()


def sha256_file(path, chunk=1 << 20):
    """整文件 SHA256，分块读，大文件不吃内存。"""
    h = hashlib.sha256()
    try:
        with open(path, 'rb') as fh:
            while True:
                b = fh.read(chunk)
                if not b:
                    break
                h.update(b)
    except OSError as exc:
        return f'ERR:{exc.errno}'
    return h.hexdigest()


def _walk_files(root: Path, patterns=None):
    """遍历文件，跳过缓存目录。patterns 为 glob 列表，None 表示全部。"""
    if not root.exists():
        return
    if root.is_file():
        yield root
        return
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if Path(name).suffix.lower() in SKIP_SUFFIX:
                continue
            p = Path(dirpath) / name
            if patterns:
                if not any(p.match(g) for g in patterns):
                    continue
            yield p


def tree_hashes(root, patterns=None):
    """返回 {相对路径(posix): sha256}。root 不存在返回空字典，不抛。"""
    root = Path(root)
    out = {}
    for p in _walk_files(root, patterns):
        try:
            rel = p.relative_to(root).as_posix()
        except ValueError:
            rel = p.as_posix()
        out[rel] = sha256_file(p)
    return out


def digest(hashes: dict):
    """把 {rel: sha} 聚成一个可比较的串。"""
    h = hashlib.sha256()
    for k in sorted(hashes):
        h.update(k.encode('utf-8'))
        h.update(hashes[k].encode('utf-8'))
    return h.hexdigest()


def rel_to(root, path):
    try:
        return Path(path).relative_to(Path(root)).as_posix()
    except ValueError:
        return Path(path).as_posix()


# ---------------------------------------------------------------- 红线判定（多入口共用）

def has_glob(s):
    return any(ch in str(s) for ch in '*?[')


def path_hit(posix, entry):
    """这个路径算不算命中这条红线。

    两种形态分开判，不能混：
      通配符条目（lib/*.py）用 fnmatch —— 拿 startswith 比 "lib/*.py"
        永远配不上 "lib/tickets.py"，会让整组红线静默失效。
      具体条目用前缀关系 —— 动的是红线文件本身、红线所在目录、
        或者包含红线的上层目录，都算命中。
    """
    posix = str(posix).rstrip('/')
    q = str(entry).rstrip('/')
    if not has_glob(q):
        return posix == q or posix.startswith(q + '/') or q.startswith(posix + '/')
    if fnmatch.fnmatch(posix, q) or fnmatch.fnmatch(posix.split('/')[-1], q):
        return True
    # 动的是模式所在的目录（或它的上层），也算命中。
    # 少了这条，`gate -p src/lib` 会放行，而它要动的正是那堆受管文件。
    cut = min([q.find(c) for c in '*?[' if q.find(c) >= 0] or [len(q)])
    head = q[:cut].rsplit('/', 1)[0]
    if not head:
        return False
    return posix == head or posix.startswith(head + '/') or head.startswith(posix + '/')


def data_label(obj, fallback=''):
    """取数据对象里给人看的名字（红线组、红线条目、配对组共用）。

    英文模式优先 `label_en`，其次 `id`，最后才退回原标签——**不硬翻**人写的中文：
    替他决定怎么描述自己的项目，下次他改中文、英文就永久对不上。
    没有 label_en 就显示 id，宁可难读，也不假装翻译过。
    """
    from lib import i18n
    obj = obj or {}
    if i18n.is_en():
        return obj.get('label_en') or obj.get('id') or obj.get('label') or fallback
    return obj.get('label') or obj.get('id') or fallback


def redline_index(redlines, expand_cap=800):
    """把红线清单摊成 [(路径或模式, 标签, kind, level)]。

    守门官（事后）、事中门（gate）、面板共用这一份。三处各写一遍，
    迟早会一个认目录、一个只认文件，然后同一件事三处结论不一致。

    通配符条目同时产出两种：展开后的现存文件（精确命中），以及模式本身
    （新建的文件还没被展开到，靠模式兜住）。只展开不保留模式的话，
    往 lib/ 里新加一个文件就能绕过门——门只认封基线时见过的那些人。

    level 两级，缺省 advisory：
      absolute  改动即停，没有有效登记就拒绝（退出码 1）
      advisory  只在简报和门里提示，不拦。这类条目是「值得知道」，
                不是「不许动」——把它们当拦截用，人会连提示一起跳过。
    level 只从条目上读，不从 kind 推：配对型也可以是绝对的，禁止型也可以只是提示。
    """
    idx = []
    for gkey, group in ((redlines or {}).get('groups') or {}).items():
        label = data_label(group, gkey)
        # root 留空 = 这份清单自己所在的仓库，锚在清单文件的父目录上。
        # 写成 '.' 的话条目变成相对路径，而门拿到的是绝对路径——
        # 两者永远比不上，红线整组对事中门静默失效（门还开着，谁都能过）。
        root = group.get('root') or REDLINES_PATH.parent.as_posix()
        for item in group.get('deny') or []:
            lv = item.get('level') or 'advisory'
            name = data_label(item)
            for p in item.get('paths') or []:
                q = Path(p)
                fp = q if q.is_absolute() else Path(root) / p
                s = fp.as_posix()
                if has_glob(s):
                    for hit in glob.glob(s, recursive=True)[:expand_cap]:
                        if Path(hit).is_file():
                            idx.append((Path(hit).as_posix(), f'{label} · {name}', 'deny', lv))
                idx.append((s, f'{label} · {name}', 'deny', lv))
        for pair in group.get('pair') or []:
            lv = pair.get('level') or 'advisory'
            name = data_label(pair)
            for m in pair.get('members') or []:
                idx.append((Path(m).as_posix(), f'{label} · {name}', 'pair', lv))
    return idx


def target_stage(cfg, key):
    """工程的纳入阶段。缺省 active：老工程不会因为新增字段而变观察期。"""
    t = ((cfg or {}).get('targets') or {}).get(key) or {}
    return t.get('stage') or 'active'


def claims_registry(cfg=None):
    """读变更登记簿。路径由 config.guard.registry 决定，只有一处。"""
    cfg = cfg if cfg is not None else (load_json(CONFIG_PATH, {}) or {})
    rel = ((cfg.get('guard') or {}).get('registry') or 'state/changes.json')
    reg = load_json(GOV_HOME / rel) or {}
    return reg.get('claims') or []


def match_claim(path, claims, now_ts=None):
    """找出覆盖这个路径、且没过期的登记。多个命中取最晚的一条。"""
    now_ts = time.time() if now_ts is None else now_ts
    best = None
    for c in claims:
        exp = c.get('expires_at')
        if exp:
            try:
                if time.mktime(time.strptime(exp, '%Y-%m-%dT%H:%M:%S')) < now_ts:
                    continue
            except ValueError:
                pass
        for p in c.get('paths') or []:
            pp = Path(p).as_posix().rstrip('/')
            if path == pp or path.startswith(pp + '/'):
                if best is None or c.get('at', '') > best.get('at', ''):
                    best = c
    return best


# ---------------------------------------------------------------- findings

@dataclass
class Finding:
    level: str
    code: str
    title: str
    detail: str = ''
    refs: list = field(default_factory=list)

    def as_dict(self):
        return {'level': self.level, 'code': self.code, 'title': self.title,
                'detail': self.detail, 'refs': list(self.refs)}


class Ctx:
    """一次运行的全部上下文。官员只往 ctx 里加 finding，不直接写盘。"""

    def __init__(self, dry_run=False, verbose=False):
        self.home = GOV_HOME
        self.cfg = load_json(CONFIG_PATH, {}) or {}
        self.criteria = load_json(CRITERIA_PATH, {}) or {}
        self.redlines = load_json(REDLINES_PATH, {}) or {}
        self.dry_run = dry_run
        self.verbose = verbose
        self.stamp = now_iso()
        self.findings = []
        self.metrics = {}
        self.notes = []

    # --- 记录
    def add(self, level, code, title, detail='', refs=None):
        self.findings.append(Finding(level, code, title, detail, refs or []).as_dict())
        return self

    def ok(self, code, title, detail='', refs=None):
        return self.add(OK, code, title, detail, refs)

    def warn(self, code, title, detail='', refs=None):
        return self.add(WARN, code, title, detail, refs)

    def fail(self, code, title, detail='', refs=None):
        return self.add(FAIL, code, title, detail, refs)

    def skip(self, code, title, detail=''):
        return self.add(SKIP, code, title, detail)

    def metric(self, **kv):
        self.metrics.update(kv)
        return self

    def note(self, text):
        self.notes.append(text)
        return self

    def take(self):
        f, self.findings = self.findings, []
        return f

    # --- 目标
    def target_root(self, key):
        t = (self.cfg.get('targets') or {}).get(key) or {}
        root = t.get('root')
        return Path(root) if root else None

    def target_label(self, key):
        t = (self.cfg.get('targets') or {}).get(key) or {}
        return t.get('label') or key

    def target_stage(self, key):
        """onboarding = 导入观察期：官员只报不阻断，凭据泄漏除外。"""
        return target_stage(self.cfg, key)


def status_of(findings):
    """一次运行的判定等级。全部跳过时返回 SKIP，不返回 OK。

    SKIP 与 OK 在排序上同秩（都不阻断），但**不是一回事**：没跑没法说「守住了」。
    混成 OK，缺实现的官就会在日报里显示「通过」——那是最坏的一种绿灯。
    """
    levels = {f.get('level') for f in findings}
    if levels and levels == {SKIP}:
        return SKIP
    rank = 0
    for f in findings:
        rank = max(rank, _LEVEL_RANK.get(f.get('level'), 0))
    return {0: OK, 1: WARN, 2: FAIL}[rank]


def summarise(findings):
    """把一次运行的发现项压成一句人话：几条 FAIL、几条 WARN。"""
    n = {OK: 0, WARN: 0, FAIL: 0, SKIP: 0}
    for f in findings:
        n[f.get('level', OK)] = n.get(f.get('level', OK), 0) + 1
    bits = []
    if n[FAIL]:
        bits.append(tr(f'{n[FAIL]} 项失败', f'{n[FAIL]} failed'))
    if n[WARN]:
        bits.append(tr(f'{n[WARN]} 项警告', f'{n[WARN]} warned'))
    if not bits and n[SKIP]:
        # 全是跳过时说「跳过」，不说「无异常」：没跑和跑过没问题是两件事，
        # 混成一句会让人以为这条判据守住了。
        bits.append(tr(f'{n[SKIP]} 项跳过', f'{n[SKIP]} skipped'))
    if not bits:
        bits.append(tr('无异常', 'nothing wrong'))
    return tr('，', ', ').join(bits)


# ---------------------------------------------------------------- 子进程

def _exec(argv, cwd=None, timeout=900, env_extra=None):
    """起一个进程。返回 (rc, stdout+stderr)。编码统一 utf-8，容错。"""
    env = os.environ.copy()
    env['PYTHONIOENCODING'] = 'utf-8'
    env['PYTHONUTF8'] = '1'
    if env_extra:
        env.update({k: str(v) for k, v in env_extra.items()})
    cmd = [str(a) for a in argv]
    try:
        p = subprocess.run(cmd, cwd=str(cwd) if cwd else None, env=env,
                           capture_output=True, timeout=timeout)
        out = decode_out(p.stdout)
        err = decode_out(p.stderr)
        return p.returncode, (out + ('\n' + err if err.strip() else '')).strip()
    except subprocess.TimeoutExpired:
        return 124, tr(f'! 超时 {timeout}s: {" ".join(cmd)}',
                       f'! timed out after {timeout}s: {" ".join(cmd)}')
    except Exception as exc:
        return 125, tr(f'! 起不来: {exc}', f'! could not start: {exc}')


def decode_out(buf):
    """把子进程的字节翻成文本：先严格 utf-8，解不动再退 gbk，最后才带替换符。

    第一层是正常路径：_exec 起的子进程带着 PYTHONUTF8=1，说的是 utf-8。
    第二层留给不受我们管的程序——批处理、别家解释器、别人的 exe、以及面板
    自己用 QProcess 起的进程（它不走 _exec，环境得自己补）。Windows 上 stdout
    是管道时 Python 按本地代码页编码，中文系统就是 cp936；一律按 utf-8 解，
    整屏中文就成替换符。

    先严格解、失败再退，比直接 e.replace 强：替换符一旦写进文本，原文就再也
    判不出来了。
    """
    raw = bytes(buf or b'')
    if not raw:
        return ''
    for enc in ('utf-8', 'gbk'):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode('utf-8', 'replace')


def run_sub(args, cwd=None, timeout=900, env_extra=None):
    """跑子命令（当前解释器 + 参数）。返回 (rc, stdout+stderr)。"""
    return _exec([sys.executable] + [str(a) for a in args], cwd, timeout, env_extra)


def split_cmd(cmdline):
    """把一行人写的命令拆成 argv。

    不能用 str.split()：路径带空格（`D:/Program Files/Python311/python.exe`）
    会被撕成两截，跑起来只报「找不到文件」，而单子上留着一条看起来正常的命令。
    posix=False 保留引号再由这里剥掉——这样 `-c "import sys; sys.exit(1)"`
    的整段代码仍是一个参数，不会被空格切开；反斜杠也不会被吞。
    """
    s = (cmdline or '').strip()
    if not s:
        return []
    try:
        parts = shlex.split(s, posix=False)
    except ValueError:              # 引号没配对的，退回老行为，至少还能跑
        return s.split()
    out = []
    for p in parts:
        if len(p) >= 2 and p[0] == p[-1] and p[0] in '"\'':
            p = p[1:-1]
        out.append(p)
    return out


_PY_ALIASES = ('python', 'python.exe', 'python3', 'python3.exe',
               'pythonw', 'pythonw.exe')


def resolve_argv(cmdline):
    """人写的命令 → 本机真正要起的 argv，连同「按什么起」的说明。

    单子上记的是给人看的一句话，不等于本机怎么起它：
      python x.py       → 当前解释器（换机器不会指着别人装的 Python）
      D:/Py311/python.exe x.py → 就用它（写死解释器，说明就要那个）
      py -3.11 x.py     → py 启动器（版本是命令的一部分，不能替）
      tools/x.py        → 当前解释器
      tools/x.bat       → cmd /c（批处理不经 shell 起不来）
      pytest            → PATH 里有就跑，没有退成 python -m pytest
    只用 argv 形式起，不交给 shell 解释：命令里的 &&、| 一律不当语法，
    免得把单子上的文字变成 shell 注入。
    """
    argv = split_cmd(cmdline)
    if not argv:
        raise ValueError(tr('空命令', 'empty command'))
    head, rest = argv[0], argv[1:]
    base = Path(head).name.lower()

    # ★2026-12-02：写死解释器的**绝对路径**要用它本身（docstring 早就这么写，
    #   实现却先按 basename 判 python.exe → 一律换成当前解释器）。本机 uv 3.11 有
    #   PySide6、系统 3.13 没有：`.../cpython-3.11.15.../python.exe app.py --selftest`
    #   被换成 3.13 去跑，rc=1，看着像金标红了，其实是解释器被顶掉。
    if base.endswith('.exe') and (os.sep in head or '/' in head) and Path(head).is_file():
        return [head] + rest, tr('按路径直接起', 'launched by path')
    if base in _PY_ALIASES:
        return [sys.executable] + rest, tr(f'当前解释器 {Path(sys.executable).name}',
                                          f'this interpreter, {Path(sys.executable).name}')
    if base in ('py', 'py.exe'):
        exe = shutil.which('py')
        if not exe:
            raise ValueError(tr('命令要用 py 启动器，但 PATH 里没有 py',
                                'the command needs the py launcher, but py is not on PATH'))
        return [exe] + rest, tr('py 启动器', 'the py launcher')
    if base.endswith(('.bat', '.cmd')):
        if not Path(head).is_file():
            raise ValueError(tr(f'找不到批处理：{head}', f'no such batch file: {head}'))
        return [os.environ.get('COMSPEC') or 'cmd.exe', '/c', head] + rest, 'cmd /c'
    if base.endswith('.py'):
        return [sys.executable, head] + rest, tr('当前解释器跑脚本',
                                                 'this interpreter running the script')
    if base.endswith('.exe'):
        if Path(head).is_file():
            return [head] + rest, tr('直接起', 'launched directly')
        found = shutil.which(head)
        if found:
            return [found] + rest, 'PATH'
        raise ValueError(tr(f'找不到可执行文件：{head}', f'no such executable: {head}'))

    found = shutil.which(head)
    if found:
        return [found] + rest, f'PATH（{found}）'
    if os.sep in head or '/' in head:
        raise ValueError(tr(f'找不到可执行文件：{head}', f'no such executable: {head}'))
    return ([sys.executable, '-m', head] + rest,
            tr(f'当前解释器的 -m {head}', f'this interpreter, -m {head}'))


def run_cmd(cmdline, cwd=None, timeout=900, env_extra=None):
    """跑一条人写的命令。返回 (rc, 输出, 实际起法说明)。

    与 run_sub 的区别：run_sub 只认「当前解释器 + 参数」，所以回归命令里写
    pytest、批处理、别的解释器全都起不来，只能写成 `python xxx.py`。
    这里按命令头的形状决定怎么起，单子上仍写人话。
    """
    try:
        argv, how = resolve_argv(cmdline)
    except ValueError as exc:
        return 126, tr(f'! 起不来：{exc}', f'! could not start: {exc}'), ''
    rc, out = _exec(argv, cwd, timeout, env_extra)
    return rc, out, how


# ---------------------------------------------------------------- 落盘

def officer_meta(ctx, key):
    return (ctx.cfg.get('officers') or {}).get(key) or {}


def officer_name(ctx, key):
    card = (ctx.criteria.get('officers') or {}).get(key) or {}
    return card.get('name') or officer_meta(ctx, key).get('name') or key


def write_result(key, name, findings, metrics=None, notes=None,
                 started=None, elapsed=0.0, dry_run=False):
    """落一次运行的结果（json + md + latest 指针），顺手挑出要给人看的几条。"""
    limit = int(((load_json(CONFIG_PATH, {}) or {}).get('limits') or {})
                .get('to_human_max', 5))
    ordered = sorted(findings, key=lambda f: -_LEVEL_RANK.get(f.get('level'), 0))
    to_human = [f for f in ordered if f.get('level') in (FAIL, WARN)][:limit]
    folded = len([f for f in ordered if f.get('level') in (FAIL, WARN)]) - len(to_human)

    result = {
        'officer': key,
        'name': name,
        'status': status_of(findings),
        'summary': summarise(findings),
        'stamp': now_iso(),
        'started': started or now_iso(),
        'elapsed_s': round(elapsed, 2),
        'dry_run': bool(dry_run),
        'counts': {lv: len([f for f in findings if f.get('level') == lv])
                   for lv in (OK, WARN, FAIL, SKIP)},
        'to_human': to_human,
        'folded': max(folded, 0),
        'findings': ordered,
        'metrics': metrics or {},
        'notes': notes or [],
    }

    save_json(LATEST_DIR / (f'{key}.dry.json' if dry_run else f'{key}.json'), result)
    if not dry_run:
        with open(STATE_DIR / 'history.jsonl', 'a', encoding='utf-8', newline='\n') as fh:
            fh.write(json.dumps({'officer': key, 'status': result['status'],
                                 'summary': result['summary'], 'stamp': result['stamp'],
                                 'counts': result['counts'],
                                 # 耗时进流水，复盘才拿得到「这一轮跑了多久」。
                                 # 只存 latest 的话只有最后一次，均值和最慢都算不出来。
                                 'elapsed_s': result['elapsed_s']}, ensure_ascii=False) + '\n')
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        (REPORTS_DIR / f'{today_str()}-{key}.md').write_text(
            render_md(result), encoding='utf-8', newline='\n')
    return result


_LEVEL_MARK = {OK: 'ok', WARN: 'warn', FAIL: 'fail', SKIP: 'skip'}


def render_md(result):
    """把一次运行结果渲染成日报里的那一段 markdown。"""
    lines = [f"# {result['name']} · {result['stamp'][:10]}", '',
             tr(f"- 状态：**{result['status']}** — {result['summary']}",
                f"- status: **{result['status']}** — {result['summary']}"),
             tr(f"- 耗时：{result['elapsed_s']}s", f"- took {result['elapsed_s']}s") +
             (tr('（预演，未落盘）', ' (dry run, nothing written)')
              if result.get('dry_run') else ''), '']
    metrics = result.get('metrics') or {}
    if metrics:
        lines.append(tr('## 指标', '## Metrics'))
        for k, v in metrics.items():
            lines.append(f'- {k}：{v}')
        lines.append('')
    for lv, title in ((FAIL, tr('失败', 'Failures')), (WARN, tr('警告', 'Warnings')),
                      (OK, tr('通过', 'Passed')), (SKIP, tr('跳过', 'Skipped'))):
        items = [f for f in result['findings'] if f.get('level') == lv]
        if not items:
            continue
        lines.append(f'## {title}（{len(items)}）')
        for f in items:
            lines.append(f"- `{f['code']}` {f['title']}")
            if f.get('detail'):
                for ln in str(f['detail']).splitlines():
                    lines.append(f'  - {ln}')
            for r in f.get('refs') or []:
                lines.append(tr(f'  - 依据：`{r}`', f'  - evidence: `{r}`'))
        lines.append('')
    if result.get('notes'):
        lines.append(tr('## 备注', '## Notes'))
        for n in result['notes']:
            lines.append(f'- {n}')
    return '\n'.join(lines) + '\n'


def latest(key):
    return load_json(LATEST_DIR / f'{key}.json')


def all_latest():
    """各官最近一次运行的结果，按官名索引。"""
    out = {}
    if LATEST_DIR.is_dir():
        for p in sorted(LATEST_DIR.glob('*.json')):
            if p.stem.endswith('.dry'):
                continue
            d = load_json(p)
            if d:
                out[d.get('officer') or p.stem] = d
    return out


def ensure_dirs():
    for d in (CASES_DIR, REPORTS_DIR, STATE_DIR, LATEST_DIR, BASELINE_DIR):
        Path(d).mkdir(parents=True, exist_ok=True)
