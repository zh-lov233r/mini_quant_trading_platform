"""Reviewed USD corporate exits. Match historical share classes, never local numeric IDs."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from math import isfinite
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class Merger:
    symbol: str
    figi: str
    last_trade: date
    effective: date
    consideration: float  # USD per share for cash, successor shares per share for stock.
    source: str
    successor: str | None = None
    successor_figi: str | None = None
    cash_component: float = 0.0
    otc_quote: tuple[str, float, str] | None = None  # Same shares, symbol / raw open / evidence.
    successor_quote: tuple[float, str] | None = None  # Verified historical unit and first tradable open.


REVIEWED_MERGERS = (
    Merger("ARQL", "BBG001S91TD8", date(2020, 1, 15), date(2020, 1, 16), 20.0,
           "https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2020-6"),
    Merger("CY", "BBG001S5XYK2", date(2020, 4, 15), date(2020, 4, 16), 23.85,
           "https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2020-64"),
    Merger("TECD", "BBG001S5WMD7", date(2020, 6, 29), date(2020, 6, 30), 145.0,
           "https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2020-31"),
    Merger("CXO", "BBG001ST88V3", date(2021, 1, 15), date(2021, 1, 19), 1.46,
           "https://www.sec.gov/Archives/edgar/data/1163165/000110465921004775/tm211520d4_8k.htm",
           "COP", "BBG001S5TZM2"),
    # The deal closed July 21. The newly issued ADSs began trading July 22.
    # Two 2021 ADSs represent one current share ($116.30 per current share).
    Merger("ALXN", "BBG001S8QH49", date(2021, 7, 20), date(2021, 7, 22), 2.1243,
           "https://www.sec.gov/Archives/edgar/data/899866/000110465921094624/tm2122733d25_8k.htm",
           "AZN", "BBG001SB80N8", cash_component=60.,
           successor_quote=(58.15, "https://query1.finance.yahoo.com/v8/finance/chart/AZN"
                            "?period1=1626739200&period2=1627084800&interval=1d")),
    Merger("MXIM", "BBG001S5TGX2", date(2021, 8, 25), date(2021, 8, 26), 0.63,
           "https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2021-172",
           "ADI", "BBG001S5ND38"),
    Merger("XLNX", "BBG001S62S63", date(2022, 2, 11), date(2022, 2, 14), 1.7234,
           "https://www.sec.gov/Archives/edgar/data/2488/000000248822000031/amd-20220214.htm",
           "AMD", "BBG001S5NN36"),
    Merger("ARNA", "BBG001SD2S95", date(2022, 3, 10), date(2022, 3, 11), 100,
           "https://www.sec.gov/Archives/edgar/data/78003/000007800322000098/pfe-10022022xex99.htm"),
    Merger("CONE", "BBG0038V5TY0", date(2022, 3, 24), date(2022, 3, 25), 90.50,
           "https://www.sec.gov/Archives/edgar/data/1553023/000110465922038090/tm229713d1_ex99-1.htm"),
    Merger("ZNGA", "BBG001T24RN2", date(2022, 5, 20), date(2022, 5, 23), 0.0406,
           "https://www.sec.gov/Archives/edgar/data/1439404/000119312522156900/d303776d8k.htm",
           "TTWO", "BBG001S9TN41", 3.50),
    Merger("CERN", "BBG001S5PNR8", date(2022, 6, 7), date(2022, 6, 8), 95,
           "https://www.sec.gov/Archives/edgar/data/1341439/000119312522169835/d290344d8k.htm"),
    Merger("CTXS", "BBG001S8M834", date(2022, 9, 29), date(2022, 9, 30), 104,
           "https://www.sec.gov/Archives/edgar/data/877890/000119312522256805/d393433d8k.htm"),
    Merger("AVLR", "BBG001ST4703", date(2022, 10, 18), date(2022, 10, 19), 93.50,
           "https://www.sec.gov/Archives/edgar/data/1348036/000119312522265324/d229813dex991.htm"),
    Merger("TWTR", "BBG001T35PT7", date(2022, 10, 27), date(2022, 10, 28), 54.20,
           "https://www.sec.gov/Archives/edgar/data/1418091/000119312522272772/d411753d8k.htm"),
    Merger("ZEN", "BBG006BJ1S81", date(2022, 11, 21), date(2022, 11, 22), 77.50,
           "https://www.sec.gov/Archives/edgar/data/1463172/000114036122042681/brhc10044488_8k.htm"),
    Merger("STOR", "BBG00265T6X6", date(2023, 2, 2), date(2023, 2, 3), 32.25,
           "https://www.sec.gov/Archives/edgar/data/1538990/000119312523024224/d404467dex991.htm"),
    Merger("COUP", "BBG001V0GVM2", date(2023, 2, 27), date(2023, 2, 28), 81,
           "https://www.sec.gov/Archives/edgar/data/1385867/000119312523054081/d455192dex991.htm"),
    Merger("MAXR", "BBG00MT6CG16", date(2023, 5, 2), date(2023, 5, 3), 53,
           "https://www.sec.gov/Archives/edgar/data/1121142/000110465923055309/tm2314357d3_ex99-1.htm"),
    Merger("AJRD", "BBG001S5RRJ6", date(2023, 7, 27), date(2023, 7, 28), 58,
           "https://www.sec.gov/Archives/edgar/data/202058/000110465923085075/tm2322078d1_8k.htm"),
    Merger("SGEN", "BBG001S9M4Q6", date(2023, 12, 13), date(2023, 12, 14), 229,
           "https://www.sec.gov/Archives/edgar/data/78003/000119312523295562/d612444dex991.htm"),
    Merger("IMGN", "BBG001S6CTN1", date(2024, 2, 9), date(2024, 2, 12), 31.26,
           "https://www.sec.gov/Archives/edgar/data/1551152/000155115224000040/abbv-20240930.htm"),
    Merger("KRTX", "BBG00NN875H9", date(2024, 3, 15), date(2024, 3, 18), 330,
           "https://www.sec.gov/Archives/edgar/data/14272/000001427225000039/bmy-20241231.htm"),
    Merger("SPLK", "BBG001TWMNG3", date(2024, 3, 15), date(2024, 3, 18), 157,
           "https://www.sec.gov/Archives/edgar/data/858877/000119312524070175/d783088d8k.htm"),
    Merger("AYX", "BBG001T9FXC4", date(2024, 3, 18), date(2024, 3, 19), 48.25,
           "https://www.sec.gov/Archives/edgar/data/1689923/000119312524070837/d784352dex991.htm"),
    Merger("PXD", "BBG001S7V1J4", date(2024, 5, 2), date(2024, 5, 3), 2.3234,
           "https://www.sec.gov/Archives/edgar/data/1038357/000119312524130052/d803313d8k.htm",
           "XOM", "BBG001S69V32"),
    Merger("CERE", "BBG00VCYVLJ2", date(2024, 7, 31), date(2024, 8, 1), 45.0,
           "https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2024-358"),
    Merger("MRO", "BBG001S69V69", date(2024, 11, 21), date(2024, 11, 22), 0.255,
           "https://www.sec.gov/Archives/edgar/data/1163165/000110465924122112/tm2428935d2_8k.htm",
           "COP", "BBG001S5TZM2"),
    Merger("SMAR", "BBG00GQK3WC4", date(2025, 1, 21), date(2025, 1, 22), 56.50,
           "https://www.sec.gov/Archives/edgar/data/1366561/000162828025002101/exhibit991-closing8xk.htm"),
    Merger("X", "BBG001S5XL75", date(2025, 6, 17), date(2025, 6, 18), 55,
           "https://www.sec.gov/Archives/edgar/data/1163302/000110465925060674/tm2517314d1_8k.htm"),
    Merger("K", "BBG001S5SJL0", date(2025, 12, 10), date(2025, 12, 11), 83.50,
           "https://www.sec.gov/Archives/edgar/data/55067/000087666125000958/ruleprovisionnotice.htm"),
    # One-for-one continuation. Value at the first vendor identity change, not
    # the July 1 legal reorganization date. Never use a later open to value June 23.
    Merger("XOM", "BBG001S69V32", date(2026, 6, 22), date(2026, 6, 23), 1.0,
           "https://www.sec.gov/Archives/edgar/data/2115436/000119312526292620/d159056ds8pos.htm",
           "XOM", "BBG023CY9NL0"),
    Merger("WBD", "BBG011386VG3", date(2026, 10, 5), date(2026, 10, 6), 31.01666668,
           "https://www.sec.gov/Archives/edgar/data/2041610/000110465926113913/tm2626659d7_ex99-1.htm"),
    Merger("KVUE", "BBG01C79X614", date(2026, 10, 30), date(2026, 11, 2), 0.14625,
           "https://www.sec.gov/Archives/edgar/data/55785/000110465926120990/tm2628636d1_8k.htm",
           "KMB", "BBG001S5SLZ0", 3.50),
    Merger("JNPR", "BBG001SCTT05", date(2025, 7, 1), date(2025, 7, 2), 40.0,
           "https://www.sec.gov/Archives/edgar/data/1645590/000114036125024519/ef20051378_8k.htm"),
    Merger("ANSS", "BBG001S926L8", date(2025, 7, 16), date(2025, 7, 17), 0.3399,
           "https://www.sec.gov/Archives/edgar/data/883241/000114036125026139/ef20051970_8k.htm",
           "SNPS", "BBG001S5VTR8", 199.91),
    Merger("HMSY", "BBG001S6RBS9", date(2021, 3, 31), date(2021, 4, 1), 37.0,
           "https://nasdaqtrader.com/TraderNews.aspx?id=ECA2021-50"),
    Merger("RPAI", "BBG001SNFH93", date(2021, 10, 21), date(2021, 10, 22), 0.623,
           "https://www.sec.gov/Archives/edgar/data/1222840/000110465921128999/tm2130475d5_8k.htm",
           "KRG", "BBG001S64LR3"),
    Merger("SUM", "BBG006K8P6F9", date(2025, 2, 10), date(2025, 2, 11), 52.50,
           "https://www.sec.gov/Archives/edgar/data/876661/000087666125000075/ruleprovisionnotice.htm"),
    # Hudson traded as HSON at settlement. Its later use of STRR is a separate rename.
    Merger("STRR", "BBG001SFBBM2", date(2025, 8, 21), date(2025, 8, 22), 0.23,
           "https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2025-434",
           "HSON", "BBG001SGFTT0"),
    Merger("IPG", "BBG001S6RLK5", date(2025, 11, 26), date(2025, 11, 28), 0.344,
           "https://www.sec.gov/Archives/edgar/data/51644/000119312525300704/d89931d8k.htm",
           "OMC", "BBG001S5VR10"),
    Merger("MCW", "BBG011FS2K56", date(2026, 5, 18), date(2026, 5, 19), 7.0,
           "https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2026-321"),
    # The new common shares retained the ticker, but have a different share-class FIGI.
    Merger("NG", "BBG001S5ZT85", date(2026, 12, 1), date(2026, 12, 2), 1.0,
           "https://www.sec.gov/Archives/edgar/data/1173420/000110465926133121/tm2630730d9_8k12b.htm",
           "NG", "BBG026NQCBB1"),
    # Dayforce traded as DAY, but this feed labels its final bars and positions CDAY.
    Merger("CDAY", "BBG005D7PF43", date(2026, 2, 3), date(2026, 2, 4), 70.0,
           "https://www.sec.gov/Archives/edgar/data/1725057/000114036126003628/ef20064744_8k.htm"),
    Merger("CFLT", "BBG007HWGYS3", date(2026, 3, 16), date(2026, 3, 17), 31.0,
           "https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2026-164"),
    Merger("TERN", "BBG00KK1SJ17", date(2026, 5, 4), date(2026, 5, 5), 53.0,
           "https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2026-286"),
    Merger("EA", "BBG001S5T5C9", date(2026, 8, 4), date(2026, 8, 5), 210.0,
           "https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2026-545"),
    Merger("AVB", "BBG001S7J2H8", date(2026, 8, 14), date(2026, 8, 17), 2.793,
           "https://www.sec.gov/Archives/edgar/data/915912/000110465926097833/tm2623381d1_8k.htm",
           "EQR", "BBG001S723L9"),
    # The legal exchange closed Dec 16. The vendor kept Dec 17–18 under the old FIGI.
    Merger("SYY", "BBG001S5WJS8", date(2026, 12, 18), date(2026, 12, 21), 1.0,
           "https://www.sec.gov/Archives/edgar/data/2134688/000110465926137625/tm2631345d27_8k12b.htm",
           "SYY", "BBG025NYZ837"),
)
# FRC common stock continued OTC under the same CUSIP. The local exchange feed
# stops on April 28. Use the first quoted OTC open only on the transfer date.
REVIEWED_OTC_EXIT = Merger(
    "FRC", "BBG001TG3G38", date(2023, 4, 28), date(2023, 5, 3), 1.0,
    "https://infomemo.theocc.com/infomemos?number=52352",
    otc_quote=("FRCB", 0.396, "https://query1.finance.yahoo.com/v8/finance/chart/FRCB"
               "?period1=1682899200&period2=1683331200&interval=1d"),
)
CASH_REASON = "merger_cash_settlement"
STOCK_REASON = "merger_stock_liquidation"
CORPORATE_EXIT_REASONS = (CASH_REASON, STOCK_REASON, "otc_stock_liquidation")


def _positive(value: Any, field: str) -> float:
    if value is None or not isfinite(float(value)) or float(value) <= 0:
        raise ValueError(f"Missing or invalid merger {field}")
    return float(value)


def load_merger_settlements(db: Session, ids: list[int], start: date, end: date) -> list[dict[str, Any]]:
    """Resolve point-in-time prices once under the market read lock, including cache hits."""
    from src.services.market_lifecycle_service import require_settleable_window
    verified = set()
    events = []
    for term in (*REVIEWED_MERGERS, REVIEWED_OTC_EXIT):
        if not start <= term.effective <= end:
            continue
        rows = list(db.execute(text("""
            SELECT i.id, i.share_class_figi, i.currency, i.delisted_at, h.symbol, b.close_u, b.close_fa
            FROM instruments i
            LEFT JOIN symbol_history h ON h.instrument_id=i.id AND h.is_primary
              AND h.valid_from<=:day AND (h.valid_to IS NULL OR h.valid_to>=:day)
            LEFT JOIN eod_bars b ON b.instrument_id=i.id AND b.dt_ny=:day
            WHERE i.id=ANY(:ids) AND (i.share_class_figi=:figi OR h.symbol=:symbol)
        """), dict(day=term.last_trade, ids=ids, figi=term.figi, symbol=term.symbol)).mappings())
        if not rows:
            continue
        row = rows[0]
        if (len(rows) != 1 or row["share_class_figi"] != term.figi or row["currency"] != "USD"
                or row["symbol"] != term.symbol
                or (row["delisted_at"] is not None and row["delisted_at"] < term.effective
                    and not (term.figi in {"BBG001S69V32", "BBG001S5WJS8"}
                             and row["delisted_at"] == term.last_trade))):
            raise ValueError(f"Unverified merger identity for {term.symbol}")
        # Holdings use the loader's adjusted price units. Never convert the successor
        # using its adjusted open, which can include unrelated later distributions.
        raw = _positive(row["close_u"], f"{term.symbol} final close")
        scale = 1.0 if row["close_fa"] is None else _positive(row["close_fa"], "adjusted close") / raw
        value = term.consideration
        event = dict(date=term.effective.isoformat(), instrument_id=int(row["id"]),
                     symbol=term.symbol, kind="stock" if term.successor else "cash",
                     source=term.source, consideration=value, price_scale=scale)
        if term.otc_quote:
            ticker, opening, evidence = term.otc_quote
            value = _positive(opening, f"{ticker} OTC open")
            event.update(kind="otc", otc_symbol=ticker, otc_open=opening, price_source=evidence)
        elif term.successor:
            successor = db.execute(text("""
                SELECT i.id, b.open_u FROM instruments i
                JOIN symbol_history h ON h.instrument_id=i.id AND h.is_primary
                  AND h.valid_from<=:day AND (h.valid_to IS NULL OR h.valid_to>=:day)
                JOIN eod_bars b ON b.instrument_id=i.id AND b.dt_ny=:day
                WHERE i.share_class_figi=:figi AND h.symbol=:symbol AND i.currency='USD'
            """), dict(day=term.effective, figi=term.successor_figi, symbol=term.successor)).mappings().one_or_none()
            if successor is None:
                if term.successor_quote is None:
                    raise ValueError(f"Missing verified merger open for {term.successor} on {term.effective}")
                opening, event["price_source"] = term.successor_quote
                event["successor_figi"] = term.successor_figi
            else:
                opening = _positive(successor["open_u"], f"{term.successor} open")
                if term.successor_quote and abs(opening - term.successor_quote[0]) > 1e-6:
                    raise ValueError(f"Historical successor quote disagrees for {term.successor} on {term.effective}")
                event["successor_id"] = int(successor["id"])
            value *= opening
            event.update(successor=term.successor, successor_open=opening)
        if term.cash_component:
            event.update(kind="mixed", cash_component=term.cash_component * scale)
            value += term.cash_component
        event["price"] = _positive(value * scale, "per-share consideration")
        if not term.otc_quote:
            verified.add((event["instrument_id"], term.symbol, term.figi, term.effective))
        events.append(event)

    require_settleable_window(db, ids, start, end, verified=verified)
    # An unreviewed vendor merger must not be silently interpreted as a worthless delisting.
    known = {(instrument, day.isoformat()) for instrument, _, _, day in verified}
    for instrument_id, day, ticker in db.execute(text("""
        SELECT instrument_id, ex_date, i.ticker_canonical FROM corporate_actions a JOIN instruments i ON i.id=a.instrument_id
        WHERE instrument_id=ANY(:ids) AND action_type='merger' AND ex_date BETWEEN :start AND :end
        ORDER BY ex_date, instrument_id
    """), dict(ids=ids, start=start, end=end)):
        if (instrument_id, day.isoformat()) not in known:
            raise ValueError(f"Merger terms need review for instrument {instrument_id} ({ticker}) on {day}. Verify consideration and price before retrying.")
    return events
