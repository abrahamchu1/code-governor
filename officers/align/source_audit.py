#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对齐官 · 第三半「真源审计」：查同一份数据有没有被造第二份。

职责（2026-11-12 用户令）：**该引用同一个真源的数据，必须引用同一个真源，不能自己再造。**

前两半问的是「页面句子 ↔ 磁盘值」「规则跑不跑得通」；这一半问的是
「同一份数据／同一段实现，是不是被复制到多个地方各自维护」。
全是机械可判的事实，不判设计好坏，不替人裁决。

  A 组（登记表 source_registry.json 驱动，结论更硬）
    A1 另起炉灶  登记的锚符号在真源以外的文件里又被定义（自己造了第二份／同名不同用途）
    A2 引用错源  代码把 forbid 级冷副本当读取源或写死成路径字面量（真源不是它）
    A3 登记过期  真源文件不在、锚符号改了名、依据句变了（先修工具自己）
    A4 分布图    锚符号在哪些文件被定义、哪些文件只引用（只摆事实）
    A5 冷副本漂移 登记为 forbid 的整目录冷副本，逐个 .py 与在用同名件比：完全相同／近似／
                  已异质。B3／B4 扫的是 scope.json 里的在用文件，结构上看不到冷副本——
                  而「照着冷副本改，改的是没人跑的那份」正是最容易出的错。
  B 组（不用登记表，自动扫在用 .py，发现级）
    B1 克隆函数  跨文件同名、函数体逐字相同的顶层函数（docstring 不参与指纹：
                  多一行说明不改变行为，2026-11-12 复核后补，否则会漏 lin_slope 这类）
    B2 克隆常量  跨文件同名、字面值相同的顶层常量
    B3 影子文件  同名且内容 sha256 完全相同的 .py 被复制到多处
    B4 近似副本  同名、内容**已经不一样**的 .py（归一化行序列相似度 ≥ 阈值）。
                  B3 只能抓「一字未改」，抓不到「改了几行」的副本——而后者才是
                  两份各自维护、随时可能再分叉的那一类（2026-11-18 用户令补）。
    B5 同源异名  文件名不同、但共享 ≥N 个逐字相同的顶层函数。整文件相似度低
                  不代表不同源：a/tree.py 与 b/count.py 整文件仅 0.22，
                  却共享 8 个一字不差的函数，也就是同一套数浪实现被抄了两份。

解码用 utf-8-sig：一批老脚本带 BOM，原来被误判成「语法解析失败」。
解析失败会记原因，并标出 3.11 的版本盲区（PEP 701 f-string，3.12+ 才可解析）。

只读：除 align/reports/ 下两份报告外不写任何文件。
退出码恒 0——它不拦任何东西、不改判定、不设闸门。
扫描范围＝`inventory.json` 的在用清单 ∪ `scope.json` 现展开的 .py（仍复用
`inventory.collect`，不另造目录扫描器）。取并集的原因：清单是快照，当天新建的文件
它没有；而 B3／B4 报的正是同名副本，漏一个文件等于整组漏报——2026-11-18 实测
两份逐字节相同的文件却没进清单，就是被这样漏掉的。差集另列 B0，不静默。

用法：
    py source_audit.py           # 全跑，出 reports/source-audit-<日期>.md 与 .json
    py source_audit.py --json    # stdout 打完整 json（仍写报告）
