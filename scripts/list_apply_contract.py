"""Rust List remote application after decoding, one operation per transaction."""

import csv
import json

from contract_support import positive, require

MINIMUM_REVISION = "a2a2c3261953499d1700fe7bd0d385ba39b2b97b"
CASES = ("Insert", "ConcurrentInsert", "TombstoneInsert", "Update", "WinningUpdate",
         "LosingUpdate", "Delete", "ConcurrentDelete")
HEADER = "list-apply,seed_size,case,width,operations,round,elapsed_ns"


def validate_contract(contract):
    scenarios = [
        {"id": f"{case}-{size}-{width}", "operation": case, "seed_size": size,
         "width": width, "budget": 256 // width}
        for size in (4096, 16384) for case in CASES for width in (1, 16)
    ]
    expected = {"schema_version": 1, "id": "list-apply/v1", "elements": 256, "value_bytes": 64,
                "execution": {"warmup_rounds": 1, "measured_rounds": 10}, "scenarios": scenarios}
    require(json.dumps(contract, sort_keys=True) == json.dumps(expected, sort_keys=True),
            "unsupported List remote apply contract")


def validate_sample(sample, contract, scenario, implementation, profile):
    require(sample["contract_id"] == contract["id"] and sample["scenario"] == scenario["id"]
            and implementation == sample["implementation"] == "rust" and profile == sample["profile"] == "full",
            "invalid List remote apply identity")
    count, elapsed = sample["operations"], sample["elapsed_ns"]
    require(positive(count) and count == scenario["budget"] and positive(elapsed)
            and type(sample["ns_per_op"]) in (float, int) and sample["ns_per_op"] == elapsed / count,
            "invalid List remote apply timing")


def collect_samples(lines, contract):
    # libtest wraps the CSV block with its own status lines, even with --nocapture.
    rows = (line.rstrip() for line in lines if line.startswith("list-apply,"))
    require(next(rows, None) == HEADER, "missing List remote apply header")
    reader = csv.reader(rows, strict=True)
    warmup, measured = [], []
    for scenario in contract["scenarios"]:
        for index in range(contract["execution"]["measured_rounds"] + 1):
            row = next(reader, [])
            require(len(row) == 7 and row[1:6] == [
                str(scenario["seed_size"]), scenario["operation"], str(scenario["width"]),
                str(scenario["budget"]), str(index)
            ] and row[6].isascii() and row[6].isdecimal(), "invalid List remote apply row")
            elapsed = int(row[6])
            sample = {"contract_id": contract["id"], "scenario": scenario["id"],
                      "implementation": "rust", "profile": "full", "operations": scenario["budget"],
                      "elapsed_ns": elapsed, "ns_per_op": elapsed / scenario["budget"], "warmup": index == 0}
            validate_sample(sample, contract, scenario, "rust", "full")
            if index:
                sample["round_index"] = index - 1
                measured.append(sample)
            else:
                warmup.append(sample)
    require(next(reader, None) is None, "extra List remote apply row")
    return warmup, measured
