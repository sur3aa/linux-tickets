"""A tiny service to break. Each way of failing is one that real programs have."""
import http.server
import os
import sys
import time

port = int(os.environ.get("PORT", 8095))
if os.environ.get("CONFIG"):
    try:
        open(os.environ["CONFIG"]).read()
    except OSError as e:
        sys.exit(f"can't read the config: {e}")
if os.environ.get("EAT"):
    hoard = []
    while True:
        hoard.append(bytearray(b"x") * 1_000_000)
        time.sleep(0.01)
if os.environ.get("LOG"):
    log = open(os.environ["LOG"], "w")
    log.write("x" * 19_600_000)
    log.flush()
try:
    http.server.HTTPServer(("127.0.0.1", port), http.server.SimpleHTTPRequestHandler).serve_forever()
except OSError as e:
    sys.exit(f"can't open port {port}: {e.strerror}")
