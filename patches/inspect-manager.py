#!/usr/bin/env python3
import sys
p=sys.argv[1]
lines=open(p, encoding="utf-8").read().splitlines()
for lo,hi in ((1,160),(778,873),(942,1000)):
    print(f"\n--- manager.py lines {lo}-{min(hi,len(lines))} ---")
    for j in range(lo-1,min(hi,len(lines))):
        print(f"{j+1}: {lines[j]}")
print("\n--- all definitions ---")
for i,line in enumerate(lines,1):
    if line.startswith("def ") or line.startswith("class "):
        print(f"{i}: {line}")
