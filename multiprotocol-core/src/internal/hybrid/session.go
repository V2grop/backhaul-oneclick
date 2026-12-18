// Package hybrid provides the authenticated QUIC datagram sidecar for XTCPMUX.
// XTCPMUX remains the reliable TCP carrier; this package only accelerates UDP flows.
package hybrid

import (
	"context"
	"crypto/ed25519"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/binary"
	"errors"
	"io"
	"math/big"
	"net"
	"strconv"
	"strings"
	"sync"
	"time"

	quic "github.com/quic-go/quic-go"
)

const (
	ALPN              = "bhmp-xtcpmux-hybrid/1"
	MaxDatagramPayload = 1100
	maxTargetLength    = 512
	flowMagic          = "BHF1"
	clientMagic        = "BHC1"
	serverMagic        = "BHS1"
)

// Session wraps one authenticated QUIC connection. A single QUIC connection is
// used per peer; QUIC handles congestion control, pacing, loss recovery and path
// validation. Application datagrams remain unreliable and preserve message bounds.
type Listener struct {
	inner *quic.Listener
	token string
}

type Session struct {
	conn    *quic.Conn
	sendMu  sync.Mutex
	closeMu sync.Once
}

type Flow struct {
	ID     uint64
	Target string
}

func tokenBytes(token string) ([]byte, error) {
	if len(token) < 16 || len(token) > 4096 {
		return nil, errors.New("hybrid token must contain 16..4096 bytes")
	}
	return []byte(token), nil
}

// certificate derives a stable Ed25519 identity from the high-entropy tunnel
// token using a domain-separated SHA-256 seed. The client trusts only this
// self-signed certificate, so no insecure certificate bypass is used.
func certificate(token string) (tls.Certificate, *x509.Certificate, error) {
	key, err := tokenBytes(token)
	if err != nil {
		return tls.Certificate{}, nil, err
	}
	seedInput := append([]byte("BHMP XTCPMUX Hybrid QUIC certificate v1\x00"), key...)
	seed := sha256.Sum256(seedInput)
	private := ed25519.NewKeyFromSeed(seed[:])
	public := private.Public().(ed25519.PublicKey)
	serialHash := sha256.Sum256(append([]byte("BHMP XTCPMUX Hybrid QUIC serial v1\x00"), key...))
	serial := new(big.Int).SetBytes(serialHash[:20])
	if serial.Sign() == 0 {
		serial.SetInt64(1)
	}
	template := &x509.Certificate{
		SerialNumber: serial,
		Subject: pkix.Name{CommonName: "bhmp-hybrid"},
		DNSNames: []string{"bhmp-hybrid.local"},
		NotBefore: time.Date(2020, 1, 1, 0, 0, 0, 0, time.UTC),
		NotAfter: time.Date(2099, 12, 31, 23, 59, 59, 0, time.UTC),
		KeyUsage: x509.KeyUsageDigitalSignature | x509.KeyUsageCertSign,
		ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth},
		BasicConstraintsValid: true,
		IsCA: true,
	}
	der, err := x509.CreateCertificate(rand.Reader, template, template, public, private)
	if err != nil {
		return tls.Certificate{}, nil, err
	}
	leaf, err := x509.ParseCertificate(der)
	if err != nil {
		return tls.Certificate{}, nil, err
	}
	pair := tls.Certificate{Certificate: [][]byte{der}, PrivateKey: private, Leaf: leaf}
	return pair, leaf, nil
}

func ServerTLS(token string) (*tls.Config, error) {
	pair, _, err := certificate(token)
	if err != nil {
		return nil, err
	}
	return &tls.Config{Certificates: []tls.Certificate{pair}, MinVersion: tls.VersionTLS13, NextProtos: []string{ALPN}}, nil
}

func ClientTLS(token string) (*tls.Config, error) {
	_, leaf, err := certificate(token)
	if err != nil {
		return nil, err
	}
	roots := x509.NewCertPool()
	roots.AddCert(leaf)
	return &tls.Config{RootCAs: roots, ServerName: "bhmp-hybrid.local", MinVersion: tls.VersionTLS13, NextProtos: []string{ALPN}}, nil
}

