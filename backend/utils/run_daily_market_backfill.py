from __future__ import annotations

import argparse
import atexit
import json
import os
import subprocess
import re
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import psycopg
from psycopg.types.json import Jsonb
from dotenv import load_dotenv


REPO_ROOT = Path(__file__).resolve().parents[2]
NEW_YORK = ZoneInfo("America/New_York")
MARKET_DATA_ADVISORY_LOCK_KEY = 7_314_582_019
MARKET_DATA_COORDINATOR_LOCK_KEY = 7_314_582_020
MAINTENANCE_OWNER_TOKEN: str | None = None

LATEST_COVERAGE_SQL = """
SELECT
  (SELECT MAX(b.dt_ny) FROM eod_bars b JOIN instruments i ON i.id=b.instrument_id WHERE i.currency='USD') AS latest_eod_date,
  (SELECT MAX(f.dt_ny) FROM daily_features f JOIN instruments i ON i.id=f.instrument_id WHERE i.currency='USD') AS latest_feature_date
"""


@dataclass(frozen=True)
class CoverageWindow:
    latest_eod_date: date | None
    latest_feature_date: date | None


class MaintenanceWindow:
    def __init__(self, database_url: str, *, market: str, validation_scope: str = 'full') -> None:
        self.database_url = database_url
        if market not in ("US", "CN"):
            raise ValueError("maintenance market must be US or CN")
        self.market = market
        self.publication = None
        if validation_scope not in {'full', 'forward_only'}:
            raise ValueError('validation_scope must be full or forward_only')
        self.validation_scope = validation_scope
        self.quality_report = {}
        self.owner_token = str(uuid4())
        self.conn: psycopg.Connection | None = None
        self.closed = False
        self.error_message = "maintenance exited before pipeline and quality gate completed"

    def start(self) -> None:
        global MAINTENANCE_OWNER_TOKEN

        self.conn = psycopg.connect(_psycopg_dsn(self.database_url), autocommit=True)
        with self.conn.cursor() as cur:
            cur.execute("SELECT to_regclass('signal_data_ready'), to_regclass('signal_scan_runs')")
            if any(name is None for name in cur.fetchone()):
                self.conn.close()
                raise SystemExit("Signal Center schema is missing; preflight and authorize schema installation before maintenance")
            cur.execute("SELECT pg_try_advisory_lock(%s)", (MARKET_DATA_COORDINATOR_LOCK_KEY,))
            if not cur.fetchone()[0]:
                self.conn.close()
                raise SystemExit("Another market-data maintenance process is active")
            cur.execute(
                """
                UPDATE market_data_maintenance_state
                SET status = 'draining', owner_token = %s, requested_at = NOW(),
                    started_at = NULL, finished_at = NULL, error_message = NULL,
                    updated_at = NOW()
                WHERE id = 1
                """,
                (self.owner_token,),
            )
            if cur.rowcount != 1:
                raise SystemExit(
                    "market_data_maintenance_state is not initialized; apply the reviewed schema SQL first"
                )

        MAINTENANCE_OWNER_TOKEN = self.owner_token
        atexit.register(self.fail_if_open)
        self._wait_for_strategy_work()
        assert self.conn is not None
        with self.conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_lock(%s)", (MARKET_DATA_ADVISORY_LOCK_KEY,))
            cur.execute(
                """
                UPDATE market_data_maintenance_state
                SET status = 'updating', started_at = NOW(), updated_at = NOW()
                WHERE id = 1 AND owner_token = %s AND status = 'draining'
                """,
                (self.owner_token,),
            )
            if cur.rowcount != 1:
                raise RuntimeError("market-data maintenance ownership changed while draining")
            cur.execute(
                """
                UPDATE support_resistance_materializations
                SET invalidated_at = NOW()
                WHERE invalidated_at IS NULL
                """
            )
            invalidated = cur.rowcount
            cur.execute("UPDATE signal_data_ready SET valid = FALSE WHERE valid AND market = %s", (self.market,))

        backend_path = str(REPO_ROOT / "backend")
        if backend_path not in sys.path:
            sys.path.insert(0, backend_path)
        from src.services.prepared_dataset_service import PreparedDatasetCache

        PreparedDatasetCache().invalidate_all()
        print(
            f"Maintenance window acquired; invalidated {invalidated} support/resistance materializations and PreparedDataset cache.",
            flush=True,
        )

    def _wait_for_strategy_work(self) -> None:
        assert self.conn is not None
        last_counts: tuple[int, int] | None = None
        while True:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                      (SELECT COUNT(*) FROM backtest_jobs WHERE status IN ('queued', 'running')) +
                      (SELECT COUNT(*) FROM signal_scan_runs WHERE status IN ('queued', 'running')),
                      (SELECT COUNT(*) FROM research_experiments WHERE status NOT IN (
                        'completed', 'partially_failed', 'failed', 'cancelled'
                      ))
                    """
                )
                counts = tuple(int(value) for value in cur.fetchone())
            if counts == (0, 0):
                return
            if counts != last_counts:
                print(
                    f"Draining strategy work: backtest_jobs={counts[0]} research_experiments={counts[1]}",
                    flush=True,
                )
                last_counts = counts
            time.sleep(2)

    def _publish(self):
        if not self.publication:
            return
        if __package__:
            from . import signal_market_state as state
            from .sync_stock_baskets import sync_baskets
        else:
            import signal_market_state as state
            from sync_stock_baskets import sync_baskets
        start, end, scheduled = self.publication
        state.publish_ready(self.database_url, self.market, start, end, connection=self.conn)
        if scheduled:
            state.require_sessions(self.database_url, self.market, start, end,
                                   published=True, connection=self.conn)
        latest = self.conn.execute("""SELECT max(session_date) FROM signal_data_ready
            WHERE market=%s AND valid""", (self.market,)).fetchone()[0]
        if latest is None or latest < start:
            raise ValueError("No verified session for basket publication")
        sync_baskets(self.conn, self.market, latest, "daily" if scheduled else "maintenance")

    def succeed(self, *, validation_scope: str = 'full', quality_report: dict | None = None) -> None:
        global MAINTENANCE_OWNER_TOKEN
        if validation_scope != self.validation_scope:
            raise ValueError('Completion scope must match the maintenance scope')
        from src.services.market_data_maintenance_service import validate_quality_report, compact_quality_report
        validate_quality_report(validation_scope, quality_report)
        self.quality_report = compact_quality_report(quality_report)
        assert self.conn is not None
        with self.conn.transaction():
            self._publish()
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE market_data_maintenance_state
                    SET status = 'ready', owner_token = NULL, finished_at = NOW(),
                        error_message = NULL, updated_at = NOW(), validation_scope = %s, quality_report = %s
                    WHERE id = 1 AND owner_token = %s
                    """,
                    (validation_scope, Jsonb(json.loads(json.dumps(self.quality_report, default=str))), self.owner_token),
                )
                if cur.rowcount != 1:
                    raise RuntimeError("market-data maintenance ownership changed before completion")
        self.closed = True
        MAINTENANCE_OWNER_TOKEN = None
        self.conn.close()

    def fail_if_open(self) -> None:
        global MAINTENANCE_OWNER_TOKEN

        if self.closed or self.conn is None or self.conn.closed:
            return
        from src.services.market_data_maintenance_service import compact_quality_report
        report = compact_quality_report(self.quality_report) if self.quality_report else {}
        try:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE market_data_maintenance_state
                    SET status = 'failed', owner_token = NULL, finished_at = NOW(),
                        error_message = %s, updated_at = NOW(), validation_scope = %s, quality_report = %s
                    WHERE id = 1 AND owner_token = %s
                    """,
                    (
                        self.error_message[:2000],
                        self.validation_scope,
                        Jsonb(json.loads(json.dumps(report, default=str))),
                        self.owner_token,
                    ),
                )
        finally:
            self.closed = True
            MAINTENANCE_OWNER_TOKEN = None
            self.conn.close()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run the daily market-data flow: security master, SIC/ticker events, EOD gaps, "
            "VWAP, corporate actions, adjusted prices, short interest, daily features, "
            "then read-only integrity checks."
        )
    )
    parser.add_argument('--validation-scope', choices=('full', 'forward_only'), default='full',
        help='forward_only repairs and certifies FA research inputs only; BA and signal readiness remain unverified.')
    parser.add_argument(
        "--start-date",
        default=None,
        help="Optional inclusive start date in YYYY-MM-DD format.",
    )
    parser.add_argument(
        "--end-date",
        default=None,
        help="Optional inclusive end date in YYYY-MM-DD format.",
    )
    parser.add_argument(
        "--lookback-days",
        type=int,
        default=14,
        help=(
            "Rolling calendar-day window to rescan when the database is already current. "
            "Defaults to 14."
        ),
    )
    parser.add_argument(
        "--cutoff-hour-ny",
        type=int,
        default=20,
        help=(
            "Before this New York hour, default end_date becomes the previous calendar day. "
            "Defaults to 20."
        ),
    )
    parser.add_argument(
        "--database-url",
        default=os.getenv("DATABASE_URL") or os.getenv("SQLALCHEMY_DATABASE_URL"),
        help="Override DATABASE_URL / SQLALCHEMY_DATABASE_URL from the environment.",
    )
    parser.add_argument(
        "--skip-security-master",
        action="store_true",
        help="Skip the instrument and symbol-history refresh.",
    )
    parser.add_argument(
        "--skip-sic",
        action="store_true",
        help="Skip SIC/reference-detail enrichment.",
    )
    parser.add_argument(
        "--skip-ticker-events",
        action="store_true",
        help="Skip raw ticker-event sync and safe identity repair.",
    )
    parser.add_argument(
        "--skip-vwap",
        action="store_true",
        help="Skip filling null eod_bars.vwap values.",
    )
    parser.add_argument(
        "--skip-short-interest",
        action="store_true",
        help="Skip the short-interest fact refresh.",
    )
    parser.add_argument(
        "--full-reference-refresh",
        action="store_true",
        help="Refresh all SIC and ticker-event candidates instead of only stale rows.",
    )
    parser.add_argument(
        "--skip-features",
        action="store_true",
        help="Only fill eod_bars and skip daily_features refresh.",
    )
    parser.add_argument(
        "--skip-adjustments",
        action="store_true",
        help="Skip recomputing adjusted OHLC prices after the EOD sync step.",
    )
    parser.add_argument(
        "--skip-corporate-actions",
        action="store_true",
        help="Skip syncing corporate actions after the EOD sync step.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect the eod gap-fill step without writing rows.",
    )
    parser.add_argument(
        "--skip-quality-check",
        action="store_true",
        help="Skip the final read-only market-data integrity gate.",
    )
    parser.add_argument(
        "--strict-quality-check",
        action="store_true",
        help="Treat quality-check warnings as failures.",
    )
    return parser.parse_args()


def _psycopg_dsn(url: str) -> str:
    normalized = url.replace("postgresql+psycopg://", "postgresql://", 1)
    return normalized.replace("postgresql+psycopg2://", "postgresql://", 1)


def _parse_date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _default_end_date(cutoff_hour_ny: int) -> date:
    now_ny = datetime.now(NEW_YORK)
    if now_ny.hour >= cutoff_hour_ny:
        return now_ny.date()
    return now_ny.date() - timedelta(days=1)


def _load_latest_coverage(database_url: str) -> CoverageWindow:
    with psycopg.connect(_psycopg_dsn(database_url)) as conn:
        with conn.cursor() as cur:
            cur.execute(LATEST_COVERAGE_SQL)
            latest_eod_date, latest_feature_date = cur.fetchone()
    return CoverageWindow(
        latest_eod_date=latest_eod_date,
        latest_feature_date=latest_feature_date,
    )


def _resolve_date_range(
    args: argparse.Namespace,
    coverage: CoverageWindow,
) -> tuple[date, date, str]:
    if args.lookback_days < 1:
        raise SystemExit("--lookback-days must be >= 1")

    end_date = _parse_date(args.end_date) or _default_end_date(args.cutoff_hour_ny)
    start_date = _parse_date(args.start_date)

    if start_date is not None:
        reason = "explicit date range"
    else:
        catchup_candidates: list[date] = []
        if coverage.latest_eod_date is not None and coverage.latest_eod_date < end_date:
            catchup_candidates.append(coverage.latest_eod_date + timedelta(days=1))
        if coverage.latest_feature_date is not None and coverage.latest_feature_date < end_date:
            catchup_candidates.append(coverage.latest_feature_date + timedelta(days=1))

        if catchup_candidates:
            start_date = min(min(catchup_candidates), end_date - timedelta(days=args.lookback_days - 1))
            reason = "catching up from the earliest missing table coverage"
        else:
            start_date = end_date - timedelta(days=args.lookback_days - 1)
            reason = "database looks current; rescanning the rolling lookback window"

    if start_date > end_date:
        raise SystemExit("start date must be on or before end date")
    return start_date, end_date, reason


def _run_step(
    step_name: str,
    script_path: Path,
    script_args: list[str],
    *,
    database_url: str,
) -> None:
    command = [sys.executable, str(script_path), *script_args]
    printable = " ".join(command)
    env = os.environ.copy()
    env["DATABASE_URL"] = database_url
    # This maintenance pipeline never needs the paper-trading runtime. Keep
    # both controls explicitly disabled for every child even if a developer's
    # shell or .env enables them for the backend application.
    env["PAPER_TRADING_SCHEDULER_ENABLED"] = "false"
    env["PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS"] = "false"
    if MAINTENANCE_OWNER_TOKEN is not None:
        env["MARKET_DATA_MAINTENANCE_OWNER"] = MAINTENANCE_OWNER_TOKEN
    print(f"\n[{step_name}] {printable}", flush=True)
    started = time.perf_counter()
    status = "failed"
    try:
        result = subprocess.run(command, cwd=REPO_ROOT, env=env, check=True, stderr=subprocess.PIPE, text=True)
        if isinstance(result.stderr, str) and result.stderr:
            print(redact_error(result.stderr), file=sys.stderr, flush=True)
        status = "completed"
    except subprocess.CalledProcessError as exc:
        detail = redact_error(exc.stderr or "child exited without an error message")
        raise RuntimeError(f"step={step_name} exit={exc.returncode}: {detail[-1200:]}") from None
    finally:
        print(f"[{step_name}] status={status} elapsed_seconds={time.perf_counter() - started:.3f}", flush=True)


def redact_error(message: str) -> str:
    for key, value in os.environ.items():
        if value and len(value) > 4 and any(name in key.upper() for name in ("TOKEN", "SECRET", "PASSWORD", "API_KEY", "DATABASE_URL")):
            message = message.replace(value, "[REDACTED]")
    message = re.sub(r"postgres(?:ql)?(?:\+\w+)?://[^\s'\"]+", "[REDACTED_DATABASE]", message)
    return re.sub(r"(?i)(apiKey=)[^&\s'\"]+", r"\1[REDACTED]", message)


def _run_adjusted_price_refresh(shared_args: list[str], *, database_url: str, validation_scope: str = 'full') -> None:
    if validation_scope == 'full':
        _run_step(
            "check-corporate-action-resolutions",
            REPO_ROOT / "backend" / "utils" / "resolve_corporate_actions.py",
            ["--require-resolved"],
            database_url=database_url,
        )
    adjustment_script = REPO_ROOT / "backend" / "utils" / "backfill_adjusted_prices.py"
    _run_step(
        "refresh-adjusted-prices",
        adjustment_script,
        [*shared_args, '--validation-scope', validation_scope],
        database_url=database_url,
    )


def _run_corporate_action_sync(shared_args: list[str], *, database_url: str) -> None:
    action_script = REPO_ROOT / "backend" / "utils" / "backfill_corporate_actions.py"
    _run_step(
        "sync-corporate-actions",
        action_script,
        shared_args,
        database_url=database_url,
    )


class MarketDataQualityError(RuntimeError):
    def __init__(self, report):
        self.report = report
        super().__init__(f"Market quality {report['status']} for {report['validation_scope']}; global full {report['global_full']['status']}")


def _run_quality_check(database_url: str, as_of_date: date | None, *, strict: bool, validation_scope: str = 'full', market: str = 'US') -> dict:
    try:
        from .check_market_data_quality import run_checks, print_text, should_fail
    except ImportError:
        from check_market_data_quality import run_checks, print_text, should_fail
    started = time.perf_counter()
    status = 'failed'
    try:
        with psycopg.connect(_psycopg_dsn(database_url)) as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            report = run_checks(conn, as_of_date=as_of_date, market=market, validation_scope=validation_scope)
        print_text(report)
        # Persisted singleton evidence is deliberately compact; retain the full
        # selected/global audit in the maintenance log, including failures.
        print(json.dumps(report, default=str, ensure_ascii=False), flush=True)
        if should_fail(report, strict=strict):
            raise MarketDataQualityError(report)
        status = 'completed'
        return report
    finally:
        print(f"[check-market-data-quality] status={status} elapsed_seconds={time.perf_counter() - started:.3f}", flush=True)


def _run_script(
    step_name: str,
    filename: str,
    script_args: list[str],
    *,
    database_url: str,
) -> None:
    _run_step(
        step_name,
        REPO_ROOT / "backend" / "utils" / filename,
        script_args,
        database_url=database_url,
    )


def main() -> None:
    load_dotenv(REPO_ROOT / ".env")
    args = parse_args()

    if not args.database_url:
        raise SystemExit("Missing DATABASE_URL or SQLALCHEMY_DATABASE_URL")

    initial_coverage = _load_latest_coverage(args.database_url)
    start_date, end_date, reason = _resolve_date_range(args, initial_coverage)

    print(
        "Resolved backfill window:",
        flush=True,
    )
    print(
        f"  start_date={start_date} end_date={end_date} reason={reason}",
        flush=True,
    )
    print(
        "Current coverage before run:",
        flush=True,
    )
    print(
        f"  latest_eod_date={initial_coverage.latest_eod_date} "
        f"latest_feature_date={initial_coverage.latest_feature_date}",
        flush=True,
    )

    if args.skip_quality_check and not args.dry_run:
        raise SystemExit("--skip-quality-check is only allowed with --dry-run")

    maintenance = None if args.dry_run else MaintenanceWindow(args.database_url, market="US", validation_scope=args.validation_scope)
    try:
        if maintenance is not None:
            maintenance.start()
        shared_args = [
            "--start-date",
            start_date.isoformat(),
            "--end-date",
            end_date.isoformat(),
        ]

        if args.dry_run:
            print("\nDry run: security-master sync is skipped because it has no dry-run mode.", flush=True)
        elif args.skip_security_master:
            print("\nSkipping security-master sync by request.", flush=True)
        else:
            _run_script(
                "sync-security-master",
                "backfill_instruments_and_symbol.py",
                [],
                database_url=args.database_url,
            )

        reference_args: list[str] = []
        if args.full_reference_refresh:
            reference_args.append("--full-refresh")
        if args.dry_run:
            reference_args.append("--dry-run")

        if args.skip_sic:
            print("\nSkipping SIC enrichment by request.", flush=True)
        else:
            _run_script(
                "sync-sic-reference",
                "backfill_sic_from_massive.py",
                reference_args,
                database_url=args.database_url,
            )

        if args.skip_ticker_events:
            print("\nSkipping ticker-event sync by request.", flush=True)
        else:
            _run_script(
                "sync-ticker-events",
                "backfill_ticker_events_from_massive.py",
                reference_args,
                database_url=args.database_url,
            )

        eod_args = [
            *shared_args,
            "--refresh-existing",
            "--skip-security-master",
            "--skip-features",
            "--skip-adjustments",
            "--skip-corporate-actions",
        ]
        if args.dry_run:
            eod_args.append("--dry-run")
        _run_script(
            "fill-eod-gaps",
            "backfill_missing_eod_from_massive.py",
            eod_args,
            database_url=args.database_url,
        )

        if args.skip_vwap:
            print("\nSkipping VWAP enrichment by request.", flush=True)
        else:
            vwap_args = [*shared_args]
            if args.dry_run:
                vwap_args.append("--dry-run")
            _run_script(
                "fill-vwap-gaps",
                "backfill_vwap_from_massive.py",
                vwap_args,
                database_url=args.database_url,
            )

        if args.dry_run:
            print(
                "\nDry run enabled; skipping corporate-action, adjusted-price, and daily_features refresh because no EOD rows were written.",
                flush=True,
            )
        elif args.skip_corporate_actions:
            print("\nSkipping corporate-action sync by request.", flush=True)
        else:
            _run_corporate_action_sync(shared_args, database_url=args.database_url)

        if args.dry_run:
            pass
        elif args.skip_adjustments:
            print("\nSkipping adjusted-price refresh by request.", flush=True)
        else:
            _run_adjusted_price_refresh(shared_args, database_url=args.database_url, validation_scope=args.validation_scope)

        if args.skip_short_interest:
            print("\nSkipping short-interest sync by request.", flush=True)
        else:
            short_args = ["--end-date", end_date.isoformat()]
            # Settlement reports are published after their trade dates.
            if args.start_date and os.getenv("QUANT_WINDOWS_MARKET") != "US":
                short_args[0:0] = ["--start-date", start_date.isoformat()]
            else:
                short_args.extend(["--lookback-days", "60"])
            if args.dry_run:
                short_args.append("--dry-run")
            _run_script(
                "sync-short-interest",
                "backfill_short_interest_from_massive.py",
                short_args,
                database_url=args.database_url,
            )

        if args.dry_run:
            pass
        elif args.skip_features:
            print("\nSkipping daily_features refresh by request.", flush=True)
        else:
            feature_script = REPO_ROOT / "backend" / "utils" / "backfill_daily_features.py"
            _run_step(
                "refresh-daily-features",
                feature_script,
                [*shared_args, "--market", "US", "--repair-stale"],
                database_url=args.database_url,
            )

        final_coverage = _load_latest_coverage(args.database_url)
        print("\nCoverage after run:", flush=True)
        print(
            f"  latest_eod_date={final_coverage.latest_eod_date} "
            f"latest_feature_date={final_coverage.latest_feature_date}",
            flush=True,
        )
        if args.skip_quality_check:
            print("Skipping market-data quality check by request.", flush=True)
        else:
            quality_report = _run_quality_check(
                args.database_url,
                end_date,
                strict=args.strict_quality_check,
                validation_scope=args.validation_scope,
            )
        if maintenance is not None:
            try:
                from .signal_market_state import sync_us_calendar
            except ImportError:
                from signal_market_state import sync_us_calendar
            scheduled = os.getenv("QUANT_WINDOWS_MARKET") == "US"
            try:
                sync_us_calendar(args.database_url)
            except (ValueError, OSError) as exc:
                if scheduled:
                    raise
                print(f"Signal calendar unavailable: {type(exc).__name__}; retention will wait.", flush=True)
            if args.validation_scope == 'full' and not args.skip_features and not args.skip_adjustments and not args.skip_corporate_actions and not args.skip_quality_check:
                if scheduled:
                    from backend.utils.signal_market_state import require_sessions
                    require_sessions(args.database_url, "US", start_date, end_date)
                maintenance.publication = (start_date, end_date, scheduled)
            maintenance.succeed(validation_scope=args.validation_scope, quality_report=quality_report)
    except (Exception, SystemExit) as exc:
        if maintenance is not None:
            if isinstance(exc, MarketDataQualityError):
                maintenance.quality_report = exc.report
            maintenance.error_message = redact_error(f"US {start_date}..{end_date}: {type(exc).__name__}: {exc}")
        raise
    finally:
        if maintenance is not None:
            maintenance.fail_if_open()


if __name__ == "__main__":
    main()
