# -*- coding: utf-8 -*-
"""锚点对账：让文档行号自己追上 md 的改动。

## 为什么要有这个东西

一份「事实账本」（`facts.json`）里每条断言写着 `src: path#L399`。行号是最脆
的坐标：一份文档挂几十条断言，中间插一行，几十条同时作废。文档一天改几轮，
每改一轮就甩掉一批锚点，靠人手工捡。

所以锚点不能只有行号，还要记「那句话是什么」：
  - `sha`  该行内容（折叠后）的指纹，用于全文精确定位
  - `text` 该行原文，用于内容小改后的模糊定位

三级定位，只有第四级才算真欠账：
    hit    #Lnn 还在原位、行内容指纹对得上        → 不动
    moved  行号漂了，全文按指纹找回来了          → 自动改行号
    fuzzy  句子有小改（补字、改标点），按原文找回 → 自动改行号，报一句
    lost   指纹和原文都找不到                    → 必须人工重审

## 口径三条

1. **不猜。** lost 一律留给人。猜错了比不猜更坏——账本上会多一条看着齐、
   其实指错的断言，而没人会再去核它。
2. **只改行号与锚点，不改断言内容。** `--write` 动的是 `src` 的行号和
   `md_anchor`，`id`／`value`／`status` 一个字不碰。
3. **缺口是入口，不是错误。** 文档加了规则没人补断言，账本看着全绿，实际判据
   层已经脱管。`gaps` 只报，不建单、不加闸门。

## 账本格式

```json
{"facts": [
  {"id": "F-001", "src": "$ROOT/docs/RULES.md#L12", "src_value": "1200",
   "md_anchor": {"sha": "ab12…", "text": "单文件上限 1200 行", "at": "2026-12-11 09:00"},
   "status": "active"}
]}
```

`src` 里的变量按 `scope.json` 的 `variables` 展开（`$ROOT` 等）。没有变量表
就原样当路径——单仓库项目不需要它。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from lib import common as C
from lib import mdanchor
from lib.i18n import tr

# 判据句的形态：含阈值或强制词。用来认出「这份文档该有锚点」，
# 不是用来判对错——真正的判定在线路里，这里只挑欠账入口。
_RULE_WORDS = re.compile(  # i18n: ok
    r"(必须|不得|一律|禁止|上限|下限|阈值|不低于|不超过|≥|≤"
    r"|\bmust\b|\bnever\b|\bforbidden\b|\bthreshold\b|\bmax(?:imum)?\b"
    r"|\bmin(?:imum)?\b|\bat most\b|\bno less than\b)")

# 不是判据形态的 md：日档、归档、镜像、日志、记忆。扫进来只是噪音。
_SKIP_PARTS = ("/archive/", "/archived/", "/logs/", "/_bak", "/build/",
               "/memory/", "/node_modules/", "/.git/", "/runs/", "/tmp/")
# 判据文档的形态：README／SKILL／references／规格·契约·清单·手册。
_RULE_DOC_NAMES = ("readme.md", "skill.md", "agents.md", "contributing.md")
_RULE_DOC_WORDS = ("规格", "契约", "checklist", "runbook", "手册", "policy",  # i18n: ok
                   "rules", "spec", "contract")


def _variables(scope_path=None):
    """变量表。读不到就空表——单仓库项目用不上变量。"""
    if not scope_path:
        return {}
    return mdanchor.scope_variables(scope_path)


def _expand(path, variables):
    """`$ROOT/x` → 绝对路径。长名优先，避免 `$ROOT` 先吃掉 `$ROOTX`。"""
    s = str(path or "")
    for name in sorted(variables or {}, key=len, reverse=True):
        s = s.replace("$" + name, str(variables[name]))
    return s


def _lines(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None


def _now():
    from datetime import datetime
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def load_facts(path):
    """读账本。读坏了当场炸——账本坏了当空，等于把整层的欠账抹成绿灯。"""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"facts": []}
    except ValueError as exc:
        raise SystemExit(tr("!! 账本读不了：%s（%s）", "!! cannot read the ledger: %s (%s)")
                         % (path, exc))


def reconcile(doc, facts_path, variables=None, init=False, write=False):
    """逐条定位并（可选）自愈。返回 (统计, 移动清单, 待人工清单)。"""
    variables = variables if variables is not None else {}
    facts = [f for f in (doc.get("facts") or []) if f.get("status") != "retired"]
    stat = {"total": 0, "hit": 0, "moved": 0, "fuzzy": 0, "lost": 0,
            "no_src": 0, "missing_file": 0}
    lost, moved = [], []

    for f in facts:
        src = f.get("src")
        if not src:
            stat["no_src"] += 1
            continue
        stat["total"] += 1
        path, n = mdanchor.split_src(src)
        abs_p = _expand(path, variables) if path else ""
        lines = _lines(abs_p) if abs_p else None
        if lines is None:
            stat["missing_file"] += 1
            lost.append((f.get("id"), src,
                         tr("文件读不到：%s", "cannot read the file: %s") % abs_p))
            continue

        old = f.get("md_anchor")
        if not isinstance(old, dict):
            old = {}
        cur_sha = old.get("sha")
        # 老字段 `anchor` 是「基准句原文」的纯字符串。它不是行内容指纹，
        # 只能当模糊定位的备料——不能当锚点的真身。
        old_text = f.get("anchor") if isinstance(f.get("anchor"), str) else ""
        cur_text = old.get("text") or old_text
        if not cur_sha and n and 0 < n <= len(lines):
            # 没有锚点：先按当前行号取一句当锚（init 用它建立基线）
            cur_sha = mdanchor.line_sha(lines[n - 1])
            cur_text = lines[n - 1].strip()

        got, level, note = mdanchor.locate(
            lines, line_no=n, sha=cur_sha, text=cur_text,
            value=f.get("src_value"))

        if level == "lost":
            stat["lost"] += 1
            lost.append((f.get("id"), src, note))
            continue
        stat[level] += 1
        if level != "hit":
            moved.append((f.get("id"), n, got, level, note))

        if write or init:
            # 自愈：行号改成实际位置；锚点按新行重建。fuzzy 命中说明句子改过，
            # 不重建的话下次还要再模糊一遍，永远停不到 hit 上。
            f["src"] = mdanchor.join_src(path, got)
            if level in ("moved", "fuzzy") or not f.get("md_anchor"):
                f["md_anchor"] = mdanchor.make_anchor(lines[got - 1], at=_now())

    if write or init:
        Path(facts_path).write_text(
            json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8", newline="\n")

    return stat, moved, lost


def _is_rule_doc(md: Path):
    """这份文档像不像「会被拿去判」的那类。记忆档、事故归因里也有「必须」，
    但那是记述不是判据——它们不承担判定，补断言没有意义。"""
    name = md.name.lower()
    if name in _RULE_DOC_NAMES:
        return True
    if "/references/" in md.as_posix().replace("\\", "/").lower():
        return True
    return any(k in name for k in _RULE_DOC_WORDS)


def _load_catalog(variables=None):
    """名册：哪几份文档才算「该挂断言」的真源。

    为什么要有名册（2026-12-12 从内部版同步过来的口径）：
      「扫出来的像判据的句子」和「人挑出来该管的文档」从来不是同一批。按形态扫，
      份数总是偏多——`references/` 下的取证快照、写给自己看的规格草稿都会命中，
      于是 gaps 永远报一堆「待补」，补进去又没人同意。名册把这两个口径分开：
      名册内的未挂＝真欠账，名册外的一律降级成候选池（要管它先入册）。

    文件缺失或读坏一律返回 None——那就退回按形态判断的老行为，不能因为
    没有名册就报「零欠账」。

    格式（`catalog.json`，与 criteria.json 同级）：
      {"groups": [{"name": "规则", "docs": ["docs/RULES.md", "$ROOT/SPEC.md"]}]}
    """
    p = C.GOV_HOME / 'catalog.json'
    if not p.is_file():
        return None
    try:
        d = json.loads(p.read_text(encoding='utf-8')) or {}
    except (OSError, ValueError):
        return None
    out = {}
    for g in d.get('groups') or []:
        for rel in (g or {}).get('docs') or []:
            try:
                p = Path(_expand(rel, variables))
            except (ValueError, TypeError, OSError):
                continue
            # 相对路径按本文件所在目录解析：catalog 与 criteria.json 同级，
            # 写 `docs/RULES.md` 就是「治理器旁边的 docs/RULES.md」。别的工程
            # 要么写绝对路径，要么用 scope 里的 `$ROOT` —— 猜工程根会把名册
            # 指到不相干的目录上去，比报「文件缺失」更坏。
            if not p.is_absolute():
                p = C.GOV_HOME / p
            out[p.as_posix()] = rel
    return out


def gaps(doc, variables=None, areas=None):
    """整份没有锚点、却满是判据句的文档。

    分母要能自己说话：不给分母，「盘上有一千份 md 只盖了几份」这种结论
    就永远是拿毛数除出来的假指标。

    有 `catalog.json` 时另给一层账：名册内待补（真欠账）／名册外候选池／
    名册列了但文件不在。看不懂的三类先在文件里说清，不要用「待补」一个词盖住。
    """
    variables = variables if variables is not None else {}
    out = {"suspect_no_anchor": [], "catalog_pending": [], "out_of_catalog": [],
           "catalog_missing": [],
           "denominator": {"seen": 0, "anchored": 0, "skip_dir": 0,
                           "skip_date": 0, "skip_shape": 0, "rule_docs": 0,
                           "catalog": 0, "catalog_anchored": 0}}
    anchored = set()
    for f in doc.get("facts") or []:
        if not f.get("src") or f.get("status") == "retired":
            continue
        path, _ = mdanchor.split_src(f["src"])
        anchored.add(Path(_expand(path, variables)).as_posix())

    den = out["denominator"]
    date_name = re.compile(r"20\d{2}-\d{2}-\d{2}")
    for area in areas or []:
        for inc in area.get("include") or []:
            p = Path(_expand(inc, variables))
            cands = ([p] if p.is_file()
                     else (sorted(p.rglob("*.md")) if p.is_dir() else []))
            base = p if p.is_dir() else p.parent
            for md in cands:
                sp = md.as_posix()
                if not sp.lower().endswith(".md"):
                    continue
                den["seen"] += 1
                if sp in anchored:
                    den["anchored"] += 1
                    continue
                # 跳过目录只看**被扫目录以内**的路径。若拿绝对路径去比，
                # 工程本身住在 /tmp 下（CI、临时克隆）就会被整片跳过，
                # 分母变成 0 而报告一句「没有欠账」——那是把临时目录当成了垃圾。
                try:
                    low = '/' + md.relative_to(base).as_posix().lower()
                except ValueError:
                    low = sp.lower()
                if any(d in low for d in _SKIP_PARTS):
                    den["skip_dir"] += 1
                    continue
                if date_name.search(md.name):
                    den["skip_date"] += 1
                    continue
                if not _is_rule_doc(md):
                    den["skip_shape"] += 1
                    continue
                den["rule_docs"] += 1
                lines = _lines(sp)
                if not lines:
                    continue
                hit = sum(1 for ln in lines if _RULE_WORDS.search(ln))
                if hit >= 3:
                    out["suspect_no_anchor"].append((sp, hit))

    # 名册那一层：名册列出的文档才是「该挂断言」的；名册外扫到的只进候选池。
    catalog = _load_catalog(variables)
    if catalog is not None:
        den["catalog"] = len(catalog)
        for abs_path, rel in sorted(catalog.items(), key=lambda kv: kv[1]):
            if not Path(abs_path).is_file():
                out["catalog_missing"].append(rel)
                continue
            if abs_path in anchored:
                den["catalog_anchored"] += 1
            else:
                out["catalog_pending"].append(rel)
        keep, out_of = [], []
        for item in out["suspect_no_anchor"]:
            (keep if item[0] in catalog else out_of).append(item)
        out["suspect_no_anchor"] = keep
        out["out_of_catalog"] = out_of
    return out


# ---------------------------------------------------------------- 命令行

def run(args):
    """锚点对账：行号追上 md 改动；报「改了却没账本管」的缺口。"""
    what = getattr(args, 'what', None) or 'heal'
    facts = Path(getattr(args, 'facts', None) or
                 (C.GOV_HOME / '.governor' / 'facts.json'))
    scope_arg = getattr(args, 'scope', None)
    scope = Path(scope_arg) if scope_arg else None
    variables = _variables(scope) if scope else {}
    doc = load_facts(facts)

    if what == 'check':
        stat, moved, lost = reconcile(doc, facts, variables)
        print(tr('锚点对账：断言 %d 条（无 src %d，文件丢失 %d）',
                 'Anchor reconcile: %d entries (no src %d, file missing %d)')
              % (stat['total'], stat['no_src'], stat['missing_file']))
        print(tr('  hit %d ／ moved %d ／ fuzzy %d ／ lost %d',
                 '  hit %d / moved %d / fuzzy %d / lost %d')
              % (stat['hit'], stat['moved'], stat['fuzzy'], stat['lost']))
        if stat['lost'] == 0 and stat['moved'] == 0 and stat['fuzzy'] == 0:
            print(tr('  全部还在原位。', '  everything still where it was.'))
        else:
            print(tr('  要自愈：gov.py align heal --write',
                     '  to self-heal: gov.py align heal --write'))
        return 0

    if what == 'heal':
        write = bool(getattr(args, 'write', False) or getattr(args, 'init', False))
        stat, moved, lost = reconcile(doc, facts, variables,
                                       init=getattr(args, 'init', False),
                                       write=write)
        print(tr('锚点对账：断言 %d 条（无 src %d，文件丢失 %d）',
                 'Anchor reconcile: %d entries (no src %d, file missing %d)')
              % (stat['total'], stat['no_src'], stat['missing_file']))
        print(tr('  hit %d ／ moved %d ／ fuzzy %d ／ lost %d',
                 '  hit %d / moved %d / fuzzy %d / lost %d')
              % (stat['hit'], stat['moved'], stat['fuzzy'], stat['lost']))
        if moved and (getattr(args, 'verbose', False) or write):
            for fid, old, new, lv, note in moved[:40]:
                print(tr('    %-9s L%s→L%s  %s', '    %-9s L%s→L%s  %s')
                      % (lv, old or '?', new, fid))
        if lost:
            print(tr('  待人工重审（不猜）：', '  needs a human (never guessed):'))
            for fid, src, why in lost[:20]:
                print('    %s  %s  —— %s' % (fid, src, why))
        if write:
            print(tr('  已写回：%s', '  written back: %s') % facts.as_posix())
        else:
            print(tr('（只报不改盘；要自愈加 --write）',
                     '(report only; add --write to self-heal)'))
        return 1 if lost else 0

    if what == 'gaps':
        scope_doc = {}
        if scope and scope.is_file():
            try:
                scope_doc = json.loads(scope.read_text(encoding='utf-8')) or {}
            except ValueError:
                scope_doc = {}
        g = gaps(doc, variables, scope_doc.get('areas') or [])
        d = g.get('denominator') or {}
        if d:
            docs_n = d['anchored'] + d['rule_docs']
            print(tr('分母（只算会被拿去判的文档）：范围里 md %d ｜ 判据文档 %d'
                     '（已挂断言 %d ＋ 待补 %d）｜ 排除 镜像/快照目录 %d·日期产出 %d·'
                     '非判据形态 %d',
                     'Denominator (only docs that actually decide something): '
                     '%d md in scope | %d rule docs (%d anchored + %d to add) | '
                     'excluded: mirror dirs %d, dated output %d, non-rule shape %d')
                  % (d['seen'], docs_n, d['anchored'], d['rule_docs'],
                     d['skip_dir'], d['skip_date'], d['skip_shape']))
        c = d.get('catalog') or 0
        if c:
            print(tr('名册：%d 份（已挂 %d ／ 待补 %d ／ 文件缺失 %d）；名册外候选池 %d 份',
                     'Catalog: %d docs (%d anchored / %d to add / %d missing); '
                     '%d outside the catalog')
                  % (c, d['catalog_anchored'], len(g['catalog_pending']),
                     len(g['catalog_missing']), len(g['out_of_catalog'])))
            for rel in g['catalog_missing']:
                print(tr('    !! 名册列了但文件不在：%s',
                         '    !! listed but missing: %s') % rel)
            for rel in g['catalog_pending'][:20]:
                print('    %s' % rel)
            if len(g['catalog_pending']) > 20:
                print(tr('    …… 另有 %d 份', '    ... %d more')
                      % (len(g['catalog_pending']) - 20))
            for rel, cnt in sorted(g['out_of_catalog'], key=lambda x: -x[1])[:5]:
                print(tr('    候选 %3d 句  %s', '    candidate %3d lines  %s')
                      % (cnt, rel))
            if g['out_of_catalog']:
                print(tr('    （名册外的要管它先入册：catalog.json；不入册就只是候选）',
                         '    (to govern something outside the catalog, add it first; '
                         'otherwise it stays a candidate)'))
        else:
            print(tr('没有 catalog.json：按文档形态判断哪些该挂断言。要有名册，'
                     '参 catalog.example.json —— 名册内未挂才算真欠账。',
                     'No catalog.json: deciding by doc shape. For a roster, copy '
                     'catalog.example.json — only unanchored catalog docs count as owed.'))
        print(tr('疑似判据句、整份没锚点（%d）：',
                 'Looks like rules but has no anchors at all (%d):')
              % len(g['suspect_no_anchor']))
        for rel, cnt in sorted(g['suspect_no_anchor'], key=lambda x: -x[1])[:15]:
            print(tr('    %3d 句  %s', '    %3d lines  %s') % (cnt, rel))
        if not g['suspect_no_anchor']:
            print(tr('    （没有。注：这只说明「锚点没覆盖到」，不等于文档写对了）',
                     '    (none. Note: this only says anchors do not cover it — '
                     'not that the doc is right.)'))
        return 0

    raise SystemExit(tr('未知子命令：%s（check／heal／gaps）',
                        'unknown subcommand: %s (check / heal / gaps)') % what)
