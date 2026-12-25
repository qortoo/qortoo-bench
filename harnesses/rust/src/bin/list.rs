use std::{io, time::Instant};

use qortoo::Datatype;
use qortoo_bench_sdk::new_client;
use serde::Deserialize;
use serde_json::json;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Case {
    operation: String,
    seed: Vec<String>,
    #[serde(default)]
    reads: usize,
    positions: Vec<usize>,
    values: Vec<String>,
}

fn main() {
    let case: Case = serde_json::from_reader(io::stdin().lock()).unwrap();
    let client = new_client();
    let list = client.create_datatype("items").build_list().unwrap();
    list.insert_many(0, case.seed).unwrap();
    list.sync().unwrap();
    if case.operation == "ToJSON" {
        let mut bytes = Vec::new();
        let start = Instant::now();
        for _ in 0..case.reads {
            bytes = std::hint::black_box(serde_json::to_vec(&list.to_json().unwrap()).unwrap());
        }
        let elapsed = start.elapsed().as_nanos();
        let values: Vec<String> = serde_json::from_slice(&bytes).unwrap();
        println!(
            "{}",
            json!({"elapsed_ns": elapsed, "output_bytes": bytes.len(), "final": values})
        );
        return;
    }
    let width = case.values.len();
    let mut single = Vec::with_capacity(case.positions.len());
    let mut batches = Vec::with_capacity(case.positions.len());
    let start = Instant::now();
    for pos in case.positions {
        match case.operation.as_str() {
            "Insert" => list.insert(pos, &case.values[0]).unwrap(),
            "InsertMany" => list.insert_many(pos, &case.values).unwrap(),
            "Get" => single.push(list.get(pos).unwrap()),
            "GetMany" => batches.push(list.get_many(pos, width).unwrap()),
            "Update" => single.push(list.update(pos, &case.values[0]).unwrap()),
            "UpdateMany" => batches.push(list.update_many(pos, &case.values).unwrap()),
            "Delete" => single.push(list.delete(pos).unwrap()),
            "DeleteMany" => batches.push(list.delete_many(pos, width).unwrap()),
            _ => panic!("unknown List operation"),
        }
    }
    let elapsed = start.elapsed().as_nanos();
    let returned: Vec<String> = single
        .iter()
        .chain(batches.iter().flatten())
        .map(|v| v.deserialize().unwrap())
        .collect();
    println!(
        "{}",
        json!({"elapsed_ns": elapsed, "returned": returned, "final": list.to_json().unwrap()})
    );
}
