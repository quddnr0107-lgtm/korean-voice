"""Exact Park source revision; legacy inputs and frozen acoustic files stay intact."""
import base64
import copy
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

import lecture_crypto as crypto
import park_sojeong_contract as c

ROOT = c.HERE.parent
BASE_CAMPAIGN_SHA = "60e9763ab344e8a59264ec634a47ee60321667bc426108100f2973a04cfdca76"
OLD_ADAPTER_RECIPE_SHA = "d8c4b688a08a8af8fb09e8202d008f43da10abc222ee19f3bf8bfccaa551a945"
MS157_CAMPAIGN_SHA = "811eeb894fc0097e6e61377dc3546f73d32ff896ab9bc98de57a3c5b9bcdf0ea"
MS157_RECIPE_SHA = "dfeb78ca125c187587e627175b83861fe16fb1337f37bd40f03c2f1e6ae3c9f4"
DR043_SOURCE_NAME = "DR-043.source-7685f0f129f848bc69435c44b3b184880f330268ba41ad2d89c2c20a41ee7634.sealed.json"
SOURCE_NAME = "MS-157.source-af014cbdc3452dfa6e94200681ad34618e3eab0e7dcd1756fd412f9b8929470d.sealed.json"
PRESERVED_BLOBS = {
    "bora-production/park-source-campaigns/811eeb894fc0097e6e61377dc3546f73d32ff896ab9bc98de57a3c5b9bcdf0ea.json": "9f5775c0f41c2dc26f3d6b1a3760c78d5f51956f",
    "lecture-military-b/inputs/MS-157.source-af014cbdc3452dfa6e94200681ad34618e3eab0e7dcd1756fd412f9b8929470d.sealed.json": "4684a10b11763a9d5b3e11e859da838f76c37f42",
    "lecture-premium/inputs/DR-043.sealed.json": "dbdeef74ec07c502a98a24570401d4d30997e952",
    "lecture-premium/queue.json": "2e7960986a6b1d3c3fc45d07314bc6eba899c9a9",
    "lecture-premium/CODE_SHA256.txt": "7d1611209ba553afde12efae4849c1f2d7d93d16",
    "lecture-premium/recipe.json": "9b4f814986732c301d9859ec3e8651de020c13b8",
    "bora-production/lecture_crypto.py": "1ca4d6da5b9272b3f5fae171d533bc2447716b7d",
    "bora-production/receiver-public.json": "0b1adeeec635952f6052cf3f63217a4c09a1b5cd",
    "bora-production/receiver-wrapped.json": "8f3a3c501adc67bb3daa59f734579bea047279c6",
    ".github/workflows/bora-fp32-production.yml": "839f07dcc5dfbe2f3a0f208ac6a428147fb955ae",
    ".github/workflows/bora-private-yebijun.yml": "b6a75a805c40d3840b1f34d7d980985ac58b205f",
    "bora-production/campaign.json": "eb68a4ce93c4b39844c0f637fd4cafe717e252b5",
    "lecture-military-b/inputs/MS-157.sealed.json": "d9604f2f68c71679bf5dfafb281891bfd3de54ab",
    "lecture-military-b/queue.json": "8d05c594cdc6a8314f311c3a43d03471c568ec7a",
    "lecture-military-b/CODE_SHA256.txt": "ca7df80f2fd43ed634a2cf39ec8f9b964b5417fb",
    "lecture-military-b/recipe.json": "9b4f814986732c301d9859ec3e8651de020c13b8",
    "bora-production/park_sojeong_voice/synthesize_park_sojeong.py": "69f7690cdae29d0fa8d1a63a6953b6efe49b3523",
    "bora-production/park_sojeong_voice/park-sojeong-profile.json": "5d7abcef0374e9f3ffbc65e410526c99a5639ad1",
    "bora-production/park_sojeong_voice/tts_normalize.py": "c561eccd9956a1563266234a08b559c125ce2821",
    "bora-production/park_sojeong_voice/process_supervisor.py": "4868a0cf5887653b722d389ae837b0c8ffedc28f",
}


def request():
    result = c.read(c.HERE / "park-sojeong-request.example.json")
    result["request_id"] = "synthetic-source-snapshot-only"
    return result


