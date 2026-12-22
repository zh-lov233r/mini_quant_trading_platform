"""Publish reviewed symbol changes in the owning market transaction."""
from collections import defaultdict
from datetime import date

from psycopg.types.json import Jsonb


SYSTEM_POOLS = {"US": "All Common Stock", "CN": "All A Shares (Tushare)"}
DESCRIPTIONS = {
    "US": "系统默认股票组合：当前全部 active US common stocks。",
    "CN": "Tushare 导入的当前正常上市 A 股；仅用于本地研究和回测。",
}


def rename_members(symbols, chains):
    result, changes, seen = [], [], set()
    for old in symbols:
        chain = chains.get(old, [])
        new = chain[-1]["successor"] if chain else old
        if new not in seen:
            result.append(new)
            seen.add(new)
        changes.extend(chain)
    return result, changes


def verified_chains(records, active):
    """Only a single, ordered path for the same issue may reach the active symbol."""
    paths = defaultdict(list)
    for record in records:
        paths[record["symbol"]].append(record)
    chains = {}
    for origin in paths:
        symbol, chain, visited = origin, [], set()
        while symbol in paths:
            options = paths[symbol]
            if len(options) != 1 or symbol in visited:
                break
            step = options[0]
            if chain and (chain[-1]["instrument_id"] != step["instrument_id"]
                          or chain[-1]["effective"] >= step["effective"]):
                break
            visited.add(symbol)
            chain.append(step)
            symbol = step["successor"]
        else:
            if chain and active.get(symbol) == chain[-1]["instrument_id"]:
                chains[origin] = chain
    return chains


def reviewed_chains(conn, market, through, active):
    rows = conn.execute("""
        SELECT r.instrument_id,r.symbol,r.successor,r.starts_on,r.evidence
        FROM market_lifecycle_reviews r JOIN instruments i ON i.id=r.instrument_id
        WHERE r.kind='rename' AND i.share_class_figi=r.share_class_figi
          AND i.locale=%s AND r.starts_on<=%s AND (r.ends_on IS NULL OR r.ends_on >= %s)
          AND EXISTS (SELECT 1 FROM symbol_history h WHERE h.instrument_id=i.id
              AND h.is_primary AND h.symbol=r.symbol AND h.valid_to=r.starts_on-1)
          AND EXISTS (SELECT 1 FROM symbol_history h WHERE h.instrument_id=i.id
              AND h.is_primary AND h.symbol=r.successor AND h.valid_from=r.starts_on
              AND h.valid_from_precision='exact')
          AND NOT EXISTS (SELECT 1 FROM symbol_history h WHERE h.instrument_id<>i.id
              AND h.symbol IN (r.symbol,r.successor) AND h.source IS DISTINCT FROM 'superseded_estimate')
          AND NOT EXISTS (SELECT 1 FROM instruments x WHERE x.id<>i.id
              AND x.ticker_canonical IN (r.symbol,r.successor))
          AND NOT EXISTS (SELECT 1 FROM corporate_actions a WHERE a.instrument_id=i.id
              AND a.action_type='merger' AND a.ex_date=r.starts_on)
          AND NOT EXISTS (SELECT 1 FROM market_lifecycle_reviews m WHERE m.instrument_id=i.id
              AND m.kind='merger_pending' AND m.starts_on<=r.starts_on
              AND (m.ends_on IS NULL OR m.ends_on>=r.starts_on))
        ORDER BY r.starts_on,r.instrument_id
    """, (market.lower(), through, through))
    return verified_chains([dict(instrument_id=i, symbol=old, successor=new,
                                 effective=d.isoformat(), evidence=source)
                            for i, old, new, d, source in rows], active)


def sync_baskets(conn, market: str, through: date, source: str):
    """Call inside an explicit transaction with the maintenance lock held."""
    name = SYSTEM_POOLS[market]
    rows = conn.execute("""
        SELECT ticker_canonical,id FROM instruments
        WHERE is_active AND asset_type='CS' AND market='stocks' AND locale=%s
          AND ticker_canonical IS NOT NULL AND (locale<>'cn' OR vendor_source='tushare')
        ORDER BY ticker_canonical
    """, (market.lower(),)).fetchall()
    active = dict(rows)
    if not active or len(active) != len(rows):
        raise ValueError(f"{market} empty or ambiguous default basket")
    chains = reviewed_chains(conn, market, through, active)
    conn.execute("""INSERT INTO stock_baskets(name,description,symbols,status)
                    VALUES (%s,%s,%s,'active') ON CONFLICT(name) DO NOTHING""",
                 (name, DESCRIPTIONS[market], Jsonb(list(active))))
    changed = 0
    for identity, title, symbols, status in conn.execute(
            "SELECT id,name,symbols,status FROM stock_baskets ORDER BY id FOR UPDATE").fetchall():
        if title in SYSTEM_POOLS.values() and title != name:
            continue
        if not isinstance(symbols, list) or any(not isinstance(s, str) or not s.strip() for s in symbols):
            raise ValueError(f"Invalid members in basket {identity}")
        updated, changes = rename_members(symbols, chains)
        if title == name:
            updated = list(active)
            if status != 'active':
                raise ValueError(f"Check ownership of reserved basket {name}")
        elif not changes:
            continue
        if symbols == updated:
            continue
        conn.execute("UPDATE stock_baskets SET symbols=%s,updated_at=clock_timestamp() WHERE id=%s",
                     (Jsonb(updated), identity))
        conn.execute("""INSERT INTO stock_basket_changes
            (basket_id, market, through_date, trigger_source, previous_symbols, next_symbols, renames)
            VALUES (%s,%s,%s,%s,%s,%s,%s)""",
            (identity,market,through,source,Jsonb(symbols),Jsonb(updated),Jsonb(changes)))
        changed += 1
    return changed
