package hybrid

import (
	"context"
	"testing"
	"time"
)

func TestAuthenticatedQUICDatagramAndFlowControl(t *testing.T) {
	const token = "0123456789abcdef0123456789abcdef"
	ctx, cancel := context.WithTimeout(context.Background(), 8*time.Second)
	defer cancel()

	listener, err := Listen("127.0.0.1:0", token, 5*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	defer listener.Close()

	type accepted struct {
		session *Session
		err error
	}
	serverResult := make(chan accepted, 1)
	go func() {
		s, err := listener.Accept(ctx)
		serverResult <- accepted{session: s, err: err}
	}()

	client, err := Dial(ctx, listener.Addr().String(), token, 5*time.Second)
	if err != nil {
		t.Fatalf("client QUIC dial/authentication failed: %v", err)
	}
	defer client.Close()

	var server *Session
	select {
	case result := <-serverResult:
		if result.err != nil {
			t.Fatalf("server QUIC authentication failed: %v", result.err)
		}
		server = result.session
	case <-ctx.Done():
		t.Fatal("server did not accept authenticated QUIC peer")
	}
	defer server.Close()

	if err := client.Send(7, []byte("udp-payload")); err != nil {
		t.Fatal(err)
	}
	id, payload, err := server.Receive(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if id != 7 || string(payload) != "udp-payload" {
		t.Fatalf("unexpected datagram: id=%d payload=%q", id, payload)
	}

	if err := server.OpenFlow(ctx, 19, "127.0.0.1:5353"); err != nil {
		t.Fatal(err)
	}
	flow, err := client.AcceptFlow(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if flow.ID != 19 || flow.Target != "127.0.0.1:5353" {
		t.Fatalf("unexpected flow control: %+v", flow)
	}
	large := make([]byte, 4096)
	for i := range large {
		large[i] = byte(i % 251)
	}
	if err := client.Send(19, large); err != nil {
		t.Fatal(err)
	}
	message, err := server.AcceptMessage(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if message.FlowID != 19 || len(message.Payload) != len(large) || string(message.Payload) != string(large) {
		t.Fatalf("large datagram was not preserved: flow=%d bytes=%d", message.FlowID, len(message.Payload))
	}
}

func TestHybridRejectsWrongToken(t *testing.T) {
	const token = "0123456789abcdef0123456789abcdef"
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	listener, err := Listen("127.0.0.1:0", token, 5*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	defer listener.Close()
	serverResult := make(chan error, 1)
	go func() {
		_, err := listener.Accept(ctx)
		serverResult <- err
	}()
	_, err = Dial(ctx, listener.Addr().String(), "abcdef0123456789abcdef0123456789", 5*time.Second)
	if err == nil {
		t.Fatal("expected a certificate or token authentication failure")
	}
	select {
	case serverErr := <-serverResult:
		if serverErr == nil {
			t.Fatal("server unexpectedly accepted a peer with a different token")
		}
	case <-ctx.Done():
		t.Fatal("server did not reject the mismatched peer")
	}
}

func TestDatagramBoundsAndTargetValidation(t *testing.T) {
	if validTarget("127.0.0.1:53") != true {
		t.Fatal("expected IPv4 endpoint to be accepted")
	}
	if validTarget("[::1]:53") != true {
		t.Fatal("expected IPv6 endpoint to be accepted")
	}
	for _, target := range []string{"", "localhost", "127.0.0.1:0", "127.0.0.1:65536", "127.0.0.1:53\r\n"} {
		if validTarget(target) {
			t.Fatalf("accepted invalid target %q", target)
		}
	}
}
