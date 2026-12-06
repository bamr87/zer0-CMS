"""`python -m reputation.simulator [--host 127.0.0.1] [--port 8765] [--scenario demo|restaurant] [--data FILE] [--verbose]`:
serve the simulated Business Profile until interrupted (reputation/simulator/server.py)."""

import argparse
from pathlib import Path

from .server import serve


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog="python -m reputation.simulator", description=__doc__)
    parser.add_argument("--host", default="127.0.0.1", help="the address to listen on (this machine by default)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--scenario", default="demo", help="the fictional business to start with: demo (a plumber) or restaurant"
    )
    parser.add_argument("--data", type=Path, help="keep the state in this JSON file (default: memory)")
    parser.add_argument("--verbose", action="store_true", help="log every request")
    args = parser.parse_args(argv)
    server = serve(args.host, args.port, args.data, quiet=not args.verbose, scenario=args.scenario)
    print(f"simulated Business Profile on http://{args.host}:{args.port}/ (Ctrl-C stops it)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
