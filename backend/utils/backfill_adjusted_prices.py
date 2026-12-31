from __future__ import annotations

import argparse
import os
import math
import sys
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import psycopg
from dotenv import load_dotenv

try:
    from backend.utils.market_data_maintenance_guard import require_market_data_maintenance_owner
except ModuleNotFoundError:
    from market_data_maintenance_guard import require_market_data_maintenance_owner


REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "backend"))
from src.services.corporate_action_service import (CorporateActionResolutionError, inspect_corporate_actions,
    inspect_forward_adjusted_actions)

ACTION_INSTRUMENTS_SQL = """
SELECT i.id FROM instruments i
WHERE i.currency = 'USD' AND i.vendor_source <> 'tushare'
  AND EXISTS (SELECT 1 FROM eod_bars b WHERE b.instrument_id=i.id)
ORDER BY i.id;
"""

STORED_ADJUSTMENTS_SQL = """
SELECT dt_ny, fwd_factor, bwd_factor, open_fa, high_fa, low_fa, close_fa,
       open_ba, high_ba, low_ba, close_ba
FROM eod_bars WHERE instrument_id=%(instrument_id)s ORDER BY dt_ny
"""


BARS_SQL = """
SELECT dt_ny, open_u, high_u, low_u, close_u
FROM eod_bars
WHERE instrument_id = %(instrument_id)s
ORDER BY dt_ny;
"""

CREATE_STAGE_SQL = """
CREATE TEMP TABLE adjusted_eod_stage (
  instrument_id BIGINT NOT NULL,
  dt_ny DATE NOT NULL,
  fwd_factor DOUBLE PRECISION NOT NULL,
  bwd_factor DOUBLE PRECISION NOT NULL,
  open_fa DOUBLE PRECISION,
  high_fa DOUBLE PRECISION,
  low_fa DOUBLE PRECISION,
  close_fa DOUBLE PRECISION,
  open_ba DOUBLE PRECISION,
  high_ba DOUBLE PRECISION,
  low_ba DOUBLE PRECISION,
  close_ba DOUBLE PRECISION,
  PRIMARY KEY (instrument_id, dt_ny)
);
"""

COPY_STAGE_SQL = """
COPY adjusted_eod_stage (
  instrument_id,
  dt_ny,
  fwd_factor,
  bwd_factor,
  open_fa,
  high_fa,
  low_fa,
  close_fa,
  open_ba,
  high_ba,
  low_ba,
  close_ba
) FROM STDIN
"""

APPLY_STAGE_SQL = """
UPDATE eod_bars e
SET
  fwd_factor = s.fwd_factor,
  bwd_factor = s.bwd_factor,
  open_fa = s.open_fa,
  high_fa = s.high_fa,
  low_fa = s.low_fa,
  close_fa = s.close_fa,
  open_ba = s.open_ba,
  high_ba = s.high_ba,
  low_ba = s.low_ba,
  close_ba = s.close_ba,
  asof = now()
FROM adjusted_eod_stage s
WHERE e.instrument_id = s.instrument_id
  AND e.dt_ny = s.dt_ny;
"""

TRUNCATE_STAGE_SQL = "TRUNCATE adjusted_eod_stage;"

CREATE_FORWARD_STAGE_SQL = """CREATE TEMP TABLE adjusted_eod_stage (
    instrument_id BIGINT NOT NULL, dt_ny DATE NOT NULL, fwd_factor DOUBLE PRECISION NOT NULL,
    open_fa DOUBLE PRECISION, high_fa DOUBLE PRECISION, low_fa DOUBLE PRECISION, close_fa DOUBLE PRECISION,
    PRIMARY KEY (instrument_id,dt_ny))"""
COPY_FORWARD_STAGE_SQL = """COPY adjusted_eod_stage
    (instrument_id,dt_ny,fwd_factor,open_fa,high_fa,low_fa,close_fa) FROM STDIN"""
