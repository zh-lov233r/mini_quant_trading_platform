"""Resolve conservative listing dates and dated ticker evidence from Massive snapshots."""
from collections import defaultdict
from datetime import date, timedelta


def same_security(item, observation):
    if not observation or observation["status"] != 200 or observation["symbol"] != observation["ticker"]:
        return False
    if not item["share_class_figi"] or observation["share_class_figi"] != item["share_class_figi"]:
        return False
    if item["cik"] and observation["cik"]:
        return item["cik"] == observation["cik"]
    return bool(item["composite_figi"]) and item["composite_figi"] == observation["composite_figi"]


def listing_date(item, observations, first_bar):
    """Require independent dates. A price sets an upper bound, never the listing date."""
    if item["listed_at"] or not first_bar:
        return None
    days = set()
    listings = set()
    for row in observations:
        if same_security(item, row) and row["list_date"]:
            day = date.fromisoformat(row["date"])
            listed = date.fromisoformat(row["list_date"])
            if listed > day or listed > first_bar or (item["delisted_at"] and listed > item["delisted_at"]):
                return None
            days.add(day)
            listings.add(listed)
    if len(days) >= 2 and len(listings) == 1:
        return listings.pop()
    return None


def review_events(item, events, intervals, panel, sessions):
    """Return event decisions and interval edits. Leave uncertain boundaries unresolved."""
    decisions, edits = {}, {}
    grouped = defaultdict(list)
    for event in events:
        grouped[event["event_date"]].append(event)

    def confirmed(symbol, day, exchange):
        row = panel.get((symbol, str(day)))
        return same_security(item, row) and row["primary_exchange"] == exchange

    previous = None
    for day, group in sorted(grouped.items()):
        before, previous = previous, None
        if len(group) != 1:
            continue
        event = group[0]
        symbol, exchange = event["ticker"], event["exchange"]
        if (event["share_class_figi"] != item["share_class_figi"]
                or event["composite_figi"] != item["composite_figi"]
                or not confirmed(symbol, day, exchange)):
            continue
        previous = event
        current = next((h for h in intervals if h["valid_from"] <= day <= (h["valid_to"] or date.max)), None)
        if not current or current["symbol"] != symbol or current["exchange"] != exchange:
            continue
        prior = sessions.get(day, day - timedelta(days=1))
        if current["valid_from"] == day:
            if current["valid_from_precision"] == "exact" or current["source"] == "massive":
                decisions[event["id"]] = "applied"
                if current["valid_from_precision"] != "exact":
                    edits[current["id"]] = {"exact": True}
        elif (current["valid_from"] <= prior and confirmed(symbol, prior, exchange)
              and (not before or before["ticker"] == symbol)):
            decisions[event["id"]] = "rejected"
        # Split an estimated interval only between two confirmed changes on the same venue.
        if (not before or before["ticker"] == symbol or before["exchange"] != exchange
                or day not in sessions or not confirmed(before["ticker"], prior, exchange)
                or confirmed(symbol, prior, exchange)):
            continue
        start, end = before["event_date"], day - timedelta(days=1)
        old = next((h for h in intervals if h["valid_from"] <= start <= end <= (h["valid_to"] or date.max)), None)
        if (not old or old["source"] != "massive" or old["valid_from_precision"] == "exact"
                or old["exchange"] != exchange or old["symbol"] != symbol or old["id"] in edits
                or (old != current and old["valid_to"] != end)
                or (old != current and event["id"] not in decisions)):
            continue
        edits[old["id"]] = {"symbol": before["ticker"], "start": start, "end": end}
        decisions[before["id"]] = decisions[event["id"]] = "applied"
    return decisions, edits
