#!/usr/bin/env python3
import sys
lines=open(sys.argv[1],encoding="utf-8").read().splitlines()
for lo,hi in ((180,254),(428,435),(530,607)):
    print(f"\n--- manager.py lines {lo}-{min(hi,len(lines))} ---")
    for j in range(lo-1,min(hi,len(lines))):
        print(f"{j+1}: {lines[j]}")
