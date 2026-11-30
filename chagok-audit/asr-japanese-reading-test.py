"""Regressions for actual Chagok ASR mistakes; no ASR/dictionary dependencies.

Run: python chagok-audit/asr-japanese-reading-test.py
The full-course test is deliberately pinned to the reviewed manuscript. A source
change requires a new reading/coverage review, not a silent fallback to pykakasi.
"""
from __future__ import annotations
from collections import Counter
import hashlib
import importlib.util
import json
from pathlib import Path
import unittest

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('chagok_safe_ja', HERE / 'asr-japanese-reading.py')
ja = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ja)


class JapaneseReadingTests(unittest.TestCase):
    def assertSafe(self, source, transcript):
        self.assertTrue(ja.verifyequivalent(source, transcript), (source, transcript, ja.classify(source, transcript)))

    def assertUnsafe(self, source, transcript, kind='mismatch'):
        result = ja.classify(source, transcript)
        self.assertFalse(result['equivalent'], (source, transcript, result))
        self.assertEqual(result['kind'], kind, (source, transcript, result))

    def test_context_readings_fix_observed_dictionary_errors(self):
        cases = [
            ('今日はざくろを一つ持ってきたよ。', 'きょうはざくろをひとつもってきたよ'),
            ('今朝', 'けさ'), ('明日', 'あした'),
            ('朝ご飯', 'あさごはん'), ('お昼ご飯', 'おひるごはん'),
            ('夕ご飯', 'ゆうごはん'), ('ご飯', 'ごはん'),
            ('君と', 'きみと'), ('練習の間', 'れんしゅうのあいだ'),
            ('片足で跳んで', 'かたあしでとんで'),
            ('ほうれん草', 'ほうれんそう'), ('市場', 'いちば'),
            ('スケート場', 'すけーとじょう'), ('キャンプ場', 'きゃんぷじょう'),
            ('船着き場', 'ふなつきば'), ('二枚貝', 'にまいがい'),
            ('ムール貝', 'むーるがい'), ('一羽', 'いちわ'),
            ('一回', 'いっかい'), ('世界中', 'せかいじゅう'),
            ('青銅色', 'せいどうしょく'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(ja.reading(source), expected)
                self.assertSafe(source, expected)

    def test_dictionary_misreadings_are_not_accepted(self):
        cases = [
            ('今日は', 'こんにちは'),
            ('今日はざくろを一つ持ってきたよ。', 'こんにちはザクロを一つ持ってきたよ'),
            ('朝ご飯', 'あさごめし'), ('お昼ご飯', 'おひるごめし'),
            ('夕ご飯', 'ゆうごめし'), ('ご飯', 'ごめし'),
            ('君と', 'くんと'), ('練習の間', 'れんしゅうのかん'),
            ('片足で跳んで', 'かたあしではんで'),
            ('ほうれん草', 'ほうれんくさ'), ('市場', 'しじょう'),
            ('スケート場', 'すけーとば'), ('キャンプ場', 'きゃんぷば'),
            ('船着き場', 'ふなつききば'), ('二枚貝', 'にまいかい'),
            ('ムール貝', 'むーるかい'), ('青銅色', 'せいどういろ'),
        ]
        for source, transcript in cases:
            with self.subTest(source=source, transcript=transcript):
                self.assertUnsafe(source, transcript)

    def test_genuine_spelling_variants(self):
        cases = [
            ('見て、イタチだよ。', '見て、いたちだよ'),
            ('キツネがいるよ。', '狐が居るよ'),
            ('シカが見えるよ。', '鹿が見えるよ'),
            ('ムシクイを見つけてみて。', '虫食いを見つけてみて'),
            ('今朝、学校で私の青い鉛筆が見つかったよ。', 'けさ、学校で私の青い鉛筆が見つかったよ'),
            ('ざくろを一つ持っているよ。', 'ザクロを1つ持っているよ'),
            ('ハヤブサが一羽。', '隼が１羽'),
            ('もう一回一緒にはってもいい？', 'もう1回一緒に這ってもいい'),
            ('まばたきする', '瞬きする'), ('おじぎする', 'お辞儀する'),
            ('カメラ。', 'ｶﾒﾗ'), ('パン。', 'ハ\u309aン'),
        ]
        for source, transcript in cases:
            with self.subTest(source=source, transcript=transcript):
                self.assertSafe(source, transcript)

    def test_draw_has_two_valid_course_readings(self):
        for reading in ('ぼうしをかいて', 'ぼうしをえがいて'):
            self.assertSafe('帽子を描いて。', reading)
        self.assertSafe('描く', 'かく')
        self.assertSafe('描く', 'えがく')
        self.assertSafe('明日', 'あす')
        self.assertSafe('金色', 'こんじき')
        self.assertSafe('銅色', 'あかがねいろ')

    def test_homophones_do_not_imply_lexical_equivalence(self):
        for source, transcript in [('橋', '箸'), ('紙', '髪'), ('紙', '神'), ('梨', '無し')]:
            with self.subTest(source=source, transcript=transcript):
                self.assertEqual(ja.reading(source), ja.reading(transcript))
                self.assertUnsafe(source, transcript)
        self.assertUnsafe('カメラ', '亀ら')
        self.assertUnsafe('カレンダー', 'カレイダー')
        self.assertSafe('カメ', '亀')
        self.assertSafe('たこ', '凧')
        self.assertSafe('タコ', '蛸')
        self.assertUnsafe('たこ', '蛸')
        self.assertUnsafe('タコ', '凧')

    def test_pilot_homophones_are_review_only(self):
        cases = [
            ('帽子を描いて。', '帽子を書いて'),
            ('ハヤブサが一羽。', 'ハヤブサが1話'),
            ('ハヤブサが一羽。', 'ハヤブサが一話'),
            ('もう一回一緒にはってもいい？', 'もう一回一緒に貼ってもいい'),
        ]
        for source, transcript in cases:
            with self.subTest(source=source, transcript=transcript):
                self.assertUnsafe(source, transcript, 'review_homophone')
                self.assertTrue(ja.classify(source, transcript)['pronunciation_compatible'])

    def test_final_lengthening_is_review_only_and_local(self):
        for suffix in ('ぁ', 'あ', 'ー'):
            self.assertUnsafe('この絵には茶色がいいな。', 'この絵には茶色がいいな' + suffix, 'review_final_lengthening')
        self.assertUnsafe('ポンチョ。', 'ポンチョウ')
        self.assertUnsafe('あの背の高い木のそばにキツネが見えるよ。', 'あのー背の高い木のそばにキツネが見えるよ')

    def test_pilot_real_pronunciation_mismatches_stay_flagged(self):
        for transcript in ('タンジリンを一つ', 'タンジュリンを一つ'):
            self.assertUnsafe('タンジェリンを一つ。', transcript)
        for transcript in ('とんちょう', 'トンチョウ'):
            self.assertUnsafe('ポンチョ。', transcript)
        self.assertUnsafe('ハヤブサが一羽。', '早ぶさが位置は')

    def test_no_quantity_particle_tense_negation_or_ending_relaxation(self):
        cases = [
            ('りんごを一つ。', 'りんごを2つ'),
            ('ハヤブサが一羽。', 'ハヤブサが二羽'),
            ('あそこにキツネがいるよ。', 'あそこでキツネがいるよ'),
            ('あそこにキツネがいるよ。', 'キツネがいるよ'),
            ('キツネが見えるよ。', 'キツネが見える'),
            ('キツネが見えるよ。', 'キツネが見えたよ'),
            ('道が分からない。', '道が分かる'),
            ('持ってきたよ。', '持ってくるよ'),
            ('水をください。', '水をくれ'),
            ('スキー', 'スキ'), ('チーズ', 'チズ'),
            ('クジャク', 'クジヤク'), ('カキ', 'カギ'),
        ]
        for source, transcript in cases:
            with self.subTest(source=source, transcript=transcript):
                self.assertUnsafe(source, transcript)

    def test_empty_transcripts_and_unknown_kanji_fail_closed(self):
        for source, transcript in [('水。', ''), ('水。', '…'), ('。', '！'), ('', '')]:
            self.assertUnsafe(source, transcript, 'empty_text')
        self.assertEqual(ja.uncovered_kanji('未登録語'), ['未', '登', '録', '語'])
        self.assertUnsafe('未登録語', 'みとうろくご')

    def test_full_frozen_manuscript_reading_coverage(self):
        data = (HERE / 'reviewed-sentences.json').read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), ja.EXPECTED_MANUSCRIPT_SHA256)
        rows = json.loads(data)
        self.assertEqual(len(rows), 365 * 12)
        self.assertEqual(Counter(r['day'] for r in rows), {day: 12 for day in range(1, 366)})
        failures = []
        for row in rows:
            source = row['ja']
            phonetic = ja.reading(source)
            if ja.uncovered_kanji(source) or ja.KANJI.search(phonetic) or not ja.verifyequivalent(source, phonetic):
                failures.append((row['id'], source, phonetic, ja.uncovered_kanji(source)))
        self.assertEqual(failures, [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
