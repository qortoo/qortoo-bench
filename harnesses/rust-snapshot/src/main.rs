//! Exploratory snapshot subscription benchmark for the public Rust SDK.
use std::{
    sync::{
        Arc, Barrier,
        atomic::{AtomicU64, Ordering::Relaxed},
    },
    thread,
    time::Instant,
};

use qortoo::{
    Client, Datatype, DatatypeError, DatatypeState, LocalConnectivity, Map, SnapshotCodecKind,
    SnapshotCompression, SnapshotErrorReason, SnapshotLimits, SnapshotWriteOptions,
};
use tracing::{Id, Subscriber};
use tracing_subscriber::{
    Layer, Registry, filter::filter_fn, layer::Context, prelude::*, registry::LookupSpan,
};

const COLLECTION: &str = "snapshot-bench";
const KEY: &str = "subject";
const ENTRIES: usize = 10_000;
const ROUNDS: usize = 10;
const PAYLOAD_SEED: u64 = 0x3de1_9c0d_f2e4_01bf;
const ALPHABET: &[u8] = b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789";
const EXCHANGE: &str = "LocalConnectivity::push_pull";
const APPLY: &str = "applyPull";

#[derive(Default)]
struct Timings {
    exchange_ns: AtomicU64,
    apply_ns: AtomicU64,
    exchanges: AtomicU64,
    applications: AtomicU64,
}

struct RecordTimings(Arc<Timings>);

impl<S: Subscriber + for<'a> LookupSpan<'a>> Layer<S> for RecordTimings {
    fn on_enter(&self, id: &Id, ctx: Context<'_, S>) {
        ctx.span(id)
            .unwrap()
            .extensions_mut()
            .insert(Instant::now());
    }

    fn on_exit(&self, id: &Id, ctx: Context<'_, S>) {
        let span = ctx.span(id).unwrap();
        let start = span.extensions_mut().remove::<Instant>().unwrap();
        let (total, count) = match span.name() {
            EXCHANGE => (&self.0.exchange_ns, &self.0.exchanges),
            APPLY => (&self.0.apply_ns, &self.0.applications),
            _ => unreachable!("only subscription spans are enabled"),
        };
        total.fetch_add(start.elapsed().as_nanos() as u64, Relaxed);
        count.fetch_add(1, Relaxed);
    }
}

fn client(backend: &Arc<LocalConnectivity>, alias: &str, limits: SnapshotLimits) -> Client {
    Client::builder(COLLECTION, alias)
        .with_connectivity(backend.clone())
        .with_snapshot_decode_limits(limits)
        .build_and_open()
        .unwrap()
}

fn payload(len: usize, pattern: &str, state: &mut u64) -> String {
    match pattern {
        "repeated" => "a".repeat(len),
        "random" => (0..len)
            .map(|_| {
                *state ^= *state << 13;
                *state ^= *state >> 7;
                *state ^= *state << 17;
                ALPHABET[(*state % ALPHABET.len() as u64) as usize] as char
            })
            .collect(),
        _ => panic!("expected repeated or random"),
    }
}

fn unsubscribe(replica: &impl Datatype) {
    replica.unsubscribe().unwrap();
    replica.sync().unwrap();
}

fn frame_bytes<D: Datatype>(
    backend: &Arc<LocalConnectivity>,
    subscribe: &impl Fn(&Client) -> D,
    logical_bytes: u64,
) -> usize {
    // A decoder with a frame limit that equals the frame length accepts the snapshot.
    let mut rejected = 0;
    let mut accepted = SnapshotLimits::default().max_frame_bytes;
    while accepted - rejected > 1 {
        let limit = rejected + (accepted - rejected) / 2;
        let client = client(
            backend,
            "size-probe",
            SnapshotLimits {
                max_frame_bytes: limit,
                ..Default::default()
            },
        );
        let replica = subscribe(&client);
        match replica.sync() {
            Ok(()) => {
                accepted = limit;
                assert_eq!(replica.get_state_bytes(), logical_bytes);
                unsubscribe(&replica);
            }
            Err(DatatypeError::SnapshotDecode(SnapshotErrorReason::LimitExceeded)) => {
                rejected = limit;
            }
            Err(error) => panic!("snapshot frame probe at {limit} bytes failed: {error}"),
        }
    }
    accepted
}

struct Run<'a> {
    backend: Arc<LocalConnectivity>,
    codec: &'a str,
    compression: &'a str,
    readers: usize,
    include_warmup: bool,
}

