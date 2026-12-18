#!/usr/bin/env python3
import re,sys
lines=open(sys.argv[1],encoding="utf-8").read().splitlines()
print("--- Manager methods ---")
for i,line in enumerate(lines,1):
    if 180 <= i <= 607 and re.match(r"    def ",line):
        print(f"{i}: {line}")
for name in ("status","action","create","install","change_source"):
    for i,line in enumerate(lines):
        if re.match(rf"    def {name}\(",line):
            j=i+1
            while j<len(lines) and not re.match(r"    def |^class ",lines[j]): j+=1
            print(f"\n--- {name}: lines {i+1}-{j} ---")
            for k in range(i,min(j,i+85)):
                print(f"{k+1}: {lines[k]}")
            break
print("\n--- Parser and main ---")
for lo,hi in ((873,985),):
    for j in range(lo-1,min(hi,len(lines))):
        print(f"{j+1}: {lines[j]}")
