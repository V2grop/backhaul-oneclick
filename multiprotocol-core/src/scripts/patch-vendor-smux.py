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
