"""Allows `python -m relaycoder.proxy --port 8000`."""

from relaycoder.proxy.server import run
import argparse

if __name__ == "__main__":
    p = argparse.ArgumentParser(prog="relaycoder.proxy")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--log-level", default="info")
    args = p.parse_args()
    run(host=args.host, port=args.port, log_level=args.log_level)
