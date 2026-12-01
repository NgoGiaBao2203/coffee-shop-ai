-- Owned by coffee-shop-ai. Kept out of `public` so the backend Flyway history is untouched.
CREATE SCHEMA IF NOT EXISTS ai;

CREATE TABLE IF NOT EXISTS ai.forecast_runs (
    run_id UUID PRIMARY KEY,
    status VARCHAR(10) NOT NULL CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED')),
    as_of DATE NOT NULL,
    horizon_months INTEGER NOT NULL,
    series_count INTEGER NOT NULL DEFAULT 0,
    error_message VARCHAR(500),
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ
);

-- One row per forecasted item. shop_id NULL means the whole chain.
CREATE TABLE IF NOT EXISTS ai.item_trends (
    run_id UUID NOT NULL REFERENCES ai.forecast_runs (run_id) ON DELETE CASCADE,
    shop_id UUID,
    drink_id UUID,
    item_key VARCHAR(100) NOT NULL,
    drink_name VARCHAR(100) NOT NULL,
    trend VARCHAR(20) NOT NULL,
    change_pct NUMERIC(10, 2),
    model VARCHAR(20) NOT NULL,
    backtest_wape NUMERIC(10, 4)
);

CREATE INDEX IF NOT EXISTS idx_item_trends_lookup ON ai.item_trends (run_id, shop_id, item_key);

CREATE TABLE IF NOT EXISTS ai.monthly_points (
    run_id UUID NOT NULL REFERENCES ai.forecast_runs (run_id) ON DELETE CASCADE,
    shop_id UUID,
    item_key VARCHAR(100) NOT NULL,
    month DATE NOT NULL,
    kind VARCHAR(10) NOT NULL CHECK (kind IN ('ACTUAL', 'FORECAST')),
    revenue NUMERIC(18, 2) NOT NULL,
    is_partial BOOLEAN NOT NULL DEFAULT false
);

CREATE INDEX IF NOT EXISTS idx_monthly_points_lookup
    ON ai.monthly_points (run_id, shop_id, item_key, month);

-- Registry of synthetic invoices, the only rows `purge-seed` is allowed to delete.
CREATE TABLE IF NOT EXISTS ai.seeded_invoices (
    invoice_id UUID PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