func QUICConfig(keepAlive time.Duration) *quic.Config {
	if keepAlive < 5*time.Second || keepAlive > 60*time.Second {
		keepAlive = 15 * time.Second
	}
	return &quic.Config{
		EnableDatagrams: true,
		HandshakeIdleTimeout: 10 * time.Second,
		MaxIdleTimeout: 45 * time.Second,
		KeepAlivePeriod: keepAlive,
		InitialPacketSize: 1200,
		MaxIncomingStreams: 32,
		MaxIncomingUniStreams: -1,
	}
}

func Listen(addr, token string, keepAlive time.Duration) (*Listener, error) {
	tlsConfig, err := ServerTLS(token)
	if err != nil {
		return nil, err
	}
	inner, err := quic.ListenAddr(addr, tlsConfig, QUICConfig(keepAlive))
	if err != nil {
		return nil, err
	}
	return &Listener{inner: inner, token: token}, nil
}

func (l *Listener) Addr() net.Addr { return l.inner.Addr() }

func (l *Listener) Close() error { return l.inner.Close() }

func (l *Listener) Accept(ctx context.Context) (*Session, error) {
	conn, err := l.inner.Accept(ctx)
	if err != nil {
		return nil, err
	}
	session := &Session{conn: conn}
	if err = session.authenticate(ctx, l.token, true); err != nil {
		_ = conn.CloseWithError(1, "hybrid authentication failed")
		return nil, err
	}
	return session, nil
}

func Dial(ctx context.Context, addr, token string, keepAlive time.Duration) (*Session, error) {
	tlsConfig, err := ClientTLS(token)
	if err != nil {
		return nil, err
	}
	conn, err := quic.DialAddr(ctx, addr, tlsConfig, QUICConfig(keepAlive))
	if err != nil {
		return nil, err
	}
	session := &Session{conn: conn}
	if err = session.authenticate(ctx, token, false); err != nil {
		_ = conn.CloseWithError(1, "hybrid authentication failed")
		return nil, err
	}
	return session, nil
}

func proof(token, label string, nonce []byte) []byte {
	mac := hmac.New(sha256.New, []byte(token))
	mac.Write([]byte("BHMP XTCPMUX Hybrid handshake v1\x00"))
	mac.Write([]byte(label))
	mac.Write(nonce)
	return mac.Sum(nil)
}

func writeAll(w io.Writer, p []byte) error {
	for len(p) > 0 {
		n, err := w.Write(p)
		if err != nil {
			return err
		}
		if n == 0 {
			return io.ErrShortWrite
		}
		p = p[n:]
	}
	return nil
}

func (s *Session) authenticate(ctx context.Context, token string, server bool) error {
	if _, err := tokenBytes(token); err != nil {
		return err
	}
	stream, err := func() (*quic.Stream, error) {
		if server {
			return s.conn.AcceptStream(ctx)
		}
		return s.conn.OpenStreamSync(ctx)
	}()
	if err != nil {
		return err
	}
	defer stream.Close()
	deadline := time.Now().Add(10 * time.Second)
	if d, ok := ctx.Deadline(); ok && d.Before(deadline) {
		deadline = d
	}
	_ = stream.SetDeadline(deadline)
	defer stream.SetDeadline(time.Time{})
	if server {
		msg := make([]byte, 4+32+32)
		if _, err = io.ReadFull(stream, msg); err != nil {
			return err
		}
		if string(msg[:4]) != clientMagic || !hmac.Equal(msg[36:], proof(token, "client", msg[4:36])) {
			return errors.New("hybrid client token authentication failed")
		}
		reply := append([]byte(serverMagic), proof(token, "server", msg[4:36])...)
		return writeAll(stream, reply)
	}
	nonce := make([]byte, 32)
	if _, err = rand.Read(nonce); err != nil {
		return err
	}
	msg := append([]byte(clientMagic), nonce...)
	msg = append(msg, proof(token, "client", nonce)...)
	if err = writeAll(stream, msg); err != nil {
		return err
	}
	reply := make([]byte, 4+32)
	if _, err = io.ReadFull(stream, reply); err != nil {
		return err
	}
	if string(reply[:4]) != serverMagic || !hmac.Equal(reply[4:], proof(token, "server", nonce)) {
		return errors.New("hybrid server authentication failed")
	}
	return nil
}