APPLY_FORWARD_STAGE_SQL = """UPDATE eod_bars e SET fwd_factor=s.fwd_factor,
    open_fa=s.open_fa,high_fa=s.high_fa,low_fa=s.low_fa,close_fa=s.close_fa,asof=now()
    FROM adjusted_eod_stage s WHERE e.instrument_id=s.instrument_id AND e.dt_ny=s.dt_ny"""
STORED_FORWARD_SQL = """SELECT dt_ny,fwd_factor,open_fa,high_fa,low_fa,close_fa
    FROM eod_bars WHERE instrument_id=%(instrument_id)s ORDER BY dt_ny"""


@dataclass(frozen=True)
class BarRow:
    dt_ny: date
    open_u: float | None
    high_u: float | None
    low_u: float | None
    close_u: float | None


@dataclass(frozen=True)
class ActionRow:
    ex_date: date
    action_type: str
    split_from: float | None
    split_to: float | None
    cash_amount: float | None


def _to_float_or_none(value) -> float | None:
    return None if value is None else float(value)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compute adjustment factors and adjusted OHLC prices from corporate_actions."
    )
    parser.add_argument(
        "--start-date",
        default=None,
        help="Ingestion start date for audit context; corrections cover full history.",
    )
    parser.add_argument(
        "--end-date",
        default=None,
        help="Ingestion end date for audit context; corrections cover full history.",
    )
    parser.add_argument(
        "--database-url",
        default=os.getenv("DATABASE_URL") or os.getenv("SQLALCHEMY_DATABASE_URL"),
        help="Override DATABASE_URL / SQLALCHEMY_DATABASE_URL from the environment.",
    )
    parser.add_argument(
        "--batch-rows",
        type=int,
        default=100_000,
        help="How many adjusted rows to stage before flushing updates.",
    )
    parser.add_argument(
        "--instrument-limit",
        type=int,
        default=None,
        help="Optional limit for smoke testing.",
    )
    parser.add_argument(
        "--instrument-id",
        type=int,
        action="append",
        default=None,
        help="Limit correction to this instrument's complete history; repeat for multiple identities.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Count inconsistent adjusted rows without writing.")
    parser.add_argument('--validation-scope', choices=('full', 'forward_only'), default='full',
        help='full updates FA and BA; forward_only updates only FA and fwd_factor and leaves BA unverified.')
    return parser.parse_args()


def _psycopg_dsn(url: str) -> str:
    normalized = url.replace("postgresql+psycopg://", "postgresql://", 1)
    return normalized.replace("postgresql+psycopg2://", "postgresql://", 1)


def _safe_price(price: float | None, factor: float) -> float | None:
    if price is None:
        return None
    adjusted = price * factor
    if not math.isfinite(adjusted) or adjusted <= 0:
        raise ValueError("adjusted price must remain finite and positive")
    return adjusted


def _event_factor_for_date(cash_amount: float, prev_close: float | None) -> float:
    if prev_close is None or not math.isfinite(prev_close) or prev_close <= 0:
        raise ValueError("cash-dividend adjustment requires a finite positive previous close")
    dividend_factor = (prev_close - cash_amount) / prev_close
    if not math.isfinite(dividend_factor) or dividend_factor <= 0:
        raise ValueError("cash-dividend adjustment factor must remain finite and positive")
    return dividend_factor


