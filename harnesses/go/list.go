//go:build ignore

// Build with client.go for local List comparisons against unpinned SDKs.
package main

import (
	"encoding/json"
	"os"
	"time"

	qortoo "github.com/qortoo/qortoo-go"
)

type listCase struct {
	Operation string
	Reads     int
	Seed      []any
	Positions []int
	Values    []any
}

func check(err error) {
	if err != nil {
		panic(err)
	}
}

func main() {
	var input listCase
	decoder := json.NewDecoder(os.Stdin)
	decoder.DisallowUnknownFields()
	check(decoder.Decode(&input))
	bc := newClient()
	defer bc.close()
	list, err := bc.client.CreateList("items", nil)
	check(err)
	defer list.Close()
	check(list.InsertMany(0, input.Seed))
	check(list.Sync())
	if input.Operation == "ToJSON" {
		var raw json.RawMessage
		start := time.Now()
		for i := 0; i < input.Reads; i++ {
			raw, err = list.ToJSON()
			check(err)
		}
		elapsed := time.Since(start).Nanoseconds()
		check(json.NewEncoder(os.Stdout).Encode(map[string]any{"elapsed_ns": elapsed, "output_bytes": len(raw), "final": raw}))
		return
	}
	width := len(input.Values)
	single := make([]qortoo.Value, 0, len(input.Positions))
	batches := make([][]qortoo.Value, 0, len(input.Positions))
	start := time.Now()
	for _, pos := range input.Positions {
		var value qortoo.Value
		var batch []qortoo.Value
		switch input.Operation {
		case "Insert":
			err = list.Insert(pos, input.Values[0])
		case "InsertMany":
			err = list.InsertMany(pos, input.Values)
		case "Get":
			value, err = list.Get(pos)
			single = append(single, value)
		case "GetMany":
			batch, err = list.GetMany(pos, width)
			batches = append(batches, batch)
		case "Update":
			value, err = list.Update(pos, input.Values[0])
			single = append(single, value)
		case "UpdateMany":
			batch, err = list.UpdateMany(pos, input.Values)
			batches = append(batches, batch)
		case "Delete":
			value, err = list.Delete(pos)
			single = append(single, value)
		case "DeleteMany":
			batch, err = list.DeleteMany(pos, width)
			batches = append(batches, batch)
		default:
			panic("unknown List operation")
		}
		check(err)
	}
	elapsed := time.Since(start).Nanoseconds()
	for _, batch := range batches {
		single = append(single, batch...)
	}
	final, err := list.ToJSON()
	check(err)
	check(json.NewEncoder(os.Stdout).Encode(map[string]any{"elapsed_ns": elapsed, "returned": single, "final": final}))
}