"""
import argparse
import ast
import copy
import difflib
import hashlib
import io
import json
import os
import re
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
try:                                     # 2026-11-21 抽出后：被审计根由 _roots 统一给
    from _align_roots import TARGET_ROOT as ROOT
except ImportError:
    ROOT = HERE.parent
REPORTS = HERE / "reports"
REGISTRY = HERE / "source_registry.json"
INVENTORY = HERE / "inventory.json"
SENTENCES = HERE / "notion" / "sentences.json"

# 只在这些「像是在读文件」的行里找冷副本路径，避免把说明句 / 注释里的
# 「_旧档-old-app-20260101/ 是冷副本，别去那查」当违规。
READ_WORDS = ("open(", "json.load", "read_text", "Path(", "import ", "load(")
MIN_FUNC_LINES = 4       # 少于 4 行的函数同名同体不值得报
MIN_CONST_LEN = 8        # 太短的常量值（0 / True / ""）同名是常态
MIN_SHADOW_BYTES = 200   # 空 __init__.py 不算影子文件
MIN_DUP_BYTES = 400      # 太短的文件逐行比没意义，同名的空壳脚本不算副本
NEAR_DUP_RATIO = 0.90    # 归一化行序列相似度 ≥ 此值即判「近似副本」（已分叉但同源）
DIVERGE_RATIO = 0.60     # 低于此值判「同名异质」：名字撞了，实现不是一回事
MIN_SHARED_FUNCS = 3     # 异名同源：共享 ≥3 个逐字相同的函数才值得报（1~2 个是多见的工具函数）
BIG_PAIR_LINES = 5000    # 两边行数合计超过这个值才退回上界估算（旧档 vs 真引擎的大文件对）
SHELL_MAX_LINES = 90     # 薄壳转发器比这个短；超过就不是转发，是有实现的文件


def is_shell(item):
    """是不是「薄壳转发」：只把实体模块的符号搬进本模块命名空间，自己没有实现。

    某次重构起 `protocol.py`、`names.py`、`indicators.py`、
    `market_charts.py` 都改成了这种形态（实体各一份，副本只转发）。
    不认出来的话，B4 会把「薄壳 vs 实体」报成「已分叉」，每周一堆噪声，
    真正该看的副本漂移反而被埋掉。
    """
    if len(norm_lines(item)) > SHELL_MAX_LINES:
        return False
    txt = "\n".join(item["lines"])
    return "spec_from_file_location" in txt and "exec_module" in txt


def norm_lines(item):
    """归一化行序列：行尾去空白、剔空行。缩进保留——缩进变了就是结构变了。

    只做这三件是因为它要判的是「同一份实现改了几行」，不是排版差异：
    换行符差异在 splitlines 里已经消化，BOM 由 utf-8-sig 解码消化。
    """
    out = []
    for ln in item["lines"]:
        s = ln.rstrip()
        if s.strip():
            out.append(s)
    return out


def near_ratio(a, b):
    """两个文件的行序列相似度。返回 (ratio, precise)。

    real_quick_ratio 是 ratio 的**上界**（只按长度算：2*min/(len_a+len_b)），
    拿它当相似度会骗人——262 行 vs 387 行的两个文件它给 0.8074，真值 0.2219。
    所以默认实算；只在两边都很大（合计 > BIG_PAIR_LINES）时才退回上界，
    并在报告里打「≈」标明未精算。
    """
    na, nb = norm_lines(a), norm_lines(b)
    if not na or not nb:
        return 0.0, False
    if len(na) + len(nb) > BIG_PAIR_LINES:
        return difflib.SequenceMatcher(None, na, nb).real_quick_ratio(), False
    return difflib.SequenceMatcher(None, na, nb).ratio(), True


def read_text(p):
    try:
        return io.open(str(p), encoding="utf-8", errors="ignore").read()
    except OSError:
        return ""


def read_json_file(p, default=None):
    t = read_text(p)
    if not t:
        return default
    try:
        return json.loads(t)
    except ValueError:
        return default


def rel(p):
    try:
        return str(Path(p).resolve().relative_to(ROOT)).replace("\\", "/")
    except (ValueError, OSError):
        return str(p).replace("\\", "/")


def scope_py_files():
    """按 scope.json 现展开在用 .py。复用 inventory.collect，不另造扫描器。

    返回 (路径 -> area, 错误)。导入失败不外抛：对齐官自己坏掉不该连累整份报告，
    但要在 B0 里写明「范围只来自快照」，让人知道这次结论偏窄。
    """
    try:
        sys.path.insert(0, str(HERE))
        import inventory as inv                    # noqa: PLC0415 同目录脚本，按需导入
        found = inv.collect_inventory(inv.load_scope())
    except Exception as e:                          # 目录读不到 / scope 写坏了
        return {}, "%s: %s" % (type(e).__name__, str(e)[:120])
    out = {}
    for p, meta in found.items():
        if not p.lower().endswith(".py"):
            continue
        ap = Path(p)
        if ap.is_file():
            out[os.path.normcase(str(ap.resolve()))] = (ap, meta.get("area", ""))
    return out, ""


def py_files():
    """在用 .py 清单元信息：inventory.json（快照）∪ scope.json（现展开）。"""
    inv = read_json_file(INVENTORY)
    if not isinstance(inv, dict) or not inv.get("files"):
        return [], "inventory.json 缺失或为空：先跑 py inventory.py", {}
    listed = {}
    for f in inv["files"]:
        if f.get("ext") != ".py":
            continue
        ap = Path(f.get("abs") or "")
        if ap.is_file():
            listed[os.path.normcase(str(ap.resolve()))] = (ap, f.get("area", ""))
    scope_map, scope_err = scope_py_files()
    meta = {
        "inventory_py": len(listed),
        "scope_py": len(scope_map),
        "in_scope_not_in_inventory": sorted(
            rel(v[0]) for k, v in scope_map.items() if k not in listed),
        "in_inventory_not_in_scope": sorted(
            rel(v[0]) for k, v in listed.items() if scope_map and k not in scope_map),
        "scope_error": scope_err,
        "inventory_at": inv.get("generated_at", ""),
    }
    merged = dict(listed)
    for k, v in scope_map.items():
        merged.setdefault(k, v)
    out = [{"abs": ap, "r": rel(ap), "area": area} for ap, area in merged.values()]
    out.sort(key=lambda x: x["r"])
    return out, "", meta


def fingerprint(node):
    """函数体归一化指纹：去掉行号/属性，保留结构；名字另存。

    docstring 要剥掉：两个函数只差一行说明，行为完全一致，算同一份实现。
    2026-11-12 复核实测 squeeze.py::lin_slope 与 trend_cont.py::lin_slope
    剥掉 docstring 后 AST 全等，旧指纹却判成两份 —— 尺子比它要量的东西还钝。
    """
    body = list(node.body)
    if body and isinstance(body[0], ast.Expr) \
            and isinstance(body[0].value, ast.Constant) \
            and isinstance(body[0].value.value, str):
        body = body[1:]
    clone = copy.copy(node)
    clone.body = body
    return hashlib.sha1(ast.dump(clone, include_attributes=False).encode("utf-8")).hexdigest()[:16]


def scan_one(entry):
    """解析一个 .py，返回顶层定义、函数/常量指纹、文件 sha。只读，不 import。"""
    p = entry["abs"]
    raw = p.read_bytes()
    # utf-8-sig：带 BOM 的老脚本否则会在第 1 行就 parse 失败
    text = raw.decode("utf-8-sig", errors="ignore")
    item = {
        "r": entry["r"], "area": entry["area"], "abs": p,
        "sha": hashlib.sha256(raw).hexdigest()[:16],
        "bytes": len(raw), "lines": text.splitlines(),
        "defs": defaultdict(list), "funcs": [], "consts": [], "cold": [],
        "parse_error": None,
    }
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError) as e:
        msg = getattr(e, "msg", "") or str(e)
        if "f-string expression part cannot include a backslash" in msg:
            why = "3.11 版本盲区：PEP 701 f-string，需 3.12+ 才能解析（文件本身能跑）"
        elif isinstance(e, SyntaxError):
            why = "语法错误 line %s：%s" % (getattr(e, "lineno", "?"), msg[:80])
        else:
            why = "解析异常：%s" % str(e)[:80]
        item["parse_error"] = {"why": why}
        return item

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            nlines = (getattr(node, "end_lineno", node.lineno) or node.lineno) - node.lineno + 1
            fp = fingerprint(node)
            item["defs"][node.name].append({"line": node.lineno, "kind": "函数"})
            if nlines >= MIN_FUNC_LINES:
                item["funcs"].append({"name": node.name, "line": node.lineno,
                                      "fp": fp, "nlines": nlines})
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            item["defs"][name].append({"line": node.lineno, "kind": "常量"})
            try:
                value = repr(ast.literal_eval(node.value))
            except (ValueError, TypeError, SyntaxError):
                value = ""
            if len(value) >= MIN_CONST_LEN:
                item["consts"].append({"name": name, "line": node.lineno, "value": value})
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            item["defs"][node.target.id].append({"line": node.lineno, "kind": "常量"})
    return item


def group_across(items, keyfn):
    """按指纹把跨 ≥2 个不同文件的实现聚成一组。"""
    buckets = defaultdict(list)
    for it in items:
        for rec in it["_src"]:
            buckets[keyfn(rec)].append({"file": it["r"], "line": rec["line"], **rec.get("extra", {})})
    out = []
    for key, rows in buckets.items():
        files = sorted({x["file"] for x in rows})
        if len(files) >= 2:
            out.append({"key": key, "files": files, "rows": rows})
    return sorted(out, key=lambda x: (-len(x["files"]), str(x["key"])))


def scope_obj():
    """现读 scope.json。失败返回 {}，冷副本比对退化为「按 global_exclude 的常用名排除」。"""
    try:
        sys.path.insert(0, str(HERE))
        import inventory as inv                    # noqa: PLC0415
        return inv.load_scope()
    except Exception:
        return {}


def cold_copy_drift(items, non_sources):
    """A5：forbid 级冷副本 vs 在用同名件，逐个比。

    冷副本不在 scope.json 里（它本来就不是在用代码），所以 B3／B4 扫不到它。
    但对「照着冷副本改」这类错，唯一有效的检查就是把两边逐文件比一遍：
    同名、同目录结构、内容差几个字节——那才是最像在跑的一份。
    """
    scope = scope_obj()
    excl_dirs = {d.lower() for d in (scope.get("global_exclude") or [])}
    by_name = defaultdict(list)
    for it in items:
        by_name[it["abs"].name].append(it)

    out = []
    for ns in non_sources:
        if ns.get("mode") != "forbid":
            continue
        token = (ns.get("token") or "").strip()
        if not token:
            continue
        base = ROOT / token.strip("/\\").replace("\\", "/")
        entry = {"token": token, "why": ns.get("why", ""), "base": str(base).replace("\\", "/"),
                 "exists": base.exists(), "files": [], "summary": {},
                 # 登记时已声明「目录已删」的条目：不再当「登记过期」报，但仍留在 A5 里
                 # ——forbid 的作用是拦人把该路径写回代码，跟目录在不在无关。
                 "declared_absent": ns.get("absent", "")}
        if not base.exists():
            out.append(entry)
            continue
        cold = []
        if base.is_file():
            cold = [base] if base.suffix == ".py" else []
        else:
            for cur, dirs, fns in os.walk(str(base)):
                dirs[:] = [d for d in dirs if d.lower() not in excl_dirs]
                for fn in fns:
                    if fn.endswith(".py"):
                        cold.append(Path(cur) / fn)
        for p in sorted(cold):
            cands = by_name.get(p.name) or []
            if not cands:
                entry["files"].append({"cold": rel(p), "hot": "", "status": "在用侧无同名件"})
                continue
            # 冷副本与真件通常同目录结构：先要求「路径尾对得上」，再退到「唯一同名」。
            # 不做模糊配对——把 tests/test_ui.py 配到另一个项目的 test_ui.py，
            # 报出来的 0.63 是假的，假数字比不报更坏。
            tail = rel(p)
            head = token.strip("/\\")
            if head:
                marker = "/" + head + "/"
                idx = tail.find(marker)
                if idx >= 0:
                    tail = tail[idx + len(marker):]
                elif tail.startswith(head + "/"):
                    tail = tail[len(head) + 1:]
            exact = [it for it in cands if it["r"].endswith("/" + tail) or it["r"] == tail]
            if exact:
                hot, how = exact[0], "路径尾部一致"
            elif len(cands) == 1:
                hot, how = cands[0], "同名异路径"
            else:
                entry["files"].append({
                    "cold": rel(p), "hot": "", "status": "在用侧无同名件",
                    "note": "%d 个同名候选，路径均对不上" % len(cands)})
                continue
            try:
                same = hashlib.sha256(p.read_bytes()).hexdigest() == \
                    hashlib.sha256(hot["abs"].read_bytes()).hexdigest()
            except OSError:
                same = False
            if same:
                entry["files"].append({"cold": rel(p), "hot": hot["r"], "how": how,
                                       "status": "完全相同", "ratio": 1.0})
                continue
            try:
                cold_bytes = p.read_bytes()
                fake = {"lines": cold_bytes.decode("utf-8-sig", errors="ignore").splitlines()}
            except OSError:
                entry["files"].append({"cold": rel(p), "hot": hot["r"], "how": how,
                                       "status": "读不了"})
                continue
            ratio, precise = near_ratio(fake, hot)
            status = "近似" if ratio >= NEAR_DUP_RATIO else (
                "已分叉" if ratio >= DIVERGE_RATIO else "同名异质")
            entry["files"].append({"cold": rel(p), "hot": hot["r"], "how": how,
                                   "status": status,
                                   "ratio": round(ratio, 4), "precise": precise})
        s = defaultdict(int)
        for f in entry["files"]:
            s[f["status"]] += 1
        entry["summary"] = dict(s)
        out.append(entry)
    return out


def audit():
    registry = read_json_file(REGISTRY, {})
    sentences = read_json_file(SENTENCES, {}) or {}
    files, err, scope_meta = py_files()
    result = {
        "at": datetime.now().isoformat(timespec="seconds"),
        "registry": str(REGISTRY), "inventory": str(INVENTORY),
        "scanned_py": len(files), "error": err, "scope": scope_meta,
        "A1_fork_def": [], "A2_cold_ref": [], "A3_registry_stale": [],
        "A4_consumer_map": [], "non_source_notes": [], "A5_cold_drift": [],
        "B1_clone_func": [], "B2_clone_const": [],
        "B3_shadow_file": [], "B4_near_dup": [], "B5_same_code": [],
        "parse_errors": [],
    }
    if err:
        return result

    items = []
    for e in files:
        it = scan_one(e)
        if it["parse_error"]:
            result["parse_errors"].append({"file": it["r"], "why": it["parse_error"]["why"]})
        items.append(it)

    # ---------- A 组：登记表驱动 ----------
    sources = registry.get("sources") or []
    non_sources = registry.get("non_sources") or []
    def_index = defaultdict(list)   # 符号 -> [{file,line,kind}]
    for it in items:
        for name, rows in it["defs"].items():
            for row in rows:
                def_index[name].append({"file": it["r"], "line": row["line"], "kind": row["kind"]})

    for src in sources:
        sid, name = src.get("id", "?"), src.get("name", "?")
        spath = src.get("path")
        src_r = rel(ROOT / spath) if spath else None
        anchors = src.get("anchors") or []

        # A3 登记过期：文件在不在、锚符号还在不在、依据句还成不成立
        if spath:
            if not (ROOT / spath).is_file():
                result["A3_registry_stale"].append(
                    {"id": sid, "kind": "真源文件不存在", "detail": spath})
            else:
                src_defs = set()
                st = read_text(ROOT / spath)
                try:
                    for node in ast.parse(st).body:
                        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            src_defs.add(node.name)
                        elif isinstance(node, ast.Assign) and len(node.targets) == 1 \
                                and isinstance(node.targets[0], ast.Name):
                            src_defs.add(node.targets[0].id)
                except (SyntaxError, ValueError):
                    pass
                for a in anchors:
                    if a not in src_defs:
                        result["A3_registry_stale"].append(
                            {"id": sid, "kind": "真源里找不到锚符号", "detail": "%s :: %s" % (spath, a)})
        ev_sid = src.get("evidence_sid")
        if ev_sid:
            ev = sentences.get(ev_sid) if isinstance(sentences, dict) else None
            ev_text = (ev or {}).get("text", "") if isinstance(ev, dict) else ""
            if not ev_text:
                result["A3_registry_stale"].append(
                    {"id": sid, "kind": "依据句已不在快照里", "detail": str(ev_sid)})
            else:
                probes = [a for a in anchors] + ([Path(spath).name] if spath else [])
                if probes and not any(x in ev_text for x in probes):
                    result["A3_registry_stale"].append(
                        {"id": sid, "kind": "依据句不再提到该真源", "detail": str(ev_sid)})

        for a in anchors:
            rows = def_index.get(a, [])
            forks = [x for x in rows if x["file"] != src_r]
            def_files = sorted({x["file"] for x in rows})
            # 引用 = 文本里出现该符号但不是本文件的定义行；只数文件，不判对错
            used = []
            for it in items:
                if any(re.search(r"\b%s\b" % re.escape(a), ln) for ln in it["lines"]):
                    used.append(it["r"])
            result["A4_consumer_map"].append({
                "id": sid, "anchor": a, "source": src_r or "（未指认，待人裁决）",
                "defined_in": def_files, "mentioned_in": sorted(set(used)),
            })
            if src_r:
                for x in forks:
                    result["A1_fork_def"].append({
                        "id": sid, "name": name, "anchor": a,
                        "source": src_r, "fork": x["file"], "line": x["line"],
                        "reason": "同名符号在真源以外被重新定义：核一下是另造一份，还是同名不同用途",
                    })
            elif len(def_files) >= 2:
                result["A1_fork_def"].append({
                    "id": sid, "name": name, "anchor": a,
                    "source": "（未指认）", "fork": "、".join(def_files), "line": 0,
                    "reason": "真源未指认，同名符号已在 %d 处各自定义，需人认领" % len(def_files),
                })

    # A2 引用错源：只查 forbid 级冷副本。两种命中：
    #   ① 该行有读取动作（open/Path/json.load…）；
    #   ② 该路径被写死进字符串字面量（如 PROD = r"C:\...\prod-stack\..."）。
    # 正斜杠与反斜杠两种写法都认——Windows 代码里全是反斜杠，只认一种会漏。
    # 说明句（「某某是冷副本，别去那查」）不带引号也不带读取动作，不会命中。
    # note 级条目（快照／上一版）对齐官自己要正常消费，只登记提醒，不报引用。
    for ns in non_sources:
        if ns.get("mode") == "note":
            result["non_source_notes"].append(ns)
            continue
        token = ns.get("token", "")
        if not token:
            continue
        variants = {token, token.replace("/", "\\")}
        for it in items:
            for i, ln in enumerate(it["lines"], 1):
                # 注释行不算：本脚本自己解释判据时举的冷路径例子，不能被判成违规
                if ln.lstrip().startswith("#"):
                    continue
                hit = next((v for v in variants if v in ln), None)
                if not hit:
                    continue
                how = "读取动作" if any(w in ln for w in READ_WORDS) else ""
                if not how:
                    for m in re.finditer(r"(['\"])(.*?)\1", ln):
                        if hit in m.group(2):
                            how = "路径字面量"
                            break
                if how:
                    result["A2_cold_ref"].append({
                        "token": token, "why": ns.get("why", ""), "how": how,
                        "file": it["r"], "line": i, "text": ln.strip()[:160],
                    })

    # ---------- B 组：自动发现 ----------
    result["A5_cold_drift"] = cold_copy_drift(items, non_sources)

    for it in items:
        it["_src"] = [{"name": x["name"], "line": x["line"], "fp": x["fp"],
                       "extra": {"行数": x["nlines"]}} for x in it["funcs"]]
    for g in group_across(items, lambda r: (r["name"], r["fp"])):
        result["B1_clone_func"].append({
            "name": g["key"][0], "fp": g["key"][1], "files": g["files"], "rows": g["rows"]})

    for it in items:
        it["_src"] = [{"name": x["name"], "line": x["line"], "value": x["value"]}
                      for x in it["consts"]]
    for g in group_across(items, lambda r: (r["name"], r["value"])):
        result["B2_clone_const"].append({
            "name": g["key"][0], "value": g["key"][1][:120],
            "files": g["files"], "rows": g["rows"]})

    shadows = defaultdict(list)
    for it in items:
        if it["bytes"] >= MIN_SHADOW_BYTES:
            shadows[(it["abs"].name, it["sha"])].append(it["r"])
    for (basename, sha), paths in shadows.items():
        if len(paths) >= 2:
            result["B3_shadow_file"].append(
                {"name": basename, "sha": sha, "files": sorted(paths)})

    # ---------- B4 近似副本：同名，但内容已经不一样 ----------
    # B3 只抓「一字未改」。改过几行的副本才是两份各自维护的那种：
    # 它不像影子文件那样一眼可辨，却又不是一个东西（一份差 18 行、一份曾经靠手 cp、
    # 还有一份已经分叉到 0.51 版本）。
    by_name = defaultdict(list)
    for it in items:
        if it["bytes"] >= MIN_DUP_BYTES and not it["parse_error"]:
            by_name[it["abs"].name].append(it)
    for basename in sorted(by_name):
        group = by_name[basename]
        if len(group) < 2:
            continue
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                a, b = group[i], group[j]
                if a["sha"] == b["sha"]:
                    continue                       # 逐字节相同 → 已由 B3 报，不重复
                ratio, precise = near_ratio(a, b)
                if is_shell(a) or is_shell(b):
                    band = "薄壳转发"
                elif ratio >= NEAR_DUP_RATIO:
                    band = "近似"
                elif ratio >= DIVERGE_RATIO:
                    band = "已分叉"
                else:
                    band = "同名异质"
                result["B4_near_dup"].append({
                    "name": basename, "band": band,
                    "ratio": round(ratio, 4), "precise": precise,
                    "a": a["r"], "b": b["r"],
                    "a_lines": len(norm_lines(a)), "b_lines": len(norm_lines(b)),
                    "a_bytes": a["bytes"], "b_bytes": b["bytes"],
                })
    result["B4_near_dup"].sort(
        key=lambda x: ({"近似": 0, "已分叉": 1, "同名异质": 2, "薄壳转发": 3}[x["band"]],
                       -x["ratio"]))

    # ---------- B5 同源异名：整文件不像，函数却一字不差 ----------
    # 名字不同最容易漏：没人会把 tree.py 和 count.py 当副本看，
    # 可它们共享 8 个逐字相同的函数——同一套数浪实现被抄了两份。
    by_rel = {it["r"]: it for it in items}
    shared = defaultdict(int)
    for g in result["B1_clone_func"]:
        fs = g["files"]
        for i in range(len(fs)):
            for j in range(i + 1, len(fs)):
                shared[tuple(sorted((fs[i], fs[j])))] += 1
    for (fa, fb), n in shared.items():
        if n < MIN_SHARED_FUNCS:
            continue
        if Path(fa).name == Path(fb).name:
            continue                                # 同名已在 B3／B4 报过
        ia, ib = by_rel.get(fa), by_rel.get(fb)
        ratio, precise = "", True
        if ia is not None and ib is not None:
            r, precise = near_ratio(ia, ib)
            ratio = round(r, 4)
        result["B5_same_code"].append({
            "a": fa, "b": fb, "shared_funcs": n, "whole_file_ratio": ratio,
            "precise": precise,
            "a_bytes": ia["bytes"] if ia else 0, "b_bytes": ib["bytes"] if ib else 0,
        })
    result["B5_same_code"].sort(key=lambda x: -x["shared_funcs"])

    for it in items:
        it.pop("_src", None)
    return result


def report_md(r):
    o = []
    w = o.append
    w("# 真源审计 · 单一真源检查（%s）" % date.today().isoformat())
    w("")
    w("**问的是：该引用同一个真源的数据，是不是各自又造了一份。** 对齐官另两半问"
      "「页面句子 ↔ 磁盘值」「规则跑不跑得通」，这一半问「同一份实现被复制到几处」。")
    w("")
    w("扫了 %d 个在用 .py（范围＝`inventory.json` 快照 ∪ `scope.json` 现展开，取并集；"
      "只取快照会漏掉当天新建的文件，而同名副本少一个就等于整组漏报）。"
      % r["scanned_py"])
    w("")
    w("登记表 `source_registry.json` 只存指针与符号名，不存真源里的值。")
    sc = r.get("scope") or {}
    if sc.get("scope_error"):
        w("")
        w("**scope 展开失败**：%s —— 本次范围只有快照，结论偏窄。" % sc["scope_error"])
    if sc.get("in_scope_not_in_inventory"):
        w("")
        w("**清单滞后 %d 个**（在 scope 里、`inventory.json` 没有；已纳入本次扫描）：%s"
          % (len(sc["in_scope_not_in_inventory"]),
             "、".join("`%s`" % x for x in sc["in_scope_not_in_inventory"][:12]))
          + ("… 等" if len(sc["in_scope_not_in_inventory"]) > 12 else ""))
    if sc.get("in_inventory_not_in_scope"):
        w("")
        w("**清单超出范围 %d 个**（在快照里、现 scope 已不收；仍按在册处理）：%s"
          % (len(sc["in_inventory_not_in_scope"]),
             "、".join("`%s`" % x for x in sc["in_inventory_not_in_scope"][:8]))
          + ("… 等" if len(sc["in_inventory_not_in_scope"]) > 8 else ""))
    if r["error"]:
        w("")
        w("**跑不起来**：%s" % r["error"])
    w("")
    w("结论分两级：**A 组登记表驱动**（真源已被点名，命中先查）；"
      "**B 组自动发现**（没点名的重复，是真复用还是克隆，要人看一眼）。"
      "工具只报位置，不判设计好坏，不替人裁决。")
    w("")
    w("## A 组 · 登记表驱动")
    w("")
    w("### A1 另起炉灶 · %d 条" % len(r["A1_fork_def"]))
    w("")
    w("登记的锚符号在真源以外又被定义。可能是另造一份，也可能只是同名不同用途——"
      "**工具只报位置，改名还是合并由人定**。泛用名（如 `judge`）不进登记表锚符号，"
      "免得把不同用途的实现混成一条。")
    w("")
    if r["A1_fork_def"]:
        w("| 真源 | 锚符号 | 另造处 | 行 | 说明 |")
        w("| --- | --- | --- | --- | --- |")
        for x in r["A1_fork_def"][:40]:
            w("| `%s` | `%s` | %s | %s | %s |"
              % (x["source"], x["anchor"], x["fork"], x["line"] or "—", x["reason"]))
        w("")
    w("### A2 引用错源 · %d 条" % len(r["A2_cold_ref"]))
    w("")
    w("代码把 forbid 级冷副本当读取源、或把冷副本路径写死成字面量。"
      "只扫 `.py`：说明句「某某是冷副本，别去那查」既没读取动作也没路径字面量，不算违规。")
    w("")
    if r["A2_cold_ref"]:
        w("| 非真源 | 命中方式 | 文件 | 行 | 原文 |")
        w("| --- | --- | --- | --- | --- |")
        for x in r["A2_cold_ref"][:40]:
            w("| `%s` | %s | %s | %d | `%s` |"
              % (x["token"], x.get("how", ""), x["file"], x["line"],
                 x["text"].replace("|", "\\|")))
        w("")
    if r["non_source_notes"]:
        w("**note 级（不报引用，只登记）**：这些是快照／历史件，对齐官程序读它们属正常消费，"
          "但别把它们当口径真源：")
        w("")
        for x in r["non_source_notes"]:
            w("- `%s` — %s" % (x.get("token", ""), x.get("why", "")))
        w("")
    w("### A3 登记过期 · %d 条" % len(r["A3_registry_stale"]))
    w("")
    w("真源文件不在、锚符号改名、依据句变了——先修工具自己，别拿旧登记去判别人。")
    w("")
    if r["A3_registry_stale"]:
        w("| 条目 | 情况 | 细节 |")
        w("| --- | --- | --- |")
        for x in r["A3_registry_stale"]:
            w("| `%s` | %s | %s |" % (x["id"], x["kind"], x["detail"]))
        w("")
    w("### A4 分布图 · %d 个锚符号" % len(r["A4_consumer_map"]))
    w("")
    w("只摆事实：符号在哪几个文件被定义、在哪几个文件被提到。有没有该引用真源却没引用的，看这张表。")
    w("")
    if r["A4_consumer_map"]:
        w("| 真源 | 锚符号 | 定义处 | 提到它的文件数 |")
        w("| --- | --- | --- | --- |")
        for x in r["A4_consumer_map"]:
            w("| %s | `%s` | %s | %d |"
              % (x["source"], x["anchor"],
                 "、".join("`%s`" % f for f in x["defined_in"]) or "—",
                 len(x["mentioned_in"])))
        w("")
    w("### A5 冷副本漂移 · %d 个冷副本" % len(r["A5_cold_drift"]))
    w("")
    w("登记为 forbid 的冷副本，逐个 `.py` 与在用同名件比。**冷副本不在 `scope.json` 里，"
      "所以 B3／B4 结构上看不到它**——「照着冷副本改」这类错只有这一节能拦住。"
      "「完全相同」占多数时尤其危险：它看起来就是源码，改它却毫无效果。")
    w("")
    for e in r["A5_cold_drift"]:
        if not e["exists"]:
            if e.get("declared_absent"):
                w("- `%s` — 登记时已声明目录删除：%s"
                  % (e["base"], e["declared_absent"]))
            else:
                w("- `%s` — **冷副本路径不存在**（登记过期？）" % e["base"])
            continue
        s = e["summary"]
        w("- `%s`：完全相同 %d／近似 %d／已分叉 %d／同名异质 %d／无同名件 %d（共 %d 个 .py）"
          % (e["token"], s.get("完全相同", 0), s.get("近似", 0), s.get("已分叉", 0),
             s.get("同名异质", 0), s.get("在用侧无同名件", 0), len(e["files"])))
        drift = [f for f in e["files"] if f["status"] in ("近似", "已分叉", "同名异质")]
        if drift:
            w("")
            w("  | 冷副本（不跑） | 在用件 | 状态 | 相似度 |")
            w("  | --- | --- | --- | --- |")
            for f in sorted(drift, key=lambda x: -x.get("ratio", 0))[:20]:
                w("  | `%s` | %s | %s | %s%.4f |"
                  % (f["cold"], "`%s`" % f["hot"] if f["hot"] else "—", f["status"],
                     "" if f.get("precise") else "≈", f.get("ratio", 0)))
            if len(drift) > 20:
                w("  | … 另 %d 个见 json | | | |" % (len(drift) - 20))
        w("")
    w("## B 组 · 自动发现（发现级，不判违规）")
    w("")
    w("### B1 克隆函数 · %d 组" % len(r["B1_clone_func"]))
    w("")
    w("跨文件同名、函数体逐字相同（≥%d 行）的顶层函数。同名不同实现不算——那只说明命名撞车。"
      "指纹剥掉 docstring：多一行说明不改变行为，不该被判成两份。" % MIN_FUNC_LINES)
    w("")
    for x in r["B1_clone_func"][:20]:
        w("- `%s`：%d 处逐字相同 → %s"
          % (x["name"], len(x["files"]), "、".join("`%s`" % f for f in x["files"])))
    if len(r["B1_clone_func"]) > 20:
        w("- 其余 %d 组见同名 json。" % (len(r["B1_clone_func"]) - 20))
    w("")
    w("### B2 克隆常量 · %d 组" % len(r["B2_clone_const"]))
    w("")
    w("跨文件同名、字面值相同的顶层常量（值长度 ≥%d，排除 0／True 这类平凡值）。" % MIN_CONST_LEN)
    w("")
    for x in r["B2_clone_const"][:20]:
        w("- `%s` = `%s`：%d 处 → %s"
          % (x["name"], x["value"].replace("|", "\\|"), len(x["files"]),
             "、".join("`%s`" % f for f in x["files"])))
    if len(r["B2_clone_const"]) > 20:
        w("- 其余 %d 组见同名 json。" % (len(r["B2_clone_const"]) - 20))
    w("")
    w("### B3 影子文件 · %d 组" % len(r["B3_shadow_file"]))
    w("")
    w("同名且内容完全一致的 `.py` 被放在多个目录（≥%d 字节，空 `__init__.py` 不算）。"
      % MIN_SHADOW_BYTES)
    w("")
    for x in r["B3_shadow_file"][:20]:
        w("- `%s`（%s）：%s" % (x["name"], x["sha"], "、".join("`%s`" % f for f in x["files"])))
    w("")
    near = [x for x in r["B4_near_dup"] if x["band"] == "近似"]
    mid = [x for x in r["B4_near_dup"] if x["band"] == "已分叉"]
    far = [x for x in r["B4_near_dup"] if x["band"] == "同名异质"]
    shell = [x for x in r["B4_near_dup"] if x["band"] == "薄壳转发"]
    w("### B4 近似副本 · %d 对（近似 %d／已分叉 %d／同名异质 %d／薄壳转发 %d）"
      % (len(near) + len(mid) + len(far), len(near), len(mid), len(far), len(shell)))
    w("")
    w("同名、但内容已经不一样的 `.py`（≥%d 字节，行序列相似度 ≥%.2f 判近似）。"
      "B3 只抓一字未改的副本；**改过几行的才是两份各自维护的那种**，"
      "它看着像影子文件，其实已经不是一个东西。相似度带「≈」的是按上界判的，未精算。"
      % (MIN_DUP_BYTES, NEAR_DUP_RATIO))
    w("")
    if near or mid:
        w("| 文件 | 相似度 | 行数 | A（较旧侧不一定是它） | B |")
        w("| --- | --- | --- | --- | --- |")
        for x in (near + mid)[:30]:
            w("| `%s` | %s%.4f | %d / %d | %s | %s |"
              % (x["name"], "" if x["precise"] else "≈", x["ratio"],
                 x["a_lines"], x["b_lines"], x["a"], x["b"]))
        w("")
    if far:
        w("**同名异质 %d 对**（名字撞了，实现不是一回事；读代码时别把它们当副本对照，"
          "改一份也绝不会影响另一份）：" % len(far))
        w("")
        for x in far[:20]:
            w("- `%s` %s%.4f：`%s` ↔ `%s`"
              % (x["name"], "" if x["precise"] else "≈", x["ratio"], x["a"], x["b"]))
        if len(far) > 20:
            w("- 其余 %d 对见同名 json。" % (len(far) - 20))
        w("")
    if shell:
        w("**薄壳转发 %d 对**（不算副本：一份是薄壳，只把实体符号搬进本模块命名空间，"
          "自己没有实现。2026-11-18 起这几组已合并，剩下的薄壳是刻意的）：" % len(shell))
        w("")
        for x in shell:
            w("- `%s`：`%s` ↔ `%s`" % (x["name"], x["a"], x["b"]))
        w("")
    w("### B5 同源异名 · %d 对（共享 ≥%d 个逐字相同的函数）"
      % (len(r["B5_same_code"]), MIN_SHARED_FUNCS))
    w("")
    w("文件名不同，函数却一字不差——这类最容易被漏掉：没人会把两个不同名的文件当副本看，"
      "于是改了一处，另一处永远不跟。整文件相似度低不代表不同源（分栏里 0.2 的那几行就是）。")
    w("")
    if r["B5_same_code"]:
        w("| 共享函数 | 整文件相似 | A | B |")
        w("| --- | --- | --- | --- |")
        for x in r["B5_same_code"][:30]:
            w("| %d | %s | %s | %s |"
              % (x["shared_funcs"],
                 ("%s%.4f" % ("" if x.get("precise", True) else "≈", x["whole_file_ratio"]))
                 if x["whole_file_ratio"] != "" else "—",
                 x["a"], x["b"]))
        w("")
    if r["parse_errors"]:
        w("### 解析失败 · %d 个（跳过，不算绿）" % len(r["parse_errors"]))
        w("")
        w("带原因列出，不假装核过；「3.11 版本盲区」不是文件坏了，是跑审计的解释器旧。")
        w("")
        w("| 文件 | 原因 |")
        w("| --- | --- |")
        for x in r["parse_errors"]:
            w("| `%s` | %s |" % (x["file"].replace("|", "\\|"),
                                x.get("why", "").replace("|", "\\|")))
        w("")
    w("## 边界")
    w("")
    w("只读；除本报告与同名 json 外不写任何文件。**退出码恒 0**——不拦任何动作、不改判定、"
      "不设闸门。登记表增删属口径裁决，本脚本不代做。B 组是线索不是结论，"
      "「同一份实现放在两处」有时是刻意留的独立副本，改不改由人定。")
    w("")
    return "\n".join(o) + "\n"


def main():
    global NEAR_DUP_RATIO, MIN_SHARED_FUNCS
    ap = argparse.ArgumentParser(description="对齐官第三半：单一真源审计")
    ap.add_argument("--json", action="store_true", help="stdout 打完整 json（仍写报告）")
    ap.add_argument("--near", type=float, default=NEAR_DUP_RATIO,
                    help="B4 近似副本的相似度阈值（默认 %.2f）" % NEAR_DUP_RATIO)
    ap.add_argument("--shared", type=int, default=MIN_SHARED_FUNCS,
                    help="B5 同源异名要求的最少共享函数数（默认 %d）" % MIN_SHARED_FUNCS)
    args = ap.parse_args()

    # 阈值可调只影响判定档位，不改扫描范围：调低会多报、不会漏报
    NEAR_DUP_RATIO, MIN_SHARED_FUNCS = args.near, args.shared

    r = audit()
    REPORTS.mkdir(parents=True, exist_ok=True)
    stamp = date.today().strftime("%Y%m%d")
    jp = REPORTS / ("source-audit-%s.json" % stamp)
    mp = REPORTS / ("source-audit-%s.md" % stamp)
    io.open(str(jp), "w", encoding="utf-8", newline="\n").write(
        json.dumps(r, ensure_ascii=False, indent=2) + "\n")
    io.open(str(mp), "w", encoding="utf-8", newline="\n").write(report_md(r))

    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print("A 另起炉灶 %d · 引用错源 %d · 登记过期 %d；B 克隆函数 %d 组／克隆常量 %d 组／影子文件 %d 组"
              % (len(r["A1_fork_def"]), len(r["A2_cold_ref"]), len(r["A3_registry_stale"]),
                 len(r["B1_clone_func"]), len(r["B2_clone_const"]), len(r["B3_shadow_file"])))
        near = [x for x in r["B4_near_dup"] if x["band"] in ("近似", "已分叉")]
        shell = sum(1 for x in r["B4_near_dup"] if x["band"] == "薄壳转发")
        print("B4 近似副本 %d 对（已分叉 %d）· B5 同源异名 %d 对 · 薄壳转发 %d 对"
              % (len(near), sum(1 for x in near if x["band"] == "已分叉"),
                 len(r["B5_same_code"]), shell))
        sc = r.get("scope") or {}
        if sc.get("in_scope_not_in_inventory"):
            print("清单滞后 %d 个（scope 有、inventory.json 没有，已并入扫描）"
                  % len(sc["in_scope_not_in_inventory"]))
        print("扫 %d 个在用 .py，解析失败 %d；报告：%s"
              % (r["scanned_py"], len(r["parse_errors"]), mp))
    return 0


if __name__ == "__main__":
    sys.exit(main())