def _build_event_factor_map(instrument_id: int, bars: list[BarRow], actions: list[ActionRow]) -> dict[date, float]:
    split_components: dict[date, float] = defaultdict(lambda: 1.0)
    cash_components: dict[date, float] = defaultdict(float)
    bar_days = [bar.dt_ny for bar in bars]
    quote_gaps: set[date] = set()

    for action in actions:
        # Apply to the observed price interval containing the ex-date. Keep
        # the corporate action itself (and therefore position timing) intact.
        index = bisect_left(bar_days, action.ex_date)
        if index == 0 or index == len(bar_days):
            continue
        day = bar_days[index]
        if day != action.ex_date:
            quote_gaps.add(day)
        if action.action_type in {"split", "reverse_split", "stock_dividend"}:
            if action.split_from and action.split_to and action.split_from > 0 and action.split_to > 0:
                split_components[day] *= action.split_from / action.split_to
        elif action.action_type == "cash_dividend":
            if action.cash_amount and action.cash_amount > 0:
                cash_components[day] += action.cash_amount

    event_factor: dict[date, float] = {}
    prev_close: float | None = None
    for index, bar in enumerate(bars):
        # The first stored quote is already ex-action and anchors the BA series.
        # There is no preceding stored return interval to adjust on this day.
        if index == 0:
            event_factor[bar.dt_ny] = 1.0
            prev_close = bar.close_u
            continue
        factor = split_components[bar.dt_ny]
        cash_amount = cash_components[bar.dt_ny]
        if cash_amount > 0:
            if bar.dt_ny in quote_gaps:
                raise ValueError(
                    f"Review cash distribution across quote gap for instrument={instrument_id} through {bar.dt_ny}"
                )
            factor *= _event_factor_for_date(cash_amount, prev_close)
        if not math.isfinite(factor) or factor <= 0:
            raise ValueError("corporate-action factor must remain finite and positive")
        event_factor[bar.dt_ny] = factor
        prev_close = bar.close_u
    return event_factor


def _compute_adjusted_rows(
    instrument_id: int,
    bars: list[BarRow],
    actions: list[ActionRow],
    *, validation_scope: str = 'full',
) -> list[tuple]:
    if validation_scope not in {'full', 'forward_only'}:
        raise ValueError('validation_scope must be full or forward_only')
    if not bars:
        return []

    event_factor = _build_event_factor_map(instrument_id, bars, actions)
    fwd_factors = [1.0] * len(bars)
    bwd_factors = [1.0] * len(bars)

    future_cum = 1.0
    for idx in range(len(bars) - 1, -1, -1):
        bar = bars[idx]
        fwd_factors[idx] = future_cum
        future_cum *= event_factor.get(bar.dt_ny, 1.0)

    if validation_scope == 'full':
        past_cum = 1.0
        for idx, bar in enumerate(bars):
            past_cum /= event_factor.get(bar.dt_ny, 1.0)
            bwd_factors[idx] = past_cum

    adjusted_rows: list[tuple] = []
    for idx, bar in enumerate(bars):
        fwd = fwd_factors[idx]
        bwd = bwd_factors[idx]
        if validation_scope == 'forward_only':
            adjusted_rows.append((instrument_id, bar.dt_ny, fwd,
                *(_safe_price(price, fwd) for price in (bar.open_u, bar.high_u, bar.low_u, bar.close_u))))
            continue
        adjusted_rows.append(
            (
                instrument_id,
                bar.dt_ny,
                fwd,
                bwd,
                _safe_price(bar.open_u, fwd),
                _safe_price(bar.high_u, fwd),
                _safe_price(bar.low_u, fwd),
                _safe_price(bar.close_u, fwd),
                _safe_price(bar.open_u, bwd),
                _safe_price(bar.high_u, bwd),
                _safe_price(bar.low_u, bwd),
                _safe_price(bar.close_u, bwd),
            )
        )
    return adjusted_rows


def _fetch_bars(conn: psycopg.Connection, instrument_id: int) -> list[BarRow]:
    with conn.cursor() as cur:
        cur.execute(BARS_SQL, {"instrument_id": instrument_id})
        return [BarRow(*row) for row in cur.fetchall()]


# Parent FIGI -> ex-date, parent, child FIGI, child, shares per old parent share,
# reviewed raw opening price, concurrent reverse split. See docs/architecture.md.
_SPINOFFS = {
    "BBG00BN969D0": (date(2026, 10, 1), "CTVA", "BBG024W5VJF0", "VYLR", 1.0, 66.0, False),
    "BBG001S5X1N1": (date(2026, 6, 29), "HON", "BBG020QYV2Q7", "HONA", 0.5, 230.0, True),
}


