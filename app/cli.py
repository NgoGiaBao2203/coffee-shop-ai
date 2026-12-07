"""Operational commands: python -m app.cli <init-db|seed|purge-seed|train>."""

import argparse
import logging
import sys
from datetime import date, timedelta

from app.config import get_settings
from app.db import get_engine, init_schema
from app.seed import synthetic
from app.services.forecast_service import RunInProgressError, start_run, today


def _target() -> str:
    url = get_engine().url
    return f"{url.host}:{url.port}/{url.database}"


def _seed(days: int, confirm: bool) -> int:
    settings = get_settings()
    end = today(settings) - timedelta(days=1)
    with get_engine().begin() as conn:
        variants, staff = synthetic.load_catalog(conn)
        plan = synthetic.build_plan(variants, staff, end, days)
        print(f"Target database : {_target()}")
        print(f"Period          : {end - timedelta(days=days - 1)} .. {end}")
        print(f"Invoices        : {len(plan.invoices)} ({len(plan.details)} lines)")
        for name, scenario in plan.scenarios.items():
            print(f"  {scenario:<6} {name}")
        if not confirm:
            print("Dry run, nothing written. Add --confirm to insert.")
            return 0
        synthetic.insert_plan(conn, plan)
    print("Inserted. These invoices WILL show on the app's invoice and revenue screens.")
    return 0


def _purge(confirm: bool) -> int:
    with get_engine().begin() as conn:
        print(f"Target database : {_target()}")
        if not confirm:
            print(f"Synthetic invoices: {synthetic.count_seeded(conn)}. Add --confirm to delete.")
            return 0
        print(f"Deleted {synthetic.purge(conn)} synthetic invoices and all forecast runs.")
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init-db", help="create the forecast tables")
    seed = commands.add_parser("seed", help="insert synthetic sales (dry run by default)")
    seed.add_argument("--days", type=int, default=183, choices=range(28, 731), metavar="28..730")
    seed.add_argument("--confirm", action="store_true")
    purge = commands.add_parser("purge-seed", help="delete synthetic sales")
    purge.add_argument("--confirm", action="store_true")
    train = commands.add_parser("train", help="run one forecast batch")
    train.add_argument("--horizon", type=int, choices=range(1, 7))
    train.add_argument("--as-of", type=date.fromisoformat)
    args = parser.parse_args(argv)

    if args.command == "init-db":
        init_schema(get_engine())
        print(f"Schema `ai` is ready on {_target()}")
        return 0
    if args.command == "train":
        try:
            job = start_run(get_engine(), get_settings(), args.horizon, args.as_of)
        except RunInProgressError:
            print("A forecast run is already in progress")
            return 1
        status = job.execute()
        print(f"Run {job.run_id}: {status}")
        return 0 if status == "SUCCESS" else 1

    # Synthetic data must never reach the production database
    if get_settings().app_env == "production" and args.command == "seed":
        print("Seeding is disabled when APP_ENV=production")
        return 1
    try:
        if args.command == "seed":
            return _seed(args.days, args.confirm)
        return _purge(args.confirm)
    except synthetic.SeedError as exc:
        print(exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
