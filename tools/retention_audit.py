# -*- coding: utf-8 -*-
"""Where do the duplicate .md files come from? (read-only)

Why this exists: on a repo that gets edited by an agent every day, the markdown
count grows quietly — snapshots, dated output, packaging copies. Any metric that
divides by "number of docs" then reports a coverage number that is mostly copies,
and the conclusion built on it is wrong. Before cleaning anything you need two
answers, both measurable:

  1. Where are the duplicates concentrated (count and bytes, grouped by directory)?
  2. Which .md names does live code actually read? Deleting those breaks things.

This script only collects evidence. Deleting is a separate act.

Counting rules, fixed here so nobody computes a second version elsewhere:
  - Directory links/junctions are not followed. A junction back into the same tree
    makes os.walk count every file twice; that alone can double a denominator.
  - .git / __pycache__ / node_modules are skipped.
  - "unique" means unique content (sha1), not unique file name.

    python tools/retention_audit.py --root D:/my-project
    python tools/retention_audit.py --root . --json
    python tools/retention_audit.py --root . --white
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

# Live code = where a .md name means "this gets read at runtime". One-off scripts
# under dated folders do not count; neither do regression fixtures, which create
# temp files with made-up names.
LIVE_DIRS = ('lib/', 'officers/', 'symptoms/', 'tools/', 'app/', 'src/')
MD_PAT = re.compile(r'[\'"]([^\'"\n]{1,80}\.md)[\'"]')


def _junctions(root: Path):
    """Absolute paths (normcase) of directory links under root; do not walk in."""
    out = set()
    for dp, dn, _fn in os.walk(root):
        for d in list(dn):
            p = os.path.join(dp, d)
            try:
                if os.path.islink(p) or (hasattr(os.path, 'isjunction')
                                         and os.path.isjunction(p)):
                    out.add(os.path.normcase(os.path.abspath(p)))
                    dn.remove(d)
            except OSError:
                pass
    return out


def scan_md(root: Path):
    """[(relative path, bytes, sha1)] with linked directories skipped."""
    skip = _junctions(root)
    rows = []
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in ('.git', 'node_modules', '__pycache__')
                 and os.path.normcase(os.path.abspath(os.path.join(dp, d))) not in skip]
        for f in fn:
            if not f.lower().endswith('.md'):
                continue
            p = Path(dp) / f
            try:
                b = p.read_bytes()
            except OSError:
                continue
            rows.append((p.relative_to(root).as_posix(), len(b),
                         hashlib.sha1(b).hexdigest()))
    return rows


def live_reads(root: Path):
    """{md name or glob: [where:line]} — names that live code builds a path for."""
    hits = defaultdict(list)
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in ('.git', 'node_modules', '__pycache__',
                                            'tests', 'tmp', 'state')]
        rel_dir = (Path(dp) / 'x').relative_to(root).as_posix().rsplit('/', 1)[0] + '/'
        if not rel_dir.startswith(LIVE_DIRS):
            continue
        for f in fn:
            if not f.endswith('.py'):
                continue
            p = Path(dp) / f
            try:
                txt = p.read_text(encoding='utf-8', errors='replace')
            except OSError:
                continue
            for i, line in enumerate(txt.splitlines(), 1):
                if line.lstrip().startswith('#'):
                    continue
                for m in MD_PAT.finditer(line):
                    name = m.group(1)
                    # sentences and prose mention a file name too; a real path
                    # shape has no space and is short.
                    if ' ' in name or len(name) > 40:
                        continue
                    where = f'{p.relative_to(root).as_posix()}:{i}'
                    if where not in hits[name]:
                        hits[name].append(where)
    return hits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--root', required=True)
    ap.add_argument('--depth', type=int, default=2,
                    help='group by the first N path segments (default 2)')
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--white', action='store_true', help='print the read-name list')
    a = ap.parse_args()
    root = Path(a.root).resolve()
    if not root.is_dir():
        raise SystemExit(f'!! not a directory: {root}')

    if a.white:
        reads = live_reads(root)
        print(f'md names built by live code ({len(reads)}):')
        for k in sorted(reads):
            print(f'  {k:44s} {reads[k][0]}')
        return 0

    rows = scan_md(root)
    by_sha = defaultdict(list)
    for rel, n, h in rows:
        by_sha[h].append(rel)

    groups = defaultdict(lambda: [0, 0, 0])       # count, unique-sha set, bytes
    uniq_seen = defaultdict(set)
    for rel, n, h in rows:
        g = '/'.join(rel.split('/')[:a.depth]) or '(root)'
        groups[g][0] += 1
        groups[g][2] += n
        uniq_seen[g].add(h)

    total, nuq = len(rows), len(by_sha)
    if a.json:
        print(json.dumps({
            'root': root.as_posix(), 'md_total': total, 'md_unique': nuq,
            'duplicate_copies': total - nuq,
            'groups': {g: {'count': v[0], 'unique': len(uniq_seen[g]), 'bytes': v[2]}
                       for g, v in groups.items()},
            'top_duplicate_sets': [
                {'copies': len(v), 'first': v[0]}
                for v in sorted(by_sha.values(), key=lambda v: -len(v))[:10] if len(v) > 1],
        }, ensure_ascii=False, indent=2))
        return 0

    print(f'md files {total} / unique content {nuq} / duplicate copies '
          f'{total - nuq} ({100.0 * (total - nuq) / max(1, total):.1f}%)')
    print(f'{"group":<44}{"files":>7}{"unique":>8}{"size":>10}')
    for g, v in sorted(groups.items(), key=lambda kv: -kv[1][0])[:20]:
        print(f'{g:<44}{v[0]:>7}{len(uniq_seen[g]):>8}{v[2] / 1048576:>9.1f}MB')

    dup_sets = [v for v in sorted(by_sha.values(), key=lambda v: -len(v))[:5]
                if len(v) > 1]
    if dup_sets:
        print('\nlargest identical sets (same bytes, several paths):')
        for v in dup_sets:
            print(f'  x{len(v)}  {v[0]}')
            for extra in v[1:3]:
                print(f'        {extra}')

    reads = live_reads(root)
    print(f'\nlive-code read names: {len(reads)} (--white for the list)')
    print('deletion is not in this script — decide after reading the numbers')
    return 0


if __name__ == '__main__':
    sys.exit(main())
