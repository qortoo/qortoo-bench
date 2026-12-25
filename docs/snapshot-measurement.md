# Snapshot lifecycle benchmarks

Snapshot benchmarks measure the cost of creating a frame from accepted SDK
state, restoring that frame, and releasing the objects owned by those steps.
The Rust harness measures subscription for Counter, Variable, and Map.
The SDK also has manual probes for isolated lifecycle phases for these three datatypes. Fixtures for future datatypes are planned.

## Measurement boundaries

| Scenario | Timed work | Validation outside timing |
| --- | --- | --- |
| Create | Capture accepted state and metadata, encode it, optionally compress it, and finalize the frame | Check frame size and restore the expected state |
| Restore | Validate the frame, decompress it when required, decode and validate the payload, rebuild the datatype, and install the candidate | Check values, logical state and metadata that affect future operations |
| Release | Drop the frame, scratch buffers, decoded candidate, or displaced state according to the case | Record which object lost its last owner and which shared objects remained live |
| Subscribe | Run a fresh client's sync through server exchange and client apply | Check the installed state against the accepted source state |
| Relay | Copy or store an already encoded frame as opaque bytes | Check byte equality |

Creation may capture a shared state root. Record which references stay alive
during encoding and restoration. For release, measure successful replacement
of an existing state and disposal of a rejected candidate separately when both
paths are supported by the datatype. Time the destructor at the point where
the benchmark releases its owner. Shared nodes may outlive that owner, and
allocator retention can keep RSS high after objects have been released.

