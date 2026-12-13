"""TEST DOUBLE for tools/demo_host.py tests: a TCP service that accepts and echoes until killed.
Optional --die-after N: exit with status 3 after N seconds (simulates a crashing service)."""
import argparse, socket, sys, threading, time

ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, required=True)
ap.add_argument("--die-after", type=float, default=None)
a = ap.parse_args()
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", a.port)); s.listen(4)
print("fake service listening", flush=True)
if a.die_after is not None:
    threading.Timer(a.die_after, lambda: (print("fake service crashing", flush=True), __import__("os")._exit(3))).start()
while True:
    c, _ = s.accept()
    c.close()
