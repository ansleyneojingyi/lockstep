"""TEST DOUBLE: connects to the fake service port, then exits with the requested status."""
import argparse, socket, sys
ap = argparse.ArgumentParser(); ap.add_argument("--port", type=int); ap.add_argument("--exit", type=int, default=0)
ap.add_argument("--sleep", type=float, default=0.0)
a = ap.parse_args()
socket.create_connection(("127.0.0.1", a.port), timeout=2).close()
import time; time.sleep(a.sleep)
print("driver done", flush=True)
sys.exit(a.exit)
