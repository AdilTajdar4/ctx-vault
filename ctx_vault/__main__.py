import argparse
import math

from .proxy import Server
from .vault import Vault


def main():
    p = argparse.ArgumentParser(description="Local context compression proxy")
    p.add_argument("--db", default="~/.ctx-vault/history.sqlite")
    p.add_argument("--port", type=int, default=8787)
    p.add_argument("--openai", default="https://api.openai.com/v1")
    p.add_argument("--anthropic", default="https://api.anthropic.com/v1")
    p.add_argument("--recent", type=int, default=3)
    p.add_argument("--k", type=int, default=2)
    p.add_argument("--rate", type=float, default=1, help="USD per million input tokens")
    p.add_argument("--mode", choices=("auto", "bytes", "tokens"), default="auto")
    a = vars(p.parse_args())
    if a["recent"] < 1 or a["k"] < 0 or not math.isfinite(a["rate"]) or a["rate"] < 0:
        p.error("invalid window or rate")
    vault = Vault(a.pop("db"))
    with Server(vault, **a) as server:
        print(
            f"http://127.0.0.1:{server.server_port}/stats.html ({server.unit})",
            flush=True,
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
