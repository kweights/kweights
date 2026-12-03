package main

import (
	"flag"
	"testing"
)

func TestFlagsFromEnv(t *testing.T) {
	fs := flag.NewFlagSet("t", flag.ContinueOnError)
	size := fs.String("staging-size", "100Gi", "")
	image := fs.String("importer-image", "", "")
	ca := fs.Bool("openshift-ca", false, "")
	env := map[string]string{"KWEIGHTS_STAGING_SIZE": "200Gi", "KWEIGHTS_OPENSHIFT_CA": "true"}
	lookup := func(k string) (string, bool) { v, ok := env[k]; return v, ok }
	if err := flagsFromEnv(fs, lookup); err != nil {
		t.Fatal(err)
	}
	if err := fs.Parse([]string{"--importer-image=img:1"}); err != nil {
		t.Fatal(err)
	}
	if *size != "200Gi" || !*ca || *image != "img:1" {
		t.Fatalf("got size=%s ca=%v image=%s", *size, *ca, *image)
	}
	env["KWEIGHTS_OPENSHIFT_CA"] = "maybe"
	if err := flagsFromEnv(fs, lookup); err == nil {
		t.Fatal("want an error for an invalid boolean")
	}
}