def _add_spin_distribution(conn, instrument_id, figi, actions):
    day, parent, child_figi, child, ratio, reviewed_open, reverse = _SPINOFFS[figi]
    first, last = conn.execute("SELECT min(dt_ny), max(dt_ny) FROM eod_bars WHERE instrument_id=%s",
                               (instrument_id,)).fetchone()
    if first is None or not first < day <= last:
        return
    expected = [ActionRow(day, "reverse_split", 2.0, 1.0, None)] if reverse else []
    if [a for a in actions if a.ex_date == day] != expected:
        raise ValueError(f"Review changed {parent} actions on {day} before applying the spin-off")
    quotes = conn.execute("""
        SELECT i.share_class_figi, h.symbol, b.open_u
        FROM instruments i JOIN symbol_history h ON h.instrument_id=i.id
        JOIN eod_bars b ON b.instrument_id=i.id
        WHERE i.share_class_figi IN (%s,%s) AND i.currency='USD' AND b.dt_ny=%s
          AND h.is_primary AND h.valid_from<=b.dt_ny AND (h.valid_to IS NULL OR h.valid_to>=b.dt_ny)
    """, (figi, child_figi, day)).fetchall()
    opens = {(f, symbol): price for f, symbol, price in quotes}
    if len(quotes) != 2 or (figi, parent) not in opens or opens.get((child_figi, child)) != reviewed_open:
        raise ValueError(f"Review missing or changed {parent}/{child} identities and opening quote on {day}")
    # Price proxy only. Never add a dividend to the ledger or vendor observations.
    actions.append(ActionRow(day, "cash_dividend", None, None, float(opens[child_figi, child]) * ratio))
    actions.sort(key=lambda action: action.ex_date)


def _reviewed_adjustments(conn: psycopg.Connection, instrument_id: int, rows: list[dict]) -> list[ActionRow]:
    """Apply narrowly scoped price corrections after the ordinary action review gate."""
    figi, currency = conn.execute("SELECT share_class_figi,currency FROM instruments WHERE id=%s",
                                  (instrument_id,)).fetchone()
    tickers = {}
    if figi in {"BBG001S5R6Q4", "BBG005ZVDK57"} and currency == "USD":
        tickers = dict(conn.execute("SELECT id,vendor_payload->>'ticker' FROM corporate_actions "
                                    "WHERE instrument_id=%s", (instrument_id,)))
    actions = []
    for row in rows:
        day = row["ex_date"]
        action = ActionRow(day, row["action_type"], _to_float_or_none(row["split_from"]),
                           _to_float_or_none(row["split_to"]), _to_float_or_none(row["cash_amount"]))
        if currency == "USD" and figi == "BBG001S5R6Q4" and day == date(2021, 10, 4):
            if (action == ActionRow(day, "reverse_split", 6.0, 1.0, None)
                    and {tickers[k] for k in row["source_ids"]} == {"FI"}):
                continue
        if currency == "USD" and figi == "BBG005ZVDK57" and date(2019, 1, 2) <= day <= date(2025, 5, 8):
            sources = {tickers[k] for k in row["source_ids"]}
            if sources == {"AMRK"} and (action.action_type == "cash_dividend"
                    or action == ActionRow(date(2022, 6, 7), "stock_dividend", 1.0, 2.0, None)):
                continue
            if sources != {"GOLD"} or action.action_type != "cash_dividend" or row["currency"] != "USD":
                raise ValueError(f"Review unexpected GOLD source or distribution on {day}")
        actions.append(action)
    if figi in _SPINOFFS and currency == "USD":
        _add_spin_distribution(conn, instrument_id, figi, actions)
    return actions


def _fetch_actions(
    conn: psycopg.Connection,
    instrument_id: int,
    *, validation_scope: str = 'full',
) -> list[ActionRow]:
    if validation_scope == 'forward_only':
        report = inspect_forward_adjusted_actions(conn, [instrument_id], position_instrument_ids=(),
            position_start=None, position_end=None)
    else:
        report = inspect_corporate_actions(conn, instrument_ids=[instrument_id])
    if report['issues']:
        raise CorporateActionResolutionError(report['issues'])
    return _reviewed_adjustments(conn, instrument_id, report["actions"])


