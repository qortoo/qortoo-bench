# List measurement contract

The [List suite](../suites/list.json) runs when both SDKs support List. The [v2 contract](../contracts/list-v2.json) retains the 24 [v1](../contracts/list.json) position cases and adds six ToJSON cases shared by the [Rust](../harnesses/rust/src/bin/list.rs) and [Go](../harnesses/go/list.go) adapters. The [runner](../scripts/list_contract.py) supplies identical fixtures and compares every returned value and the complete final array in order against a Python list. Each position sample stores a SHA-256 digest of those two arrays so the exporter can repeat the check without keeping thousands of strings per round.

Each position workload seeds 4,096 distinct 64-byte JSON strings on manual LocalConnectivity and syncs once. A sample processes 256 elements through 256 single calls or 16 calls of width 16. The operation is Insert, Get, Update or Delete. Each call targets the front, middle or end of the current valid range. Inserts at the end append. Repeated reads and updates revisit the same range. The replacement strings repeat across calls.

Timing covers local public calls and collecting results, including Go's cgo and buffer ownership costs. It excludes seeding, sync, decoding returned strings and checking results. The driver alternates SDK order, discards one warmup and records ten rounds. Compare elapsed time for equal element counts or divide the reported median per call by the batch width for time per element.

## ToJSON

One operation exports the entire ordered array as JSON bytes. Rust times `to_json` followed by `serde_json::to_vec`. Go times `ToJSON` through the returned raw bytes. Both seed distinct ASCII strings and sync before timing. After timing, the runner compares the final timed output with the expected array in order. The exporter verifies call count, latency and compact output length, including quotes, commas and brackets.

| Variable | Fixed condition | Values | Calls per measured round |
| --- | --- | --- | --- |
| Array length | 64 B per JSON string | 1,000 / 10,000 / 100,000 | 100 / 10 / 2 |
| Encoded string size | 256 elements | 64 B / 1 KiB / 16 KiB | 400 / 25 / 2 |

Smoke uses one call per JSON case. Only the original 24 workloads share v1 history. Native collection comparisons and deletion history studies remain separate from this contract.

## Run through the central runner

With matching Rust and Go revisions in the source lock, use `make smoke SUITE=list` for one validated round or `make bench SUITE=list` for the full local measurement. Each reported operation is a public call. Compare single and batch throughput using the width in the contract. Candidate comparisons include List only when both legs support it.

## Compare local checkouts

The standalone [comparison script](../scripts/compare_list.py) runs the v1 position workloads with two local binaries. It prints local samples outside the publication workflow.

Use a fresh benchmark worktree with empty `_sources` and `._runtime` directories. Set `RS` and `GO_SDK` to absolute paths to matching List-capable checkouts. The Rust adapter uses the SDK lockfile in a temporary build directory. The Go adapter builds independently of the pinned Variable and Map suites.

```sh
mkdir -p _sources ._runtime
ln -s "$RS" _sources/rust
ln -s "$GO_SDK" _sources/go
make -C "$RS" native-sdk-stage NATIVE_SDK_PROFILE=release
cp -R harnesses/rust ._runtime/list-rust
cp "$RS/Cargo.lock" ._runtime/list-rust/
(cd ._runtime/list-rust && cargo build --release --features list --bin list)
export CGO_CFLAGS="-I$RS/target/native-sdk/release/include"
export CGO_LDFLAGS="-L$RS/target/native-sdk/release/lib"
(cd harnesses/go && go build -a -o ../../._runtime/list-go client.go list.go)
python3 scripts/compare_list.py ._runtime/list-rust/target/release/list ._runtime/list-go
```

Add `--smoke` to check one round per case. The output is JSON Lines with all elapsed times in nanoseconds.

## Remote Apply

The [list-apply/v1 contract](../contracts/list-apply.json) measures Rust application of decoded transactions. It has its own history. The central runner selects this suite from [Rust PR #93](https://github.com/qortoo/qortoo-rs/pull/93) onward. A default run skips it on older revisions. An explicit `--suite list-apply` requires a supported revision. Smoke and PR candidate comparisons cover paired public calls only.

Each round applies 256 elements as 256 single-element transactions or 16 transactions of width 16. Each transaction contains one operation. The runner records elapsed nanoseconds per transaction. Divide one billion by the median of the ten round means for op/sec. Round zero is retained separately as warmup.

| Case | State before timing |
| --- | --- |
| Insert | Insert at the head of the seed list |
| ConcurrentInsert | Skip a newer live prefix equal in length to the seed |
| TombstoneInsert | Skip the same prefix after deletion, before reclamation |
| Update | Update distinct seed elements |
| WinningUpdate / LosingUpdate | Target elements already updated by a second writer with an earlier or later timestamp |
| Delete / ConcurrentDelete | Delete live elements or repeat a second writer's deletion |

The seed contains 4,096 or 16,384 distinct 64-byte JSON strings. The two prefix cases retain twice the seed size in nodes. Timing includes operation context creation, rollback bookkeeping, Lamport updates and delete approvals. It excludes transport, decoding, setup, validation and tombstone collection. The SDK checks order, values, clock and reclamation after timing. The [collector](../scripts/list_apply_contract.py) verifies all 352 rows and the exporter compares the stored samples against the SDK output.
