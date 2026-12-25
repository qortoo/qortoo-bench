//go:build !qortoo_list

package main

import qortoo "github.com/qortoo/qortoo-go"

func isNull(v any) bool                                           { return v == nil }
func readVariable(v *qortoo.Variable, dst *variablePayload) error { return v.Get(dst) }
