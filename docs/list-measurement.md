# List measurement contract

The [List suite](../suites/list.json) runs when both SDKs support List. The [contract](../contracts/list.json) defines 24 cases shared by the [Rust](../harnesses/rust/src/bin/list.rs) and [Go](../harnesses/go/list.go) adapters. The [runner](../scripts/list_contract.py) supplies identical fixtures and compares every returned value and the complete final array in order against a Python list. Each sample stores a SHA-256 digest of those two arrays so the exporter can repeat the check without keeping thousands of strings per round.

Each process seeds 4,096 distinct 64-byte JSON strings on manual LocalConnectivity and syncs once. A sample processes 256 elements through 256 single calls or 16 calls of width 16. The operation is Insert, Get, Update or Delete. Each call targets the front, middle or end of the current valid range. Inserts at the end append. Repeated reads and updates revisit the same range. The replacement strings repeat across calls.

Timing covers local public calls and collecting results, including Go's cgo and buffer ownership costs. It excludes seeding, sync, decoding returned strings and checking results. The driver alternates SDK order, discards one warmup and records ten rounds. Compare elapsed time for equal element counts or divide the reported median per call by the batch width for time per element.

## Run through the central runner

With matching Rust and Go revisions in the source lock, use `make smoke SUITE=list` for one validated round or `make bench SUITE=list` for the full local measurement. Each reported operation is a public call. Compare single and batch throughput using the width in the contract. Candidate comparisons include List only when both legs support it.

## Compare local checkouts

The standalone [comparison script](../scripts/compare_list.py) also accepts two local binaries. It prints local samples outside the publication workflow.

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
