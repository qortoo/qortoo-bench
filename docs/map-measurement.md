# Map measurement contract

The [current Map contract](../contracts/map-v2.json) measures Put, Get, Remove,
Transaction, and ToJSON at the original initial entry counts. In each Put round,
a call inserts a new key, then the next overwrites its neighboring live key.
A full round has 32 pairs and a smoke round has two. Each call counts as one
operation. The validator verifies previous values, the new values, and growth
by half the call count. One transaction overwrites ten distinct keys and commits once. One ToJSON call serializes the
whole seeded Map. JSON content is checked independently of key order.

The [legacy Map contract](../contracts/map.json) measures four public SDK workloads
in Rust and Go. Insert uses an absent key, Overwrite replaces an existing
value, Get reads an existing value, and Remove deletes an existing entry.
Each operation runs at 1,000, 10,000, and 100,000 initial live entries. Both
values are strings that serialize to 64 JSON bytes.

Each round starts from a fresh Map on manual LocalConnectivity. The adapters
seed even-numbered keys in batches and sync before timing. Measured keys are
evenly spread across the fixture and visited in the same deterministic order
in both languages. Inserts target the intervening odd-numbered keys. A smoke
sample times four calls and a full sample times 64.

Get includes decoding the string. Writes include input conversion, local commit and the SDK cost of returning previous values. Older SDKs decode previous values inside the call. With shared JSON values the adapters retain the results during timing and decode them afterward for validation. Transaction discards each write result. Compare write timings across SDK generations as public call costs with no caller-requested decoding.

Fixture creation, sync, key formatting, result checks and release run outside the timer. The validator checks key order, returned values, final values at the measured keys and the live entry count.

The shared runner discards one warmup and records ten rounds per operation,
entry count, and language. Raw measurements use `ns/op`, and the Performance
page derives `op/sec` from the latency median.

Map requires SDK revisions containing the Map C ABI and Go binding. Automatic
selection retains Counter and Variable for older SDK pairs. Candidate runs
measure the suites supported by both the base and head SDK pairs.

The [Rust adapter](../harnesses/rust/src/bin/map.rs) and
[Go adapter](../harnesses/go/map.go) share the contract and
[result validator](../scripts/map_contract.py).
