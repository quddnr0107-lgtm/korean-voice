"""Regression tests against accidental ASR equivalence or evidence rewriting."""
import copy
import importlib
import unittest

m = importlib.import_module('asr-en-ko-triage')


def fixture(source='I can identify a mussel.', transcripts=None, language='en'):
    transcripts = transcripts or ['I can identify a muscle.', 'I can identify a muscle.']
    ident = m.c.job_id(language, source)
    references = [dict(day=1, level=1, slot=language)]
    row = dict(id=ident, language=language, source=source, source_sha256=ident,
               mp3_sha256='a' * 64, prompt_used=False, automatic_approval=False,
               status='review_required', references=references, attempts=[])
    for model, text in zip(('small', 'turbo'), transcripts):
        expected, heard = m.recognizer.normalized(source), m.recognizer.normalized(text)
        errors = m.recognizer.edit_distance(expected, heard)
        row['attempts'].append(dict(model=model, revision=m.recognizer.MODELS[model]['revision'],
                                    text=text, exact_normalized=expected == heard,
                                    same_reading=expected == heard, character_errors=errors,
                                    cer=errors / max(len(expected), 1)))
    return row, {ident:dict(id=ident, text=source, lang=language, references=references)}


class TriageTests(unittest.TestCase):
    def test_exact_case_punctuation_and_korean_spacing(self):
        for source, heard, lang in [('Water.', 'water!', 'en'),
                                     ('여우 한 마리.', '여우한마리', 'ko')]:
            with self.subTest(source=source):
                self.assertEqual(m.classify(source, heard, lang)['kind'], 'normalized_exact')

    def test_only_explicit_source_anchored_number_notation(self):
        for source, heard, lang in [('Can we run one more time?', 'Can we run 1 more time?', 'en'),
                                     ('Before our first class.', 'Before our 1st class.', 'en'),
                                     ('여우 한 마리가 보여.', '여우 1마리가 보여.', 'ko')]:
            with self.subTest(source=source):
                self.assertEqual(m.classify(source, heard, lang)['kind'], 'explicit_number_notation')
        self.assertFalse(m.classify('Can we run one more time?', 'Can we run 2 more time?', 'en')['equivalent'])
        self.assertFalse(m.classify('착한 마리.', '착1마리.', 'ko')['equivalent'])
        self.assertFalse(m.classify('한 마리오.', '1마리오.', 'ko')['equivalent'])

    def test_word_boundaries_apostrophes_and_numeric_symbols_are_not_erased(self):
        for source, heard in [('A board.', 'Aboard.'), ("I can't run.", 'I cant run.'),
                               ('1.5', '15'), ('-1', '1')]:
            with self.subTest(source=source):
                self.assertFalse(m.classify(source, heard, 'en')['equivalent'])
        self.assertFalse(m.classify('1.5개', '15개', 'ko')['equivalent'])

    def test_contractions_and_homophone_words_remain_review_only(self):
        self.assertEqual(m.classify('Here is my notepad.', "Here's my notepad.", 'en')['kind'],
                         'contraction_requires_review')
        value = m.classify('I can identify a mussel.', 'I can identify a muscle.', 'en')
        self.assertFalse(value['equivalent'])
        self.assertEqual(value['kind'], 'homophone_word_requires_review')

    def test_mussel_rule_cannot_hide_an_added_word_or_missing_preposition(self):
        for heard in ['I can identify a muscle now.', 'I identify a muscle.',
                      "I can't identify a muscle."]:
            with self.subTest(heard=heard):
                value = m.classify('I can identify a mussel.', heard, 'en')
                self.assertFalse(value['equivalent'])
                self.assertNotEqual(value['kind'], 'homophone_word_requires_review')

    def test_korean_vowels_particles_and_endings_are_not_relaxed(self):
        for source, heard in [('게 한 마리.', '개 한 마리.'), ('내 새 책.', '내 세 책.'),
                               ('이 종이에 반지를 그려 줘.', '이 종이의 반지를 그려 줘.'),
                               ('금색으로 칠할까 해.', '금색으로 칠할 거예요.')]:
            with self.subTest(source=source):
                self.assertFalse(m.classify(source, heard, 'ko')['equivalent'])

    def test_original_evidence_and_both_attempts_are_preserved(self):
        row, jobs = fixture()
        original = copy.deepcopy(row)
        m.validate_row(row, jobs)
        output = m.triage_row(row)
        self.assertEqual(row, original)
        self.assertEqual({key:output[key] for key in row}, original)
        self.assertFalse(output['triage']['human_listening_performed'])
        self.assertFalse(output['triage']['confirmed_pronunciation_error'])
        self.assertFalse(output['triage']['publication_approved'])
        self.assertEqual(output['triage']['priority'], 3)

    def test_model_source_audio_and_metric_changes_are_rejected(self):
        row, jobs = fixture()
        cases = [('source', 'Changed source.'), ('mp3_sha256', 'not-a-hash')]
        for field, value in cases:
            with self.subTest(field=field):
                bad = copy.deepcopy(row); bad[field] = value
                with self.assertRaises(ValueError):
                    m.validate_row(bad, jobs)
        for field, value in [('revision', '0' * 40), ('character_errors', 0), ('text', 'Different words.')]:
            with self.subTest(field=field):
                bad = copy.deepcopy(row); bad['attempts'][0][field] = value
                with self.assertRaises(ValueError):
                    m.validate_row(bad, jobs)

    def test_homophone_group_records_other_model_changes_explicitly(self):
        row, _ = fixture(transcripts=['I can identify a muscle.', 'I can identify a muscle now.'])
        group = m.review_groups([m.triage_row(row)])['homophone_word_review_candidates'][0]
        self.assertEqual(group['matching_models'], ['small'])
        self.assertTrue(group['other_word_or_syllable_differences_present'])
        self.assertEqual(group['models_with_other_differences'], ['turbo'])
        self.assertFalse(group['automatic_approval'])


if __name__ == '__main__':
    unittest.main()
