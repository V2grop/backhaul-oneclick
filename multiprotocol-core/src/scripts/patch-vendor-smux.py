#!/usr/bin/env python3
"""Apply the small-write safety fix to the vendored smux transport.

go mod vendor refreshes upstream files, so CI reapplies this deterministic patch
before running tests and building release binaries.
"""
from pathlib import Path

root = Path(__file__).resolve().parents[1]
stream = root / "vendor/github.com/xtaci/smux/stream.go"
session = root / "vendor/github.com/xtaci/smux/session.go"

s = stream.read_text()
needle = "nw, ew := w.Write(buf)"
if s.count(needle) != 2:
    raise SystemExit("unexpected smux stream.WriteTo implementation; refusing to patch")
s = s.replace(needle, "nw, ew := writeFull(w, buf)")
marker = "// WriteTo implements io.WriteTo"
helper = """// writeFull handles legal short writes from net.Conn implementations.
func writeFull(w io.Writer, p []byte) (int, error) {
	total := 0
	for len(p) > 0 {
		n, err := w.Write(p)
		if n > 0 {
			total += n
			p = p[n:]
		}
		if err != nil {
			return total, err
		}
		if n == 0 {
			return total, io.ErrShortWrite
		}
	}
	return total, nil
}

"""
if marker not in s:
    raise SystemExit("smux WriteTo marker missing")
if "func writeFull(" not in s:
    s = s.replace(marker, helper + marker, 1)

# A stream may receive both FINs while unread payload is still buffered. Do not
# remove it from the session map (which recycles/discards those buffers) until
# the application has drained the final bytes.
read_v1 = """	if n > 0 {
		s.sess.returnTokens(n)
		return n, nil
	}"""
read_v1_fixed = """	if n > 0 {
		s.sess.returnTokens(n)
		s.tryHalfCloseCleanup()
		return n, nil
	}"""
if read_v1 not in s:
    raise SystemExit("smux v1 read completion marker missing")
s = s.replace(read_v1, read_v1_fixed, 1)

read_v2 = """	if n > 0 {
		s.sess.returnTokens(n)

		// send window update if necessary
		if notifyConsumed > 0 {
			return n, s.sendWindowUpdate(notifyConsumed)
		}
		return n, nil
	}"""
read_v2_fixed = """	if n > 0 {
		s.sess.returnTokens(n)

		// send window update if necessary
		if notifyConsumed > 0 {
			updateErr := s.sendWindowUpdate(notifyConsumed)
			s.tryHalfCloseCleanup()
			return n, updateErr
		}
		s.tryHalfCloseCleanup()
		return n, nil
	}"""
if read_v2 not in s:
    raise SystemExit("smux v2 read completion marker missing")
s = s.replace(read_v2, read_v2_fixed, 1)

cleanup_old = """	s.dieOnce.Do(func() {
		close(s.die)
	})
	s.sess.streamClosed(s.id)
}"""
cleanup_new = """	// FIN is ordered after all payload on the carrier, but the application
	// may not have consumed every buffered byte yet. Keep the stream registered
	// until the receive ring is empty; Read invokes this again after draining.
	s.bufferLock.Lock()
	empty := s.bufferRing.len() == 0
	s.bufferLock.Unlock()
	if !empty {
		return
	}
	s.dieOnce.Do(func() {
		close(s.die)
		s.sess.streamClosed(s.id)
	})
}"""
if cleanup_old not in s:
    raise SystemExit("smux half-close cleanup marker missing")
s = s.replace(cleanup_old, cleanup_new, 1)
stream.write_text(s)

s = session.read_text()
marker = "\t\t\t\t// support for scatter-gather I/O"
if marker not in s:
    raise SystemExit("smux sendLoop marker missing")
if "expectedFrameBytes := headerSize + len(request.frame.data)" not in s:
    s = s.replace(marker, "\t\t\t\texpectedFrameBytes := headerSize + len(request.frame.data)\n" + marker, 1)
marker = "\t\t\t\tn -= headerSize"
if marker not in s:
    raise SystemExit("smux sendLoop byte-count marker missing")
replacement = "\t\t\t\tif err == nil && n != expectedFrameBytes {\n\t\t\t\t\terr = io.ErrShortWrite\n\t\t\t\t}\n" + marker
if "err = io.ErrShortWrite" not in s[s.index("expectedFrameBytes"):s.index("expectedFrameBytes")+1200]:
    s = s.replace(marker, replacement, 1)
session.write_text(s)
