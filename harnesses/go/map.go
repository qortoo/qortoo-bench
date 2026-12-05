//go:build qortoo_map

package main

import (
	"encoding/json"
	"fmt"
	"time"

	qortoo "github.com/qortoo/qortoo-go"
)

type mapScenario struct {
	ID             string `json:"id"`
	Operation      string `json:"operation"`
	InitialEntries int    `json:"initial_entries"`
	Budget         int    `json:"budget"`
	SmokeBudget    int    `json:"smoke_budget"`
}

type mapContract struct {
	SchemaVersion         int           `json:"schema_version"`
	ID                    string        `json:"id"`
	Execution             execution     `json:"execution"`
	Original              string        `json:"original"`
	Replacement           string        `json:"replacement"`
	JSONBytes             int           `json:"json_bytes"`
	TransactionOperations int           `json:"transaction_operations"`
	Scenarios             []mapScenario `json:"scenarios"`
}

type mapEntry struct {
	Key        string  `json:"key"`
	Returned   *string `json:"returned"`
	FinalValue *string `json:"final_value"`
}

type mapSample struct {
	SchemaVersion  int        `json:"schema_version"`
	ContractID     string     `json:"contract_id"`
	Implementation string     `json:"implementation"`
	Profile        string     `json:"profile"`
	Scenario       string     `json:"scenario"`
	InitialEntries int        `json:"initial_entries"`
	FinalEntries   int        `json:"final_entries"`
	JSONBytes      int        `json:"json_bytes"`
	Operations     int        `json:"operations"`
	ElapsedNS      int64      `json:"elapsed_ns"`
	NSPerOp        float64    `json:"ns_per_op"`
	Entries        []mapEntry `json:"entries"`
}

func init() {
	executeMapRound = func(path, profile, scenario string) any {
		var contract mapContract
		readContractJSON(path, &contract)
		require(contract.SchemaVersion == 1 && (contract.ID == "map/v1" || contract.ID == "map/v2"), "unsupported Map contract")
		e := contract.Execution
		require(!e.Realtime && !e.HandlerRegistered && e.MeasurementThreads == 1, "unsupported execution conditions")
		for _, value := range []string{contract.Original, contract.Replacement} {
			bytes, err := json.Marshal(value)
			require(err == nil && len(bytes) == contract.JSONBytes, "Map payload byte count mismatch")
		}
		for _, s := range contract.Scenarios {
			if s.ID == scenario {
				return runMapRound(contract, s, profile)
			}
		}
		panic("scenario must exist in contract")
	}
}

func mapKey(index int) string {
	return fmt.Sprintf("key-%06d", index)
}

func seedMap(m *qortoo.Map, entries int, value string) {
	const batch = 4096
	for start := 0; start < entries; start += batch {
		mustMapCall(m.Transaction("seed", func(tx *qortoo.Map) error {
			for i := start; i < min(start+batch, entries); i++ {
				if _, _, err := tx.Put(mapKey(2*i), value); err != nil {
					return err
				}
			}
			return nil
		}))
	}
	mustMapCall(m.Sync())
	require(m.Len() == entries, "invalid initial Map size")
}

func mustMapCall(err error) {
	if err != nil {
		panic(err)
	}
}

type mapCall[T any] struct {
	value T
	found bool
	err   error
}

func timeMapCalls[T any](keys []string, call func(string) (T, bool, error), toString func(T) string) (int64, []*string) {
	results := make([]mapCall[T], 0, len(keys))
	start := time.Now()
	for _, key := range keys {
		value, found, err := call(key)
		results = append(results, mapCall[T]{value, found, err})
	}
	elapsed := time.Since(start).Nanoseconds()
	returned := make([]*string, len(keys))
	for i, result := range results {
		mustMapCall(result.err)
		if result.found {
			value := toString(result.value)
			returned[i] = &value
		}
	}
	return elapsed, returned
}

func runMapRound(contract mapContract, scenario mapScenario, profile string) any {
	operations := scenario.Budget
	if profile == "smoke" {
		operations = scenario.SmokeBudget
	} else {
		require(profile == "full", "profile must be smoke or full")
	}
	require(operations > 0 && operations <= scenario.InitialEntries, "invalid operation budget")
	client := newClient()
	defer client.close()
	m, err := client.client.CreateMap("map", nil)
	mustMapCall(err)
	defer m.Close()
	seedMap(m, scenario.InitialEntries, contract.Original)
	if scenario.Operation == "ToJSON" {
		expected := make(map[string]string, scenario.InitialEntries)
		for index := 0; index < scenario.InitialEntries; index++ {
			expected[mapKey(2*index)] = contract.Original
		}
		return measureJSON(contract.ID, scenario.ID, profile, uint64(operations), m, expected)
	}
	keyCount := operations
	if scenario.Operation == "Transaction" {
		keyCount *= contract.TransactionOperations
	}

	offset := 0
	if scenario.Operation == "Insert" {
		offset = 1
	}
	keys := make([]string, keyCount)
	if scenario.Operation == "Put" {
		require(keyCount%2 == 0, "Put requires insert/overwrite pairs")
		pairs := keyCount / 2
		for i := range pairs {
			existing := 2 * ((i * 37 % pairs) * scenario.InitialEntries / pairs)
			keys[2*i] = mapKey(existing + 1)
			keys[2*i+1] = mapKey(existing)
		}
	} else {
		for i := range keys {
			keys[i] = mapKey(2*((i*37%keyCount)*scenario.InitialEntries/keyCount) + offset)
		}
	}

	valueString := func(value any) string { return value.(string) }
	var elapsed int64
	var returned []*string
	switch scenario.Operation {
	case "Insert", "Overwrite", "Put":
		elapsed, returned = timeMapCalls(keys, func(key string) (any, bool, error) {
			return m.Put(key, contract.Replacement)
		}, valueString)
	case "Get":
		elapsed, returned = timeMapCalls(keys, func(key string) (string, bool, error) {
			var value string
			found, err := m.Get(key, &value)
			return value, found, err
		}, func(value string) string { return value })
	case "Remove":
		elapsed, returned = timeMapCalls(keys, m.Remove, valueString)
	case "Transaction":
		width := contract.TransactionOperations
		start := time.Now()
		for index := 0; index < operations; index++ {
			batch := keys[index*width : (index+1)*width]
			mustMapCall(m.Transaction("bench", func(tx *qortoo.Map) error {
				for _, key := range batch {
					if _, _, err := tx.Put(key, contract.Replacement); err != nil {
						return err
					}
				}
				return nil
			}))
		}
		elapsed = time.Since(start).Nanoseconds()
		returned = make([]*string, keyCount)
	default:
		panic("unknown Map operation")
	}

	entries := make([]mapEntry, len(keys))
	for i, key := range keys {
		entries[i] = mapEntry{Key: key, Returned: returned[i]}
		var value string
		found, err := m.Get(key, &value)
		mustMapCall(err)
		if found {
			entries[i].FinalValue = &value
		}
	}
	finalEntries := m.Len()
	mustMapCall(m.Unsubscribe())
	mustMapCall(m.Sync())
	return mapSample{
		SchemaVersion: 1, ContractID: contract.ID, Implementation: "go",
		Profile: profile, Scenario: scenario.ID, InitialEntries: scenario.InitialEntries,
		FinalEntries: finalEntries, JSONBytes: contract.JSONBytes, Operations: operations,
		ElapsedNS: elapsed, NSPerOp: float64(elapsed) / float64(operations), Entries: entries,
	}
}
