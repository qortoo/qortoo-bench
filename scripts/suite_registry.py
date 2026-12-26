"""Resolve declared suites and dispatch their workload-specific validators."""

import json
import re
import subprocess
import sys

import counter_contract
import list_contract
import list_apply_contract
import map_contract
import snapshot_contract
import variable_contract
from contract_support import require

VALIDATORS = {"counter": counter_contract, "map": map_contract, "variable": variable_contract, "list": list_contract}
VERSIONED_SUITES = frozenset(VALIDATORS)
CENTRAL_VALIDATORS = {**VALIDATORS, "snapshot": snapshot_contract, "list-apply": list_apply_contract}
MAP_MINIMUM_REVISIONS = {
    "rust": "9361c4ab4adf0b8c1e0ac0184f9e9da8df98797e",
    "go": "69e530916b86e27669b7c6f96c99286f50a4cb8a",
}

JSON_READ_MINIMUM_REVISIONS = {
    "rust": "328d4a08149823746045ac7a5e85b8df29605fba",
    "go": "18db35cfca445ad43fffa8beaaeaac66db5149ad",
}


def datatype_contract_version(root):
    return 2 if all(includes_revision(root, component, sha) for component, sha in JSON_READ_MINIMUM_REVISIONS.items()) else 1


def includes_revision(root, component, sha):
    git = ["git", "-C", str(root / "_sources" / component)]
    known = subprocess.run([*git, "cat-file", "-e", f"{sha}^{{commit}}"], capture_output=True)
    if known.returncode != 0:
        return False
    ancestor = subprocess.run([*git, "merge-base", "--is-ancestor", sha, "HEAD"], capture_output=True)
    if ancestor.returncode == 1:
        return False
    ancestor.check_returncode()
    return True


def sample_command(binary, path, profile, scenario, implementation):
    command = [str(binary), str(path), profile, scenario]
    if path.name in ("list.json", "list-v2.json"):
        return [sys.executable, list_contract.__file__, *command, implementation]
    return command


def has_list(root, component):
    path = {"rust": "rust/src/datatypes/list.rs", "go": "go/list.go"}[component]
    return (root / "_sources" / path).is_file()


def available_suites(root):
    """Use both SDK histories so old reproducible requests can still run."""
    suites = set(VALIDATORS)
    if not all(includes_revision(root, component, sha) for component, sha in MAP_MINIMUM_REVISIONS.items()):
        suites.remove("map")
    if not all(has_list(root, component) for component in ("rust", "go")):
        suites.remove("list")
    return suites


def select_suites(root, requested):
    available = available_suites(root)
    if requested:
        require("list" not in requested or "list" in available, "List suite requires both List SDKs")
        require(set(requested) <= available, "Map suite requires SDKs containing the Map ABI and Go binding")
        return list(dict.fromkeys(requested))
    omitted = sorted(set(VALIDATORS) - available)
    if omitted:
        print(f"Suites unavailable at the selected SDK revisions: {', '.join(omitted)}", flush=True)
    return sorted(available)


def select_central_suites(root, requested):
    paired = [name for name in requested or () if name in VALIDATORS]
    names = select_suites(root, paired) if paired or not requested else []
    for name, revision in (("snapshot", MAP_MINIMUM_REVISIONS["rust"]),
                           ("list-apply", list_apply_contract.MINIMUM_REVISION)):
        if requested and name not in requested:
            continue
        if includes_revision(root, "rust", revision):
            names.append(name)
        elif requested:
            raise ValueError(f"{name} requires Rust SDK revision {revision} or a descendant")
        else:
            print(f"{name} unavailable at the selected Rust SDK revision", flush=True)
    return names


def load_suite(root, lock, name="counter", *, datatype_version=1):
    require(name in CENTRAL_VALIDATORS, "unsupported suite")
    require(lock["profile"] == "release" and lock["rust_features"] == ["observability"], "unsupported SDK build configuration")
    components = json.loads((root / "components.json").read_text())
    suite = json.loads((root / f"suites/{name}.json").read_text())
    require(components["schema_version"] == suite["schema_version"] == 1, "unsupported component/suite schema")
    registry = components["components"]

    def dependencies(name, ancestors=()):
        require(name in registry, f"unknown component: {name}")
        require(name not in ancestors, "component dependency cycle")
        item = registry[name]
        require(item["source"] in lock["sources"], f"missing source for {name}")
        resolved = {name}
        for dependency in item["depends_on"]:
            resolved.update(dependencies(dependency, ancestors + (name,)))
        return resolved

    for component_name in registry:
        dependencies(component_name)
    require(suite["id"] == name, "suite identity mismatch")
    implementations, metric = suite_protocol(name)
    require(set(suite["implementations"]) == implementations, "unsupported suite adapters")
    for implementation, adapter in suite["implementations"].items():
        dependencies(adapter["component"])
        require(registry[adapter["component"]]["source"] == implementation, "adapter/source mismatch")
        if name == "list-apply":
            require(adapter.get("test") == "datatypes::crdts::list_crdt::tests::list_remote::can_measure_remote_list_apply",
                    "unsupported Rust List test")
            continue
        require((root / adapter["harness"]).is_dir(), "missing harness directory")
        require(re.fullmatch(r"[a-z][a-z0-9_-]*", adapter["executable"]), "invalid executable name")
    if "go" in implementations:
        require(suite["implementations"]["rust"]["component"] in dependencies(suite["implementations"]["go"]["component"]), "Go adapter must depend on the Rust SDK")
    require(suite["metric"] == metric, "unsupported suite metric")
    require(datatype_version in {1, 2}, "unsupported datatype contract version")
    if name in VERSIONED_SUITES and datatype_version == 2:
        suite["contract"] = f"contracts/{name}-v2.json"
    path = root / suite["contract"]
    contract = json.loads(path.read_text())
    CENTRAL_VALIDATORS[name].validate_contract(contract)
    return suite, contract, path


def suite_protocol(name):
    if name == "snapshot":
        return {"rust"}, {"id": "latency", "unit": "ns/sync", "direction": "smaller"}
    implementations = {"rust"} if name == "list-apply" else {"rust", "go"}
    return implementations, {"id": "latency", "unit": "ns/op", "direction": "smaller"}
