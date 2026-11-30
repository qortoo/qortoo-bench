use std::time::Instant;

use qortoo::{Datatype, DatatypeError, Map};
use qortoo_bench_sdk::{Execution, new_client};
use serde::{Deserialize, Serialize};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Contract {
    schema_version: u32,
    id: String,
    execution: Execution,
    original: String,
    replacement: String,
    json_bytes: usize,
    scenarios: Vec<Scenario>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Scenario {
    id: String,
    operation: Operation,
    initial_entries: usize,
    budget: usize,
    smoke_budget: usize,
}

#[derive(Clone, Copy, Deserialize)]
enum Operation {
    Insert,
    Overwrite,
    Get,
    Remove,
}

#[derive(Serialize)]
struct Entry {
    key: String,
    returned: Option<String>,
    final_value: Option<String>,
}

#[derive(Serialize)]
struct Sample<'a> {
    schema_version: u32,
    contract_id: &'a str,
    implementation: &'static str,
    profile: &'a str,
    scenario: &'a str,
    initial_entries: usize,
    final_entries: usize,
    json_bytes: usize,
    operations: usize,
    elapsed_ns: u128,
    ns_per_op: f64,
    entries: Vec<Entry>,
}

fn key(index: usize) -> String {
    format!("key-{index:06}")
}

fn seed(map: &Map, entries: usize, value: &str) {
    const SEED_BATCH: usize = 4096;
    for start in (0..entries).step_by(SEED_BATCH) {
        let end = entries.min(start + SEED_BATCH);
        let value = value.to_owned();
        map.transaction("seed", move |map| {
            for index in start..end {
                map.put(&key(2 * index), &value)?;
            }
            Ok(())
        })
        .unwrap();
    }
    map.sync().unwrap();
    assert_eq!(map.len(), entries);
}

fn time_calls<T>(
    keys: &[String],
    mut call: impl FnMut(&str) -> Result<Option<T>, DatatypeError>,
    into_string: impl Fn(T) -> String,
) -> (u128, Vec<Option<String>>) {
    let mut results = Vec::with_capacity(keys.len());
    let start = Instant::now();
    for key in keys {
        results.push(call(key));
    }
    let elapsed = start.elapsed().as_nanos();
    let returned = results
        .into_iter()
        .map(|result| {
            result
                .expect("timed Map call must succeed")
                .map(&into_string)
        })
        .collect();
    (elapsed, returned)
}

fn run_case<'a>(contract: &'a Contract, scenario: &'a Scenario, profile: &'a str) -> Sample<'a> {
    let operations = match profile {
        "smoke" => scenario.smoke_budget,
        "full" => scenario.budget,
        _ => panic!("profile must be smoke or full"),
    };
    assert!(operations > 0 && operations <= scenario.initial_entries);
    let client = new_client();
    let map = client.create_datatype("map").build_map().unwrap();
    seed(&map, scenario.initial_entries, &contract.original);
    let offset = usize::from(matches!(scenario.operation, Operation::Insert));
    let keys: Vec<_> = (0..operations)
        .map(|i| key(2 * ((i * 37 % operations) * scenario.initial_entries / operations) + offset))
        .collect();

    let value_string = |value: serde_json::Value| value.as_str().expect("JSON string").to_owned();
    let (elapsed_ns, returned) = match scenario.operation {
        Operation::Insert | Operation::Overwrite => time_calls(
            &keys,
            |key| map.put(key, &contract.replacement),
            value_string,
        ),
        Operation::Get => time_calls(&keys, |key| map.get::<String>(key), std::convert::identity),
        Operation::Remove => time_calls(&keys, |key| map.remove(key), value_string),
    };
    let entries = keys
        .into_iter()
        .zip(returned)
        .map(|(key, returned)| Entry {
            final_value: map.get::<String>(&key).unwrap(),
            key,
            returned,
        })
        .collect();
    let final_entries = map.len();
    map.unsubscribe().unwrap();
    map.sync().unwrap();
    Sample {
        schema_version: 1,
        contract_id: &contract.id,
        implementation: "rust",
        profile,
        scenario: &scenario.id,
        initial_entries: scenario.initial_entries,
        final_entries,
        json_bytes: contract.json_bytes,
        operations,
        elapsed_ns,
        ns_per_op: elapsed_ns as f64 / operations as f64,
        entries,
    }
}

fn main() {
    let args: Vec<_> = std::env::args().collect();
    assert_eq!(
        args.len(),
        4,
        "usage: map <contract.json> <smoke|full> <case>"
    );
    let contract: Contract = serde_json::from_slice(&std::fs::read(&args[1]).unwrap()).unwrap();
    assert_eq!(contract.schema_version, 1);
    assert_eq!(contract.id, "map/v1");
    assert!(!contract.execution.realtime && !contract.execution.handler_registered);
    assert_eq!(contract.execution.measurement_threads, 1);
    for value in [&contract.original, &contract.replacement] {
        assert_eq!(
            serde_json::to_vec(value).unwrap().len(),
            contract.json_bytes
        );
    }
    let scenario = contract
        .scenarios
        .iter()
        .find(|s| s.id == args[3])
        .expect("case must exist");
    println!(
        "{}",
        serde_json::to_string(&run_case(&contract, scenario, &args[2])).unwrap()
    );
}
