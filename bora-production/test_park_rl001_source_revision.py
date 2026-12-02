"""Validate the one-course source addition using public ciphertext and synthetic request metadata."""
import base64
import copy
import unittest

import lecture_crypto
import park_sojeong_checkpoint as checkpoint
import park_sojeong_contract as contract


def request():
    value = contract.read(contract.HERE / "park-sojeong-request.example.json")
    return {**value, "request_id": "fixture-rl001-source-only", "lesson_id": "RL-001",
            "expected_script_sha256": contract.RL001_SCRIPT_SHA256,
            "recipe_sha256": contract.RL001_RECIPE_SHA256, "campaign_sha256": contract.RL001_CAMPAIGN_SHA256}


class ScopedSourceRevision(unittest.TestCase):
    def test_only_one_source_row_and_no_acoustic_recipe_changes(self):
        original_recipe = contract.read(contract.HERE / "park-sojeong-recipe.json")
        original = contract.read(contract.HERE / contract.CAMPAIGN_PATH)
        self.assertEqual(contract.identity(original_recipe), contract.RECIPE_SHA256)
        self.assertEqual(contract.identity(original), contract.CAMPAIGN_SHA256)
        recipe, campaign, selected = contract.configuration(request=request())
        self.assertEqual(selected, request())
        self.assertEqual(contract.identity(recipe), contract.RL001_RECIPE_SHA256)
        self.assertEqual(contract.identity(campaign), contract.RL001_CAMPAIGN_SHA256)
        self.assertEqual(recipe, {**original_recipe, "source_bank_campaign_sha256": contract.RL001_CAMPAIGN_SHA256})
        expected = copy.deepcopy(original)
        row = next(r for r in expected["inputs"] if r["id"] == "RL-001")
        self.assertEqual(row["file"], "RL-001.sealed.json")
        row["file"] = "RL-001.source-" + contract.RL001_SCRIPT_SHA256 + ".sealed.json"
        row["cipher_sha256"] = "fa273e699110dbea2353a04982b26a31e10db535e158c2f564985f248c47e68f"
        self.assertEqual(campaign, expected)
        sealed = contract.read(contract.HERE.parent / row["source_directory"] / "inputs" / row["file"])
        self.assertEqual(set(sealed), {"record", "cipher_b64"})
        self.assertEqual(sealed["record"]["header"]["receiver"], lecture_crypto.PINNED_PUBLIC)
        self.assertEqual(sealed["record"]["header"]["lesson_id"], "RL-001")
        self.assertEqual(contract.sha(base64.b64decode(sealed["cipher_b64"], validate=True)), row["cipher_sha256"])
        self.assertEqual(sealed["record"]["cipher_sha256"], row["cipher_sha256"])

    def test_other_lessons_wrong_owner_and_mixed_pins_are_rejected(self):
        cases = ({"lesson_id": "DR-043"}, {"expected_script_sha256": "0"*64}, {"worker_key": "W06"},
                 {"campaign_sha256": contract.CAMPAIGN_SHA256}, {"recipe_sha256": contract.RECIPE_SHA256})
        for change in cases:
            for delivery in (False, True):
                with self.subTest(change=change, delivery=delivery), self.assertRaises(ValueError):
                    contract.validate_request({**request(), **change}, historical_delivery=delivery)

    def test_unchanged_default_and_historical_request_still_resolve(self):
        default = contract.read(contract.HERE / "park-sojeong-request.example.json")
        self.assertEqual(contract.identity(contract.configuration(request=default)[1]), contract.CAMPAIGN_SHA256)
        historical = {**default, "lesson_id": contract.HISTORICAL_DELIVERY_LESSON,
                      "expected_script_sha256": contract.HISTORICAL_DELIVERY_SCRIPT_SHA256,
                      "recipe_sha256": contract.HISTORICAL_DELIVERY_RECIPE_SHA256,
                      "campaign_sha256": contract.HISTORICAL_DELIVERY_CAMPAIGN_SHA256}
        self.assertEqual(contract.identity(contract.configuration(request=historical, historical_delivery=True)[1]),
                         contract.HISTORICAL_DELIVERY_CAMPAIGN_SHA256)
        with self.assertRaises(ValueError):
            contract.configuration(request=historical)
        # The old request remains inspectable with its exact previous campaign bytes.
        prior = {**request(), "recipe_sha256": contract.RECIPE_SHA256, "campaign_sha256": contract.CAMPAIGN_SHA256}
        self.assertEqual(contract.identity(contract.configuration(request=prior)[1]), contract.CAMPAIGN_SHA256)
        self.assertEqual(contract.identity(contract.configuration(request=request(), historical_delivery=True)[0]),
                         contract.RL001_RECIPE_SHA256)

    def test_native_checkpoint_and_delivery_use_the_source_specific_binding(self):
        recipe = contract.read(contract.HERE / "park-sojeong-recipe.json")
        files = recipe["frozen_files"]
        # Public identity skeleton for the same fields read by the frozen producer's identity().
        # It contains no manuscript or generation result.
        identity = {"lesson_id": "RL-001", "script_sha256": contract.RL001_SCRIPT_SHA256,
                    "source_script_revision_id": "sha256:" + contract.RL001_SCRIPT_SHA256,
                    "migration_id": contract.MIGRATION, "voice_profile_id": "park-sojeong",
                    "voice_profile_commit": contract.PROFILE_COMMIT, "recipe_sha256": recipe["voice_recipe_sha256"],
                    "normalization_ruleset": "lecture-tts-normalize/v1", "plan_sha256": "0"*64,
                    "normalizer_sha256": files["tts_normalize.py"], "profile_sha256": files["park-sojeong-profile.json"]}
        binding = checkpoint.make_binding(identity)
        self.assertEqual(binding["execution_recipe_sha256"], contract.RL001_RECIPE_SHA256)
        checkpoint.validate_binding(binding)
        checkpoint.validate_binding(binding, historical_delivery=True)
        with self.assertRaises(ValueError):
            checkpoint.validate_binding({**binding, "lesson_id": "DR-043"})
        self.assertEqual(checkpoint.make_binding({**identity, "lesson_id": "DR-043"})["execution_recipe_sha256"],
                         contract.RECIPE_SHA256)
        self.assertEqual(checkpoint.make_binding({**identity, "script_sha256": "1"*64})["execution_recipe_sha256"],
                         contract.RECIPE_SHA256)


if __name__ == "__main__":
    unittest.main()
