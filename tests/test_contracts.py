from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest
from subprocess import CompletedProcess
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import map_contract
from export_results import add_datatype_history, identity
from suite_registry import VALIDATORS, datatype_contract_version, load_suite, select_suites
from variable_contract import validate_contract


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.variable = json.loads((ROOT / "contracts/variable.json").read_text())

    def test_registered_suites_load_together(self):
        lock = json.loads((ROOT / "sources.lock.json").read_text())
        for name in VALIDATORS:
            suite, contract, _ = load_suite(ROOT, lock, name)
            self.assertEqual(suite["id"], name)
            self.assertEqual(contract["id"], f"{name}/v1")

    def test_new_contracts_bridge_only_unchanged_workloads(self):
        lock = json.loads((ROOT / "sources.lock.json").read_text())
        expected = {"counter": (5, 3), "variable": (13, 9), "map": (15, 6), "list": (30, 24)}
        for name, (case_count, legacy_count) in expected.items():
            with self.subTest(name=name):
                suite, contract, _ = load_suite(ROOT, lock, name, datatype_version=2)
                _, legacy, _ = load_suite(ROOT, lock, name)
                stats = {"scenarios": [{"scenario_id": scenario["id"], "operation": scenario.get("operation")}
                                       for scenario in contract["scenarios"]]}
                add_datatype_history(suite, contract, stats)
                self.assertEqual(contract["id"], f"{name}/v2")
                self.assertEqual(len(stats["scenarios"]), case_count)
                self.assertEqual([row["previous_contract_sha256"] for row in stats["scenarios"]
                                  if "previous_contract_sha256" in row], [identity(legacy)] * legacy_count)
                self.assertFalse(any(row["scenario_id"].startswith(("SyncLocal", "BuildCounter"))
                                     for row in stats["scenarios"]))
                if name == "map":
                    puts = [row for row in stats["scenarios"] if row["operation"] == "Put"]
                    self.assertEqual(len(puts), 3)
                    self.assertFalse(any("previous_contract_sha256" in row for row in puts))
                first = contract["scenarios"][0]
                first["budget"] += 1
                changed = {"scenarios": [{"scenario_id": first["id"]}]}
                add_datatype_history(suite, contract, changed)
                self.assertNotIn("previous_contract_sha256", changed["scenarios"][0])

    @patch("suite_registry.includes_revision")
    def test_json_read_version_requires_both_sdk_revisions(self, includes):
        includes.side_effect = [True, False]
        self.assertEqual(datatype_contract_version(ROOT), 1)
        includes.side_effect = [True, True]
        self.assertEqual(datatype_contract_version(ROOT), 2)

    def test_envelope_includes_seed_payload(self):
        # Ten writes plus the seeded value need eleven full serialized payloads.
        c = deepcopy(self.variable)
        c["max_payload_bytes_per_chunk"] = 10 * 16384
        with self.assertRaisesRegex(ValueError, "serialized payload envelope"):
            validate_contract(c)

    def test_transaction_size_changes_payload_envelope(self):
        c = deepcopy(self.variable)
        c["transaction_operations"] = 20
        with self.assertRaisesRegex(ValueError, "serialized payload envelope"):
            validate_contract(c)

    def test_missing_payload_operation_pair_is_rejected(self):
        c = deepcopy(self.variable)
        c["scenarios"].pop()
        with self.assertRaisesRegex(ValueError, "missing Variable cases"):
            validate_contract(c)

    def test_duplicate_case_is_rejected(self):
        c = deepcopy(self.variable)
        c["scenarios"].append(deepcopy(c["scenarios"][0]))
        with self.assertRaisesRegex(ValueError, "invalid/duplicate case"):
            validate_contract(c)

    def test_payload_must_fit_json_shape(self):
        c = deepcopy(self.variable)
        c["payloads"][0]["json_bytes"] = 1
        with self.assertRaisesRegex(ValueError, "invalid payload size"):
            validate_contract(c)

    def test_unknown_payload_is_rejected(self):
        c = deepcopy(self.variable)
        c["scenarios"][0]["payload"] = "missing"
        with self.assertRaisesRegex(ValueError, "unsupported operation/payload"):
            validate_contract(c)

    def test_background_handler_work_is_rejected(self):
        c = deepcopy(self.variable)
        c["execution"]["handler_registered"] = True
        with self.assertRaisesRegex(ValueError, "unsupported execution conditions"):
            validate_contract(c)

    def test_mixed_put_checks_alternation_and_final_growth(self):
        contract = json.loads((ROOT / "contracts/map-v2.json").read_text())
        scenario = next(case for case in contract["scenarios"] if case["id"] == "Put-1000")
        sample = {
            "schema_version": 1, "contract_id": "map/v2", "scenario": "Put-1000",
            "implementation": "go", "profile": "smoke", "operations": 4,
            "initial_entries": 1000, "final_entries": 1002, "json_bytes": 64,
            "elapsed_ns": 40, "ns_per_op": 10,
            "entries": [
                {"key": key, "returned": None if i % 2 == 0 else contract["original"],
                 "final_value": contract["replacement"]}
                for i, key in enumerate(("key-000001", "key-000000", "key-001001", "key-001000"))
            ],
        }
        map_contract.validate_sample(sample, contract, scenario, "go", "smoke")
        sample["entries"][0]["returned"] = contract["original"]
        with self.assertRaisesRegex(ValueError, "entry result mismatch"):
            map_contract.validate_sample(sample, contract, scenario, "go", "smoke")

    def test_map_sample_requires_matching_key_and_previous_value(self):
        contract = json.loads((ROOT / "contracts/map.json").read_text())
        scenario = contract["scenarios"][1]
        sample = {
            "schema_version": 1, "contract_id": "map/v1", "scenario": "Overwrite-1000",
            "implementation": "go", "profile": "smoke", "operations": 4,
            "initial_entries": 1000, "final_entries": 1000, "json_bytes": 64,
            "elapsed_ns": 40, "ns_per_op": 10,
            "entries": [
                {"key": key, "returned": contract["original"], "final_value": contract["replacement"]}
                for key in ("key-000000", "key-000500", "key-001000", "key-001500")
            ],
        }
        map_contract.validate_sample(sample, contract, scenario, "go", "smoke")
        sample["entries"][0]["returned"] = None
        with self.assertRaisesRegex(ValueError, "entry result mismatch"):
            map_contract.validate_sample(sample, contract, scenario, "go", "smoke")

    @patch("suite_registry.subprocess.run")
    @patch("suite_registry.has_list", return_value=False)
    def test_map_requires_both_sdk_revisions(self, has_list, run):
        ok = CompletedProcess([], 0)
        old = CompletedProcess([], 1)
        run.side_effect = [ok, ok, ok, old]
        self.assertEqual(select_suites(ROOT, None), ["counter", "variable"])
        run.side_effect = [ok, ok, ok, old]
        with self.assertRaisesRegex(ValueError, "Map suite requires SDKs"):
            select_suites(ROOT, ["map"])
        run.side_effect = [ok, ok, ok, ok]
        self.assertEqual(select_suites(ROOT, None), ["counter", "map", "variable"])


if __name__ == "__main__":
    unittest.main()
