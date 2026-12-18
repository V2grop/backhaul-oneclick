package core

import (
	"testing"

	"backhaul.local/ir_spoof/internal/config"
)

func TestLeastActiveSchedulerRotatesTies(t *testing.T) {
	e := &Engine{cfg: configForSchedulerTest()}
	e.pool = []*peer{{}, {}, {}}
	seen := map[*peer]bool{}
	for i := 0; i < 6; i++ {
		e.mu.Lock()
		p := e.selectPeerLocked()
		e.mu.Unlock()
		if p == nil {
			t.Fatal("expected a selectable peer")
		}
		seen[p] = true
	}
	if len(seen) != 3 {
		t.Fatalf("tie rotation did not distribute candidates: %d peers", len(seen))
	}
}

func TestLeastActiveSchedulerPrefersLessLoadedPeer(t *testing.T) {
	e := &Engine{cfg: configForSchedulerTest()}
	a, b := &peer{}, &peer{}
	a.active.Store(7)
	b.active.Store(2)
	e.pool = []*peer{a, b}
	e.mu.Lock()
	got := e.selectPeerLocked()
	e.mu.Unlock()
	if got != b {
		t.Fatal("scheduler did not choose the least-active peer")
	}
}

func configForSchedulerTest() config.Config {
	return config.Config{Mux: config.Mux{Concurrency: 64}}
}
