import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import list_contract
from list_contract import fixture
from suite_registry import load_suite, select_suites
from compare_list import compare


class ListComparisonTests(unittest.TestCase):
    def setUp(self):
        self.contract = json.loads((ROOT / "contracts/list.json").read_text())
        self.contract.update(initial_elements=6, elements_per_round=4, batch_width=2,
                             json_bytes=4, operations=["Delete"], positions=["end"])

    def test_end_positions_follow_the_current_length(self):
        case, returned, final = fixture(self.contract, "Delete", "end", 2)
        self.assertEqual(case["positions"], [4, 2])
        self.assertEqual(returned, ["s4", "s5", "s2", "s3"])
        self.assertEqual(final, ["s0", "s1"])

    def test_rejects_wrong_return_order_or_final_state_even_when_sdks_agree(self):
        valid = dict(elapsed_ns=50, returned=["s5", "s4", "s3", "s2"], final=["s0", "s1"])
        for field in ("returned", "final"):
            wrong = {**valid, field: valid[field][::-1]}
            with self.subTest(field=field), patch("subprocess.check_output", return_value=json.dumps(wrong)):
                with self.assertRaises(ValueError):
                    list(compare(self.contract, {"rust": "rust", "go": "go"}, True))


class ListContractTests(unittest.TestCase):
    def setUp(self):
        self.contract = json.loads((ROOT / "contracts/list.json").read_text())

    def test_all_operations_have_single_and_batch_cases_at_each_position(self):
        list_contract.validate_contract(self.contract)
        cases = self.contract["scenarios"]
        self.assertEqual(len(cases), 24)
        for scenario in cases:
            self.assertEqual(scenario["width"] * scenario["budget"], 256)
            self.assertEqual(scenario["budget"], scenario["smoke_budget"])
        cases[-1] = cases[0]
        with self.assertRaisesRegex(ValueError, "duplicate"):
            list_contract.validate_contract(self.contract)

    def test_export_checks_ordered_results_and_latency_per_call(self):
        scenario = next(s for s in self.contract["scenarios"] if s["id"] == "DeleteMany-end")
        case, returned, final = list_contract.model(self.contract, scenario)
        self.assertEqual(case["positions"], list(range(4080, 3839, -16)))
        sample = dict(schema_version=1, contract_id="list/v1", implementation="rust", profile="full",
                      scenario=scenario["id"], operations=16, elapsed_ns=256, ns_per_op=16,
                      result_sha256=list_contract.result_digest(returned, final))

        def validate(**changes):
            list_contract.validate_sample({**sample, **changes}, self.contract, scenario, "rust", "full")

        validate()
        for change in (dict(ns_per_op=1), dict(operations=256), dict(implementation="go"),
                       dict(result_sha256=list_contract.result_digest(returned[::-1], final)),
                       dict(result_sha256=list_contract.result_digest(returned, final[::-1]))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate(**change)

    def test_list_requires_both_sdks_and_selects_json_contract(self):
        lock = json.loads((ROOT / "sources.lock.json").read_text())
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for component, path in (("rust", "src/datatypes/list.rs"), ("go", "list.go")):
                source = root / "_sources" / component / path
                source.parent.mkdir(parents=True)
                with self.assertRaisesRegex(ValueError, "List suite"):
                    select_suites(root, ["list"])
                source.touch()
            self.assertEqual(select_suites(root, ["list"]), ["list"])
        _, contract, _ = load_suite(ROOT, lock, "list", datatype_version=2)
        self.assertEqual(contract["id"], "list/v2")
        list_contract.validate_contract(contract)

    def test_json_array_size_budgets_and_order(self):
        contract = json.loads((ROOT / "contracts/list-v2.json").read_text())
        cases = [s for s in contract["scenarios"] if s["operation"] == "ToJSON"]
        self.assertEqual(len(cases), 6)
        for scenario in cases:
            case, _, expected = list_contract.model(contract, scenario, "smoke")
            self.assertEqual(case["reads"], 1)
            self.assertEqual(len(expected), scenario["initial_entries"])
            self.assertLess(expected[0], expected[-1])
            size = len(json.dumps(expected, separators=(",", ":")))
            for profile, count in [("smoke", 1), ("full", scenario["budget"])]:
                sample = dict(schema_version=1, contract_id="list/v2", scenario=scenario["id"],
                              implementation="go", profile=profile, operations=count,
                              elapsed_ns=count * 10, ns_per_op=10, output_bytes=size)
                list_contract.validate_sample(sample, contract, scenario, "go", profile)
                for bad in [dict(output_bytes=size-1), dict(operations=count+1), dict(ns_per_op=1)]:
                    with self.assertRaises(ValueError):
                        list_contract.validate_sample({**sample, **bad}, contract, scenario, "go", profile)
        cases[0]["initial_entries"] += 1
        with self.assertRaises(ValueError):
            list_contract.validate_contract(contract)
