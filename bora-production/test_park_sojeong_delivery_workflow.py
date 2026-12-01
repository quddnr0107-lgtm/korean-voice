"""Existing workflow compatibility and exact production-key separation."""
import hashlib
from pathlib import Path
import re
from types import SimpleNamespace
import unittest

import park_sojeong_contract as c
import park_sojeong_delivery as delivery


ROOT = Path(__file__).resolve().parents[1]


class ParkDeliveryWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = (ROOT/'.github/workflows/bora-private-yebijun.yml').read_text()
        cls.old, cls.park = cls.workflow.split('  export:\n',1)[1].split('  park_delivery:\n',1)

    def admitted(self, block, message, repo=c.REPO, ref='refs/heads/'+c.BRANCH, event='push'):
        expression = re.search(r'^    if: (.+)$',block,re.M)[1]
        expression = expression.replace('&&',' and ').replace('!startsWith','not startsWith')
        github = SimpleNamespace(repository=repo, ref=ref, event_name=event,
                                 event=SimpleNamespace(head_commit=SimpleNamespace(message=message)))
        return eval(expression, {'__builtins__':{}}, {'github':github,'startsWith':lambda text,prefix:text.startswith(prefix)})

    def test_original_export_body_and_checkout_pin_are_byte_identical(self):
        body = '    runs-on: '+self.old.split('    runs-on: ',1)[1]
        self.assertEqual(hashlib.sha256(body.encode()).hexdigest(),
                         '9043528e5fb5a8c6c2543f9aaf25c761e1599af1a810acb915ca28818f736573')
        self.assertIn('ref: d99883bb7fe2539b599e07feb182f0cedb878a71',body)

    def test_preparation_commit_starts_neither_publisher(self):
        for message in (delivery.PREPARATION_MESSAGE,delivery.PREPARATION_MESSAGE+'\n\nReviewed code only.'):
            self.assertFalse(self.admitted(self.old,message))
            self.assertFalse(self.admitted(self.park,message))

    def test_old_requests_keep_original_conditions(self):
        for message in ('Store final Bora originals privately: MS-005','Store authenticated Bora originals'):
            self.assertTrue(self.admitted(self.old,message))
            self.assertFalse(self.admitted(self.park,message))
        message='Prepare private receipt-based import for the 15 original Bora lessons'
        self.assertFalse(self.admitted(self.old,message))
        self.assertFalse(self.admitted(self.park,message))

    def test_park_request_routes_to_only_current_protected_mode(self):
        message=delivery.REQUEST_PREFIX+' synthetic'
        self.assertTrue(self.admitted(self.park,message)); self.assertFalse(self.admitted(self.old,message))
        for kwargs in ({'repo':'another/repo'},{'ref':'refs/heads/main'},{'event':'workflow_dispatch'}):
            self.assertFalse(self.admitted(self.park,message,**kwargs))
        self.assertIn('ref: ${{ github.sha }}',self.park)
        self.assertEqual(self.park.count('persist-credentials: false'),1)

    def test_existing_environment_permissions_and_global_concurrency_remain(self):
        prefix=self.workflow.split('jobs:\n',1)[0]
        self.assertIn('permissions:\n  contents: read\nconcurrency:\n  group: bora-private-yebijun\n'
                      '  cancel-in-progress: false\n  queue: max\n',prefix)
        for block in (self.old,self.park):
            self.assertIn('    permissions:\n      contents: write\n',block)
            self.assertIn('    environment: admin-law-premium-production\n',block)
        self.assertNotIn('workflow_dispatch',self.workflow)
        self.assertNotIn('cancel-in-progress: true',self.workflow)

    def test_new_request_path_is_explicit_and_ack_paths_do_not_trigger(self):
        prefix=self.workflow.split('jobs:\n',1)[0]
        self.assertIn('bora-production/park-sojeong-delivery-request.json',prefix)
        self.assertIn('bora-production/private-final15-ready.json',prefix)
        self.assertNotIn('park-delivery-acks',prefix)
        self.assertNotIn('bora-production/request.json',prefix)

    def test_gate_precedes_keys_and_private_token_and_no_model_install(self):
        gate=self.park.index('park_sojeong_delivery.py gate')
        self.assertLess(gate,self.park.index('secrets.ADMIN_LAW_PREMIUM_MEDIA_KEY_B64'))
        self.assertLess(gate,self.park.index('secrets.YEBIJUN_AUDIO_WRITE_TOKEN'))
        self.assertNotIn('setup_runtime.sh',self.park)
        self.assertNotIn('download_models.py',self.park)
        self.assertNotIn('synthesize_park_sojeong.py',self.park)
        self.assertNotIn('ADMIN_LAW_PREMIUM_SOURCE_KEY',self.park)

    def test_only_existing_media_key_and_destination_token_are_scoped_separately(self):
        self.assertEqual(set(re.findall(r'secrets\.([A-Z0-9_]+)',self.park)),
                         {'ADMIN_LAW_PREMIUM_MEDIA_KEY_B64','YEBIJUN_AUDIO_WRITE_TOKEN'})
        scopes=re.findall(r'^        env:\n((?:          [^\n]+\n)+)',self.park,re.M)
        self.assertEqual([set(re.findall(r'^          ([A-Z0-9_]+):',scope,re.M)) for scope in scopes],
                         [{'GITHUB_TOKEN'},{'GITHUB_TOKEN'},{'MEDIA_KEY'},{'GH_TOKEN'}])
        preserve=re.search(r'sudo --preserve-env=([^\s]+)',self.park)[1].split(',')
        self.assertEqual(set(preserve),{'MEDIA_KEY','BORA_HOST_NETNS','GITHUB_REPOSITORY','GITHUB_EVENT_NAME',
             'GITHUB_REF','GITHUB_SHA','GITHUB_WORKFLOW_REF','GITHUB_RUN_ID','GITHUB_RUN_ATTEMPT','RUNNER_TEMP'})
        self.assertIn('unshare --net --setgid "$(id -g)" --setuid "$(id -u)"',self.park)

    def test_only_receipt_is_uploaded_and_existing_ci_covers_delivery_files(self):
        artifact=self.park.split('uses: actions/upload-artifact@',1)[1]
        self.assertIn('path: ${{ runner.temp }}/park-private-delivery-receipt.json',artifact)
        self.assertNotIn('park-delivery-verified',artifact)
        self.assertNotIn('park-delivery-input',artifact)
        ci=(ROOT/'.github/workflows/bora-execution-ci.yml').read_text()
        self.assertEqual(ci.count("'bora-production/test_park_sojeong_*.py'"),2)
        self.assertEqual(ci.count("'bora-production/park_sojeong_*.py'"),2)
        self.assertEqual(ci.count("'.github/workflows/bora-private-yebijun.yml'"),2)
        self.assertIn("python -m unittest discover -s bora-production -p 'test_*.py'",ci)


if __name__=='__main__':
    unittest.main()
