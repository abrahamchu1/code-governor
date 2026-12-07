# -*- coding: utf-8 -*-
"""事中门。

审计发现问题，门拦住问题。这两件事不能由同一个东西干：
审计看见问题只能记下来，门看见问题必须当场说不。

两个动作：
  edit  这个文件要动——红线内且没有有效登记 → 拒绝
  pack  要打包——配对组内哈希不一致 → 拒绝
  send  要外发——敏感资产 / 含凭据 → 硬拒，登记也不放行；红线内代码 → 要有登记

退出码就是判据：0 放行，1 拒绝。任何脚本都能接在后面：
  python gov.py gate --action pack && 打包命令

为什么不做「实时审查 AI 的每一步」：
  写文件的方式是无限的，逐个设卡不可能。
  但不可逆的出口是有限的——改红线、打包、删东西、外发。
  门只该站在出口上，站在过程里必然变成噪声源。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import common as C  # noqa: E402


def check_edit(path, cfg=None, redlines=None):
    """这个路径要动，能不能动。双向匹配：动的是红线本身，或者动的东西包含红线，都算命中。

    两级判定：
      absolute  没有有效登记 → 拒绝（ok=False，退出码 1）
      advisory  一律放行，但把命中的条目带回去，由调用方打印提示

    为什么必须 resolve：门拿到的是人敲进来的字符串。`gate -p gov.py` 这种相对
    路径如果不折成绝对路径，"gov.py" 永远比不上 "/path/to/gov.py"——门会给
    「不在红线内，放行」，而它要动的正是判据主控。这不是漏配一条规则，
    是判定入口本身就认不出自己家门口的路。
    """
    cfg = cfg if cfg is not None else (C.load_json(C.CONFIG_PATH, {}) or {})
    redlines = redlines if redlines is not None else (C.load_json(C.REDLINES_PATH, {}) or {})
    posix = Path(path).expanduser().resolve().as_posix().rstrip('/')
    hits, hints = [], []
    seen = set()
    for p, lab, kind, lv in C.redline_index(redlines):
        # 匹配统一走 C.path_hit：通配符条目（lib/*.py）拿 startswith 比是永远不中的，
        # 那会让「执法细则」整组红线对门静默失效——门还开着，但谁都能过。
        if C.path_hit(posix, p):
            # 通配符条目会同时产出「展开后的精确路径」和「模式本身」，两者都命中时
            # 是同一条规则。不去重的话，门会把一句话打两遍，看着像撞了两条。
            k = (lab, kind)
            if k in seen:
                continue
            seen.add(k)
            row = {'path': p, 'label': lab, 'kind': kind, 'level': lv}
            (hits if lv == 'absolute' else hints).append(row)
    if not hits and not hints:
        return {'ok': True, 'why': '不在红线内', 'path': posix, 'hits': [],
                'hints': [], 'claim': None}
    claim = C.match_claim(posix, C.claims_registry(cfg))
    if not hits:
        return {'ok': True, 'path': posix, 'hits': [], 'hints': hints, 'claim': claim,
                'why': f'只命中 {len(hints)} 条提示级红线，不拦'}
    return {'ok': bool(claim), 'path': posix, 'hits': hits, 'hints': hints, 'claim': claim,
            'why': '红线内，已有登记' if claim else '红线内，且没有有效登记'}


def check_pack(redlines=None, only=None):
    """打包前校验：配对组内所有拷贝必须同内容。缺一份、或者不一致，都不许打包。"""
    redlines = redlines if redlines is not None else (C.load_json(C.REDLINES_PATH, {}) or {})
    rows = []
    for gkey, group in (redlines.get('groups') or {}).items():
        for pair in group.get('pair') or []:
            key = f'{gkey}/{pair.get("id")}'
            if only and only not in (key, pair.get('id')):
                continue
            members = pair.get('members') or []
            if not members:
                continue
            shas = {}
            for m in members:
                fp = Path(m)
                shas[m] = C.sha256_file(fp) if fp.is_file() else 'MISSING'
            uniq = set(shas.values())
            rows.append({
                'key': key,
                'label': pair.get('label') or key,
                'ok': len(uniq) == 1 and 'MISSING' not in uniq,
                'shas': shas,
                'why': pair.get('why') or '',
            })
    return rows


def check_send(path, cfg=None, redlines=None, cap=500):
    """这个文件要外发。

    三段判定，力度递增：
      1 敏感资产（台账、授权书、凭据文件）→ 拒绝，登记也不放行
      2 内容里有凭据特征          → 拒绝，登记也不放行。写进文件的值按已泄漏算
      3 红线内的代码              → 有有效登记才放行

    第 1、2 条不给登记开口子，是刻意的：外发撤回不了。
    给它们留一个「登记就能走」的口子，等于把门做成留言板。
    """
    cfg = cfg if cfg is not None else (C.load_json(C.CONFIG_PATH, {}) or {})
    redlines = redlines if redlines is not None else (C.load_json(C.REDLINES_PATH, {}) or {})
    from lib import secrets as S

    fp = Path(path)
    files = []
    if fp.is_file():
        files = [fp]
    elif fp.is_dir():
        for h in C._walk_files(fp):
            files.append(h)
            if len(files) >= cap:
                break

    hard, soft = [], []
    if not files:
        hard.append('路径不存在，或目录里没有可外发的文件')

    sensitive = (redlines or {}).get('sensitive') or {}
    idx = C.redline_index(redlines)
    claim = C.match_claim(Path(path).expanduser().resolve().as_posix(),
                          C.claims_registry(cfg))

    for f in files:
        why = S.sensitive_file_reason(f, sensitive)
        if why:
            hard.append(f'敏感资产 · {why} · {f.as_posix()}')
            continue
        text = S.read_text(f)
        if text:
            hits = S.scan_secrets(text, cap=3)
            if hits:
                desc = '／'.join(f'{h["kind"]} 第 {h["line"]} 行 {h["masked"]}' for h in hits)
                hard.append(f'含凭据 · {desc} · {f.as_posix()}')
        posix = f.as_posix()
        for p, lab, kind, lv in idx:
            if C.path_hit(posix, p):
                # 提示级红线不挡外发：外发的硬边界是敏感资产与凭据（上面两条），
                # 不是「这份代码重不重要」。混在一起，人会以为提示也能走登记。
                if lv == 'absolute':
                    soft.append(f'红线内代码 · {lab} · {posix}')
                break

    if hard:
        return {'ok': False, 'path': Path(path).expanduser().resolve().as_posix(), 'hard': hard,
                'soft': soft, 'claim': claim,
                'why': '碰到硬禁止（敏感资产或凭据），登记不放行'}
    if soft and not claim:
        return {'ok': False, 'path': Path(path).expanduser().resolve().as_posix(), 'hard': [],
                'soft': soft, 'claim': None,
                'why': '红线内的代码外发，没有有效登记'}
    return {'ok': True, 'path': Path(path).expanduser().resolve().as_posix(), 'hard': [], 'soft': soft,
            'claim': claim, 'why': '不在硬禁止范围' + ('，且已登记' if soft else '')}


def _brief(path, todo=False):
    """命中红线时附上的简报。

    没有简报模块时静默跳过，不打印「生成失败」——门是出口，宁可少说一句，
    不能在出口上抛异常或抛一句自己都解释不清的话，否则后面接的打包/发布脚本
    会看到一个含糊的失败，然后去查一个根本不存在的故障。
    """
    try:
        from lib import brief as B
    except ImportError:
        return ''
    try:
        return B.render([path], todo=todo)
    except Exception:                                       # noqa: BLE001
        return ''


def run(action, paths=None, only=None, as_json=False, quiet=False):
    """跑一道门：edit / pack / send。返回是否放行，不放行要说清撞了哪条。"""
    paths = paths or []
    if action == 'edit':
        if not paths:
            raise SystemExit('!! edit 门要给路径：--path D:/xxx/yyy.py')
        results = [check_edit(p) for p in paths]
        bad = [r for r in results if not r['ok']]
        if as_json:
            for r in results:
                if r['hits'] or r['hints']:
                    # 简报模块是可选的：没有就不给 brief 字段，别让 JSON 门崩掉。
                    try:
                        from lib import brief as B
                        r['brief'] = B.build([r['path']])
                    except Exception:                       # noqa: BLE001
                        r['brief'] = None
            print(json.dumps({'action': 'edit', 'ok': not bad, 'results': results},
                             ensure_ascii=False, indent=2))
            return 0 if not bad else 1
        for r in results:
            if r['ok']:
                if not quiet:
                    if r['hits']:
                        tail = f'已登记 {r["claim"].get("id")}（{r["claim"].get("by") or "?"}）'
                    elif r['hints']:
                        tail = f'只命中 {len(r["hints"])} 条提示级红线，不拦'
                    else:
                        tail = '不在红线内，放行'
                    print(f'[gate] 放行 · {r["path"]}')
                    print(f'        {tail}')
                    if r['hints']:
                        for h in r['hints']:
                            print(f'        提示：{h["label"]}（{h["kind"]}·不用登记，改完记得跑 run）')
                    if r['hits'] or r['hints']:
                        # 放行也要把配对端摆出来：登记只证明「这次改是有意的」，
                        # 不代表「另一端也改过了」。漏改另一端是这类事故的主因。
                        print('')
                        print(_brief(r['path']))
                        print('')
            else:
                print(f'[gate] 拒绝 · {r["path"]}')
                for h in r['hits']:
                    print(f'        命中：{h["label"]}（{h["kind"]}·绝对红线）')
                for h in r['hints']:
                    print(f'        另：{h["label"]}（{h["kind"]}·提示级，不挡）')
                print(f'        原因：{r["why"]}')
                print(f'        先登记：gov.py claim -m "改了什么" --impact "影响面" '
                      f'--ran "实跑结论" -p "{r["path"]}"')
                print('')
                print(_brief(r['path']))
                print('')
        return 0 if not bad else 1

    if action == 'pack':
        rows = check_pack(only=only)
        if not rows:
            if as_json:
                print(json.dumps({'action': 'pack', 'ok': True, 'results': []},
                                 ensure_ascii=False))
            elif not quiet:
                print('[gate] 放行 · 没有需要校验的配对组')
            return 0
        bad = [r for r in rows if not r['ok']]
        if as_json:
            print(json.dumps({'action': 'pack', 'ok': not bad, 'results': rows},
                             ensure_ascii=False, indent=2))
            return 0 if not bad else 1
        if not bad:
            if not quiet:
                print(f'[gate] 放行 · {len(rows)} 组配对全部一致')
                for r in rows:
                    print(f'        {r["label"]}')
            return 0
        print('[gate] 拒绝 · 打包前配对校验不通过')
        for r in bad:
            print(f'  {r["label"]}')
            for m, sha in r['shas'].items():
                # 只标「存在/缺失」会骗人：三份都在但内容不同，一行行都是 ok，结论却是不通过。
                # 所以打短哈希，差异一眼看得出。
                print(f'    [{"缺失" if sha == "MISSING" else sha[:8]}] {m}')
            if r['why']:
                print(f'    原因：{r["why"]}')
        return 1

    if action == 'send':
        if not paths:
            raise SystemExit('!! send 门要给路径：--path D:/xxx/yyy.zip')
        results = [check_send(p) for p in paths]
        bad = [r for r in results if not r['ok']]
        if as_json:
            print(json.dumps({'action': 'send', 'ok': not bad, 'results': results},
                             ensure_ascii=False, indent=2))
            return 0 if not bad else 1
        for r in results:
            if r['ok']:
                if not quiet:
                    print(f'[gate] 放行 · {r["path"]}')
                    if r['soft']:
                        print(f'        红线内代码，已登记 {r["claim"].get("id")}'
                              f'（{r["claim"].get("by") or "?"}）')
                    else:
                        print('        不在硬禁止范围')
            else:
                print(f'[gate] 拒绝 · {r["path"]}')
                for h in r['hard']:
                    print(f'        硬禁止：{h}')
                for s in r['soft']:
                    print(f'        需登记：{s}')
                print(f'        原因：{r["why"]}')
                if r['hard']:
                    print('        硬禁止不接受登记放行——先把凭据作废、或把该文件从外发范围剔除。')
                else:
                    print(f'        先登记：gov.py claim -m "外发理由" --impact "发给谁" '
                          f'--ran "内容已核" -p "{r["path"]}"')
        return 0 if not bad else 1

    raise SystemExit(f'!! 不认识的门动作：{action}（edit / pack / send）')
