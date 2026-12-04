"""Validate the Rust one-reader snapshot subscription workload."""

import csv

from contract_support import positive, require


CASES = {
    "Counter-wide": ("none", ["counter", "wide"], "wide"),
    "Variable-1MiB": ("zstd1", ["variable", "1mib", "random"], "1mib-random"),
    "Map-0-deletions": ("zstd1", ["map", "random", "reclaimed"], "random-reclaimed"),
    "Map-10000-deletions": ("zstd1", ["map", "random", "retained"], "random-retained"),
}


def validate_contract(contract):
    require(contract["schema_version"] == 1 and contract["id"] == "snapshot/v1", "unsupported snapshot contract")
    require(contract["codec"] == "bitcode" and contract["readers"] == 1, "unsupported snapshot codec/readers")
    require(contract["execution"] == {"warmup_rounds": 1, "measured_rounds": 10}, "unsupported snapshot rounds")
    scenarios = contract["scenarios"]
    require(len(scenarios) == len(CASES) and {s["id"] for s in scenarios} == set(CASES), "invalid snapshot cases")
    for scenario in scenarios:
        expected = CASES[scenario["id"]]
        require((scenario["compression"], scenario["workload"], scenario["fixture"]) == expected
                and scenario["budget"] == 1, "invalid snapshot workload")


def validate_sample(sample, contract, scenario, implementation, profile):
    require(sample["contract_id"] == contract["id"] and sample["scenario"] == scenario["id"], "snapshot sample identity mismatch")
    require(sample["implementation"] == implementation == "rust" and sample["profile"] == profile == "full", "invalid snapshot sample profile")
    require(sample["codec"] == contract["codec"] and sample["compression"] == scenario["compression"]
            and sample["fixture"] == scenario["fixture"] and sample["readers"] == contract["readers"], "snapshot sample workload mismatch")
    require(sample["operations"] == 1 and positive(sample["elapsed_ns"]) and sample["ns_per_op"] == sample["elapsed_ns"], "invalid subscription latency")
    require(positive(sample["frame_bytes"]) and sample["frame_bytes"] > 24, "invalid snapshot frame size")


def collect_samples(lines, contract, scenario):
    rows = list(csv.DictReader(lines, delimiter="\t"))
    rounds = contract["execution"]["measured_rounds"]
    require([int(row["round"]) for row in rows] == list(range(rounds + 1)), "invalid snapshot round sequence")
    samples = []
    for round_number, row in enumerate(rows):
        require(row["reader"] == "1" and row["datatype"].lower() == scenario["workload"][0], "unexpected snapshot sample reader/datatype")
        elapsed_ns = int(row["subscribe_ns"])
        sample = {
            "contract_id": contract["id"], "scenario": scenario["id"],
            "implementation": "rust", "profile": "full", "operations": 1,
            "elapsed_ns": elapsed_ns, "ns_per_op": elapsed_ns,
            "codec": row["codec"], "compression": row["compression"],
            "fixture": row["fixture"], "readers": int(row["readers"]),
            "frame_bytes": int(row["frame_bytes"]), "warmup": round_number == 0,
        }
        if round_number:
            sample["round_index"] = round_number - 1
        validate_sample(sample, contract, scenario, "rust", "full")
        samples.append(sample)
    return samples
