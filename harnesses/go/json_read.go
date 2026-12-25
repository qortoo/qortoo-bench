package main

import (
	"encoding/json"
	"reflect"
	"time"
)

type jsonReadSample struct {
	SchemaVersion  int     `json:"schema_version"`
	ContractID     string  `json:"contract_id"`
	Implementation string  `json:"implementation"`
	Profile        string  `json:"profile"`
	Scenario       string  `json:"scenario"`
	Operations     uint64  `json:"operations"`
	ElapsedNS      int64   `json:"elapsed_ns"`
	NSPerOp        float64 `json:"ns_per_op"`
	OutputBytes    int     `json:"output_bytes"`
}

func measureJSON[T any](contract, scenario, profile string, budget uint64, datatype any, expected T) jsonReadSample {
	// Old SDKs can still build the harness and execute their original workloads.
	reader, ok := datatype.(interface {
		ToJSON() (json.RawMessage, error)
	})
	require(ok, "ToJSON requires a compatible SDK")
	var raw json.RawMessage
	start := time.Now()
	for i := uint64(0); i < budget; i++ {
		var err error
		raw, err = reader.ToJSON()
		if err != nil {
			panic(err)
		}
	}
	elapsed := time.Since(start).Nanoseconds()
	var value T
	if err := json.Unmarshal(raw, &value); err != nil {
		panic(err)
	}
	require(reflect.DeepEqual(value, expected), "unexpected JSON read value")
	return jsonReadSample{
		SchemaVersion: 1, ContractID: contract, Implementation: "go",
		Profile: profile, Scenario: scenario, Operations: budget, ElapsedNS: elapsed,
		NSPerOp: float64(elapsed) / float64(budget), OutputBytes: len(raw),
	}
}

func jsonBudget(profile string, full, smoke uint64) uint64 {
	if profile == "smoke" {
		return smoke
	}
	require(profile == "full", "profile must be smoke or full")
	return full
}

func counterJSONRound(c counterContract, s counterScenario, profile string) jsonReadSample {
	bc := newClient()
	defer bc.close()
	counter := newCounter(bc.client, "json-counter")
	defer counter.Close()
	var value int64 = 12345
	if s.ID == "ToJSON-MinInt64" {
		value = -1 << 63
	}
	got, err := counter.IncreaseBy(value)
	require(err == nil && got == value, "invalid Counter seed")
	return measureJSON(c.ID, s.ID, profile, jsonBudget(profile, s.Budget, s.SmokeBudget), counter, value)
}

func variableJSONRound(c variableContract, s variableScenario, profile string) jsonReadSample {
	bc := newClient()
	defer bc.close()
	v, err := bc.client.CreateVariable("json-variable", nil)
	if err != nil {
		panic(err)
	}
	defer v.Close()
	for _, p := range c.Payloads {
		if p.ID == s.Payload {
			value := makePayload(0, p.JSONBytes)
			prior, err := v.Set(value)
			require(err == nil && isNull(prior), "invalid Variable seed")
			return measureJSON(c.ID, s.ID, profile, jsonBudget(profile, s.Budget, s.SmokeBudget), v, value)
		}
	}
	panic("payload must exist")
}
