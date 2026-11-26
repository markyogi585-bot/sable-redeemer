#!/usr/bin/env python3
"""Sable Claim Engine entry point.

    python main.py            # telegram bot (Railway default)
    python main.py bot        # same
    python main.py doctor     # CLI passthrough
    python main.py run --once
"""

from __future__ import annotations

import signal
import sys

CLI_COMMANDS = {"doctor", "panels", "keys", "run", "check", "stats", "export",
                "redeem", "account", "bot"}


def run_bot() -> None:
    from sable.config import Config
    from sable.engine import Engine
    from sable.health import HealthServer
    from sable.logbus import LogBus
    from sable.store import Store

    cfg = Config.load()
    if not cfg.token:
        raise SystemExit("TELEGRAM_BOT_TOKEN missing — set it in Railway variables")

    store = Store(cfg.db_path)
    from sable.seed import autoload

    seeded, _ = autoload(store, cfg.data_dir)
    if seeded:
        print("seed: imported {} old claim(s)".format(seeded), flush=True)
    log = LogBus(cfg.log_path)
    engine = Engine(cfg, store, log)
    health = HealthServer(cfg, engine, store)
    health.start()

    from sable.telegram_ui import BotApp

    app = BotApp(cfg, engine, store)

    def shutdown(*_: object) -> None:
        print("SIGTERM — stopping", flush=True)
        engine.stop()
        health.stop()
        sys.exit(0)

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    print(
        "🖤 Sable Claim Engine v2 | base={} | keys={} | workers={} | "
        "panels={} | claims={} | data={}".format(
            cfg.base, len(engine.solver.keys()),
            store.get_settings()["workers"],
            len(store.get_settings()["panels"]),
            store.count_vouchers(), cfg.data_dir,
        ),
        flush=True,
    )
    app.run()


def main() -> None:
    args = sys.argv[1:]
    if args and args[0] in CLI_COMMANDS - {"bot"}:
        from sable.cli import main as cli_main

        raise SystemExit(cli_main(args))
    if args and args[0] == "bot":
        args = args[1:]
    if args:
        from sable.cli import main as cli_main

        raise SystemExit(cli_main(args))
    run_bot()


if __name__ == "__main__":
    main()
