"""Map fixture and result validation shared by the Rust and Go measurements."""

import json
import math

from contract_support import positive, require

OPERATIONS = {"Insert", "Overwrite", "Get", "Remove"}


def validate_contract(contract):
    require(set(contract) == {"schema_version", "id", "execution", "original", "replacement", "json_bytes", "scenarios"}, "unknown/missing Map field")
    require(contract["schema_version"] == 1 and contract["id"] == "map/v1", "unsupported Map contract")
    require(contract["execution"] == {
        "realtime": False, "handler_registered": False, "measurement_threads": 1,
        "warmup_rounds": 1, "measured_rounds": 10, "smoke_warmup_rounds": 0, "smoke_rounds": 1,
    }, "unsupported Map execution conditions")
    require(positive(contract["json_bytes"]), "invalid Map JSON size")
    for value in (contract["original"], contract["replacement"]):
        require(isinstance(value, str) and value.isascii() and value.isalnum(), "invalid Map payload")
        require(len(json.dumps(value).encode()) == contract["json_bytes"], "Map payload byte count mismatch")
    require(contract["original"] != contract["replacement"], "Map payloads must differ")
    seen = set()
    sizes = set()
    for case in contract["scenarios"]:
        require(set(case) == {"id", "operation", "initial_entries", "budget", "smoke_budget"}, "unknown/missing Map scenario field")
        operation, size = case["operation"], case["initial_entries"]
        require(operation in OPERATIONS and positive(size), "invalid Map operation or size")
        require(case["id"] == f"{operation}-{size}" and (operation, size) not in seen, "invalid/duplicate Map scenario")
        require(all(positive(case[budget]) and math.gcd(case[budget], 37) == 1 for budget in ("budget", "smoke_budget")), "invalid Map key permutation")
        require(case["smoke_budget"] <= case["budget"] <= size, "invalid Map budget")
        seen.add((operation, size))
        sizes.add(size)
    require(bool(sizes) and seen == {(op, size) for op in OPERATIONS for size in sizes}, "missing Map scenarios")


def validate_sample(sample, contract, scenario, implementation, profile):
    count = scenario["smoke_budget"] if profile == "smoke" else scenario["budget"]
    size, operation = scenario["initial_entries"], scenario["operation"]
    final_size = size + count * {"Insert": 1, "Overwrite": 0, "Get": 0, "Remove": -1}[operation]
    require(sample["schema_version"] == 1 and sample["contract_id"] == contract["id"], "Map sample contract mismatch")
    require(sample["scenario"] == scenario["id"] and sample["profile"] == profile and sample["implementation"] == implementation, "Map sample identity mismatch")
    require(sample["operations"] == count and sample["initial_entries"] == size and sample["final_entries"] == final_size and sample["json_bytes"] == contract["json_bytes"], "Map sample size/budget mismatch")
    require(type(sample["elapsed_ns"]) is int and sample["elapsed_ns"] > 0, "invalid Map elapsed time")
    require(math.isfinite(sample["ns_per_op"]) and math.isclose(sample["ns_per_op"], sample["elapsed_ns"] / count), "invalid Map latency")
    returned = None if operation == "Insert" else contract["original"]
    final_value = {"Insert": contract["replacement"], "Overwrite": contract["replacement"],
                   "Get": contract["original"], "Remove": None}[operation]
    expected = [
        {"key": f"key-{2 * ((i * 37 % count) * size // count) + (operation == 'Insert'):06d}",
         "returned": returned, "final_value": final_value}
        for i in range(count)
    ]
    require(sample["entries"] == expected, "Map key order or entry result mismatch")
