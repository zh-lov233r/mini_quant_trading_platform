import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from backend.utils import backfill_corporate_actions as backfill
from backend.utils import run_daily_market_backfill as maintenance
from backend.utils.backfill_corporate_actions import _fetch_page, _safe_url


class _ResponseContext:
    def __init__(self, *, payload=None, error=None):
        self.payload = payload
        self.error = error
        self.status = 200
        self.reason = "OK"

    async def __aenter__(self):
        if self.error:
            raise self.error
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False

    async def json(self):
        return self.payload


class _Session:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = 0

    def get(self, *args, **kwargs):
        self.calls += 1
        return next(self.responses)


class CorporateActionBackfillTest(unittest.IsolatedAsyncioTestCase):
    async def test_sync_retains_observations_and_reports_unresolved_groups(self):
        split = {"id": "split-1", "ticker": "TEST", "execution_date": "2024-01-03",
                 "split_from": 1, "split_to": 2}
        dividend = {"id": "dividend-1", "ticker": "TEST", "ex_dividend_date": "2024-01-04",
                    "cash_amount": .2}

        async def pages(session, url, params):
            yield [split if url == backfill.SPLITS_URL else dividend]

        connection = MagicMock()
        connection.__enter__.return_value = connection
        issue = {"error_code": "corporate_action_resolution_required", "instrument_id": 1,
                 "ex_date": "2020-01-02"}
        with patch.object(backfill, "load_dotenv"), \
                patch.object(backfill, "parse_args", return_value=SimpleNamespace(
                    database_url="postgresql://local/test", start_date="2024-01-02", end_date="2024-01-05")), \
                patch.object(backfill, "require_market_data_maintenance_owner"), \
                patch.dict("os.environ", {"MASSIVE_API_KEY": "test-key"}), \
                patch.object(backfill.psycopg, "connect", return_value=connection), \
                patch.object(backfill, "_load_common_stock_symbols", return_value={"TEST"}), \
                patch.object(backfill, "_lookup_instrument_id", return_value=(1, "resolved")), \
                patch.object(backfill.aiohttp, "ClientSession"), \
                patch.object(backfill, "_fetch_all", side_effect=pages), \
                patch.object(backfill, "inspect_corporate_actions", return_value={"issues": [issue]}), \
                patch("builtins.print") as output:
            await backfill.main()

        cursor = connection.cursor.return_value.__enter__.return_value
        self.assertEqual([call.args[1]["vendor_event_id"] for call in cursor.execute.call_args_list],
                         ["split-1", "dividend-1"])
        self.assertEqual(connection.commit.call_count, 2)
        rendered = " ".join(str(call.args[0]) for call in output.call_args_list)
        self.assertIn("corporate_action_resolution_required", rendered)
        self.assertIn("Fetched=2 upserted=2", rendered)

    def test_full_resolution_failure_still_stops_before_adjusted_price_writes(self):
        with patch.object(maintenance, "_run_step", side_effect=RuntimeError("unresolved groups")) as step:
            with self.assertRaisesRegex(RuntimeError, "unresolved groups"):
                maintenance._run_adjusted_price_refresh([], database_url="postgresql://local/test")
        step.assert_called_once_with("check-corporate-action-resolutions",
            maintenance.REPO_ROOT / "backend" / "utils" / "resolve_corporate_actions.py",
            ["--require-resolved"], database_url="postgresql://local/test")

    async def test_transient_timeout_is_retried(self):
        session = _Session(
            [
                _ResponseContext(error=asyncio.TimeoutError()),
                _ResponseContext(payload={"results": [{"id": "ok"}]}),
            ]
        )

        with patch(
            "backend.utils.backfill_corporate_actions.asyncio.sleep",
            new=AsyncMock(),
        ):
            payload = await _fetch_page(
                session,
                "https://api.massive.com/v3/reference/dividends?apiKey=secret",
                None,
            )

        self.assertEqual(payload["results"], [{"id": "ok"}])
        self.assertEqual(session.calls, 2)

    def test_safe_url_removes_query_credentials(self):
        self.assertEqual(
            _safe_url("https://api.massive.com/v3/reference/dividends?apiKey=secret"),
            "https://api.massive.com/v3/reference/dividends",
        )


if __name__ == "__main__":
    unittest.main()
