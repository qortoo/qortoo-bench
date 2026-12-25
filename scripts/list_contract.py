"""Run a List fixture and validate the ordered results against a Python list."""

import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

from contract_support import positive, require


def fixture(contract, operation, position, width):
    if width <= 0 or contract["elements_per_round"] % width:
        raise ValueError("batch width must divide the element budget")
    if not 0 < contract["elements_per_round"] <= contract["initial_elements"]:
        raise ValueError("invalid List element budget")

    def payload(prefix, i):
        value = prefix + str(i).zfill(contract["json_bytes"] - 3)
        if len(value) + 2 != contract["json_bytes"]:
            raise ValueError("payload exceeds configured JSON size")
        return value

    seed = [payload("s", i) for i in range(contract["initial_elements"])]
    values = [payload("v", i) for i in range(width)]
    state = seed.copy()
    positions = []
    returned = []
    for _ in range(contract["elements_per_round"] // width):
        end = len(state) if operation == "Insert" else len(state) - width
        pos = {"front": 0, "middle": end // 2, "end": end}[position]
        positions.append(pos)
        if operation != "Insert":
            returned.extend(state[pos:pos + width])
        if operation == "Insert":
            state[pos:pos] = values
        elif operation == "Update":
            state[pos:pos + width] = values
        elif operation == "Delete":
            del state[pos:pos + width]
        elif operation != "Get":
            raise ValueError(operation)
    name = operation if width == 1 else operation + "Many"
    case = dict(operation=name, seed=seed, positions=positions, values=values)
    return case, returned, state


def validate_contract(contract):
    require(set(contract) == {"id", "schema_version", "operations", "positions", "initial_elements", "json_bytes",
                              "batch_width", "elements_per_round", "execution", "scenarios"},
            "unknown or missing List field")
    require(contract["id"] == "list/v1" and contract["schema_version"] == 1, "unsupported List contract")
    require(contract["operations"] == ["Insert", "Get", "Update", "Delete"]
            and contract["positions"] == ["front", "middle", "end"], "invalid List cases")
    for key, expected in (("initial_elements", 4096), ("json_bytes", 64), ("elements_per_round", 256),
                          ("batch_width", 16),):
        require(positive(contract[key]) and contract[key] == expected, f"invalid List {key}")
    require(contract["execution"] == {
        "realtime": False, "handler_registered": False, "measurement_threads": 1,
        "warmup_rounds": 1, "measured_rounds": 10, "smoke_warmup_rounds": 0, "smoke_rounds": 1,
    }, "unsupported List execution conditions")
    expected = {}
    for op in contract["operations"]:
        for position in contract["positions"]:
            for width in (1, contract["batch_width"]):
                name = op if width == 1 else op + "Many"
                count = contract["elements_per_round"] // width
                key = f"{name}-{position}"
                expected[key] = dict(id=key, operation=name, position=position, width=width,
                                     budget=count, smoke_budget=count)
    for scenario in contract["scenarios"]:
        require(scenario == expected.pop(scenario["id"], None), "invalid or duplicate List scenario")
    require(not expected, "missing List scenarios")


def model(contract, scenario):
    return fixture(contract, scenario["operation"].removesuffix("Many"), scenario["position"], scenario["width"])


def result_digest(returned, final):
    # Retaining all 4,096 strings per round exceeds the candidate artifact limit.
    data = json.dumps([returned, final], separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


def validate_sample(sample, contract, scenario, implementation, profile):
    require(sample["schema_version"] == 1 and sample["contract_id"] == contract["id"]
            and sample["implementation"] == implementation and sample["profile"] == profile
            and sample["scenario"] == scenario["id"], "List sample identity mismatch")
    count = scenario["budget"]
    require(positive(sample["operations"]) and sample["operations"] == count, "invalid List call count")
    require(positive(sample["elapsed_ns"]) and math.isclose(sample["ns_per_op"], sample["elapsed_ns"] / count),
            "invalid List latency")
    _, returned, final = model(contract, scenario)
    require(sample["result_sha256"] == result_digest(returned, final), "List results differ from model")


if __name__ == "__main__":
    binary, path, profile, name, implementation = sys.argv[1:]
    contract = json.loads(Path(path).read_text())
    validate_contract(contract)
    scenario = next(s for s in contract["scenarios"] if s["id"] == name)
    case, returned, final = model(contract, scenario)
    result = json.loads(subprocess.check_output([binary], input=json.dumps(case).encode()))
    require(result["returned"] == returned and result["final"] == final, "List results differ from model")
    count = len(case["positions"])
    print(json.dumps(dict(schema_version=1, contract_id=contract["id"], scenario=name, profile=profile,
                          implementation=implementation, operations=count, elapsed_ns=result["elapsed_ns"],
                          ns_per_op=result["elapsed_ns"] / count, result_sha256=result_digest(returned, final))))
