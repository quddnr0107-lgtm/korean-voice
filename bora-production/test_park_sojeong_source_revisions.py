"""Fixed source revisions and historical private delivery; no real keys or media."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import park_sojeong_contract as c
import park_sojeong_checkpoint as k
import park_sojeong_delivery as delivery
import test_park_sojeong_checkpoint as fixtures
import test_park_sojeong_delivery as delivery_fixtures

OLD_RECIPE = 'dfeb78ca125c187587e627175b83861fe16fb1337f37bd40f03c2f1e6ae3c9f4'
OLD_CAMPAIGN = '811eeb894fc0097e6e61377dc3546f73d32ff896ab9bc98de57a3c5b9bcdf0ea'
OLD_SCRIPT = 'af014cbdc3452dfa6e94200681ad34618e3eab0e7dcd1756fd412f9b8929470d'
DR043_SCRIPT = '7685f0f129f848bc69435c44b3b184880f330268ba41ad2d89c2c20a41ee7634'


def producer_request(lesson='MS-157', script=OLD_SCRIPT, historical=True):
    request = c.read(c.HERE / 'park-sojeong-request.example.json')
    request.update(request_id='synthetic-source-revision', lesson_id=lesson,
                   expected_script_sha256=script, worker_key='W06', owner_binding_sha256='5'*64)
    if historical:
        request.update(recipe_sha256=OLD_RECIPE, campaign_sha256=OLD_CAMPAIGN)
    return request


def delivery_request(original, producer, generation, candidate):
    return dict(schema='park-sojeong-delivery-request/v1', execution_profile='park_sojeong_private_delivery',
        migration_id=c.MIGRATION, voice_profile_id='park-sojeong', voice_profile_commit=c.PROFILE_COMMIT,
        recipe_sha256=original['recipe_sha256'], request_id='synthetic-historical-delivery',
        worker_key='W06', owner_binding_sha256='6'*64, lesson_id=original['lesson_id'],
        expected_script_sha256=original['expected_script_sha256'],
        expected_wav_sha256=generation['wav_sha256'], expected_mp3_sha256=generation['mp3_sha256'],
        expected_source_revision_id=generation['source_revision_id'], producer=producer, producer_request=original,
        candidate=dict(release_tag='park-sojeong-48k-20261130-v1-'+original['lesson_id'][:2].lower()+'-candidates',
            release_id=1, asset_id=2, name=candidate.name, bytes=candidate.stat().st_size,
            sha256=c.sha(candidate.read_bytes())))


class SourceRevisionScopeTests(unittest.TestCase):
    def test_current_dr043_request_uses_new_bank_and_unchanged_source(self):
        value = producer_request('DR-043', DR043_SCRIPT, historical=False)
        recipe, campaign, checked = c.configuration(request=value)
        self.assertEqual(checked, value)
        self.assertEqual(c.identity(recipe), c.RECIPE_SHA256)
        row = next(row for row in campaign['inputs'] if row['id'] == 'DR-043')
        self.assertEqual(row['file'], 'DR-043.source-'+DR043_SCRIPT+'.sealed.json')

    def test_historical_request_only_enters_explicit_delivery_configuration(self):
        value = producer_request()
        with self.assertRaisesRegex(ValueError, 'park_request_pins'):
            c.configuration(request=value)
        recipe, campaign, checked = c.configuration(request=value, historical_delivery=True)
        self.assertEqual(checked, value)
        self.assertEqual(c.identity(recipe), OLD_RECIPE)
        self.assertEqual(c.identity(campaign), OLD_CAMPAIGN)
        self.assertEqual(recipe['frozen_files'], c.read(c.HERE/'park-sojeong-recipe.json')['frozen_files'])

    def test_historical_admission_has_exact_source_lesson_profile_and_pair(self):
        for change in ({'lesson_id':'DR-043'}, {'expected_script_sha256':DR043_SCRIPT},
                       {'recipe_sha256':'f'*64}, {'campaign_sha256':c.CAMPAIGN_SHA256},
                       {'voice_profile_commit':'f'*40}, {'migration_id':'other'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                c.validate_request({**producer_request(), **change}, historical_delivery=True)
        self.assertEqual(c.HISTORICAL_DELIVERY_SCRIPT_SHA256, OLD_SCRIPT)
        self.assertEqual(c.HISTORICAL_DELIVERY_LESSON, 'MS-157')

    def test_historical_configuration_requires_actual_immutable_old_snapshot(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root/'park-sojeong-recipe.json').write_bytes((c.HERE/'park-sojeong-recipe.json').read_bytes())
            with self.assertRaisesRegex(ValueError, 'json_bounds'):
                c.configuration(root=root, request=producer_request(), historical_delivery=True)

    def test_historical_configuration_does_not_mask_current_recipe_tampering(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            recipe = c.read(c.HERE/'park-sojeong-recipe.json')
            recipe['soft_limit_seconds'] += 1
            (root/'park-sojeong-recipe.json').write_bytes(c.enc(recipe))
            with self.assertRaisesRegex(ValueError, 'park_execution_recipe_changed'):
                c.configuration(root=root, request=producer_request(), historical_delivery=True)

    def test_historical_binding_is_never_a_current_production_checkpoint(self):
        plan = c.voice().make_plan('시험 문장입니다.'.encode(), 'MS-157')
        binding = k.make_binding(plan)
        binding.update(script_sha256=OLD_SCRIPT, source_script_revision_id='sha256:'+OLD_SCRIPT,
                       execution_recipe_sha256=OLD_RECIPE)
        k.validate_binding(binding, historical_delivery=True)
        with self.assertRaisesRegex(ValueError, 'park_historical_delivery_scope'):
            k.validate_binding(binding)
        with self.assertRaisesRegex(ValueError, 'park_historical_delivery_scope'):
            k.seal_checkpoint(bytes(range(32)), binding, 'state', 0, {'completed_chunks':[]})
        for change in ({'lesson_id':'DR-043'}, {'script_sha256':DR043_SCRIPT},
                       {'execution_recipe_sha256':'f'*64}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                k.validate_binding({**binding, **change}, historical_delivery=True)


class HistoricalCandidateChainTests(unittest.TestCase):
    """Use synthetic source in the exact old/new data-revision path, with real AES.

    The test-only source-hash patch keeps the private MS157 manuscript out of CI.
    Separate scope tests above assert the production old MS157 hash exactly.
    """
    def setUp(self):
        self.fixture = fixtures.ParkCheckpointTests('runTest')
        self.fixture.frozen = c.voice()
        self.fixture.plan = self.fixture.frozen.make_plan('첫 문장입니다.\n둘째 문장입니다.'.encode(), 'MS-157')
        self.fixture.binding = {**k.make_binding(self.fixture.plan), 'execution_recipe_sha256':OLD_RECIPE}
        self.fixture.key = bytes(range(32))
        self.original = producer_request(script=self.fixture.plan['script_sha256'])
        self.fixture.producer = dict(run_id='321', run_attempt='1', request_commit='3'*40,
            request_sha256=c.identity(self.original), worker_key='W06', owner_binding_sha256='5'*64)
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root
        self.path = self.root/'MS-157-r321-a1.park-candidate.zip'
        self.generation = self.fixture.generation()
        old_config = self.root/'old-config'
        old_config.mkdir()
        old_recipe = c.read(c.HERE/'park-sojeong-recipe.json')
        old_recipe['source_bank_campaign_sha256'] = OLD_CAMPAIGN
        self.assertEqual(c.identity(old_recipe), OLD_RECIPE)
        (old_config/'park-sojeong-recipe.json').write_bytes(c.enc(old_recipe))
        # Simulate the previous pinned runtime solely while sealing fixture bytes.
        with patch.object(c, 'RECIPE_SHA256', OLD_RECIPE), patch.object(c, 'CAMPAIGN_SHA256', OLD_CAMPAIGN), \
             patch.object(k, 'RECIPE_SHA256', OLD_RECIPE), patch.object(k, 'HERE', old_config):
            k.seal_candidate(self.path, self.fixture.key, self.fixture.binding, '321', '1',
                             self.generation, self.fixture.audio, producer=self.fixture.producer)
        self.original_bytes = self.path.read_bytes()
        self.scope = patch.object(c, 'HISTORICAL_DELIVERY_SCRIPT_SHA256', self.fixture.plan['script_sha256'])
        self.scope.start(); self.addCleanup(self.scope.stop)
        self.request = delivery_request(self.original, self.fixture.producer, self.generation, self.path)

    def test_old_aes_candidate_preserves_recipe_source_and_bytes_through_private_delivery(self):
        self.assertEqual(delivery.validate_request(self.request), self.request)
        request_path = self.root/'request.json'
        request_path.write_bytes(c.enc(self.request))
        self.assertEqual(delivery.configuration(request_path), self.request)
        backend = delivery_fixtures.SourceBackend(self.original, self.fixture.producer, self.path)
        delivery.verify_producer_provider(self.request, backend)
        public = delivery.verify_public_candidate(self.path, self.request)
        self.assertEqual(public['binding']['execution_recipe_sha256'], OLD_RECIPE)
        destination = self.root/'recovered'
        generation = k.open_candidate(self.path, self.fixture.key, destination=destination,
            expected=delivery.expected_candidate(self.request), historical_delivery=True)
        self.assertEqual(generation, self.generation)
        (destination/'provenance.json').write_bytes(c.enc(delivery.provenance(self.request)))
        files = delivery.verified_plain_files(destination, self.request)
        for kind in ('wav','mp3'):
            self.assertEqual(files['audio.'+kind].read_bytes(), (self.fixture.audio/('audio.'+kind)).read_bytes())
        self.assertEqual(self.path.read_bytes(), self.original_bytes)
        self.assertFalse(generation['quality_approval'])
        self.assertFalse(generation['production_input_promoted'])

    def test_old_candidate_is_refused_on_default_current_runtime_path(self):
        with self.assertRaisesRegex(ValueError, 'park_historical_delivery_scope'):
            k.validate_candidate(self.path, 'MS')
        with self.assertRaisesRegex(ValueError, 'park_historical_delivery_scope'):
            k.open_candidate(self.path, self.fixture.key, self.fixture.plan)
        with self.assertRaisesRegex(ValueError, 'historical_delivery_external_expectation_required'):
            k.open_candidate(self.path, self.fixture.key, self.fixture.plan, historical_delivery=True)

    def test_delivery_cannot_relabel_old_producer_as_new_execution_recipe(self):
        wrong = copy.deepcopy(self.request)
        wrong['recipe_sha256'] = c.RECIPE_SHA256
        with self.assertRaisesRegex(ValueError, 'delivery_execution_recipe_changed'):
            delivery.validate_request(wrong)
        members = self.fixture.members(self.path)
        for name in list(members):
            document = k.canonical_json(members[name])
            document['binding']['execution_recipe_sha256'] = c.RECIPE_SHA256
            members[name] = k.enc(document)
        self.fixture.rewrite(self.path, members)
        wrong = copy.deepcopy(self.request)
        wrong['candidate'].update(bytes=self.path.stat().st_size, sha256=c.sha(self.path.read_bytes()))
        with self.assertRaisesRegex(ValueError, 'delivery_public_candidate_changed'):
            delivery.verify_public_candidate(self.path, wrong)

    def test_unknown_source_and_provider_identity_remain_blocked(self):
        bad = copy.deepcopy(self.request)
        bad['producer_request']['expected_script_sha256'] = '0'*64
        with self.assertRaises(ValueError):
            delivery.validate_request(bad)
        backend = delivery_fixtures.SourceBackend(self.original, self.fixture.producer, self.path)
        backend.run['conclusion'] = 'failure'
        with self.assertRaisesRegex(ValueError, 'delivery_producer_not_exact_successful_terminal'):
            delivery.verify_producer_provider(self.request, backend)


if __name__ == '__main__':
    unittest.main()
