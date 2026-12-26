import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import list_apply_contract as apply
import test_export_results as export_tests
from export_results import digest, export_run, series_definition
from suite_registry import VALIDATORS, load_suite, select_central_suites


class ListApplyTests(unittest.TestCase):
    def setUp(self):
        self.lock = json.loads((ROOT / "sources.lock.json").read_text())
        self.suite, self.contract, _ = load_suite(ROOT, self.lock, "list-apply")
        self.lines = ["running 1 test", apply.HEADER]
        for case in self.contract["scenarios"]:
            for i in range(11):
                self.lines.append(f"list-apply,{case['seed_size']},{case['operation']},{case['width']},"
                                  f"{case['budget']},{i},{case['budget'] * (100 if i else 999)}")

    def test_requires_sdk_support_and_excludes_paired_candidates(self):
        self.assertNotIn("list-apply", VALIDATORS)
        with patch("suite_registry.includes_revision", return_value=False) as revision:
            with self.assertRaisesRegex(ValueError, "list-apply requires"):
                select_central_suites(ROOT, ["list-apply"])
            revision.assert_called_once_with(ROOT, "rust", apply.MINIMUM_REVISION)
            with patch("suite_registry.select_suites", return_value=["counter"]):
                self.assertEqual(select_central_suites(ROOT, None), ["counter"])
        with patch("suite_registry.includes_revision", return_value=True):
            self.assertEqual(select_central_suites(ROOT, ["list-apply"]), ["list-apply"])

    def test_rejects_invalid_contract_and_incomplete_or_malformed_sdk_output(self):
        for bad in (self.lines[:-1], self.lines + self.lines[-1:], self.lines[:3] + self.lines[2:],
                    self.lines[:2] + [self.lines[2].replace(",256,", ",16,")] + self.lines[3:],
                    self.lines[:-1] + [self.lines[-1].rsplit(",", 1)[0] + ",0"]):
            with self.assertRaises(ValueError):
                apply.collect_samples(bad, self.contract)
        self.contract["scenarios"][0]["width"] = 16
        with self.assertRaises(ValueError):
            apply.validate_contract(self.contract)

    def test_sdk_lock_does_not_change_paired_or_snapshot_series(self):
        f = export_tests.ExportTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        snapshot, contract, _ = load_suite(ROOT, self.lock, "snapshot")
        f.inputs["suites"].append({"suite": snapshot, "contract": contract})
        f.inputs["build_dependencies"] = {"rust-0.lock": "paired", "rust-1.lock": "snapshot"}
        def definitions():
            return [series_definition(s, c, f.inputs, f.metadata, f.environment)
                    for s, c in ((f.suite, f.contract), (snapshot, contract))]
        before = definitions()
        f.inputs["suites"].append({"suite": self.suite, "contract": self.contract})
        f.inputs["build_dependencies"]["rust-sdk.lock"] = "sdk"
        self.assertEqual(before, definitions())

    def test_export_checks_raw_timings_and_excludes_warmup(self):
        f = export_tests.ExportTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.suite, f.contract = self.suite, self.contract
        f.inputs["suites"] = [{"suite": f.suite, "contract": f.contract}]
        f.inputs["sources"]["rust"]["sha"] = apply.MINIMUM_REVISION
        f.inputs["build_dependencies"] = f.metadata["build_dependencies"] = {"rust-sdk.lock": digest(b"lock")}
        (f.run / "rust-sdk.lock").write_bytes(b"lock")
        log = f.run / "list-apply.stdout.log"
        log.write_text("\n".join(self.lines))
        f.warmup, f.samples = apply.collect_samples(self.lines, f.contract)
        self.assertEqual((len(f.warmup), len(f.samples)), (32, 320))
        f.write("warmup-samples.json", f.warmup)
        f.write("samples.json", f.samples)
        f.write("run-inputs.json", f.inputs)
        f.metadata.update(suite_ids=["list-apply"], validated_samples=320,
                          run_inputs_sha256=digest((f.run / "run-inputs.json").read_bytes()))
        f.refresh_metadata()
        export_run(f.run, f.output, f.environment)
        rows = json.loads((f.output / "metrics/list-apply.json").read_text())
        self.assertEqual(len(rows), 32)
        self.assertEqual({(r["unit"], r["value"]) for r in rows}, {("ns/op", 100)})
        log.write_text(log.read_text().replace(",25600", ",25601", 1))
        with self.assertRaisesRegex(ValueError, "differ from SDK output"):
            export_run(f.run, f.root / "corrupt", f.environment)