func (s *Session) Context() context.Context { return s.conn.Context() }

func (s *Session) Close() error {
	var err error
	s.closeMu.Do(func() { err = s.conn.CloseWithError(0, "hybrid session closed") })
	return err
}

// Send sends one UDP payload as one QUIC DATAGRAM. Oversized payloads must be
// routed through the XTCPMUX fallback by the caller; this package never fragments.
func (s *Session) Send(flowID uint64, payload []byte) error {
	if flowID == 0 {
		return errors.New("invalid hybrid flow ID")
	}
	if len(payload) == 0 || len(payload) > MaxDatagramPayload {
		return errors.New("hybrid UDP payload exceeds the safe datagram limit")
	}
	frame := make([]byte, 8+len(payload))
	binary.BigEndian.PutUint64(frame[:8], flowID)
	copy(frame[8:], payload)
	s.sendMu.Lock()
	err := s.conn.SendDatagram(frame)
	s.sendMu.Unlock()
	return err
}

// Receive returns the flow ID and payload from one authenticated QUIC DATAGRAM.
func (s *Session) Receive(ctx context.Context) (uint64, []byte, error) {
	frame, err := s.conn.ReceiveDatagram(ctx)
	if err != nil {
		return 0, nil, err
	}
	if len(frame) < 9 || len(frame) > 8+MaxDatagramPayload {
		return 0, nil, errors.New("invalid hybrid datagram frame")
	}
	id := binary.BigEndian.Uint64(frame[:8])
	if id == 0 {
		return 0, nil, errors.New("invalid hybrid flow ID")
	}
	payload := append([]byte(nil), frame[8:]...)
	return id, payload, nil
}

// OpenFlow announces a server-side UDP mapping to the remote backend. Flow
// setup uses a reliable QUIC stream; only UDP payloads use QUIC DATAGRAM.
func (s *Session) OpenFlow(ctx context.Context, id uint64, target string) error {
	if id == 0 || !validTarget(target) {
		return errors.New("invalid hybrid UDP flow")
	}
	stream, err := s.conn.OpenStreamSync(ctx)
	if err != nil {
		return err
	}
	defer stream.Close()
	_ = stream.SetDeadline(time.Now().Add(10 * time.Second))
	if len(target) > maxTargetLength {
		return errors.New("hybrid UDP target is too long")
	}
	frame := make([]byte, 14+len(target))
	copy(frame[:4], flowMagic)
	binary.BigEndian.PutUint64(frame[4:12], id)
	binary.BigEndian.PutUint16(frame[12:14], uint16(len(target)))
	copy(frame[14:], target)
	return writeAll(stream, frame)
}

// AcceptFlow receives a reliable flow-open command from the authenticated peer.
func (s *Session) AcceptFlow(ctx context.Context) (Flow, error) {
	stream, err := s.conn.AcceptStream(ctx)
	if err != nil {
		return Flow{}, err
	}
	defer stream.Close()
	_ = stream.SetDeadline(time.Now().Add(10 * time.Second))
	header := make([]byte, 14)
	if _, err = io.ReadFull(stream, header); err != nil {
		return Flow{}, err
	}
	if string(header[:4]) != flowMagic {
		return Flow{}, errors.New("invalid hybrid flow control frame")
	}
	id := binary.BigEndian.Uint64(header[4:12])
	n := int(binary.BigEndian.Uint16(header[12:14]))
	if id == 0 || n < 1 || n > maxTargetLength {
		return Flow{}, errors.New("invalid hybrid flow control fields")
	}
	target := make([]byte, n)
	if _, err = io.ReadFull(stream, target); err != nil {
		return Flow{}, err
	}
	value := string(target)
	if !validTarget(value) {
		return Flow{}, errors.New("invalid hybrid UDP target")
	}
	return Flow{ID: id, Target: value}, nil
}

func validTarget(value string) bool {
	if value == "" || len(value) > maxTargetLength || strings.ContainsAny(value, "\r\n\x00 \t") {
		return false
	}
	_, port, err := net.SplitHostPort(value)
	if err != nil {
		return false
	}
	n, err := strconv.Atoi(port)
	return err == nil && n > 0 && n <= 65535
}
