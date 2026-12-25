"""Local, unpinned List SDK comparison. See docs/list-measurement.md."""

import argparse
import json
import statistics
import subprocess
from pathlib import Path

from list_contract import fixture


def compare(contract, binaries, smoke):
    execution = contract["execution"]
    rounds = execution["smoke_rounds" if smoke else "measured_rounds"]
    warmup = execution["smoke_warmup_rounds" if smoke else "warmup_rounds"]
    for operation in contract["operations"]:
        for position in contract["positions"]:
            for width in (1, contract["batch_width"]):
                case, returned, final = fixture(contract, operation, position, width)
                data = json.dumps(case).encode()
                calls = len(case["positions"])
                samples = {sdk: [] for sdk in binaries}
                for index in range(-warmup, rounds):
                    order = binaries if index % 2 == 0 else reversed(binaries)
                    for sdk in order:
                        result = json.loads(subprocess.check_output([binaries[sdk]], input=data))
                        elapsed = result["elapsed_ns"]
                        if result["returned"] != returned or result["final"] != final or elapsed <= 0:
                            raise ValueError((sdk, case["operation"], position, index))
                        if index >= 0:
                            samples[sdk].append(elapsed)
                for sdk, times in samples.items():
                    yield dict(sdk=sdk, operation=case["operation"], position=position,
                               calls=calls, elements=calls * width, elapsed_ns=times,
                               median_ns_per_call=statistics.median(times) / calls)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rust")
    parser.add_argument("go")
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    path = Path(__file__).resolve().parents[1] / "contracts/list.json"
    contract = json.loads(path.read_text())
    binaries = {"rust": args.rust, "go": args.go}
    for result in compare(contract, binaries, args.smoke):
        print(json.dumps({"contract": contract["id"], **result}), flush=True)
