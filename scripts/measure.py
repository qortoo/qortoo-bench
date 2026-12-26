#!/usr/bin/env python3
"""Execute full multi-round benchmark measurements across registered SDK suites."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import re
import subprocess
import sys
import uuid

from bench_support import (
    build_harnesses,
    check_toolchains,
    checksum,
    finalize_metadata,
    prepare_sources,
    setup_environment,
    stage_native_sdk,
    validate_source,
    validate_compatibility,
    validate_build_dependencies,
)
from comparison import (
    build_comparison_summary,
    generate_markdown_report,
    validate_measured_samples,
)
import list_apply_contract
from snapshot_contract import collect_samples
from suite_registry import (
    CENTRAL_VALIDATORS, VERSIONED_SUITES, datatype_contract_version, load_suite,
    sample_command, select_central_suites,
)


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--go", default="go", help="Go executable matching sources.lock.json")
    parser.add_argument("--source-root", type=Path, help="directory containing local qortoo-rs/qortoo-go repositories")
    parser.add_argument("--lock-file", type=Path, default=ROOT / "sources.lock.json")
    parser.add_argument("--run-id", help="unique run/attempt identity for central execution")
    parser.add_argument("--environment", type=Path, help="environment captured on the measurement host")
    parser.add_argument("--suite", action="append", choices=sorted(CENTRAL_VALIDATORS), help="suite to measure; repeat to select several (default: all)")
    args = parser.parse_args()

    lock_path = args.lock_file.resolve()
    lock_path.relative_to(ROOT)
    lock = json.loads(lock_path.read_text())
    names = list(dict.fromkeys(args.suite or sorted(CENTRAL_VALIDATORS)))
    resolved = [load_suite(ROOT, lock, name) for name in names]

    input_paths = [lock_path, ROOT / "components.json"]
    if args.environment:
        input_paths.append(args.environment.resolve())
    for suite, contract, contract_path in resolved:
        input_paths.extend([ROOT / f"suites/{suite['id']}.json", contract_path])
        if suite["id"] in VERSIONED_SUITES:
            input_paths.append(ROOT / "contracts" / f"{suite['id']}-v2.json")
    input_hashes = {str(p.relative_to(ROOT)): checksum(p) for p in input_paths}

    env = setup_environment(lock)
    go, go_version, rust_version = check_toolchains(lock, args.go, env)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = args.run_id or f"{stamp}-{uuid.uuid4().hex[:8]}"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", run_id):
        raise ValueError("invalid run ID")
    output = ROOT / "results" / run_id
    output.mkdir(parents=True)

    metadata = {
        "schema_version": 3,
        "status": "running",
        "performance_baseline": False,
        "suite_ids": names,
        "profile": "full",
        "input_files_sha256": input_hashes,
        "sources": lock["sources"],
        "build_profile": lock["profile"],
        "rust_features": lock["rust_features"],
        "rustc": rust_version,
        "go": go_version,
        "platform": platform.platform(),
        "started_at_utc": stamp,
        "commands": [],
    }
    if args.environment:
        metadata["environment"] = json.loads(args.environment.read_text())
        if metadata["environment"]["os"] != metadata["platform"]:
            raise ValueError("captured environment does not match measurement platform")
    inputs = {
        "schema_version": 2,
        "suites": [{"suite": suite, "contract": contract} for suite, contract, _ in resolved],
        "sources": lock["sources"],
        "toolchains": lock["toolchains"],
        "profile": "full",
        "build_profile": lock["profile"],
        "rust_features": lock["rust_features"],
        "input_files_sha256": input_hashes,
        "components": json.loads((ROOT / "components.json").read_text()),
    }
    if "request" in lock:
        metadata["request"] = inputs["request"] = lock["request"]
    (output / "run-inputs.json").write_text(json.dumps(inputs, indent=2) + "\n")

    warmup_samples = []
    measured_samples = []
    comparison_summary = None
    report_md = None

    def run(label, command, cwd=ROOT):
        metadata["failure_phase"] = label
        metadata["commands"].append({"label": label, "argv": list(map(str, command)), "cwd": str(cwd)})
        with (output / f"{label}.stdout.log").open("w") as stdout, (output / f"{label}.stderr.log").open("w") as stderr:
            subprocess.run(command, cwd=cwd, env=env, stdout=stdout, stderr=stderr, check=True)
        metadata.pop("failure_phase", None)

    try:
        run("unit-tests", [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"])
        prepare_sources(ROOT, lock, args.source_root, run)
        names = select_central_suites(ROOT, args.suite)
        version = datatype_contract_version(ROOT)
        resolved = [load_suite(ROOT, lock, name, datatype_version=version) for name in names]
        metadata["suite_ids"] = names
        inputs["suites"] = [{"suite": suite, "contract": contract} for suite, contract, _ in resolved]
        metadata["native_sdk"] = stage_native_sdk(ROOT, env, run)
        validate_compatibility(ROOT, go, run)
        binaries = build_harnesses(ROOT, resolved, output, env, go, run)
        metadata["build_dependencies"] = inputs["build_dependencies"] = json.loads((output / "build-dependencies.json").read_text())
        (output / "run-inputs.json").write_text(json.dumps(inputs, indent=2) + "\n")

        paired_suites = [item for item in resolved if "go" in item[0]["implementations"]]
        # 1. Warmup round (1 discarded round per implementation/scenario)
        if paired_suites:
            print("Executing discarded SDK operation warmup rounds...", flush=True)
        for suite, contract, contract_path in paired_suites:
            suite_id = suite["id"]
            for scenario in contract["scenarios"]:
                sc_id = scenario["id"]
                for impl in ("rust", "go"):
                    adapter = suite["implementations"][impl]
                    binary = binaries[(impl, adapter["harness"], adapter["executable"])]
                    label = f"{suite_id}-{impl}-warmup-{sc_id}"
                    run(label, sample_command(binary, contract_path, "full", sc_id, impl))
                    sample = json.loads((output / f"{label}.stdout.log").read_text())
                    CENTRAL_VALIDATORS[suite_id].validate_sample(sample, contract, scenario, impl, "full")
                    sample["warmup"] = True
                    warmup_samples.append(sample)

        # 2. Measured rounds (10 rounds with interleaved implementation order)
        num_rounds = 10
        if paired_suites:
            print(f"Executing {num_rounds} measured rounds with interleaved implementation order...", flush=True)
        for r in range(num_rounds if paired_suites else 0):
            order = ("rust", "go") if (r % 2 == 0) else ("go", "rust")
            print(f"  Round {r + 1}/{num_rounds} (order: {' -> '.join(order)})", flush=True)
            for suite, contract, contract_path in paired_suites:
                suite_id = suite["id"]
                for scenario in contract["scenarios"]:
                    sc_id = scenario["id"]
                    for impl in order:
                        adapter = suite["implementations"][impl]
                        binary = binaries[(impl, adapter["harness"], adapter["executable"])]
                        label = f"{suite_id}-{impl}-full-{sc_id}-r{r:02d}"
                        run(label, sample_command(binary, contract_path, "full", sc_id, impl))
                        sample = json.loads((output / f"{label}.stdout.log").read_text())
                        CENTRAL_VALIDATORS[suite_id].validate_sample(sample, contract, scenario, impl, "full")
                        sample["round_index"] = r
                        sample["warmup"] = False
                        measured_samples.append(sample)

        for suite, contract, _ in resolved:
            if suite["id"] == "list-apply":
                test = suite["implementations"]["rust"]["test"]
                run("list-apply", ["cargo", "test", "--release", "--locked", "--lib", "--features",
                                   "observability", test, "--", "--ignored", "--exact", "--nocapture",
                                   "--test-threads=1"], ROOT / "_sources/rust")
                with (output / "list-apply.stdout.log").open() as stdout:
                    warmup, measured = list_apply_contract.collect_samples(stdout, contract)
                warmup_samples.extend(warmup)
                measured_samples.extend(measured)
                continue
            if suite["id"] != "snapshot":
                continue
            adapter = suite["implementations"]["rust"]
            binary = binaries[("rust", adapter["harness"], adapter["executable"])]
            for scenario in contract["scenarios"]:
                print(f"Measuring Rust snapshot subscriptions: {scenario['id']}", flush=True)
                label = f"snapshot-rust-{scenario['id']}"
                run(label, [str(binary), "--include-warmup", contract["codec"], scenario["compression"],
                            str(contract["readers"]), *scenario["workload"]])
                with (output / f"{label}.stdout.log").open() as stdout:
                    warmup, *measured = collect_samples(stdout, contract, scenario)
                warmup_samples.append(warmup)
                measured_samples.extend(measured)

        for name, source in lock["sources"].items():
            validate_source(ROOT / "_sources" / name, source["sha"])
        validate_build_dependencies(ROOT, metadata["build_dependencies"])
        for path in input_paths:
            if checksum(path) != input_hashes[str(path.relative_to(ROOT))]:
                raise RuntimeError(f"input changed during execution: {path}")

        # Validate measured sample consistency across all suites and cases
        validate_measured_samples(measured_samples, resolved, expected_rounds=num_rounds, expected_profile="full")

        metadata["status"] = "passed"

        # Finalize metadata identity before summary and report generation
        finalize_metadata(ROOT, output, metadata, len(measured_samples))

        # Baseline promotion: promote only if execution passed, git tree is clean, and commit SHA exists
        is_clean_baseline = (metadata["status"] == "passed") and (not metadata["harness_dirty"]) and (metadata["harness_sha"] is not None)
        metadata["performance_baseline"] = is_clean_baseline

        # Build comparison summary and Markdown report with finalized metadata
        comparison_summary = build_comparison_summary(measured_samples, resolved, metadata)
        report_md = generate_markdown_report(comparison_summary, metadata)

        (output / "comparison.json").write_text(json.dumps(comparison_summary, indent=2) + "\n")
        (output / "comparison.md").write_text(report_md)

        baseline_str = "true" if is_clean_baseline else "false (local/development)"
        print(f"\nMeasurement passed: {len(measured_samples)} validated samples across {names}; performance baseline: {baseline_str}", flush=True)
        print("\n" + report_md, flush=True)
    except Exception as error:
        metadata.update(status="failed", error=str(error), performance_baseline=False)
        raise
    finally:
        if metadata.get("completed_at_utc") is None:
            finalize_metadata(ROOT, output, metadata, len(measured_samples))
        (output / "warmup-samples.json").write_text(json.dumps(warmup_samples, indent=2) + "\n")
        (output / "samples.json").write_text(json.dumps(measured_samples, indent=2) + "\n")
        (output / "metadata.json").write_text(json.dumps(metadata, indent=2) + "\n")
        print(f"Benchmark run evidence saved at: {output}", flush=True)


if __name__ == "__main__":
    main()
