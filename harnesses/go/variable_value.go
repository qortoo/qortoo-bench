//go:build qortoo_list

package main

import qortoo "github.com/qortoo/qortoo-go"

func isNull(v qortoo.Value) bool { return v.String() == "null" }
func readVariable(v *qortoo.Variable, dst *variablePayload) error {
	value, err := v.Get()
	if err != nil {
		return err
	}
	return value.Decode(dst)
}
