"""Evidence-binding and non-approval boundaries of the three-model comparison."""
import copy
import importlib
import json
from pathlib import Path
import tempfile
import unittest

m=importlib.import_module('asr-ja-crosscheck')

def pair(source, earlier, new):
    ident=m.c.job_id('ja',source)
    prior=dict(id=ident,source_sha256=ident,source=source,mp3_sha256='1'*64,
        references=[dict(day=1,level=1)],triage=dict(category='regeneration_candidate_pending_audio',source_reading_alternatives=[]),
        attempts=[dict(model=name,revision='fixture-revision',text=text) for name,text in zip(('small','turbo'),earlier)])
    record=dict(id=ident,source_sha256=ident,source=source,mp3_sha256='1'*64,receipt_sha256='2'*64,
        key=ident+'--original',status='transcribed',text=new,model=dict(repo='reazon-research/reazonspeech-k2-v2',revision='fixture-revision'))
    return prior,record

def compare(prior,record):
    ref=dict(path='fixture.json',sha256='3'*64,json_pointer='/results/0')
    return m.compare_bound_row(prior,record,ref,ref,[])

class CrosscheckTests(unittest.TestCase):
    def test_reazon_support_does_not_erase_both_earlier_disagreements(self):
        prior,record=pair('橋。',['はっしー','はっしー。'],'はし')
        saved=copy.deepcopy(prior);out=compare(prior,record)
        self.assertTrue(out['reazon_supports_source_written_form'])
        self.assertEqual(out['prior_models_with_differences'],['small','turbo'])
        self.assertEqual(out['relation'],'reazon_written_support_with_prior_disagreement')
        self.assertEqual(out['original_prior_evidence'],saved)
        self.assertFalse(out['retention_approved'])
        self.assertFalse(out['automatic_approval'])

    def test_earlier_safe_result_does_not_hide_reazon_phoneme_difference(self):
        prior,record=pair('橋。',['はし'],'はっしー')
        out=compare(prior,record)
        self.assertEqual(out['relation'],'reazon_difference_despite_prior_written_support')
        self.assertEqual(out['reazon_category'],'observed_phoneme_word_or_grammar_difference')
        self.assertFalse(out['reazon_supports_source_written_form'])
        self.assertFalse(out['models']['turbo']['present'])
        self.assertIsNone(out['models']['turbo']['text'])
        self.assertEqual(out['actual_transcript_models'],2)

    def test_audio_or_source_swap_is_rejected(self):
        for changed,value in [('mp3_sha256','9'*64),('source','箸。'),('source_sha256','8'*64)]:
            prior,record=pair('橋。',['はし'],'はし');record[changed]=value
            with self.assertRaises(ValueError):compare(prior,record)

    def test_prefix_omission_is_only_diagnostic_never_safe(self):
        result=m.classify_text('今日、学校に行ってみて。','学校に行ってみて','reazon',2)
        self.assertEqual(result['category'],'observed_phoneme_word_or_grammar_difference')
        self.assertEqual(result['omitted_source_prefix']['source_fragment'],'今日、')
        self.assertFalse(result['supports_source_written_form'])
        self.assertFalse(result['automatic_approval'])

    def test_literal_vs_same_word_orthography_vs_homophone(self):
        cases=[('橋。','橋','normalized_literal_exact',True),
            ('橋。','はし','safe_same_word_orthography',True),
            ('橋。','箸','established_homophone_review',False),
            ('塔を描いてください。','等を書いてください','conditional_reading_or_spelling_review',False)]
        for source,text,category,support in cases:
            with self.subTest(text=text):
                result=m.classify_text(source,text,'reazon',2)
                self.assertEqual(result['category'],category)
                self.assertEqual(result['supports_source_written_form'],support)

    def test_exact_pair_manual_annotations_cannot_be_used_as_safe_aliases(self):
        for source,text,kind,reason in m._MANUAL_PAIRS:
            with self.subTest(source=source):
                result=m.classify_text(source,text,'reazon',2)
                self.assertFalse(result['supports_source_written_form'])
                self.assertFalse(result['automatic_approval'])
                self.assertIsNotNone(result['exact_pair_manual_review'])
                changed=m.classify_text(source,text+'別文','reazon',2)
                self.assertIsNone(changed['exact_pair_manual_review'])

    def test_missing_recognition_is_not_written_support(self):
        prior,record=pair('橋。',['はし'],'');record['status']='error'
        out=compare(prior,record)
        self.assertFalse(out['models']['reazon']['present'])
        self.assertEqual(out['reazon_category'],'recognition_evidence_unavailable')
        self.assertFalse(out['reazon_supports_source_written_form'])

    def test_actual_collected_receipt_pin_cannot_be_swapped(self):
        path=m.ROOT/'asr-ja-followup-collected/summary.json'
        data=json.loads(path.read_text());data['results'][0]['receipt_sha256']='9'*64
        with tempfile.TemporaryDirectory() as directory:
            base=Path(directory);altered=base/'altered.json';altered.write_text(json.dumps(data,ensure_ascii=False))
            with self.assertRaises(ValueError):
                m.crosscheck(altered,m.ROOT/'asr-reuse-ja-triage.json',m.ROOT/'asr-ja-followup-request.json',base/'out.json')


if __name__=='__main__':unittest.main(verbosity=2)
