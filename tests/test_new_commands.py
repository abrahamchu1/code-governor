# -*- coding: utf-8 -*-
"""新增子命令的测试：地图、简报、签名、锚点、导入、膨胀规则。

每一条都对应一个「算错了会给出假绿灯」的点，不是为覆盖率凑的：

- 地图的解析强度分错 → 影响面翻倍或归零，而数字看着照样精确
- 简报把提示级算成绝对 → 人开始习惯「报什么都拦」，然后整页跳过
- 签名摘要把 rulings 也算进去 → 加一条历史记录就把签名弄失效
- 锚点对 lost 猜一个位置 → 账本上多一条看着齐、其实指错的断言
- 导入不判重叠 → 父工程与子工程都扫，同一批文件算两遍
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from lib import adopt as A          # noqa: E402
from lib import align as AL         # noqa: E402
from lib import brief as B          # noqa: E402
from lib import common as C         # noqa: E402
from lib import mdanchor as MA      # noqa: E402
from lib import map as M            # noqa: E402
from lib import rsign as RS         # noqa: E402


def _tree(files):
    """造一棵临时树。files = {相对路径: 内容}。"""
    d = tempfile.mkdtemp(prefix='gov_test_')
    root = Path(d)
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding='utf-8')
    return root


class MapResolveTest(unittest.TestCase):
    """解析强度：exact / suffix / stem / none。这一层判错，整张图都是假数字。"""

    def test_exact_beats_suffix(self):
        by_key = {'a.b': 'a/b.py', 'x.a.b': 'x/a/b.py'}
        by_stem = {'b': ['a/b.py', 'x/a/b.py']}
        hit, kind = M._resolve('a.b', by_key, by_stem)
        self.assertEqual((hit, kind), (['a/b.py'], 'exact'))

    def test_single_segment_name_never_uses_suffix(self):
        # `import b` 是单段短名，靠 sys.path 不靠包层级；拿后缀去比会命中全部同名。
        by_key = {'a.b': 'a/b.py', 'x.a.b': 'x/a/b.py'}
        by_stem = {'b': ['a/b.py', 'x/a/b.py']}
        hit, kind = M._resolve('b', by_key, by_stem)
        self.assertEqual(kind, 'stem')
        self.assertEqual(len(hit), 2)          # 两个候选都记下，由调用方标歧义

    def test_unknown_module_is_none_not_guess(self):
        self.assertEqual(M._resolve('nope', {}, {}), ([], 'none'))

    def test_ambiguous_edges_do_not_count_toward_indegree(self):
        root = _tree({
            'a/foo.py': 'X = 1\n',
            'b/foo.py': 'X = 2\n',
            'main.py': 'import foo\n',
        })
        doc = M.build(root)
        # 两个 foo 同名，落点由 sys.path 定 → 边标歧义，两个文件各记 1 条歧义入度，
        # 硬入度必须还是 0，否则「影响面 2」是编的。
        self.assertEqual(doc['files']['a/foo.py']['in'], 0)
        self.assertEqual(doc['files']['b/foo.py']['in'], 0)
        self.assertEqual(doc['files']['a/foo.py']['in_amb'], 1)

    def test_byte_identical_copies_use_normalised_hash(self):
        # CRLF 与行尾空白不算差异：那是格式，不是判据分歧。
        root = _tree({'a/x.py': 'A = 1\nB = 2\n'})
        (root / 'b').mkdir(parents=True, exist_ok=True)
        # 用 bytes 写：文本模式在 Windows 上会把 \n 再转一次，测的就不是原意了。
        (root / 'b/x2.py').write_bytes(b'A = 1\r\nB = 2\r\n')
        doc = M.build(root)
        self.assertEqual(doc['n_files'], 2)
        # 不同 stem，不会进 same_stem；但内容归一后相同 → 应当有 1 组同源副本
        self.assertEqual(len(doc['copies']), 1)


class MapTreeTest(unittest.TestCase):
    """结构图：块要分对、层要压对。层压反了，人照着图去改底层，实际改的是入口。"""

    def test_blocks_group_by_first_dir_and_root_is_labelled(self):
        root = _tree({
            'lib/a.py': 'X = 1\n',
            'lib/b.py': 'import a\n',
            'gov.py': 'import lib.a\n',
        })
        doc = M.build(root)
        lines = '\n'.join(M.tree_lines(doc))
        self.assertIn('lib', lines)
        # 根目录的块 key 是空串，显示名必须落到「根／root」，不能印成一片空白
        self.assertRegex(lines, r'(根|root)')

    def test_caller_sits_above_callee(self):
        root = _tree({
            'lib/base.py': 'X = 1\n',
            'lib/mid.py': 'import base\n',
            'app.py': 'import lib.mid\n',
        })
        doc = M.build(root)
        text = '\n'.join(M.tree_lines(doc))
        # 层号从高到低打印：app 那一块必须出现在 lib 之前
        self.assertLess(text.index('app'), text.index('lib'))


class BriefLocateTest(unittest.TestCase):
    """简报只解释不判定，但「绝对／提示」两级必须分开。"""

    def _redlines(self, level):
        return {'groups': {'g': {
            'label': 'G', 'root': '/r',
            'deny': [{'id': 'i1', 'label': '受保护', 'paths': ['a.py'],
                      'level': level, 'why': 'w'}],
            'pair': [{'id': 'p1', 'label': '同源', 'level': level,
                      'members': ['/r/b.py', '/r/c.py']}],
        }}}

    def test_deny_and_pair_both_hit(self):
        r = self._redlines('absolute')
        self.assertTrue(B.locate('/r/a.py', redlines=r))
        hits = B.locate('/r/b.py', redlines=r)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]['other'], ['/r/c.py'])

    def test_advisory_does_not_require_claim(self):
        r = self._redlines('advisory')
        d = B.build(['/r/a.py'], redlines=r,
                    criteria={'total_rules': []}, cfg={})
        self.assertEqual(d['n_hits'], 1)
        self.assertEqual(d['n_abs'], 0)
        self.assertFalse(d['in_redline'])     # claim 只给绝对级用

    def test_absolute_requires_claim(self):
        r = self._redlines('absolute')
        d = B.build(['/r/a.py'], redlines=r,
                    criteria={'total_rules': []}, cfg={})
        self.assertTrue(d['in_redline'])

    def test_same_item_matched_by_two_paths_is_deduped(self):
        # gov.py 和 lib/common.py 同属一组时，同一句话不能出现两遍。
        r = self._redlines('absolute')
        r['groups']['g']['deny'][0]['paths'] = ['a.py', 'b.py']
        r['groups']['g']['pair'] = []        # 只留禁止型，免得 pair 再命中一条
        d = B.build(['/r/a.py', '/r/b.py'], redlines=r,
                    criteria={'total_rules': []}, cfg={})
        self.assertEqual(d['n_hits'], 1)
        self.assertEqual(len(d['hits'][0]['matched']), 2)


class SignatureTest(unittest.TestCase):
    """签名是「签完之后有没有再改过」的唯一证据，摘要口径错了它就没用了。"""

    def test_digest_covers_groups_and_sensitive(self):
        a = {'groups': {'g': {'root': '/r'}}, 'sensitive': {'paths': ['/r/.env']}}
        b = {'groups': {'g': {'root': '/r'}}, 'sensitive': {'paths': ['/r/.env']},
             'rulings': [{'at': 'x'}]}
        # rulings 是流水，不该让签名作废
        self.assertEqual(RS.digest(a), RS.digest(b))
        b['sensitive']['paths'].append('/r/key.pem')
        self.assertNotEqual(RS.digest(a), RS.digest(b))

    def test_unsigned_state_is_not_ok(self):
        st = RS.state({'groups': {}})
        self.assertFalse(st['ok'])
        self.assertTrue(st['why'])

    def test_sign_then_edit_breaks_it(self):
        d = tempfile.mkdtemp(prefix='gov_sign_')
        p = Path(d) / 'redlines.json'
        p.write_text(json.dumps({'groups': {'g': {'root': '/r'}}}), encoding='utf-8')
        RS.sign('tester', p)
        self.assertTrue(RS.state(path=p)['ok'])
        doc = json.loads(p.read_text(encoding='utf-8'))
        doc['groups']['g']['root'] = '/r2'
        p.write_text(json.dumps(doc), encoding='utf-8')
        st = RS.state(path=p)
        self.assertFalse(st['ok'])
        self.assertIn('→', st['why'])

    def test_sign_requires_a_name(self):
        with self.assertRaises(SystemExit):
            RS.sign('')

    def test_criteria_digest_ignores_ledger_fields(self):
        # 条目的 at/by 是记账，不是判据正文；改它不该让签名作废。
        a = {'rules': [{'id': 'r1', 'text': 'x', 'at': '2026-01-01', 'by': 'A'}]}
        b = {'rules': [{'id': 'r1', 'text': 'x', 'at': '2026-02-02', 'by': 'B'}]}
        self.assertEqual(RS.criteria_digest(a), RS.criteria_digest(b))
        b['rules'][0]['text'] = 'y'
        self.assertNotEqual(RS.criteria_digest(a), RS.criteria_digest(b))


class AnchorTest(unittest.TestCase):
    """锚点三级定位。第四级（lost）必须留给人——猜一个位置比不猜更坏。"""

    def test_hit_when_nothing_moved(self):
        lines = ['# t', '必须保留 1200 行上限', 'x']
        sha = MA.line_sha(lines[1])
        n, lv, _ = MA.locate(lines, line_no=2, sha=sha, text=lines[1])
        self.assertEqual((n, lv), (2, 'hit'))

    def test_moved_when_line_inserted(self):
        lines = ['# t', '', '必须保留 1200 行上限', 'x']
        sha = MA.line_sha('必须保留 1200 行上限')
        n, lv, _ = MA.locate(lines, line_no=2, sha=sha, text='必须保留 1200 行上限')
        self.assertEqual((n, lv), (3, 'moved'))

    def test_fuzzy_when_sentence_edited(self):
        old = '必须保留单文件 1200 行上限'
        lines = ['# t', '必须保留单文件 1200 行上限（含注释）', 'x']
        n, lv, note = MA.locate(lines, line_no=2, sha=None, text=old)
        self.assertEqual(lv, 'fuzzy')
        self.assertEqual(n, 2)
        self.assertIn('2', note)

    def test_lost_when_sentence_gone(self):
        lines = ['# t', '完全不同的内容', 'x']
        n, lv, _ = MA.locate(lines, line_no=2, sha=MA.line_sha('没了'), text='没了')
        self.assertEqual((n, lv), (None, 'lost'))

    def test_reconcile_writes_line_number_back(self):
        d = tempfile.mkdtemp(prefix='gov_al_')
        md = Path(d) / 'RULES.md'
        md.write_text('# t\n\n必须保留 1200 行上限\n', encoding='utf-8')
        facts = Path(d) / 'facts.json'
        doc = {'facts': [{'id': 'F-1', 'src': md.as_posix() + '#L1',
                          'md_anchor': MA.make_anchor('必须保留 1200 行上限')}]}
        facts.write_text(json.dumps(doc, ensure_ascii=False), encoding='utf-8')
        stat, moved, lost = AL.reconcile(doc, facts, {}, write=True)
        self.assertEqual(stat['moved'], 1)
        self.assertEqual(stat['lost'], 0)
        new = json.loads(facts.read_text(encoding='utf-8'))
        self.assertTrue(new['facts'][0]['src'].endswith('#L3'))

    def test_reconcile_never_guesses_lost(self):
        d = tempfile.mkdtemp(prefix='gov_al2_')
        md = Path(d) / 'RULES.md'
        md.write_text('# t\n\n别的句子\n', encoding='utf-8')
        facts = Path(d) / 'facts.json'
        doc = {'facts': [{'id': 'F-1', 'src': md.as_posix() + '#L2',
                          'md_anchor': MA.make_anchor('早就删掉的那句')}]}
        facts.write_text(json.dumps(doc, ensure_ascii=False), encoding='utf-8')
        stat, moved, lost = AL.reconcile(doc, facts, {}, write=True)
        self.assertEqual(stat['lost'], 1)
        new = json.loads(facts.read_text(encoding='utf-8'))
        self.assertTrue(new['facts'][0]['src'].endswith('#L2'))   # 原位不动

    def test_gaps_counts_rule_docs_only(self):
        d = tempfile.mkdtemp(prefix='gov_al3_')
        root = Path(d)
        (root / 'README.md').write_text(
            '# r\n必须一\n不得二\n一律三\n', encoding='utf-8')
        (root / 'notes.md').write_text('必须一\n不得二\n一律三\n', encoding='utf-8')
        (root / '2026-12-11.md').write_text('必须一\n不得二\n一律三\n', encoding='utf-8')
        g = AL.gaps({'facts': []}, {}, [{'include': [root.as_posix()]}])
        rels = [Path(r).name for r, _ in g['suspect_no_anchor']]
        self.assertIn('README.md', rels)
        self.assertNotIn('notes.md', rels)          # 非判据形态
        self.assertNotIn('2026-12-11.md', rels)     # 日期产出
        self.assertEqual(g['denominator']['seen'], 3)


class CatalogGapsTest(unittest.TestCase):
    """名册把「真欠账」与「候选」分开。算错就会两头都错：
    名册外的混进待补（永远还不完），或名册内缺文件却不报（账本看着齐）。"""

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix='gov_cat_')
        self.root = Path(self.d)
        (self.root / 'RULES.md').write_text('必须一\n不得二\n一律三\n', encoding='utf-8')
        (self.root / 'POLICY.md').write_text('必须一\n不得二\n一律三\n', encoding='utf-8')
        (self.root / 'catalog.json').write_text(json.dumps(
            {'groups': [{'name': 'g', 'docs': ['RULES.md', 'GONE.md']}]},
            ensure_ascii=False), encoding='utf-8')
        self._old = C.GOV_HOME
        C.GOV_HOME = self.root

    def tearDown(self):
        C.GOV_HOME = self._old

    def test_catalog_splits_owed_from_candidates(self):
        g = AL.gaps({'facts': []}, {}, [{'include': [self.root.as_posix()]}])
        d = g['denominator']
        self.assertEqual(d['catalog'], 2)                 # 名册两份
        self.assertEqual(d['catalog_anchored'], 0)        # 一条断言都没有
        self.assertIn('GONE.md', g['catalog_missing'])    # 列了但文件不在
        names = [Path(x).name for x in g['catalog_pending']]
        self.assertIn('RULES.md', names)
        self.assertNotIn('POLICY.md', names)              # 名册外不算待办
        cands = [Path(x[0]).name for x in g['out_of_catalog']]
        self.assertEqual(cands, ['POLICY.md'])            # 只进候选池
        keep = [Path(x[0]).name for x in g['suspect_no_anchor']]
        self.assertEqual(keep, ['RULES.md'])              # 名册内的留在待补一栏

    def test_no_catalog_keeps_old_behaviour(self):
        (self.root / 'catalog.json').unlink()
        g = AL.gaps({'facts': []}, {}, [{'include': [self.root.as_posix()]}])
        self.assertEqual(g['denominator']['catalog'], 0)
        names = [Path(x[0]).name for x in g['suspect_no_anchor']]
        self.assertIn('RULES.md', names)                  # 退回按形态判断
        self.assertIn('POLICY.md', names)


class AdoptTest(unittest.TestCase):
    """导入：勘查只读，登记要人的动作，重叠必须显形。"""

    def test_probe_counts_and_never_reads_secrets(self):
        root = _tree({'main.py': 'print(1)\n',
                      '.env': 'API_KEY=very-secret-value\n',
                      'tests/test_a.py': 'assert 1\n'})
        pr = A.probe(root, cfg={})
        self.assertTrue(pr['exists'])
        self.assertEqual(pr['files'], 3)
        self.assertIn('main.py', pr['entries'])
        self.assertIn('.env', pr['sensitive'])
        self.assertNotIn('very-secret-value', json.dumps(pr))   # 只报名字

    def test_overlap_inside_existing_root(self):
        root = _tree({'main.py': 'x\n'})
        cfg = {'targets': {'outer': {'root': root.as_posix()}}}
        pr = A.probe(Path(root) / '', cfg=cfg)
        self.assertEqual(pr['overlap_kind'], 'inside')

    def test_overlap_contains_existing_root(self):
        root = _tree({'sub/main.py': 'x\n'})
        cfg = {'targets': {'inner': {'root': (root / 'sub').as_posix()}}}
        pr = A.probe(root, cfg=cfg)
        self.assertEqual(pr['overlap_kind'], 'contains')

    def test_draft_leaves_goal_empty(self):
        root = _tree({'main.py': 'x\n'})
        d = A.draft(A.probe(root, cfg={}), cfg={})
        self.assertEqual(d['target']['goal'], '')
        self.assertEqual(d['key'], A._slug(root.name))

    def test_duplicate_key_gets_suffix(self):
        cfg = {'targets': {'proj': {'root': '/x'}}}
        d = A.draft(A.probe(_tree({'a.py': 'x\n'}), cfg=cfg), cfg=cfg, key=None)
        self.assertNotEqual(d['key'], 'proj')


if __name__ == '__main__':
    unittest.main()
