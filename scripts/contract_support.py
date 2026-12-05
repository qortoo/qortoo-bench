"""Shared contract validation primitives."""

import math

def require(condition, message):
    if not condition:
        raise ValueError(message)


def positive(value):
    return type(value) is int and value > 0


def validate_json_read(sample, contract, scenario, implementation, profile, output_bytes):
    count = scenario["smoke_budget"] if profile == "smoke" else scenario["budget"]
    require(sample["schema_version"] == 1 and sample["contract_id"] == contract["id"], "JSON read contract mismatch")
    require(sample["scenario"] == scenario["id"] and sample["implementation"] == implementation
            and sample["profile"] == profile, "JSON read identity mismatch")
    require(type(sample["operations"]) is int and sample["operations"] == count, "JSON read operation count mismatch")
    require(type(sample["output_bytes"]) is int and sample["output_bytes"] == output_bytes, "JSON read byte count mismatch")
    elapsed = sample["elapsed_ns"]
    require(type(elapsed) is int and elapsed > 0, "invalid JSON read elapsed time")
    require(math.isfinite(sample["ns_per_op"]) and math.isclose(sample["ns_per_op"], elapsed / count),
            "invalid JSON read latency")
