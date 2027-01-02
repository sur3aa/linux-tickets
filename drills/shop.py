"""A tiny service to break. Each way of failing is one that real programs have."""
import http.server
import os
import sys
import time

if os.environ.get("NAME"):
    open("/proc/self/comm", "w").write(os.environ["NAME"])
# Many programs put the time at the start of each line they log.
stamp = time.strftime("%Y-%m-%d %H:%M:%S ") if os.environ.get("STAMP") else ""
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
    # One big log, or many small ones that fill the disk together
    pieces = int(os.environ.get("PIECES", 1))
    logs = [open(os.environ["LOG"] + (f".{n}" if n else ""), "w") for n in range(pieces)]
    for log in logs:
        if os.environ.get("SPARSE"):
            log.truncate(500_000_000)    # looks like 500 MB, and takes no space at all
        else:
            log.write("x" * (20_400_000 // pieces))
            log.flush()
try:
    http.server.HTTPServer(("127.0.0.1", port), http.server.SimpleHTTPRequestHandler).serve_forever()
except OSError as e:
    sys.exit(f"{stamp}can't open port {port}: {e.strerror}")
