//go:build qortoo_map && qortoo_list

package main

import qortoo "github.com/qortoo/qortoo-go"

type mapValue = qortoo.Value

func valueString(v mapValue) string {
	var s string
	mustMapCall(v.Decode(&s))
	return s
}

func readMap(m *qortoo.Map, key string, dst *string) (bool, error) {
	v, found, err := m.Get(key)
	if err != nil || !found {
		return found, err
	}
	return true, v.Decode(dst)
}