For periodic snapshot workloads, identify the operations between snapshots and
keep the operation batch, creation, restoration and cleanup timings available.
The current subscription harness reports server exchange and client apply
spans. These span totals describe a coarser boundary than isolated lifecycle
phases. See the [SDK snapshot format](https://github.com/qortoo/qortoo-rs/blob/main/docs/snapshot-format.md)
for the wire format.

## Datatype workloads

Use cases that exercise the costs of each datatype's actual snapshot
representation. Compare codec and compression policies within the same
fixture, operation sequence, ownership pattern and worker count.

| Datatype | Representative fixtures |
| --- | --- |
| Counter | `empty` (0 with no writes), `small` (1), and `wide` (the largest signed 64-bit value) |
| Variable | A 64-byte or 1 MiB JSON string with repeated or deterministic pseudorandom characters, including the quotes in the byte count |
| Map | 10,000 live keys with repeated or deterministic pseudorandom JSON payloads, with 10,000 retained tombstones or after collection |
| List, once supported | Sequence length, element payload sizes, and retained deletion or ordering metadata where applicable |
| JSON document, once supported | Object and array shapes, document depth and breadth, and retained node or deletion metadata where applicable |

Add each new datatype when the SDK can create and restore a real fixture.
Record the visible state shape and the metadata that survives a round trip.
A fragmented state with retained metadata can cost more to restore or release
than another state of the same visible size.

## Reporting

Record the SDK revision, host and toolchain, fixture dimensions, logical state
size, codec and compression, worker count, and sample count. Report frame bytes
alongside latency and throughput. When reporting allocations or peak memory,
identify the interval and distinguish phase-local measurements from the
process RSS high-water mark. Keep the full subscription timing alongside any
isolated stage results.

## Run the subscription benchmark

The [central benchmark](central-workflow.md) runs the [Snapshot subscription contract](../contracts/snapshot.json)
against supported Rust SDK revisions. It uses one reader and Bitcode for Counter wide without
compression, 1 MiB of pseudorandom Variable JSON with Zstd1, and a Zstd1 Map with 10,000 live keys
and either zero or 10,000 deletion records. Each workload runs in its own process. The official
result reports median sync time across ten subscriptions after one warmup and complete frame bytes.
The expanded matrix and internal lifecycle probes below can be run separately.

The Rust harness uses the public SDK from `_sources/rust` and
`LocalConnectivity`. The central Counter, Variable, and Map operation suites
use their existing runner and dependency lock.

From the repository root, prepare the SDK sources from `sources.lock.json` with
`make smoke SUITE=map` if they are missing. Record the SDK revision and host before
comparing runs.

```sh
git -C _sources/rust rev-parse HEAD
cargo +1.97.1 build --release --locked --features list --manifest-path harnesses/rust-snapshot/Cargo.toml
harnesses/rust-snapshot/target/release/qortoo-bench-snapshot bitcode none 1 counter wide
harnesses/rust-snapshot/target/release/qortoo-bench-snapshot postcard zstd1 4 variable 1mib random
harnesses/rust-snapshot/target/release/qortoo-bench-snapshot bitcode zstd1 1 map repeated retained
```

The `list` feature selects the shared JSON value API used by the pinned SDK. The central runner selects the API automatically for each SDK revision.

Pass the codec (`bitcode` or `postcard`), compression (`none` or `zstd1`),
and reader count, followed by one of these workload selectors.

| Workload | Fixture arguments |
| --- | --- |
| `counter` | `empty\|small\|wide` |
| `variable` | `64b\|1mib` and `repeated\|random` |
| `map` | `repeated\|random` and `retained\|reclaimed` |

Use one and four readers for a concurrency comparison. Run cases in separate
processes to compare process peak RSS. On macOS, prepend `/usr/bin/time -l` to get maximum resident set size in bytes. On
Linux, GNU `/usr/bin/time -v` reports maximum resident set size in KiB. This
high-water mark covers the entire process, including fixture creation,
subscription verification, and frame-size probes.

### Map fixture and timing

The harness writes 20,000 entries, then removes half. A lagging read-only peer
protects the tombstones in the retained case. In the reclaimed case, the peer
reports its progress and the server collects them. Both cases have 10,000 live
entries containing 128 printable ASCII characters each. The repeated payload
uses one character and the random payload uses a fixed pseudorandom sequence.
The harness checks the expected logical state size before sampling.

### Timing and output

Each run warms up once and records ten waves of fresh subscribers. The readers
in a wave start together and subscribe to the same source. After sync returns,
the harness checks the subscribed state, accepted server sequence, logical size,
and value. Variable validation compares the exact stored JSON bytes, while Map
validation checks the live entries and logical size.
Frame size is measured after sampling by finding the smallest inclusive SDK
decoder frame limit that accepts the snapshot.

| TSV column | Meaning |
| --- | --- |
| `datatype`, `fixture` | SDK datatype and selected fixture, such as `wide` or `1mib-random` |
| `logical_state_bytes` | Logical state bytes reported by the SDK |
| `frame_bytes` | Bytes in the complete snapshot frame |
| `subscribe_ns` | Wall time of one reader's `sync()` |
| `wave_ns` | Wall time from the first reader entering sync until the last reader returns |
| `server_exchange_ns_sum` | Sum of the existing `LocalConnectivity::push_pull` span durations for the wave, including server lock wait, progress handling, and snapshot creation |
| `client_apply_ns_sum` | Sum of the existing `applyPull` span durations for the wave, including validation, decode, and state installation |

Wave values repeat on every reader row. Use one row per wave for throughput and
phase aggregates. Concurrent span durations overlap and the server serializes
access to the source datatype, so a wave's span sums can exceed its wall time.
The trace subscriber is active during timing. The phase spans group the operations shown
above, and the process RSS includes state outside the timed subscription.

## Measure lifecycle phases

The SDK contains ignored release-mode probes for its private snapshot codecs.
Run these commands from a `qortoo-rs` checkout containing the probes.

```sh
cargo +1.97.1 test --release --locked --lib -F snapshot-postcard \
  measure_counter_snapshot_lifecycle -- --ignored --nocapture --test-threads=1
cargo +1.97.1 test --release --locked --lib -F snapshot-postcard \
  measure_map_snapshot_lifecycle -- --ignored --nocapture --test-threads=1
```

Use `measure_variable_snapshot_lifecycle` for the 1 MiB JSON Variable fixture.
The Counter probe uses the empty, small, and wide value fixtures from the subscription harness.
The Map probe uses 10,000 live keys and either 0 or 10,000 approved tombstones
with repeated or pseudorandom JSON and one writer. Each Map sample prepares the
displaced state outside timing by independently decoding a 10,000-entry live
Map. This fixes the cost of releasing the displaced state across incoming
fixtures and gives its nodes and values independent ownership.

All probes compare Bitcode and Postcard with and without Zstd1. Eight warmup
rounds precede forty recorded rounds. The first case rotates between rounds.
The output identifies the datatype, fixture, and logical state size.

| TSV column | Timed boundary |
| --- | --- |
| `create_ns` | Encode the prepared state and its snapshot metadata, including JSON validation, optional compression, and framing |
| `decode_ns` | Validate the frame, optionally decompress, decode and validate the JSON, and build the candidate using the SDK decoder |
| `install_ns` | Move the candidate into the current state slot with `mem::replace` while retaining the displaced state for separate timing |
| `displaced_drop_ns` | Drop the prior state prepared outside timing |
| `frame_drop_ns` | Drop the encoded frame buffer |
| `restored_drop_ns` | Drop the installed state after validating it against the fixture |

The encoded frame and any heap payloads in the two states have independent ownership.
The production assignment drops the displaced state during installation. The
probe holds it briefly to time its release separately. Codec scratch buffers
are released within the codec calls. Creation starts from a prepared state,
and this probe has no server exchange, client progress update, or transport.
Interpret nanosecond-scale moves and drops near the timer overhead.

### Count allocations by phase

Run the allocation mode separately from the wall-time probe on the same fixtures.

```sh
cargo +1.97.1 test --release --locked --lib -F snapshot-postcard \
  measure_variable_snapshot_allocations -- --ignored --nocapture --test-threads=1
```

Use `measure_counter_snapshot_allocations` or `measure_map_snapshot_allocations`
for the corresponding fixtures. Each row records one phase. The test allocator delegates to `System` and
counts successful allocations, reallocations, requested bytes, and released
bytes on the benchmark thread. A successful reallocation counts its new
requested size and releases its old size at the same observation point.

`peak_growth_bytes` is the maximum increase in outstanding requested bytes
above the phase's starting point. A frame already present at the start of
decode contributes to that starting point. A drop can release bytes from an
earlier phase while reporting zero growth. The counter excludes allocator
overhead and other threads. With Zstd's default allocator, native contexts
and workspaces remain outside this measurement. Process peak RSS from the
subscription harness captures a different boundary.

### Include native Zstd allocations

Repeat the allocation probe with the locked Zstd dependency's
`with-rust-allocator` feature. Zstd still runs the native codec. Its context
and workspace allocation callbacks now use the Rust global allocator, so the
same phase counter observes their lifetimes alongside Rust buffers.

```sh
cargo +1.97.1 test --release --locked --lib \
  --features snapshot-postcard,zstd/with-rust-allocator \
  measure_variable_snapshot_allocations -- --ignored --nocapture --test-threads=1
```

Use the same SDK revision and fixture for the default and callback builds.
Compare the uncompressed rows as a control and verify that frame lengths
and restored state agree. Report the callback build's combined peak per
phase. Independent Rust-only and native allocation peaks can occur at
different points within a phase.

This opt-in benchmark build changes which allocator receives Zstd's requests
and includes the callback's per-allocation bookkeeping. Report the combined
requested bytes separately from process RSS and allocator overhead. The
default SDK build continues to use Zstd's standard allocation path.

## Measure Map restore, update, and save

Run the following release-mode probes from the SDK checkout. The time and
allocation passes use the same fixtures, transaction order, and codec policy.

```sh
cargo +1.97.1 test --release --locked --lib \
  measure_map_snapshot_update_lifecycle -- --ignored --nocapture --test-threads=1
cargo +1.97.1 test --release --locked --lib -F zstd/with-rust-allocator \
  measure_map_snapshot_update_allocations -- --ignored --nocapture --test-threads=1
```

For Rust-only allocation counts, omit `-F zstd/with-rust-allocator` from the
allocation command. Both probes compare Bitcode with and without Zstd1.
Each input frame holds 10,000 live keys with repeated or pseudorandom 130-byte
JSON strings. After restoring the frame, the probe replays three accepted
transactions of 32 operations each. They overwrite 32 keys, remove another
32, and insert 32 new keys. The output has 10,000 live keys and 32 tombstones.

Timing starts before state restoration and ends when the output frame is
ready. The restore phase installs the decoded state. The apply phase forks the
restored state, replays the accepted transactions with their server sequences,
and replaces the old root. The create phase encodes the updated state. Input
frames and prepared transactions are already in memory. Server admission,
transport, storage, and cleanup after the new frame is ready are outside the
timed path.

After timing, the probe restores the output frame again and verifies the
entire updated state, including each deletion's server sequence. The
allocation pass records each phase's requested-byte peak above that phase's
entry point. A peak for the whole path uses the retained bytes at each phase
entry plus that phase's peak growth. The initial frame and transactions remain
part of the baseline. These values measure requested allocation bytes,
including Zstd context callbacks when enabled.

## Measure periodic snapshots of a resident Map

This probe starts with the 10,000 live entries already restored in memory.
It replays ten accepted batches of 96 operations per sample. Every batch
overwrites 32 values and swaps 32 live keys between two key groups. The Map
keeps 10,000 live keys and 32 tombstones after each batch. The two cadences
create a frame after every batch or only after batch ten. Each cadence sees
the same transactions and ends at the same state.

```sh
cargo +1.97.1 test --release --locked --lib \
  measure_map_periodic_snapshot_lifecycle -- --ignored --nocapture --test-threads=1
cargo +1.97.1 test --release --locked --lib -F zstd/with-rust-allocator \
  measure_map_periodic_snapshot_allocations -- --ignored --nocapture --test-threads=1
```

Both probes use Bitcode and compare no compression with Zstd1 for repeated
and pseudorandom JSON. The time probe reports summed apply and save times
alongside the full ten-batch interval. Saving includes replacing and dropping
the previous frame after the new frame is ready. Only the newest frame
remains live between saves. The byte total counts every frame created during
the interval. The last frame is validated by restoring it outside timing.

The allocation probe records batches and saves in execution order. Compute
the interval peak by adding the retained-byte delta from preceding steps to
each step's local peak. The resident Map and prepared transactions are part
of the baseline. Omit the Zstd feature argument for Rust-only allocations.
The measured boundary includes in-memory frame generation and replacement.
Disk writes, `fsync`, and network transfer are outside that boundary.

## Measure encoded frame relay

This release-mode probe transfers complete SDK frames through a memory copy,
a buffered temporary-file write/read, and a persistent loopback TCP connection.
It uses a wide Counter and two 10,000-key Maps with repeated or pseudorandom
JSON. Each case uses one or four concurrent workers and checks every received
frame byte for byte. Each case prepares the receiver buffers, TCP connections, and input frame
before its measured waves begin.

```sh
cargo +1.97.1 test --release --locked --lib \
  measure_snapshot_opaque_relay -- --ignored --nocapture --test-threads=1
```

Report per-worker p50, p95, and p99 alongside wall time and process CPU for the
whole worker group. Group timing includes start and completion synchronization.
Payload throughput counts each delivered frame once. Buffer bytes count the
shared input and one destination per worker. The worker allocator counter
records additional Rust requests during transfer. Kernel buffers, page cache,
and file durability are outside that counter. The file path uses buffered I/O
without `fsync`. TCP runs on the same host, and workers wait for a one-byte
acknowledgement after each full read.

## Measure Map codec and frame stages

The SDK probe times Map raw encoding, frame creation, frame decoding, and raw
state reconstruction using the production codec. The fixture set varies
payload entropy, writer cardinality, key prefix length, and entry count.
The raw decode step includes domain validation and tree reconstruction.
The frame steps include compression or decompression when enabled. The
subscription path captures and encodes the accepted state under the server
lock. The probe starts with a prepared state. The subscription benchmark
retains the full server exchange interval.

```sh
cargo +1.97.1 test --release --locked --lib -F zstd/with-rust-allocator \
  measure_map_snapshot_codec_stages -- --ignored --nocapture --test-threads=1
```

These stage timings include allocation accounting, so use the uninstrumented
workflow timings for policy comparisons. To export the exact Bitcode payloads,
set `QORTOO_SNAPSHOT_RAW_OUTPUT` to an existing output directory before running
the probe. Compare LZ4 on those bytes with its native command-line benchmark
and verify decompression byte for byte. LZ4 frame results use the CLI format
and timing boundary. Qortoo snapshots use the QTSN frame and SDK timing boundary.

## Interpret compression comparisons

Use the complete restore–update–save or periodic workload to compare compute
cost, and use the relay probe to compare transport and byte costs. For a path
that encodes once and restores once, divide saved bytes by the additional
compute time to estimate the transfer bandwidth at which the time tradeoff
changes. Use the applicable number of writes, transfers, and restores for a
deployed workload. The loopback results describe this host and buffer layout.

Payload size, compressed frame size, and memory during decode have separate
budgets. In particular, a small compressed frame can expand to a large raw
payload while the new state is being constructed. The SDK checks frame and
raw size, and the local backend also applies the collection's snapshot frame
limit. Use the phase results to size a memory budget independently.