def _load_action_instruments(conn: psycopg.Connection) -> list[int]:
    with conn.cursor() as cur:
        cur.execute(ACTION_INSTRUMENTS_SQL)
        return [row[0] for row in cur.fetchall()]


def _flush_stage(conn: psycopg.Connection, stage_rows: list[tuple], *, validation_scope: str = 'full') -> None:
    if not stage_rows:
        return
    with conn.cursor() as cur:
        with cur.copy(COPY_FORWARD_STAGE_SQL if validation_scope == 'forward_only' else COPY_STAGE_SQL) as copy:
            for row in stage_rows:
                copy.write_row(row)
        cur.execute(APPLY_FORWARD_STAGE_SQL if validation_scope == 'forward_only' else APPLY_STAGE_SQL)
        cur.execute(TRUNCATE_STAGE_SQL)
    conn.commit()


def changed_adjustment_rows(expected: list[tuple], stored: dict[date, tuple]) -> list[tuple]:
    def equal(left, right):
        if left is None or right is None:
            return left is right
        return math.isclose(float(left), float(right), rel_tol=1e-12, abs_tol=1e-12)
    return [row for row in expected if not all(
        equal(left, right) for left, right in zip(row[2:], stored[row[1]])
    )]


def main() -> None:
    load_dotenv(REPO_ROOT / ".env")
    args = parse_args()
    if not args.database_url:
        raise SystemExit("Missing DATABASE_URL or SQLALCHEMY_DATABASE_URL")
    if not args.dry_run:
        require_market_data_maintenance_owner(args.database_url)
    if args.batch_rows < 1 or (args.instrument_limit is not None and args.instrument_limit < 1):
        raise SystemExit("batch rows and instrument limit must be positive")
    if args.start_date and args.end_date and date.fromisoformat(args.start_date) > date.fromisoformat(args.end_date):
        raise SystemExit("start date must be on or before end date")
    changed_instruments = changed_rows = 0
    with psycopg.connect(_psycopg_dsn(args.database_url)) as conn:
        if args.dry_run:
            conn.execute("SET TRANSACTION READ ONLY")
        else:
            conn.execute(CREATE_FORWARD_STAGE_SQL if args.validation_scope == 'forward_only' else CREATE_STAGE_SQL)
            conn.commit()
        instrument_ids = _load_action_instruments(conn)
        if args.instrument_id is not None:
            requested = sorted(set(args.instrument_id))
            if set(requested) - set(instrument_ids):
                raise SystemExit("instruments must have US market data and cannot be Tushare-owned")
            instrument_ids = requested
        elif args.instrument_limit is not None:
            instrument_ids = instrument_ids[:args.instrument_limit]
        for index, instrument_id in enumerate(instrument_ids, 1):
            # New/corrected actions change prices outside the ingestion window.
            bars = _fetch_bars(conn, instrument_id)
            expected = _compute_adjusted_rows(instrument_id, bars, _fetch_actions(conn, instrument_id,
                validation_scope=args.validation_scope), validation_scope=args.validation_scope)
            stored_sql = STORED_FORWARD_SQL if args.validation_scope == 'forward_only' else STORED_ADJUSTMENTS_SQL
            stored = {r[0]: r[1:] for r in conn.execute(stored_sql, {"instrument_id": instrument_id})}
            changed = changed_adjustment_rows(expected, stored)
            if changed:
                changed_instruments += 1
                changed_rows += len(changed)
                if not args.dry_run:
                    for offset in range(0, len(changed), args.batch_rows):
                        _flush_stage(conn, changed[offset:offset + args.batch_rows], validation_scope=args.validation_scope)
            if index % 500 == 0:
                print(f"Adjustment progress={index}/{len(instrument_ids)} changed_rows={changed_rows}", flush=True)
        print(f"Adjustment audit complete: scope={args.validation_scope} instruments={len(instrument_ids)} changed_instruments={changed_instruments} changed_rows={changed_rows} dry_run={args.dry_run}", flush=True)


if __name__ == "__main__":
    main()
