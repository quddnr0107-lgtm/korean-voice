import copy
import importlib
import unittest

qa = importlib.import_module('build-spoken-qa')


class EvidenceBeforePublication(unittest.TestCase):
    def setUp(self):
        self.ident = qa.c.job_id('en', 'There is a fox.')
        self.jobs = {self.ident: dict(id=self.ident, text='There is a fox.', lang='en')}
        self.plan = dict(corpus_sha256='a'*64, sentences_sha256='b'*64)
        self.inventory = dict(schema='chagok-bora-v2-restored/v1', complete=True,
                              corpus_sha256='a'*64,
                              clips=[dict(id=self.ident, mp3_sha256='c'*64)])
        self.row = dict(id=self.ident, source_sha256=self.ident, source='There is a fox.',
                        language='en', mp3_sha256='c'*64, prompt_used=False, status='matched',
                        attempts=[dict(text='There is a fox.', exact_normalized=True)])
        self.collection = dict(schema='chagok-asr-collection/v1', corpus_sha256='a'*64,
                               sentences_sha256='b'*64, publication_allowed=False,
                               checked=1, results=[self.row])
        self.review = dict(schema='chagok-bora-explicit-spoken-review/v1',
                           corpus_sha256='a'*64, reviewer='assistant',
                           manual_listening_claimed=False, collection_sha256=['d'*64], decisions=[])

    def build(self, **kwargs):
        return qa.build(self.plan, self.jobs, self.inventory,
                        [('d'*64, self.collection)], self.review, **kwargs)

    def test_complete_evidence_requires_explicit_publication(self):
        self.assertTrue(self.build()['complete'])
        self.assertFalse(self.build()['publication_allowed'])
        self.assertTrue(self.build(approve=True)['publication_allowed'])

    def test_old_recognition_cannot_cover_replaced_mp3(self):
        self.inventory['clips'][0]['mp3_sha256'] = 'e'*64
        with self.assertRaisesRegex(ValueError, 'different_audio'):
            self.build(approve=True)

    def test_missing_recognition_stays_incomplete(self):
        self.collection.update(checked=0, results=[])
        result = self.build(approve=True)
        self.assertFalse(result['complete'])
        self.assertFalse(result['publication_allowed'])
        self.assertEqual(result['unresolved'][0]['reason'], 'missing_authenticated_recognition')

    def test_mismatch_is_not_an_exact_pass_or_implicit_review(self):
        self.row['attempts'][0]['text'] = 'There is a dog.'
        with self.assertRaisesRegex(ValueError, 'false_exact'):
            self.build(approve=True)
        self.row['attempts'][0]['exact_normalized'] = False
        self.row['status'] = 'review_required'
        self.assertFalse(self.build(approve=True)['publication_allowed'])

    def test_explicit_uncertainty_is_separate_from_exact(self):
        self.row.update(status='review_required',
                        attempts=[dict(text='There is a box.', exact_normalized=False)])
        self.review['decisions'] = [dict(id=self.ident, mp3_sha256='c'*64,
            status='reviewed_uncertain', basis='fixture_written_review',
            reason='Recognition remains ambiguous; this fixture does not claim correct pronunciation.')]
        result = self.build(approve=True)
        self.assertEqual(result['statuses'], {'reviewed_uncertain': 1})
        self.assertNotIn('asr_exact', result['statuses'])

    def test_a_review_for_different_evidence_is_rejected(self):
        self.review['collection_sha256'] = ['e'*64]
        with self.assertRaisesRegex(ValueError, 'stale_collection'):
            self.build(approve=True)

    def test_repair_requires_both_actual_selected_audio_transcripts(self):
        repair = dict(mp3_sha256='c'*64, approval_basis='both_normalized_exact', asr={})
        for model in ('small', 'turbo'):
            repair['asr'][model] = dict(mp3_sha256='c'*64, exact_normalized=True,
                                        text='There is a fox.')
        self.assertTrue(self.build(repairs={self.ident: repair}, approve=True)['publication_allowed'])
        repair['asr']['turbo']['text'] = 'There is a dog.'
        with self.assertRaisesRegex(ValueError, 'repair_recognition'):
            self.build(repairs={self.ident: repair}, approve=True)


if __name__ == '__main__':
    unittest.main()
