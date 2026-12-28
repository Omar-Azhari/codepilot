"""Redis-protocol server for local development on machines without Redis.

Uses fakeredis' TCP server. It speaks RESP over a real socket, so the API and worker use
the same redis-py code path as in Docker (where a real `redis:7` container is used).
Not for production: data lives in this process's memory only.
"""

from __future__ import annotations

import argparse

from fakeredis import TcpFakeServer


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=56389)
    args = parser.parse_args()
    server = TcpFakeServer((args.host, args.port), server_type="redis")
    print(f"fakeredis TCP server listening on {args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
