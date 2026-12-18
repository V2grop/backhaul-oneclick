#!/usr/bin/env python3
import re, sys
p=sys.argv[1]
lines=open(p, encoding="utf-8").read().splitlines()
patterns=re.compile(r"def .*menu|def main|Tunnel ID|Existing TOML|argparse|sys\.argv|add_argument|choices=|input\(")
for i,line in enumerate(lines,1):
    if patterns.search(line):
        print(f"{i}: {line[:240]}")
for needle in ("Tunnel ID", "Existing TOML file"):
    for i,line in enumerate(lines):
        if needle in line:
            lo=max(0,i-24); hi=min(len(lines),i+35)
            print(f"\n--- {needle}: lines {lo+1}-{hi} ---")
            for j in range(lo,hi):
                print(f"{j+1}: {lines[j]}")
