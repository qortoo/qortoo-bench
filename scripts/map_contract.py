"""Map fixture and result validation shared by the Rust and Go measurements."""

import json
import math

from contract_support import positive, require, validate_json_read

OPERATIONS = {"Insert", "Overwrite", "Get", "Remove"}


def validate_contract(contract):
    require(contract["schema_version"] == 1 and contract["id"] in {"map/v1", "map/v2"}, "unsupported Map contract")
    fields = {"schema_version", "id", "execution", "original", "replacement", "json_bytes", "scenarios"}
    operations = OPERATIONS
    if contract["id"] == "map/v2":
        fields.add("transaction_operations")
        require(contract["transaction_operations"] == 10, "invalid Map transaction size")
        operations = {"Put", "Get", "Remove", "Transaction", "ToJSON"}
    require(set(contract) == fields, "unknown/missing Map field")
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
        require(operation in operations and positive(size), "invalid Map operation or size")
        require(case["id"] == f"{operation}-{size}" and (operation, size) not in seen, "invalid/duplicate Map scenario")
        width = contract["transaction_operations"] if operation == "Transaction" else 1
        require(all(positive(case[b]) for b in ("budget", "smoke_budget")), "invalid Map budget")
        if operation == "Put":
            require(all(case[b] % 2 == 0 for b in ("budget", "smoke_budget")), "Put requires insert/overwrite pairs")
            require(all(math.gcd(case[b] // 2, 37) == 1 for b in ("budget", "smoke_budget")), "invalid Map key permutation")
        elif operation != "ToJSON":
            require(all(math.gcd(case[b] * width, 37) == 1 for b in ("budget", "smoke_budget")), "invalid Map key permutation")
        require(case["smoke_budget"] <= case["budget"] <= size // width, "invalid Map budget")
        seen.add((operation, size))
        sizes.add(size)
    require(bool(sizes) and seen == {(op, size) for op in operations for size in sizes}, "missing Map scenarios")


def validate_sample(sample, contract, scenario, implementation, profile):
    count = scenario["smoke_budget"] if profile == "smoke" else scenario["budget"]
    size, operation = scenario["initial_entries"], scenario["operation"]
    if operation == "ToJSON":
        key_bytes = sum(len(f'"key-{2*i:06}":') for i in range(size))
        validate_json_read(sample, contract, scenario, implementation, profile,
                           2 + key_bytes + size * contract["json_bytes"] + size - 1)
        return
    growth = {"Insert": count, "Overwrite": 0, "Put": count // 2, "Get": 0, "Remove": -count, "Transaction": 0}
    final_size = size + growth[operation]
    require(sample["schema_version"] == 1 and sample["contract_id"] == contract["id"], "Map sample contract mismatch")
    require(sample["scenario"] == scenario["id"] and sample["profile"] == profile and sample["implementation"] == implementation, "Map sample identity mismatch")
    require(sample["operations"] == count and sample["initial_entries"] == size and sample["final_entries"] == final_size and sample["json_bytes"] == contract["json_bytes"], "Map sample size/budget mismatch")
    require(type(sample["elapsed_ns"]) is int and sample["elapsed_ns"] > 0, "invalid Map elapsed time")
    require(math.isfinite(sample["ns_per_op"]) and math.isclose(sample["ns_per_op"], sample["elapsed_ns"] / count), "invalid Map latency")
    key_count = count * (contract["transaction_operations"] if operation == "Transaction" else 1)
    returned = None if operation in {"Insert", "Transaction"} else contract["original"]
    final_value = {"Insert": contract["replacement"], "Overwrite": contract["replacement"], "Put": contract["replacement"],
                   "Get": contract["original"], "Remove": None, "Transaction": contract["replacement"]}[operation]
    expected = []
    for i in range(key_count):
        if operation == "Put":
            pairs = key_count // 2
            inserting = i % 2 == 0
            index = 2 * ((i // 2 * 37 % pairs) * size // pairs) + inserting
            previous = None if inserting else contract["original"]
        else:
            index = 2 * ((i * 37 % key_count) * size // key_count) + (operation == "Insert")
            previous = returned
        expected.append({"key": f"key-{index:06d}", "returned": previous, "final_value": final_value})
    require(sample["entries"] == expected, "Map key order or entry result mismatch")
