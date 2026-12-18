// Configuration safety regressions by ir_spoof. https://t.me/ir_spoof
package config

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

const testConfig = `[listener]
bind_addr = "127.0.0.1:4000"
[transport]
type = "tcp"
[security]
token = "a-long-example-peer-secret-for-tests-only"
[tuning]
auto_tuning = false
`

func readTest(t *testing.T, s string) (Config, error) {
	t.Helper()
	p := filepath.Join(t.TempDir(), "test.toml")
	if e := os.WriteFile(p, []byte(s), 0600); e != nil {
		t.Fatal(e)
	}
	return Load(p)
}
func TestConfigurationRejectsUnsafeAndUnknownInputs(t *testing.T) {
	if _, err := readTest(t, testConfig); err != nil {
		t.Fatal(err)
	}
	for name, value := range map[string]string{
		"unknown":          testConfig + "made_up_option = true\n",
		"negative_timeout": testConfig + "read_timeout = -1\n",
		"overflow_port":    strings.Replace(testConfig, "4000", "18446744073709551617", 1),
		"autotuning":       strings.Replace(testConfig, "auto_tuning = false", "auto_tuning = true", 1),
		"cipher":           testConfig + "\n[tls]\nnot_a_cert = true\n",
		"source_hostname":  "[dialer]\nremote_addr=\"localhost:4000\"\nlocal_addr=\"example.invalid\"\n[security]\ntoken=\"a-long-example-peer-secret-for-tests-only\"\n",
	} {
		t.Run(name, func(t *testing.T) {
			if _, err := readTest(t, value); err == nil {
				t.Fatal("unsafe configuration was accepted")
			}
		})
	}
}
func TestConfigurationDoesNotLookUpConfiguredHostnames(t *testing.T) {
	c, err := readTest(t, "[dialer]\nremote_addr=\"unresolved-peer.invalid:4000\"\n[security]\ntoken=\"a-long-example-peer-secret-for-tests-only\"\n")
	if err != nil {
		t.Fatal(err)
	}
	if c.Server() {
		t.Fatal("dialer incorrectly classified")
	}
}
func TestTLSListenerRequiresUsableLocalFiles(t *testing.T) {
	_, err := readTest(t, strings.Replace(testConfig, "type = \"tcp\"", "type = \"wss\"", 1))
	if err == nil {
		t.Fatal("missing TLS identity accepted")
	}
}
func TestStrictBoundedJSON(t *testing.T) {
	for _, s := range []string{`{"listener":{"bind_addr":"127.0.0.1:4000"},"security":{"token":"a-long-example-peer-secret-for-tests-only"},"unknown":true}`, strings.Repeat("x", 1024*1024+1)} {
		if _, err := readTest(t, s); err == nil {
			t.Fatal("invalid document accepted")
		}
	}
}

func TestMuxProfilesDefaultToLowLatencyWithoutOverridingExplicitNoDelay(t *testing.T) {
	c, err := readTest(t, `[listener]
bind_addr = "127.0.0.1:4000"
[transport]
type = "xwsmux"
[security]
token = "a-long-example-peer-secret-for-tests-only"
`)
	if err != nil {
		t.Fatal(err)
	}
	if c.Transport.NoDelay == nil || !*c.Transport.NoDelay {
		t.Fatal("mux profile should default TCP_NODELAY on")
	}
	if c.Transport.KeepalivePeriod != 20 || c.Transport.HeartbeatInterval != 5 || c.Transport.HeartbeatTimeout != 15 || c.Dialer.RetryInterval != 2 {
		t.Fatalf("unexpected mux timing defaults: keepalive=%d heartbeat=%d/%d retry=%d", c.Transport.KeepalivePeriod, c.Transport.HeartbeatInterval, c.Transport.HeartbeatTimeout, c.Dialer.RetryInterval)
	}
	if c.Mux.StreamBuffer != 1048576 {
		t.Fatalf("unexpected XWSMUX stream buffer default: %d", c.Mux.StreamBuffer)
	}

	explicit, err := readTest(t, `[listener]
bind_addr = "127.0.0.1:4000"
[transport]
type = "xtcpmux"
nodelay = false
[security]
token = "a-long-example-peer-secret-for-tests-only"
`)
	if err != nil {
		t.Fatal(err)
	}
	if explicit.Transport.NoDelay == nil || *explicit.Transport.NoDelay {
		t.Fatal("explicit nodelay=false was not preserved")
	}
}

func TestAdaptiveMuxPoolDefaultsAndOptOut(t *testing.T) {
	for _, transport := range []string{"xwsmux", "xtcpmux"} {
		c, err := readTest(t, `[listener]
bind_addr = "127.0.0.1:4000"
[transport]
type = "`+transport+`"
[security]
token = "a-long-example-peer-secret-for-tests-only"
`)
		if err != nil {
			t.Fatal(err)
		}
		if c.Transport.AdaptivePool == nil || !*c.Transport.AdaptivePool {
			t.Fatalf("%s should enable adaptive pool by default", transport)
		}
		if c.Mux.StreamOpenTimeout != 5 {
			t.Fatalf("unexpected stream open timeout: %d", c.Mux.StreamOpenTimeout)
		}
	}
	c, err := readTest(t, `[listener]
bind_addr = "127.0.0.1:4000"
[transport]
type = "xwsmux"
adaptive_pool = false
[security]
token = "a-long-example-peer-secret-for-tests-only"
`)
	if err != nil {
		t.Fatal(err)
	}
	if c.Transport.AdaptivePool == nil || *c.Transport.AdaptivePool {
		t.Fatal("explicit adaptive_pool=false was not preserved")
	}
}

func TestStreamOpenTimeoutIsBounded(t *testing.T) {
	_, err := readTest(t, `[listener]
bind_addr = "127.0.0.1:4000"
[transport]
type = "xwsmux"
[mux]
stream_open_timeout = 61
[security]
token = "a-long-example-peer-secret-for-tests-only"
`)
	if err == nil {
		t.Fatal("out-of-range stream_open_timeout was accepted")
	}
}
