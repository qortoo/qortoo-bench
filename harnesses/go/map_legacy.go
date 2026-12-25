//go:build qortoo_map && !qortoo_list

package main

import qortoo "github.com/qortoo/qortoo-go"

type mapValue = any

func valueString(v mapValue) string                                { return v.(string) }
func readMap(m *qortoo.Map, key string, dst *string) (bool, error) { return m.Get(key, dst) }