fn main() {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let args: Vec<_> = args.iter().map(String::as_str).collect();
    let (include_warmup, args) = match args.as_slice() {
        ["--include-warmup", rest @ ..] => (true, rest),
        rest => (false, rest),
    };
    let [codec, compression, readers, workload @ ..] = args else {
        panic!(
            "usage: qortoo-bench-snapshot <bitcode|postcard> <none|zstd1> <readers> <workload> [fixture arguments]"
        );
    };
    let options = SnapshotWriteOptions {
        codec: match *codec {
            "bitcode" => SnapshotCodecKind::Bitcode,
            "postcard" => SnapshotCodecKind::Postcard,
            _ => panic!("expected bitcode or postcard"),
        },
        compression: match *compression {
            "none" => SnapshotCompression::None,
            "zstd1" => SnapshotCompression::Zstd1,
            _ => panic!("expected none or zstd1"),
        },
    };
    let readers: usize = readers.parse().expect("expected a positive reader count");
    assert!(readers > 0);
    let backend = LocalConnectivity::new_arc_with_snapshot_options(options);
    backend.set_realtime(false);
    let writer = client(&backend, "writer", SnapshotLimits::default());
    let run = Run {
        backend,
        codec,
        compression,
        readers,
        include_warmup,
    };
    match workload {
        ["counter", fixture @ ("empty" | "small" | "wide")] => {
            let source = writer.create_datatype(KEY).build_counter().unwrap();
            let expected = match *fixture {
                "empty" => 0,
                "small" => 1,
                _ => i64::MAX,
            };
            if *fixture != "empty" {
                source.increase_by(expected).unwrap();
            }
            source.sync().unwrap();
            measure(
                &run,
                &source,
                fixture,
                |client| client.subscribe_datatype(KEY).build_counter().unwrap(),
                |replica| assert_eq!(replica.get_value(), expected),
            );
        }
        [
            "variable",
            size @ ("64b" | "1mib"),
            pattern @ ("repeated" | "random"),
        ] => {
            let source = writer.create_datatype(KEY).build_variable().unwrap();
            let bytes = if *size == "64b" { 64 } else { 1_048_576 };
            let mut seed = PAYLOAD_SEED;
            let text = payload(bytes - 2, pattern, &mut seed);
            let json = format!("\"{text}\"");
            #[cfg(feature = "list")]
            source.set(qortoo::QJson(json.as_bytes())).unwrap();
            #[cfg(not(feature = "list"))]
            source.set_raw(json.as_bytes()).unwrap();
            source.sync().unwrap();
            assert_eq!(source.get_state_bytes(), bytes as u64);
            measure(
                &run,
                &source,
                &format!("{size}-{pattern}"),
                |client| client.subscribe_datatype(KEY).build_variable().unwrap(),
                |replica| {
                    #[cfg(feature = "list")]
                    assert_eq!(replica.get().as_bytes(), json.as_bytes());
                    #[cfg(not(feature = "list"))]
                    assert_eq!(&*replica.get_raw(), json.as_bytes());
                },
            );
        }
        [
            "map",
            pattern @ ("repeated" | "random"),
            tombstones @ ("retained" | "reclaimed"),
        ] => {
            let pattern = if *pattern == "repeated" {
                "repeated"
            } else {
                "random"
            };
            measure_map(&run, &writer, pattern, tombstones);
        }
        _ => panic!(
            "expected counter <empty|small|wide>, variable <64b|1mib> <repeated|random>, or map <repeated|random> <retained|reclaimed>"
        ),
    }
}

fn measure_map(run: &Run<'_>, writer: &Client, pattern: &'static str, tombstones: &str) {
    let map = writer.create_datatype(KEY).build_map().unwrap();
    // Fixed seed and printable ASCII keep the payload and JSON byte length reproducible.
    let mut state = PAYLOAD_SEED;
    map.transaction("seed", move |map| {
        for index in 0..ENTRIES {
            let value = payload(128, pattern, &mut state);
            map.put(&format!("live-{index:05}"), &value)?;
            map.put(&format!("removed-{index:05}"), &value)?;
        }
        Ok(())
    })
    .unwrap();
    map.sync().unwrap();

    let peer_client = client(&run.backend, "peer", SnapshotLimits::default());
    let peer = peer_client
        .subscribe_datatype(KEY)
        .with_readonly()
        .build_map()
        .unwrap();
    peer.sync().unwrap();
    map.transaction("delete", |map| {
        for index in 0..ENTRIES {
            #[cfg(feature = "list")]
            map.remove(&format!("removed-{index:05}"))?;
            #[cfg(not(feature = "list"))]
            map.remove_raw(&format!("removed-{index:05}"))?;
        }
        Ok(())
    })
    .unwrap();
    map.sync().unwrap();
    map.sync().unwrap();
    // Each live entry stores a ten-byte key and a 130-byte JSON string.
    let live_bytes = ENTRIES as u64 * (42 + 10 + 130);
    let removed_bytes = ENTRIES as u64 * (42 + 13);
    assert_eq!(map.get_state_bytes(), live_bytes + removed_bytes);
    if tombstones == "reclaimed" {
        peer.sync().unwrap();
        peer.sync().unwrap();
        map.sync().unwrap();
        assert_eq!(map.get_state_bytes(), live_bytes);
    }
    let expected = map.to_json().unwrap();
    assert_eq!(map.len(), ENTRIES);
    measure(
        run,
        &map,
        &format!("{pattern}-{tombstones}"),
        |client| client.subscribe_datatype(KEY).build_map().unwrap(),
        |replica: &Map| {
            assert_eq!(replica.len(), ENTRIES);
            assert_eq!(replica.to_json().unwrap(), expected);
        },
    );
}

