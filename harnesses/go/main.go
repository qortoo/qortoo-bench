package main

import (
	"encoding/json"
	"os"
	"strings"
)

// Set by the Map adapter when the selected SDKs support Map.
var executeMapRound func(path, profile, scenario string) any

func main() {
	require(len(os.Args) == 4, "usage: sdk <contract.json> <smoke|full> <scenario>")
	data, err := os.ReadFile(os.Args[1])
	if err != nil {
		panic(err)
	}
	var identity struct {
		ID string `json:"id"`
	}
	if err := json.Unmarshal(data, &identity); err != nil {
		panic(err)
	}
	if strings.HasPrefix(identity.ID, "map/") {
		require(executeMapRound != nil, "Map adapter requires Map-capable SDKs")
		if err := json.NewEncoder(os.Stdout).Encode(executeMapRound(os.Args[1], os.Args[2], os.Args[3])); err != nil {
			panic(err)
		}
		return
	}
	if strings.HasPrefix(identity.ID, "variable/") {
		c := loadVariableContract(os.Args[1])
		for _, s := range c.Scenarios {
			if s.ID == os.Args[3] {
				var result any
				if s.Operation == "ToJSON" {
					result = variableJSONRound(c, s, os.Args[2])
				} else {
					result = runVariableRound(c, s, os.Args[2])
				}
				if err := json.NewEncoder(os.Stdout).Encode(result); err != nil {
					panic(err)
				}
				return
			}
		}
		panic("scenario must exist in contract")
	}
	c := loadCounterContract(os.Args[1])
	for _, s := range c.Scenarios {
		if s.ID == os.Args[3] {
			var result any
			if strings.HasPrefix(s.ID, "ToJSON-") {
				result = counterJSONRound(c, s, os.Args[2])
			} else {
				result = runCounterRound(c, s, os.Args[2])
			}
			if err := json.NewEncoder(os.Stdout).Encode(result); err != nil {
				panic(err)
			}
			return
		}
	}
	panic("scenario must exist in contract")
}