class SourceSnapshotTests(unittest.TestCase):
    def temporary_root(self, include_snapshot=True):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        shutil.copyfile(c.HERE / "campaign.json", root / "campaign.json")
        shutil.copyfile(c.HERE / "park-sojeong-recipe.json", root / "park-sojeong-recipe.json")
        shutil.copytree(c.HERE / "park_sojeong_voice", root / "park_sojeong_voice")
        if include_snapshot:
            target = root / c.CAMPAIGN_PATH
            target.parent.mkdir(parents=True)
            shutil.copyfile(c.HERE / c.CAMPAIGN_PATH, target)
        return root

    def test_shared_inputs_and_frozen_acoustic_files_preserved(self):
        for path, expected in PRESERVED_BLOBS.items():
            raw = (ROOT / path).read_bytes()
            blob = hashlib.sha1(b"blob " + str(len(raw)).encode("ascii") + b"\0" + raw).hexdigest()
            with self.subTest(path=path):
                self.assertEqual(blob, expected)

    def test_snapshot_changes_only_ms157_source_pointer(self):
        snapshot = c.read(c.HERE / "park-source-campaigns" / (MS157_CAMPAIGN_SHA + ".json"))
        baseline = c.read(c.HERE / "campaign.json")
        self.assertEqual(c.identity(baseline), BASE_CAMPAIGN_SHA)
        self.assertEqual(c.identity(snapshot), MS157_CAMPAIGN_SHA)
        self.assertEqual(len(snapshot["inputs"]), 303)
        old = next(row for row in baseline["inputs"] if row["id"] == "MS-157")
        new = next(row for row in snapshot["inputs"] if row["id"] == "MS-157")
        self.assertEqual(new["source_directory"], old["source_directory"])
        self.assertEqual(new["file"], SOURCE_NAME)
        self.assertEqual(set(new), set(old))
        self.assertNotEqual(new["cipher_sha256"], old["cipher_sha256"])
        restored = copy.deepcopy(snapshot)
        restored["inputs"] = [copy.deepcopy(old) if row["id"] == "MS-157" else row for row in restored["inputs"]]
        self.assertEqual(restored, baseline)
        envelope = c.read(ROOT / new["source_directory"] / "inputs" / new["file"])
        cipher = base64.b64decode(envelope["cipher_b64"], validate=True)
        self.assertEqual(c.sha(cipher), new["cipher_sha256"])
        self.assertEqual(envelope["record"]["cipher_sha256"], new["cipher_sha256"])
        self.assertEqual(envelope["record"]["header"]["receiver"], crypto.PINNED_PUBLIC)
        self.assertEqual(envelope["record"]["header"]["namespace"], crypto.namespace_for("MS-157"))
        self.assertEqual(envelope["record"]["header"]["lesson_id"], "MS-157")

    def test_latest_snapshot_changes_only_dr043_source_pointer(self):
        recipe, snapshot, _ = c.configuration(request=request())
        previous = c.read(c.HERE / "park-source-campaigns" / (MS157_CAMPAIGN_SHA + ".json"))
        self.assertEqual(c.identity(previous), MS157_CAMPAIGN_SHA)
        self.assertEqual(Path(c.CAMPAIGN_PATH).parts, ("park-source-campaigns", c.CAMPAIGN_SHA256 + ".json"))
        self.assertEqual(c.identity(snapshot), c.CAMPAIGN_SHA256)
        self.assertEqual(recipe["source_bank_campaign_sha256"], c.CAMPAIGN_SHA256)
        self.assertEqual(len(snapshot["inputs"]), 303)
        old = next(row for row in previous["inputs"] if row["id"] == "DR-043")
        new = next(row for row in snapshot["inputs"] if row["id"] == "DR-043")
        self.assertEqual(new["source_directory"], old["source_directory"])
        self.assertEqual(new["file"], DR043_SOURCE_NAME)
        self.assertEqual(set(new), set(old))
        restored = copy.deepcopy(snapshot)
        restored["inputs"] = [copy.deepcopy(old) if row["id"] == "DR-043" else row for row in restored["inputs"]]
        self.assertEqual(restored, previous)
        envelope = c.read(ROOT / new["source_directory"] / "inputs" / new["file"])
        cipher = base64.b64decode(envelope["cipher_b64"], validate=True)
        self.assertNotEqual(new["cipher_sha256"], old["cipher_sha256"])
        self.assertEqual(c.sha(cipher), new["cipher_sha256"])
        self.assertEqual(envelope["record"]["cipher_sha256"], new["cipher_sha256"])
        self.assertEqual(envelope["record"]["header"]["receiver"], crypto.PINNED_PUBLIC)
        self.assertEqual(envelope["record"]["header"]["namespace"], crypto.namespace_for("DR-043"))
        self.assertEqual(envelope["record"]["header"]["lesson_id"], "DR-043")

    def test_missing_snapshot_does_not_fall_back_to_shared_campaign(self):
        root = self.temporary_root(include_snapshot=False)
        with self.assertRaisesRegex(ValueError, "json_bounds"):
            c.configuration(root=root, request=request())

    def test_altered_snapshot_is_rejected(self):
        root = self.temporary_root()
        target = root / c.CAMPAIGN_PATH
        snapshot = c.read(target)
        snapshot["inputs"][0]["cipher_sha256"] = "f" * 64
        target.write_bytes(c.enc(snapshot))
        with self.assertRaisesRegex(ValueError, "source_bank_campaign_changed"):
            c.configuration(root=root, request=request())

    def test_request_cannot_select_another_snapshot(self):
        value = request()
        value["campaign_path"] = "campaign.json"
        with self.assertRaisesRegex(ValueError, "park_request_fields"):
            c.validate_request(value)

    def test_stale_campaign_or_adapter_recipe_pin_is_rejected(self):
        for key, old in (("campaign_sha256", BASE_CAMPAIGN_SHA),
                         ("recipe_sha256", OLD_ADAPTER_RECIPE_SHA),
                         ("campaign_sha256", MS157_CAMPAIGN_SHA),
                         ("recipe_sha256", MS157_RECIPE_SHA)):
            value = request()
            value[key] = old
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "park_request_pins"):
                c.validate_request(value)


if __name__ == "__main__":
    unittest.main()