fn measure<D: Datatype + Sync>(
    run: &Run<'_>,
    source: &D,
    fixture: &str,
    subscribe: impl Fn(&Client) -> D,
    assert_value: impl Fn(&D),
) {
    let Run {
        backend,
        codec,
        compression,
        readers,
        include_warmup,
    } = run;
    let readers = *readers;
    let logical_bytes = source.get_state_bytes();
    let timings = Arc::new(Timings::default());
    let spans = RecordTimings(timings.clone()).with_filter(filter_fn(|meta| {
        meta.is_span() && matches!(meta.name(), EXCHANGE | APPLY)
    }));
    tracing::subscriber::set_global_default(Registry::default().with(spans)).unwrap();

    let mut samples = Vec::with_capacity(ROUNDS * readers);
    for round in 0..=ROUNDS {
        let clients: Vec<_> = (0..readers)
            .map(|_| client(backend, "sample", SnapshotLimits::default()))
            .collect();
        let replicas: Vec<_> = clients.iter().map(&subscribe).collect();
        for counter in [
            &timings.exchange_ns,
            &timings.apply_ns,
            &timings.exchanges,
            &timings.applications,
        ] {
            counter.store(0, Relaxed);
        }

        let ready = Barrier::new(readers);
        let epoch = Instant::now();
        let intervals = thread::scope(|scope| {
            let tasks: Vec<_> = replicas
                .iter()
                .map(|replica| {
                    let ready = &ready;
                    scope.spawn(move || {
                        ready.wait();
                        let start = epoch.elapsed().as_nanos();
                        replica.sync().unwrap();
                        (start, epoch.elapsed().as_nanos())
                    })
                })
                .collect();
            tasks
                .into_iter()
                .map(|task| task.join().unwrap())
                .collect::<Vec<_>>()
        });
        assert_eq!(timings.exchanges.load(Relaxed), readers as u64);
        assert_eq!(timings.applications.load(Relaxed), readers as u64);
        if *include_warmup || round != 0 {
            let start = intervals.iter().map(|(start, _)| *start).min().unwrap();
            let end = intervals.iter().map(|(_, end)| *end).max().unwrap();
            for (reader, (begin, finish)) in intervals.into_iter().enumerate() {
                samples.push((
                    round,
                    reader,
                    finish - begin,
                    end - start,
                    timings.exchange_ns.load(Relaxed),
                    timings.apply_ns.load(Relaxed),
                ));
            }
        }
        for replica in replicas {
            assert_eq!(replica.get_state(), DatatypeState::Subscribed);
            assert_eq!(replica.get_state_bytes(), logical_bytes);
            assert_eq!(replica.get_server_version(), source.get_server_version());
            assert_value(&replica);
            unsubscribe(&replica);
        }
    }

    // Failed decode probes can leave a server subscription, so run them after timing.
    let frame = frame_bytes(backend, &subscribe, logical_bytes);
    let datatype = source.get_type();
    println!(
        "round\treader\treaders\tdatatype\tfixture\tcodec\tcompression\tlogical_state_bytes\tframe_bytes\tsubscribe_ns\twave_ns\tserver_exchange_ns_sum\tclient_apply_ns_sum"
    );
    for (round, reader, latency, wave, exchange, apply) in samples {
        println!(
            "{round}\t{}\t{readers}\t{datatype}\t{fixture}\t{codec}\t{compression}\t{logical_bytes}\t{frame}\t{latency}\t{wave}\t{exchange}\t{apply}",
            reader + 1
        );
    }
}
