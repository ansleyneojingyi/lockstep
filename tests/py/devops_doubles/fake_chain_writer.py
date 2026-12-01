"""TEST DOUBLE: writes a valid (or deliberately tampered) hash-chained decision log, prints READY, waits."""
import argparse, json, sys, time
sys.path.insert(0, sys.argv[sys.argv.index("--root") + 1])
from tools.verify import chain_hash, GENESIS

ap = argparse.ArgumentParser()
ap.add_argument("--root"); ap.add_argument("--out", required=True); ap.add_argument("--tamper", action="store_true")
a = ap.parse_args()
prev = GENESIS
with open(a.out, "w") as f:
    for i, kind in enumerate(["BOOT", "MODE", "HELP", "RESOLVE"]):
        line = {"seq": i, "tick": i * 10, "kind": kind, "mode": "HOLD", "reason": 0, "inputs": {}, "decision": {}}
        line["prev"] = prev; line["h"] = chain_hash(prev, line); prev = line["h"]
        if a.tamper and i == 2:
            line["tick"] = 999
        f.write(json.dumps(line) + "\n")
print("READY", flush=True)
while True:
    time.sleep(1)
