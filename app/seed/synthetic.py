"""Synthetic paid invoices for development, with known UP / DOWN / STABLE scenarios."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from uuid import uuid4

import numpy as np
from sqlalchemy import Connection, text

from app.data import repository
from app.services.pipeline import item_key

SCENARIOS = ("UP", "DOWN", "STABLE")
# Monday .. Sunday
WEEKDAY_FACTORS = (0.9, 0.9, 0.95, 1.0, 1.1, 1.3, 1.2)
CODE_PREFIX = "SYN-"


class SeedError(Exception):
    pass


@dataclass
class SeedPlan:
    invoices: list[dict]
    details: list[dict]
    scenarios: dict[str, str]


def _factor(scenario: str, progress: float) -> float:
    """Demand multiplier; `progress` goes from 0 (oldest day) to 1 (yesterday)."""
    if scenario == "UP":
        return 0.6 + 0.9 * progress
    if scenario == "DOWN":
        return 1.5 - 0.9 * progress
    return 1.0


def build_plan(
    variants: list[dict], staff: dict[str, str], end: date, days: int, seed: int = 42
) -> SeedPlan:
    """Generate rows in memory. `end` is the last day with sales."""
    rng = np.random.default_rng(seed)
    names = sorted({item_key(v["drink_name"]) for v in variants})
    scenarios = {name: SCENARIOS[i % len(SCENARIOS)] for i, name in enumerate(names)}

    shops: dict[str, dict[str, list[dict]]] = {}
    for variant in variants:
        shop = shops.setdefault(str(variant["shop_id"]), {})
        shop.setdefault(item_key(variant["drink_name"]), []).append(variant)

    invoices, details = [], []
    for shop_id, drinks in sorted(shops.items()):
        base = {name: rng.uniform(4, 15) for name in sorted(drinks)}
        for offset in range(days):
            day = end - timedelta(days=days - 1 - offset)
            progress = offset / max(days - 1, 1)
            lines = []
            for name in sorted(drinks):
                expected = base[name] * _factor(scenarios[name], progress)
                for _ in range(rng.poisson(expected * WEEKDAY_FACTORS[day.weekday()])):
                    lines.append(drinks[name][rng.integers(len(drinks[name]))])
            rng.shuffle(lines)
            while lines:
                size = int(rng.integers(1, 5))
                basket, lines = lines[:size], lines[size:]
                invoice_id = uuid4()
                created = datetime.combine(day, time(7)) + timedelta(
                    seconds=int(rng.integers(15 * 3600))
                )
                invoices.append(
                    {
                        "invoice_id": str(invoice_id),
                        "invoice_code": CODE_PREFIX + invoice_id.hex[:20].upper(),
                        "shop_id": shop_id,
                        "profile_id": staff[shop_id],
                        "total_amount": sum(item["price"] for item in basket),
                        "created_at": created,
                    }
                )
                details += [
                    {
                        "invoice_detail_id": str(uuid4()),
                        "invoice_id": str(invoice_id),
                        "drink_detail_id": str(item["drink_detail_id"]),
                        "unit_price": item["price"],
                    }
                    for item in basket
                ]
    return SeedPlan(invoices, details, scenarios)


def load_catalog(conn: Connection) -> tuple[list[dict], dict[str, str]]:
    """Sellable variants of existing active drinks, and one profile per shop to own invoices."""
    drinks = repository.load_active_drinks(conn)
    if drinks.empty:
        raise SeedError("No active drinks. Create shops and drinks in the app first.")
    variants = [
        dict(row)
        for row in conn.execute(
            text("""SELECT d.shop_id, d.drink_name, dd.drink_detail_id, dd.price
                    FROM drink_details dd JOIN drinks d ON d.drink_id = dd.drink_id
                    WHERE dd.deleted_at IS NULL AND dd.price > 0
                      AND d.deleted_at IS NULL AND d.is_deleted = FALSE AND d.status = 1
                    ORDER BY d.shop_id, d.drink_name, dd.drink_detail_id""")
        ).mappings()
    ]
    active_shops = {str(s) for s in drinks["shop_id"]}
    variants = [v for v in variants if str(v["shop_id"]) in active_shops]
    if not variants:
        raise SeedError("Active drinks have no priced size (drink_details).")

    assigned = {
        str(row.shop_id): str(row.profile_id)
        for row in conn.execute(
            text("SELECT shop_id, profile_id FROM profile_shops WHERE deleted_at IS NULL")
        )
    }
    fallback = conn.execute(
        text("SELECT profile_id FROM profiles WHERE deleted_at IS NULL ORDER BY profile_id LIMIT 1")
    ).scalar()
    if fallback is None:
        raise SeedError("No profile exists to own the invoices.")
    shop_ids = {str(v["shop_id"]) for v in variants}
    return variants, {shop: assigned.get(shop, str(fallback)) for shop in shop_ids}


def count_seeded(conn: Connection) -> int:
    return conn.execute(text("SELECT COUNT(*) FROM ai.seeded_invoices")).scalar()


def insert_plan(conn: Connection, plan: SeedPlan) -> None:
    """Insert invoices and register them in the same transaction."""
    if count_seeded(conn):
        raise SeedError("Synthetic data already exists. Run purge-seed first.")
    conn.execute(
        text("""INSERT INTO invoices (invoice_id, invoice_code, shop_id, profile_id,
                total_amount, status, created_at, is_deleted)
                VALUES (:invoice_id, :invoice_code, :shop_id, :profile_id,
                :total_amount, 1, :created_at, FALSE)"""),
        plan.invoices,
    )
    conn.execute(
        text("""INSERT INTO invoice_details (invoice_detail_id, invoice_id, drink_detail_id,
                quantity, unit_price)
                VALUES (:invoice_detail_id, :invoice_id, :drink_detail_id, 1, :unit_price)"""),
        plan.details,
    )
    conn.execute(
        text("INSERT INTO ai.seeded_invoices (invoice_id) VALUES (:invoice_id)"),
        [{"invoice_id": i["invoice_id"]} for i in plan.invoices],
    )


def purge(conn: Connection) -> int:
    """Delete only registered synthetic invoices, plus the forecasts trained on them."""
    count = count_seeded(conn)
    if not count:
        return 0
    registered = "SELECT invoice_id FROM ai.seeded_invoices"
    conn.execute(text(f"DELETE FROM invoice_details WHERE invoice_id IN ({registered})"))
    conn.execute(text(f"DELETE FROM invoices WHERE invoice_id IN ({registered})"))
    conn.execute(text("DELETE FROM ai.seeded_invoices"))
    conn.execute(text("DELETE FROM ai.forecast_runs"))
    return count
