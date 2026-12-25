# Qortoo Bench

Counter, Variable, Map and List benchmarks run through the Rust and Go public APIs. Both adapters use the same workload contract for each suite.

Start with the [Performance guide](docs/performance.md) for workflow triggers,
result locations, and measurement interpretation.

## Requirements

- Git, Make, Python 3.9 or newer, and a C compiler.
- Rust 1.97.1 through rustup (selected by `rust-toolchain.toml`).
- Go 1.27.2 with cgo enabled.

`sources.lock.json` selects full SDK commits. The Rust revision matches the native
SDK pin in the selected Go revision's CI. Both Rust paths enable `observability`
and use release builds; no telemetry pipeline or handler is installed.

## Run the smoke check

From this repository:

```sh
make smoke
```

This validates every suite supported by the selected SDK revisions. To select one:

```sh
make smoke SUITE=variable
make smoke SUITE=counter
make smoke SUITE=map
```

The runner clones the pinned SDK commits into gitignored `_sources/`. To use
existing local Git repositories as clone sources and select a Go installation:

```sh
make smoke SOURCE_ROOT=.. GO=/opt/homebrew/opt/go@1.27/bin/go
```

`SOURCE_ROOT` must contain `qortoo-rs` and `qortoo-go`. Only committed objects are
copied, so local changes in those repositories are not inputs. Existing source
checkouts must be clean and match the lock; the runner refuses mismatches rather
than resetting them. Gitignored build output is allowed.

The runner stages a release native SDK and builds the harnesses with locked Rust dependencies and fresh Go builds. It runs one smoke round per scenario and implementation in separate processes. The SDK revisions determine which suites and contract versions are available.

Counter and Variable check reset behavior. Map checks returned values, final values and entry counts. [List](docs/list-measurement.md) checks returned values and the complete final sequence across 24 scenarios. Use `make smoke SUITE=list` with a source lock that selects two List-capable SDKs.

Each run saves stdout/stderr logs, `run-inputs.json`, validated `samples.json`,
and `metadata.json` in gitignored `results/<run-id>/`.

## Explore snapshot lifecycle benchmarks

The [snapshot benchmark guide](docs/snapshot-measurement.md) defines creation,
restoration, and release measurements across datatypes. Its runnable Rust
runner compares codec, compression, and concurrent readership during Counter,
Variable, and Map subscription.

## Run full measurements

To run full budget multi-round comparative benchmarks on the same host:

```sh
make bench SOURCE_ROOT=.. GO=/opt/homebrew/opt/go@1.27/bin/go
```

To benchmark a single suite:

```sh
make bench SUITE=counter SOURCE_ROOT=.. GO=/opt/homebrew/opt/go@1.27/bin/go
make bench SUITE=variable SOURCE_ROOT=.. GO=/opt/homebrew/opt/go@1.27/bin/go
make bench SUITE=map SOURCE_ROOT=.. GO=/opt/homebrew/opt/go@1.27/bin/go
```

Full measurement executes:
- 1 discarded warmup round per scenario/implementation.
- 10 measured rounds per scenario/implementation (660 SDK operation samples for Counter, Variable and Map v2, plus 600 for List v2 or 480 for List v1).
- Interleaved execution order across measured rounds (`Rust -> Go` on even rounds, `Go -> Rust` on odd rounds).
- Per-scenario statistical summary (min, max, mean, median, stddev, p95) and same-host comparison report (`comparison.md`, `comparison.json`).

Smoke and full budgets use the same workload code. Smoke validates execution;
full measurement produces comparative performance data on a controlled host.

See [Counter measurement](docs/counter-measurement.md), [Variable measurement](docs/variable-measurement.md),
[Map measurement](docs/map-measurement.md), [List measurement](docs/list-measurement.md), and [Results](docs/results.md) for contracts, timing boundaries, and interpretation.

## Export results

Use `scripts/export_results.py` to create a validated neutral JSON bundle and
custom JSON input for the pinned `github-action-benchmark` integration. Export
defaults to the exploratory channel; official data requires a clean baseline and
verified central publication context. See [Result export and publication](docs/result-publishing.md)
for the command, environment input, metric/series identity, durable storage policy,
and local Action compatibility check.

See [Central workflow](docs/central-workflow.md) to measure both SDKs on
GitHub Actions, inspect permanent results, or retry an attempt.

## Automatic SDK main measurements

SDK main push callers send the exact changed SHA to the central workflow. The
[central workflow guide](docs/central-workflow.md) defines dependency selection,
credential setup, compatibility checks, the request ledger, and recovery commands.
PR opened/reopened/head updates use the separate [candidate comparison workflow](docs/pr-candidates.md).
Candidate execution requires Docker and keeps base/head comparisons out of official
history. Website result refresh is a separate integration.
