"""Focused safety tests for the Japanese text-only triage boundaries."""
from __future__ import annotations
import contextlib
import copy
import importlib
import io
import json
from pathlib import Path
import tempfile
import unittest

m=importlib.import_module('asr-ja-triage')

def row(source,*texts):
    ident=m.c.job_id('ja',source)
    return dict(id=ident,source_sha256=ident,source=source,language='ja',mp3_sha256='1'*64,
        prompt_used=False,status='review_required',reported_status='matched_japanese_reading',
        automatic_approval=False,references=[dict(day=1,level=1,slot='ja')],
        attempts=[dict(model=model,revision='fixture-model-revision',text=text,
            exact_normalized=False,same_reading=False,character_errors=0,cer=0)
            for model,text in zip(('small','turbo'),texts)])

class TriageTests(unittest.TestCase):
    def test_same_word_spelling_does_not_erase_a_particle_change(self):
        source='明日、学校でお昼ご飯を食べるときに、パンをもう少し食べてもいい？'
        self.assertTrue(m.classify_row(row(source,source.replace('ときに','時に')))['safe_written_equivalence'])
        self.assertFalse(m.classify_row(row(source,source.replace('ときに','時は')))['safe_written_equivalence'])
        self.assertTrue(m.classify_row(row('くし。','櫛'))['safe_written_equivalence'])
        self.assertFalse(m.classify_row(row('くし。','串'))['safe_written_equivalence'])

    def test_homophone_evidence_is_review_only_with_additional_differences_stated(self):
        good=m.classify_row(row('帽子を描いて。','帽子を書いて'))
        self.assertEqual(good['category'],'homophone_review')
        self.assertFalse(good['safe_written_equivalence'])
        self.assertFalse(good['attempt_analyses'][0]['homophone_additional_differences'])
        self.assertTrue(good['all_attempts_explained_by_homophones_or_safe_spellings'])
        mixed=m.classify_row(row('帽子を描いて。','帽子を変えて','帽子を書いて'))
        self.assertEqual(mixed['category'],'homophone_review')
        self.assertFalse(mixed['all_attempts_explained_by_homophones_or_safe_spellings'])
        self.assertEqual(mixed['homophone_bundle_unexplained_attempt_indices'],[0])
        changed=m.classify_row(row('帽子を描いて。','帽子を急に書いて','帽子を急に書いて'))
        self.assertFalse(changed['safe_written_equivalence'])
        self.assertEqual(changed['category'],'regeneration_candidate_pending_audio')
        self.assertTrue(changed['attempt_analyses'][0]['homophone_additional_differences'])

    def test_counter_homophone_is_not_a_quantity_or_extra_word_alias(self):
        pure=m.classify_row(row('ハヤブサが一羽。','ハヤブサが1話'))
        self.assertEqual(pure['category'],'homophone_review')
        changed=m.classify_row(row('ハヤブサが一羽。','ピンチが1話'))
        self.assertFalse(changed['safe_written_equivalence'])
        self.assertTrue(changed['attempt_analyses'][0]['homophone_additional_differences'])
        for heard in ('ハヤブサが2羽','ハヤブサが1は'):
            self.assertFalse(m.classify_row(row('ハヤブサが一羽。',heard))['safe_written_equivalence'])

    def test_lengthening_remains_separate_from_homophone_approval(self):
        for source,heard,category in [
            ('この絵には茶色がいいな。','この絵には茶色がいいなぁ','sentence_final_lengthening_review'),
            ('カレイ。','カレー','vowel_length_or_ending_review'),
            ('カフェ。','カーフェ','vowel_length_or_ending_review')]:
            with self.subTest(source=source):
                verdict=m.classify_row(row(source,heard))
                self.assertEqual(verdict['category'],category)
                self.assertFalse(verdict['safe_written_equivalence'])
                self.assertFalse(verdict['automatic_approval'])
                self.assertEqual(verdict['homophone_attempt_indices'],[])

    def test_context_errors_and_absent_second_model_are_visible(self):
        verdict=m.classify_row(row('あの市場。','あの史上'))
        self.assertEqual(verdict['category'],'contextual_reading_review')
        self.assertTrue(verdict['second_model_needed'])
        self.assertFalse(verdict['safe_written_equivalence'])
        for source,heard in [('今日は','こんにちは'),('朝ご飯','あさごめし'),
            ('キツネが見えるよ。','キツネが見える'),('道が分からない。','道が分かる')]:
            self.assertFalse(m.classify_row(row(source,heard))['safe_written_equivalence'])

    def test_added_speech_is_a_review_candidate_never_a_confirmed_defect(self):
        verdict=m.classify_row(row('手をたたいてもいい？','手を叩いてもいい追加発話','手を叩いてもいい追加発話'))
        self.assertEqual(verdict['category'],'regeneration_candidate_pending_audio')
        self.assertEqual(verdict['attempt_analyses'][0]['additional_transcribed_tail'],'追加発話')
        self.assertFalse(verdict['pronunciation_defect_confirmed'])
        self.assertFalse(verdict['audio_listened'])
        self.assertEqual(verdict['next_action'],'compare_candidate_audio_and_evidence_before_explicit_selection')

    def test_new_same_word_partial_spellings_are_narrow(self):
        pairs=[('私専用のくし。','わたし専用のくし'),
            ('ハリネズミがいる。','針ネズミがいる'),
            ('この絵には藍色がいいな。','この絵にはアイ色がいいな'),
            ('タツノオトシゴ。','たつの落としご'),
            ('オオヤマネコがいる。','お、お山猫がいる')]
        for source,heard in pairs:
            with self.subTest(source=source):
                verdict=m.classify_row(row(source,heard))
                self.assertTrue(verdict['safe_written_equivalence'])
                self.assertFalse(verdict['automatic_approval'])
                self.assertFalse(m.classify_row(row(source,heard+'ね'))['safe_written_equivalence'])
        for source,heard in [('私専用のくし。','わたし専有のくし'),
            ('ハリネズミがいる。','張りネズミがいる'),
            ('この絵には藍色がいいな。','この絵には愛色がいいな'),
            ('タツノオトシゴ。','タスノオトシゴ'),
            ('オオヤマネコがいる。','お山猫がいる')]:
            self.assertFalse(m.classify_row(row(source,heard))['safe_written_equivalence'])

    def test_all_declared_same_word_spellings_against_frozen_course(self):
        manuscript=json.loads((m.ROOT/'reviewed-sentences.json').read_text())
        checked=0
        for sentence in manuscript:
            source=sentence['ja']
            for code,expected,observed,note in m.SPELLINGS:
                if expected not in source:continue
                heard=source.replace(expected,observed)
                with self.subTest(rule=code,source=source):
                    self.assertTrue(m.classify_row(row(source,heard))['safe_written_equivalence'])
                    self.assertFalse(m.classify_row(row(source,heard+'別文'))['safe_written_equivalence'])
                checked+=1
        self.assertGreater(checked,120)

    def test_new_homophones_are_never_safe_or_audio_approved(self):
        pairs=[('私たちは行進する。','私たちは更新する'),
            ('ぶどうが一つ見えるよ。','武道が一つ見えるよ'),
            ('いちじくが一つ見えるよ。','一軸が一つ見えるよ'),
            ('今日は銅色を選んで。','今日は同色を選んで'),
            ('キジを見つけたよ。','記事を見つけたよ'),
            ('スズメを見つけたよ。','鈴芽を見つけたよ'),
            ('紙にお皿を描いてくれる？','神にお皿を書いてくれる'),
            ('クラゲだと分かるよ。','喰らげだとわかるよ'),
            ('くるりと回ってもいい？','来るりと回ってもいい'),
            ('カラスが一羽。','カラスが位置は'),
            ('絵の中にワシを見つけたよ。','絵の中には死を見つけたよ'),
            ('木のそばにワピチが見えるよ。','木のそばにはピチが見えるよ')]
        for source,heard in pairs:
            with self.subTest(source=source):
                verdict=m.classify_row(row(source,heard))
                self.assertEqual(verdict['category'],'homophone_review')
                self.assertFalse(verdict['safe_written_equivalence'])
                self.assertFalse(verdict['automatic_approval'])
                self.assertTrue(verdict['all_attempts_explained_by_homophones_or_safe_spellings'])
                extra=m.classify_row(row(source,heard+'ね'))
                self.assertFalse(extra['all_attempts_explained_by_homophones_or_safe_spellings'])
                self.assertTrue(extra['attempt_analyses'][0]['homophone_additional_differences'])

    def test_polyphonic_kanji_and_titles_need_reading_disambiguation(self):
        for source,heard in [('塔を描いてください。','等を書いてください'),
            ('鼻歌を歌う。','花歌を歌う'),('ハヤブサが一羽。','ハヤブサが1は')]:
            with self.subTest(source=source):
                verdict=m.classify_row(row(source,heard))
                self.assertEqual(verdict['category'],'uncertain_spelling_review')
                self.assertFalse(verdict['safe_written_equivalence'])
                self.assertFalse(verdict['all_attempts_explained_by_homophones_or_safe_spellings'])
                self.assertEqual(verdict['homophone_attempt_indices'],[])
                self.assertEqual(verdict['conditional_homophone_attempt_indices'],[0])
        mixed=m.classify_row(row('カラスが一羽。','カラスが位置は','カラスが1は'))
        self.assertEqual(mixed['category'],'homophone_review')
        self.assertFalse(mixed['all_attempts_explained_by_homophones_or_safe_spellings'])
        self.assertEqual(mixed['homophone_bundle_unexplained_attempt_indices'],[1])

    def test_nonstandard_kanji_is_not_assigned_a_convenient_reading(self):
        for source,heard in [('オコジョが見えるよ。','お子女が見えるよ'),
            ('クズリが見えるよ。','崩りが見えるよ'),('私の電卓。','私の伝託'),
            ('あれはセイウチだよ。','あれは声打ちだよ'),
            ('本の中のオヒョウ。','本の中のお表')]:
            with self.subTest(source=source):
                verdict=m.classify_row(row(source,heard))
                self.assertEqual(verdict['category'],'uncertain_spelling_review')
                self.assertFalse(verdict['safe_written_equivalence'])
                self.assertEqual(verdict['homophone_attempt_indices'],[])

    def test_uncertain_spelling_does_not_hide_ending_or_particle_differences(self):
        ending=m.classify_row(row('この絵には銅色がいいな。','この絵にはどう色がいいなぁ'))
        self.assertEqual(ending['category'],'uncertain_spelling_review')
        self.assertTrue(ending['attempt_analyses'][0]['uncertain_spelling_with_final_lengthening'])
        self.assertTrue(ending['attempt_analyses'][0]['length_or_ending_evidence'])
        self.assertFalse(ending['safe_written_equivalence'])
        starfish=m.classify_row(row('ヒトデを見分けられるよ。','人でお見分けられるよ'))
        self.assertEqual(starfish['category'],'uncertain_spelling_review')
        self.assertTrue(starfish['attempt_analyses'][0]['homophone_additional_differences'])
        self.assertFalse(starfish['safe_written_equivalence'])
        different=m.classify_row(row('ヒトデを見分けられるよ。','人でが見分けられるよ'))
        self.assertFalse(different['attempt_analyses'][0]['uncertain_spelling_rewrite_matches_whole_source'])

    def test_observed_phoneme_changes_remain_review_candidates(self):
        for source,heard in [('定規。','テーキ'),('ガチョウ。','ガッチョー'),
            ('電車を描いて。','電子を書いて'),('イカ。','行こう'),
            ('二枚貝を見分けられるよ。','二枚回を見分けられるよ'),
            ('スケート場に行ってみよう。','スケート課に行ってみよう'),
            ('絵筆。','いつ'),('絵筆があるよ。','F字があるよ'),
            ('朱色。','水色'),('指輪を描いてくれる？','指を描いてくれる')]:
            with self.subTest(source=source):
                verdict=m.classify_row(row(source,heard,heard))
                self.assertEqual(verdict['category'],'regeneration_candidate_pending_audio')
                self.assertTrue(verdict['suggested_regeneration_candidate'])
                self.assertFalse(verdict['safe_written_equivalence'])
                self.assertFalse(verdict['pronunciation_defect_confirmed'])
                self.assertFalse(verdict['audio_listened'])

    def test_new277_same_word_spellings_do_not_relax_particles_or_readings(self):
        for source,heard in [('アライグマがいる。','洗いグマがいる'),
            ('メロンを一つ持ってきたよ。','メロンを一つ持って来たよ'),
            ('今日、はちみつをもう少し食べてもいい？','今日、蜂蜜をもう少し食べてもいい'),
            ('この絵には紺色がいいな。','この絵にはこん色がいいな'),
            ('私たちはパドルでこぐ。','私たちはパドルで漕ぐ'),
            ('私たちはつま先で歩く。','私たちは爪先で歩く'),
            ('船着き場に行ってみてください。','船つき場に行ってみてください'),
            ('オニカマスを見分けられるよ。','鬼かますを見分けられるよ')]:
            with self.subTest(source=source):
                verdict=m.classify_row(row(source,heard))
                self.assertTrue(verdict['safe_written_equivalence'])
                self.assertFalse(m.classify_row(row(source,heard+'よね'))['safe_written_equivalence'])
        for source,heard in [('今日、はちみつをもう少し食べてもいい？','今日、蜂蜜ももう少し食べてもいい'),
            ('今日、はちみつをもう少し食べてもいい？','こんにちはちみつをもう少し食べてもいい'),
            ('メロンを一つ持ってきたよ。','メロンを一つ持って行ったよ'),
            ('私たちはつま先で歩く。','私たちはつめ先で歩く'),
            ('船着き場に行ってみてください。','船つき場で行ってみてください')]:
            self.assertFalse(m.classify_row(row(source,heard))['safe_written_equivalence'])

    def test_puffin_segmentation_is_homophone_not_consonant_error(self):
        for heard in ('二室のめどりが一羽','2室のめどりが一羽','荷室のめどりが一羽'):
            verdict=m.classify_row(row('ニシツノメドリが一羽。',heard))
            self.assertEqual(verdict['category'],'homophone_review')
            self.assertFalse(verdict['safe_written_equivalence'])
            self.assertFalse(verdict['attempt_analyses'][0]['observed_difference_notes'])
        wrong='2室のめどりが1位は'
        verdict=m.classify_row(row('ニシツノメドリが一羽。',wrong,wrong))
        self.assertEqual(verdict['category'],'regeneration_candidate_pending_audio')
        self.assertTrue(verdict['attempt_analyses'][0]['homophone_additional_differences'])
        self.assertFalse(verdict['all_attempts_explained_by_homophones_or_safe_spellings'])

    def test_new277_known_homophones_are_separate_from_same_word_aliases(self):
        pairs=[('泊まったホテル。','止まったホテル'),('私のくし。','私の駆使'),
            ('橋を描いてくれる？','箸を書いてくれる'),
            ('コウモリが見えるよ。','こう森が見えるよ'),
            ('私の方位磁針。','私の包囲自身'),
            ('ミソサザイを見つけたよ。','味噌サザイを見つけたよ'),
            ('一緒にパドルでこいでもいい？','一緒にパドルで恋でもいい'),
            ('私たちはよじ登る。','私たちは4時昇る'),
            ('カレイを見分けられるよ。','華麗を見分けられるよ'),
            ('私のうちわ。','私の内輪'),('私のうちわ。','私のうちは'),
            ('指輪。','指は')]
        for source,heard in pairs:
            with self.subTest(source=source):
                verdict=m.classify_row(row(source,heard))
                self.assertEqual(verdict['category'],'homophone_review')
                self.assertFalse(verdict['safe_written_equivalence'])
                self.assertFalse(verdict['automatic_approval'])

    def test_new277_conditional_readings_do_not_become_established_homophones(self):
        for source,heard in [('あれはイカだよ。','あれは如何だよ'),
            ('ハヤブサを見つけたよ。','早ぶさを見つけたよ'),
            ('お城を描いて。','お白を書いて'),('私のうちわ。','私の家は')]:
            with self.subTest(source=source):
                verdict=m.classify_row(row(source,heard))
                self.assertEqual(verdict['category'],'uncertain_spelling_review')
                self.assertFalse(verdict['safe_written_equivalence'])
                self.assertFalse(verdict['all_attempts_explained_by_homophones_or_safe_spellings'])
                self.assertEqual(verdict['homophone_attempt_indices'],[])

    def test_new277_long_vowels_and_loanword_variants_are_never_safe(self):
        for source,heard in [('毛布。','モーフ'),('オウム。','オーム'),
            ('コヨーテ。','こようて'),('マーモット。','まあもっと'),
            ('オオカミがいる。','おー髪がいる'),
            ('あそこにオオカミがいるよ。','ああそこに狼がいるよ')]:
            with self.subTest(source=source):
                verdict=m.classify_row(row(source,heard))
                self.assertEqual(verdict['category'],'vowel_length_or_ending_review')
                self.assertFalse(verdict['safe_written_equivalence'])
        for source,heard in [('キヌアを食べてもいい？','キノアを食べてもいい'),
            ('さくらんぼを一つ。','さくらんぼう一つ')]:
            verdict=m.classify_row(row(source,heard))
            self.assertEqual(verdict['category'],'uncertain_spelling_review')
            self.assertFalse(verdict['safe_written_equivalence'])

    def test_new277_omissions_and_other_verbs_are_not_punctuation_changes(self):
        for source,heard in [('私たちははうことができるよ。','私たちはうことができるよ'),
            ('家を描いてくれる？','家を変えてくれる'),
            ('お昼ご飯を食べるときに。','お昼ご飯も食べるときに'),
            ('ほうれん草をもう少し食べてもいい？','ほうれん草もう少し食べてもいい'),
            ('たった今、クジャクを見つけたよ。','た、た今、クジャクを見つけたよ'),
            ('ニンニクを食べてもいい？','ニンクを食べてもいい'),
            ('うちわを用意してください。','内話を用意してください')]:
            with self.subTest(source=source):
                verdict=m.classify_row(row(source,heard,heard))
                self.assertEqual(verdict['category'],'regeneration_candidate_pending_audio')
                self.assertFalse(verdict['safe_written_equivalence'])
                self.assertFalse(verdict['pronunciation_defect_confirmed'])

    def test_expected_reading_is_declared_without_claiming_observed_audio(self):
        verdict=m.classify_row(row('船着き場を描いて。','船つき場を書いて'))
        self.assertEqual(verdict['source_preferred_reading'],'ふなつきばをかいて')
        alternatives={x['source_fragment']:x['readings'] for x in verdict['source_reading_alternatives']}
        self.assertEqual(set(alternatives['描いて']),{'かいて','えがいて'})
        self.assertFalse(verdict['audio_listened'])

    def test_a_safe_model_does_not_hide_the_other_transcript(self):
        original=row('クズリが見えるよ。','崩れが見えるよ','くずりが見えるよ')
        saved=copy.deepcopy(original)
        verdict=m.classify_row(original)
        self.assertTrue(verdict['safe_written_equivalence'])
        self.assertTrue(verdict['other_attempts_have_differences'])
        self.assertEqual(verdict['safe_attempt_indices'],[1])
        self.assertEqual(original,saved)

    def test_report_preserves_raw_evidence_and_input_digest(self):
        original=row('水。','みず')
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'input.json';out=root/'triage.json';homophones=root/'homophones.json'
            source.write_text(json.dumps([original],ensure_ascii=False))
            with contextlib.redirect_stdout(io.StringIO()):report=m.triage(source,out,homophones)
            actual=json.loads(out.read_text())
            self.assertEqual(actual['input_sha256'],m.c.sha(source.read_bytes()))
            self.assertEqual(actual['results'][0]['attempts'],original['attempts'])
            self.assertEqual(actual['results'][0]['mp3_sha256'],original['mp3_sha256'])
            self.assertFalse(actual['publication_allowed'])
            self.assertFalse(actual['audio_listened'])
            self.assertEqual(actual['pronunciation_defects_confirmed'],0)
            self.assertFalse(any('require actual listening' in rule for rule in actual['policy']))
            self.assertEqual(json.loads(homophones.read_text())['triage_report_sha256'],m.c.sha(out.read_bytes()))

    def test_followup_preserves_original_audio_and_previous_verdict(self):
        original=row('私専用のくし。','わたし専用のくし')
        original['triage']=dict(category='unresolved_transcript_review')
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'baseline.json';output=root/'followup.json'
            source.write_text(json.dumps(dict(input_sha256='a'*64,selected=[original]),ensure_ascii=False))
            report=m.followup(source,output);actual=report['results'][0]
            self.assertEqual(actual['attempts'],original['attempts'])
            self.assertEqual(actual['mp3_sha256'],original['mp3_sha256'])
            self.assertEqual(actual['previous_triage'],original['triage'])
            self.assertEqual(actual['updated_category'],'safe_written_equivalence')
            self.assertEqual(report['baseline_sha256'],m.c.sha(source.read_bytes()))
            self.assertFalse(report['audio_listened'])

if __name__=='__main__':unittest.main(verbosity=2)
