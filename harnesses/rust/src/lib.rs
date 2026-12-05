use qortoo::{Client, ClientError, LocalConnectivity};
use serde::Deserialize;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Execution {
    pub realtime: bool,
    pub handler_registered: bool,
    pub measurement_threads: u32,
    pub warmup_rounds: u32,
    pub measured_rounds: u32,
    pub smoke_warmup_rounds: u32,
    pub smoke_rounds: u32,
}

pub fn new_client() -> Client {
    let connectivity = LocalConnectivity::new_arc();
    connectivity.set_realtime(false);
    let client = Client::builder("bench-collection", "bench-counter")
        .with_connectivity(connectivity)
        .build()
        .expect("client must build");
    client.open().expect("client must open");
    client
}

// Candidate comparisons also build against SDK revisions whose build() returns a ready client.
// On newer SDKs, the inherent Client::open method takes precedence over this fallback.
#[allow(dead_code, reason = "used only with SDK revisions before Client::open")]
trait LegacyClientOpen {
    fn open(&self) -> Result<(), ClientError> {
        Ok(())
    }
}

impl LegacyClientOpen for Client {}

#[cfg(feature = "json-read")]
pub fn measure_json<T>(
    contract: &str,
    scenario: &str,
    profile: &str,
    budget: u64,
    datatype: &impl qortoo::Datatype,
    expected: T,
) -> serde_json::Value
where
    T: serde::de::DeserializeOwned + PartialEq + std::fmt::Debug,
{
    let mut bytes = Vec::new();
    let start = std::time::Instant::now();
    for _ in 0..budget {
        bytes = std::hint::black_box(
            serde_json::to_vec(&datatype.to_json().expect("read JSON")).expect("encode JSON"),
        );
    }
    let elapsed = start.elapsed().as_nanos();
    assert_eq!(
        serde_json::from_slice::<T>(&bytes).expect("decode JSON"),
        expected
    );
    serde_json::json!({
        "schema_version": 1,
        "contract_id": contract,
        "scenario": scenario,
        "profile": profile,
        "implementation": "rust",
        "operations": budget,
        "elapsed_ns": elapsed,
        "ns_per_op": elapsed as f64 / budget as f64,
        "output_bytes": bytes.len(),
    })
}
