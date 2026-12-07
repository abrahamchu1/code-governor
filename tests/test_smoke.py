# -*- coding: utf-8 -*-
"""开源版的测试。只测「判据会不会算错」，不测输出措辞。

为什么不多测：这个工具的价值全在判据上，而**判据算错比判据太松更坏**。
太松会被看见（分数虚高，一眼假），算错只会让人放弃这条线——他会以为
「这东西就是不准」，然后再也不打开它。

所以下面每一条都对应一个真出过的问题，不是为覆盖率凑的。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from lib import common as C          # noqa: E402
from lib import secrets as S         # noqa: E402
from lib import symptoms as SY       # noqa: E402


class PathHitTest(unittest.TestCase):
    """红线命中判定。这条判错，事中门就是个摆设：门开着，谁都能过。"""

    def test_exact_and_prefix(self):
        self.assertTrue(C.path_hit('/a/b/c.py', '/a/b/c.py'))
        self.assertTrue(C.path_hit('/a/b/c.py', '/a/b'))       # 动的是上层目录
        self.assertTrue(C.path_hit('/a/b', '/a/b/c.py'))       # 动的是所在目录
        self.assertFalse(C.path_hit('/a/b/d.py', '/a/b/c.py'))

    def test_glob_needs_fnmatch_not_startswith(self):
        # 拿 startswith 比 'lib/*.py' 永远配不上 'lib/x.py'，
        # 整组通配符红线会静默失效——门还开着，但一条都拦不住。
        self.assertTrue(C.path_hit('/r/lib/x.py', '/r/lib/*.py'))
        # fnmatch 的 `*` 会跨 `/`，所以子目录也命中。这是已知行为，不改：
        # 红线这一侧宁可多拦不可漏拦，放宽判据的代价比多报一条大得多。
        self.assertTrue(C.path_hit('/r/lib/sub/x.py', '/r/lib/*.py'))
        # 但要确认它没有宽到「什么都命中」
        self.assertFalse(C.path_hit('/r/other/x.py', '/r/lib/*.py'))

    def test_trailing_slash(self):
        self.assertTrue(C.path_hit('/a/b/', '/a/b'))


class RedlineIndexTest(unittest.TestCase):
    """空 root 的红线组必须锚在「清单自己所在目录」，不是「正在被检查的目录」。

    写错成 '.' 的后果：条目变成相对路径，门拿到的是绝对路径，两者永远比不上，
    整组红线对事中门静默失效。而更坏的一种错法是锚到被检查目录——
    那样拿它去体检别人的仓库，别人的项目也会被判「有红线、覆盖 0 个文件」，
    S6 永远满分。一个永远不会报错的检查比没有更坏。
    """

    def test_empty_root_anchors_to_manifest_dir(self):
        rl = {'groups': {'g': {'label': '核心', 'root': '',
                               'deny': [{'id': 'x', 'level': 'absolute',
                                         'paths': ['a.py']}]}}}
        idx = C.redline_index(rl)
        paths = [p for p, _lab, _k, _lv in idx]
        want = (C.REDLINES_PATH.parent / 'a.py').as_posix()
        self.assertIn(want, paths, '空 root 应锚到清单所在目录，实际：%s' % paths)
        # 不能出现裸相对路径，否则门永远比不上
        self.assertNotIn('a.py', paths)

    def test_level_defaults_to_advisory(self):
        rl = {'groups': {'g': {'root': '', 'deny': [{'id': 'x', 'paths': ['a.py']}]}}}
        lv = [l for _p, _lab, _k, l in C.redline_index(rl)]
        self.assertEqual(lv, ['advisory'], '缺 level 不能默认成拦截，会把人训练成无脑跳过')


class SecretScanTest(unittest.TestCase):
    """凭据扫描。误报是这套东西最大的敌人——一份天天误报的报告，第三天就没人看了。"""

    def test_real_key_hits(self):
        hits = S.scan_secrets('API_KEY = "sk-abcdefghijklmnopqrstuvwxyz012345"')
        self.assertTrue(hits, '真密钥必须命中')
        self.assertTrue(all('masked' in h for h in hits), '报告里只能是掩码，不能是原值')

    def test_placeholder_not_hit(self):
        for text in ('password = "your_password_here"',
                     'api_key = "CHANGE_ME_PLEASE"',
                     'secret = "${SECRET_FROM_ENV}"',
                     'token = "***"'):
            self.assertEqual(S.scan_secrets(text), [], '占位符被误判成凭据：%s' % text)

    def test_sk_prefix_needs_credential_context(self):
        # Chrome 的 TTS 引擎文件里也有 "fileId": "sk-..."，光看前缀会天天误报
        self.assertEqual(S.scan_secrets('"fileId": "sk-abcdefghijklmnopqrstuvwxyz"'), [])
        self.assertTrue(S.scan_secrets('apiKey: "sk-abcdefghijklmnopqrstuvwxyz"'))

    def test_cert_bundle_is_not_secret(self):
        with tempfile.TemporaryDirectory() as d:
            ca = Path(d) / 'cacert.pem'
            ca.write_text('-----BEGIN CERTIFICATE-----\nxx\n-----END CERTIFICATE-----',
                          encoding='utf-8')
            self.assertIsNone(S.sensitive_file_reason(ca, {'name_globs': ['*.pem']}),
                              'CA 证书包不是私钥，按扩展名一刀切会天天误报')
            key = Path(d) / 'server.key'
            key.write_text('-----BEGIN PRIVATE KEY-----\nxx', encoding='utf-8')
            self.assertIsNotNone(S.sensitive_file_reason(key, {'name_globs': ['*.key']}))


class SmallProjectTest(unittest.TestCase):
    """小项目不该被按大工程的标准扣分。

    3 个文件的脚本没有红线清单不是缺陷；README 写「我的小工具」也算有文档。
    按覆盖率判它，永远 0 分——第一印象就毁了，人不会再跑第二次。
    """

    def _mk(self, d, n):
        for i in range(n):
            (Path(d) / ('m%02d.py' % i)).write_text(
                '"""模块。"""\n\n\ndef f():\n    """做一件事。"""\n    return 1\n',
                encoding='utf-8')
        (Path(d) / 'README.md').write_text('# 小工具\n', encoding='utf-8')

    def test_tiny_project_skips_redline(self):
        with tempfile.TemporaryDirectory() as d:
            self._mk(d, 3)
            rep = SY.run_all(d, with_suggest=False, record=False)
            s6 = [r for r in rep['lines'] if r['id'] == 's6'][0]
            self.assertIsNone(s6['score'], '3 个文件的项目不该被判红线分数')
            self.assertIn('—', SY.render(rep), '不适用的线在终端要显示成 —，不是 0')

    def test_big_project_reports_missing_redlines(self):
        with tempfile.TemporaryDirectory() as d:
            self._mk(d, 12)
            rep = SY.run_all(d, with_suggest=False, record=False)
            s6 = [r for r in rep['lines'] if r['id'] == 's6'][0]
            self.assertIsNotNone(s6['score'], '12 个文件的项目该判红线')
            self.assertLess(s6['score'], 60, '没有红线清单就该低分')


class AggregateTest(unittest.TestCase):
    """不适用的线剔除后，剩余权重必须归一化。

    少一条还按原分母算，等于把「不归它管」当成「它考了 0 分」——
    3 个文件的小工具会因此永远上不了 70 分。
    """

    def test_score_uses_only_applicable_lines(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'a.py').write_text('def f():\n    return 1\n', encoding='utf-8')
            rep = SY.run_all(d, with_suggest=False, record=False)
            scored = [r for r in rep['lines'] if r['score'] is not None]
            self.assertTrue(scored)
            self.assertGreaterEqual(rep['score'], 0)
            self.assertLessEqual(rep['score'], 100)
            self.assertNotIn(rep['score'], (0,), '整份报告不该因为一条线不适用就归零')


class ReportTest(unittest.TestCase):
    """HTML 报告：单文件、无外链、不把「不适用」染成红色。

    band_of(None) 返回红色的话，小项目会被标成「在烂」——那是错的信息，
    比没有信息更坏。
    """

    def test_render_with_none_score(self):
        from lib import check_report as R
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'a.py').write_text('def f():\n    return 1\n', encoding='utf-8')
            rep = SY.run_all(d, with_suggest=False, record=False)
            html = R.render(rep)
        self.assertIn('<html', html.lower())
        self.assertNotIn('http://', html, '报告要能断网打开，不许有外链')
        self.assertNotIn('https://', html)

    def test_band_of_none_is_neutral(self):
        from lib import check_report as R
        label, fg, _bg = R.band_of(None)
        self.assertEqual(label, '不适用')
        self.assertNotEqual(fg, '#A32D2D', '不适用不能染成「在烂」的红')


class TuneGoalTest(unittest.TestCase):
    """目标参与排序，但不参与分数。这两件事分开，系统才不会自己给自己松绑。"""

    def test_gap_direction(self):
        from symptoms import s4_tune as T4
        # 覆盖率越高越好：0.86 对 0.60 已达标
        self.assertTrue(T4._reached('cover_rate', 0.864, 0.60))
        self.assertFalse(T4._reached('cover_rate', 0.40, 0.60))
        # 密度越低越好：0.0085 对 0.03 已达标——方向判反会让模型去「追」一个已超的数
        self.assertTrue(T4._reached('dup_rate', 0.0085, 0.03))
        self.assertFalse(T4._reached('dup_rate', 0.09, 0.03))

    def test_urgency_rises_with_gap(self):
        from symptoms import s4_tune as T4
        near = T4._urgency('s1', 88, {'scores': {'s1': 90}})
        far = T4._urgency('s1', 50, {'scores': {'s1': 90}})
        self.assertGreater(far, near, '离目标越远越该急')
        # 已达标不加急：加急会让「已经很好的线」挤掉真正需要动的
        self.assertEqual(T4._urgency('s1', 95, {'scores': {'s1': 90}}), 1.0)
        # 没给目标就不加急
        self.assertEqual(T4._urgency('s1', 50, None), 1.0)

    def test_goal_does_not_touch_score(self):
        from symptoms import s4_tune as T4
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'a.py').write_text('def f():\n    return 1\n', encoding='utf-8')
            plain = SY.run_all(d, with_suggest=False, record=False)
            aimed = SY.run_all(d, with_suggest=False, record=False,
                               goals={'scores': {'s1': 100}})
        self.assertEqual(plain['score'], aimed['score'],
                         '目标只能改排序和差距，不能把分数抬起来')

    def test_brief_skips_reached_gaps(self):
        """已达标的差距不能出现在「还差什么」里。

        混进去的后果不是数字难看：模型会认真建议你去追一个已经超过的数，
        而那条建议读起来完全合理，人不会怀疑。
        """
        from lib import tune_plan as TP
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'a.py').write_text('def f():\n    return 1\n', encoding='utf-8')
            rep = SY.run_all(d, with_suggest=True, record=False)
            text = TP.brief(TP.gather(d, report=rep))
        self.assertIn('离目标还差什么', text)
        self.assertIn('这是第一轮', text, '没有历史时要说清「没有历史」，不能让章节空着')


class TunePlanTest(unittest.TestCase):
    """模型交回来的判断要过校验。三种错都见过：编路径、给动作不给验收、一次给十件。"""

    def _plan(self, items):
        return {'schema': 'governor-tune-plan-1', 'reading': 'r', 'items': items}

    def test_rejects_fake_path(self):
        from lib import tune_plan as TP
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'a.py').write_text('x = 1\n', encoding='utf-8')
            items, bad = TP.validate(self._plan([{
                'title': '做点什么', 'why': 'w', 'accept': 'a',
                'line': 's1', 'evidence': [{'path': 'lib/nowhere.py'}]}]), d)
        self.assertEqual(items, [], '坐标全编的建议不该留下——没有落点的建议是废话')
        self.assertTrue(any('不存在' in b for b in bad))

    def test_rejects_missing_accept(self):
        from lib import tune_plan as TP
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'a.py').write_text('x = 1\n', encoding='utf-8')
            items, bad = TP.validate(self._plan([{
                'title': '做点什么', 'why': 'w', 'line': 's1',
                'evidence': [{'path': 'a.py'}]}]), d)
        self.assertEqual(items, [])
        self.assertTrue(any('验收' in b for b in bad))

    def test_caps_at_five(self):
        from lib import tune_plan as TP
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'a.py').write_text('x = 1\n', encoding='utf-8')
            items, bad = TP.validate(self._plan([{
                'title': '第 %d 件' % i, 'why': 'w', 'accept': 'a', 'line': 's1',
                'evidence': [{'path': 'a.py'}]} for i in range(9)]), d)
        self.assertEqual(len(items), 5)
        self.assertTrue(any('只收前 5' in b for b in bad))

    def test_to_num_accepts_percent(self):
        from symptoms import common as SC
        self.assertEqual(SC.to_num('90%'), 90.0)
        self.assertEqual(SC.to_num(90), 90.0)
        self.assertIsNone(SC.to_num('不知道'), '读不出来要给 None，不能兜底成 0——0 是合法目标')


class I18nTest(unittest.TestCase):
    """输出语言。这几条防的是「翻了 90%，最后 10% 混在英文报告里」。

    半句中文比全中文更难读：读的人会以为这工具只做了一半，然后关掉它。
    所以这里不测「翻了多少」，测「英文模式下一个中文字都不出现」。
    """

    def setUp(self):
        from lib import i18n as I
        self._was = I.LANG

    def tearDown(self):
        from lib import i18n as I
        I.set_lang(self._was)

    def test_tr_switches_and_falls_back(self):
        from lib import i18n as I
        I.set_lang('zh')
        self.assertEqual(I.tr('中文', 'English'), '中文')
        I.set_lang('en')
        self.assertEqual(I.tr('中文', 'English'), 'English')
        # 缺英文回退中文，不抛错——半句中文比整段崩掉好，审计脚本负责把漏的指出来
        self.assertEqual(I.tr('只有中文'), '只有中文')

    def test_lang_accepts_locale_forms(self):
        from lib import i18n as I
        for v in ('en', 'EN', 'en-US', 'en_US'):
            self.assertEqual(I.set_lang(v), 'en', v)
        # 不认识的值当没设，不能把语言置成空
        self.assertEqual(I.set_lang('klingon'), 'en')
        self.assertEqual(I.set_lang('zh-CN'), 'zh')

    def test_grade_has_english(self):
        from symptoms import thresholds as TH
        from lib import i18n as I
        I.set_lang('en')
        self.assertNotIn('\u5065', TH.grade_of(90), '档位在英文模式下不能是中文')

    def test_labels_switch_language(self):
        """显示名表：同一个键两种说法，且不许出现空值。

        表值写成 `('中文', 'English')`，加键时两格都得填——漏一格不报错，
        只在那张单上显示成空字符串，比显示裸键更难查。
        """
        from lib import labels as L
        from lib import i18n as I
        I.set_lang('zh')
        self.assertEqual(L.state_label('fixing'), '待修')
        self.assertEqual(L.block_label('review'), '等复核')
        I.set_lang('en')
        self.assertEqual(L.state_label('fixing'), 'open')
        self.assertEqual(L.block_label('review'), 'awaiting review')
        for table in (L.STATE_ZH, L.BLOCK_ZH, L.KIND_ZH, L.ORIGIN_ZH, L.OFFICER_ZH):
            for k, pair in table.items():
                self.assertIsInstance(pair, tuple, k)
                self.assertEqual(len(pair), 2, k)
                self.assertTrue(all(pair), '%s 有一格是空的' % k)
        # 表里没有的键原样返回，不能变成 None 或抛错
        self.assertEqual(L.state_label('nonsense'), 'nonsense')

    def _run(self, args, env=None):
        import subprocess
        e = dict(os.environ)
        e.update(env or {})
        return subprocess.run([sys.executable, str(ROOT / 'gov.py')] + args,
                              capture_output=True, text=True, encoding='utf-8',
                              errors='replace', timeout=180, env=e)

    def test_check_has_no_chinese_in_english_mode(self):
        """端到端：真跑一次 --lang en，输出里不许有中文。"""
        import re
        r = self._run(['check', str(ROOT), '--lang', 'en', '--no-suggest'])
        out = (r.stdout or '') + (r.stderr or '')
        zh = re.findall(r'[\u4e00-\u9fff]+', out)
        self.assertEqual(zh[:5], [], '英文模式下 check 输出里还有中文：%s' % zh[:5])

    def test_ticket_and_gate_have_no_chinese_in_english_mode(self):
        """工单与事中门：英文模式下同样不许有中文。

        跑在一份临时状态上（GOV_STATE）。不这么做的话，测的就是这台机器上
        真实工单的标题——那是人写的中文，不是没翻的界面。
        """
        import re
        import tempfile
        state = tempfile.mkdtemp(prefix='gov-test-i18n-')
        try:
            env = {'GOV_STATE': state}
            for args in (['ticket', 'new', '-t', 'demo', '--lang', 'en'],
                         ['ticket', 'list', '--lang', 'en'],
                         ['ticket', 'show', 'T-0001', '--lang', 'en'],
                         ['ticket', 'close', 'T-0001', '--rule', 'criteria',
                          '--lang', 'en'],
                         ['gate', '--action', 'edit', '-p', 'gov.py',
                          '--lang', 'en'],
                         ['gate', '--action', 'send', '-p', 'nope.zip',
                          '--lang', 'en']):
                r = self._run(args, env)
                out = (r.stdout or '') + (r.stderr or '')
                zh = re.findall(r'[\u4e00-\u9fff]+', out)
                self.assertEqual(zh[:5], [],
                                 '%s 的英文输出里还有中文：%s' % (args[0], zh[:5]))
        finally:
            import shutil
            shutil.rmtree(state, ignore_errors=True)

    def test_child_output_survives_local_codepage(self):
        """子进程说 cp936 时也得解对。

        真出过：面板用 QProcess 起 gov.py，Windows 上 stdout 是管道，Python 按
        本地代码页（cp936）吐中文；面板一律按 utf-8 解，整屏中文变替换符。
        修法两条——给子进程补 PYTHONUTF8/PYTHONIOENCODING，解码时先严格 utf-8
        再退 gbk。这里钉住第二条：解码绝不能「一律 replace」。
        """
        text = '中文输出：发现 3 处问题'
        self.assertEqual(C.decode_out(text.encode('gbk')), text)
        self.assertEqual(C.decode_out(text.encode('utf-8')), text)
        self.assertEqual(C.decode_out(b''), '')
        # 真解不动才允许出替换符，且不许抛异常。
        self.assertIn('\ufffd', C.decode_out(b'\xff\xfe\x00abc'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
