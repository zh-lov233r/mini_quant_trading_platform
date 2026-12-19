# Corporate-action resolution

[中文](corporate-action-resolution.zh-CN.md) · [Documentation](README.md)

Vendor event identity is not economic event identity. `corporate_actions` retains every vendor observation and its payload. Calculations use the shared economic-action resolver; an alias with a different vendor ID must not multiply a split twice. This does not change T-close signals, next-valid-session open fills, transaction costs, or broker state.

## Resolution contract

Groups use stable `instrument_id`, `ex_date` and action family. `split`, `reverse_split` and `stock_dividend` share the split family; cash dividends form a separate family. A single valid source needs no review. Multiple split observations require review, including conflicting ratios and equivalent ratios with different representations. Distinct cash amounts/currencies remain separate additive dividends; repeated cash economics require review rather than automatic merging.

An immutable `corporate_action_resolutions` row binds the full source fingerprint to reviewed canonical actions, their source IDs, reviewer and evidence. Every current source must belong to exactly one canonical event. Separate legitimate same-day events can remain separate. A review can correct a source's economic terms while retaining its original payload. There is no smallest-ID winner and no raw DELETE.

The fingerprint includes source identities, economic fields, dates, vendor IDs and payloads. Source ordering and synchronization timestamps do not affect it. New aliases, changed payloads, changed economics or changed group membership require fresh review; a prior resolution is not silently carried forward. Repeating the same manifest is idempotent. The same fingerprint cannot be overwritten with different review content.

Conflicting same-day `stock_dividend` ratios together with cash can describe mutually exclusive elections. These require **both** families to be explicitly reviewed, including a singleton or unequal cash amount. Both evidence objects must carry the complete combined `joint_source_fingerprint`, `policy: "cash_election"` and the same ISO `policy_authorized_on` date. This policy needs an explicit user choice; the resolver does not choose for the investor. Either family's source change invalidates both. The manifest includes both reviews (or a matching existing counterpart). Ordinary split-plus-cash dates without conflicting stock-dividend alternatives do not require joint review. Keep disclosed approximate entitlements identified as approximate in the evidence.

The same resolver serves adjusted-price rebuilding and unadjusted execution quantity adjustments. Missing schema, unresolved dependencies, stale reviews and invalid economics are structured blocking errors. Vendor ingestion retains observations and reports unresolved groups; the audit report does not fail raw synchronization. This does not certify readiness: the maintenance pipeline enforces the requested resolution scope before adjusted-price writes, and the mandatory final quality gate reports `corporate_action_resolution_issues`. Unresolved groups still block `full` rebuilding and readiness. A reviewed `forward_only` run may exclude proven non-dependencies while retaining their source fingerprints and the failing `global_full` report; see [maintenance validation scope](research-experiments.md#maintenance-validation-scope).

## Stored price-series anchors

US price rebuilding normalizes forward-adjusted prices to the latest stored quote and backward-adjusted prices to the first stored ex-action raw quote (`bwd_factor = 1` on that first day). An event on the first stored day has no preceding stored return interval: it does not enter either price factor. This avoids requiring an unavailable prehistory close for a first-day cash dividend; it does not replace an invalid factor with one. Interior dividends still require a finite positive previous close and a positive resulting factor. Source retention, economic-action review and raw-position adjustments remain independent and unchanged.

This corrects the former first-day backward normalization. Rebuild complete affected histories: an initial-day action can rescale their BA series by a constant. Skipping that first-day price interval leaves every FA value unchanged, so this boundary correction does not change FA-derived features, signals or fills. Separately reviewed action corrections can change FA and must rebuild their feature histories. T-close signals and next-session-open fills remain unchanged.

## Prelisting multiclass applicability

A reviewed legacy recapitalization can be outside the stored listed security's domain without being an executable same-security split. This is a separate typed disposition, not a 1:1 replacement or permission to omit sources. `canonical_actions: []` is accepted only when `evidence.applicability` has exactly these fields:

```json
{
  "kind": "prelisting_multiclass_recapitalization",
  "source_ids": [1756, 1757],
  "instrument_id": 2725,
  "share_class_figi": "BBG00V4VSCS1",
  "cik": "0001595527",
  "security_class": "A",
  "economic_date": "2020-08-05",
  "listed_from": "2020-08-18",
  "old_shares": "9.72",
  "class_a_shares": "1",
  "class_b_shares": "3",
  "economic_reference": "https://www.sec.gov/Archives/edgar/data/1595527/000110465920090723/tm2026540d1_8k.htm",
  "listing_reference": "https://www.sec.gov/Archives/edgar/data/1595527/000159552722000007/ex44nycr-descriptionofsecu.htm"
}
```

The ordinary resolution fields, exact complete source fingerprint, reviewer, reason and references remain required. Both SEC links must also appear in `evidence.references`. Every source ID belongs to the disposition exactly once; its reverse-split and total-share components must match the reviewed multiclass terms. The [August 5 issuer filing](https://www.sec.gov/Archives/edgar/data/1595527/000110465920090723/tm2026540d1_8k.htm) distinguishes one A plus three unlisted B shares from the former common shares. The [final securities description](https://ir.americanstrategicinvestment.com/financial-info/sec-filings/content/0001595527-22-000007/ex44nycr-descriptionofsecu.htm) confirms only A listed August 18 and documents later B conversions. Listed A purchasers do not receive legacy B entitlements.

Manifest preflight, apply and every shared resolver load reread actual FIGI/CIK/class and the earliest stored bar. The economic date must precede the independently reviewed listing date; the vendor group must be dated at that listing boundary, and every stored bar must be on or after it. Vendor `instruments.listed_at` is not trusted as this boundary: disagreement is retained as `master_listed_at_conflict`. Changed sources, a moved/disappeared source group, changed identity, missing price context or imported prelisting bars block the disposition. Raw execution also requires both window boundaries and rejects starts before listing. Forward-price filtering cannot skip this validation.

The reviewed fact is that neither component was an action on listed A at its first bar. Price normalization at the first stored quote does not establish that fact or authorize dropping the source review or legacy-position protections. A full rebuild uses the stored-price anchors above, retains later applicable actions, and leaves forward prices unchanged. `full` certifies both price bases for the stored listed-Class-A domain; `unsupported_legacy` retains this supported domain and listing metadata disagreement. Class B valuation, legacy holdings, fractional-share cash and holder-specific conversions still need a separate economic/ledger model. This adds no columns, changes no vendor rows, invokes no broker actions, and does not automatically change readiness.

## Reviewed ticker reuse and foreign-security cash events

`ticker_reuse_wrong_security` is a second narrow applicability disposition for pre-boundary cash events of an explicitly different OTC security. [Nasdaq's MCHB reuse notice](https://www.nasdaqtrader.com/TraderNews.aspx?id=dn2025-25) separates old OTC Mechanics Bank from the HomeStreet Nasdaq security that began using MCHB on September 2, 2025. The [issuer SEC filing](https://www.sec.gov/Archives/edgar/data/1518715/000114036125033560/ef20054890_8k.htm) establishes the HomeStreet-to-Mechanics-Bancorp chain. The old bank's distributions are retained as source observations; they produce no event for HomeStreet and are not converted to zero amounts or scaled by the merger exchange ratio.

Keep the ordinary review fields and `canonical_actions: []`. Its exact `evidence.applicability` shape is:

```json
{
  "kind": "ticker_reuse_wrong_security",
  "source_ids": [74533],
  "instrument_id": 2342,
  "share_class_figi": "BBG001V190V6",
  "cik": "0001518715",
  "source_ticker": "MCHB",
  "predecessor_ticker": "HMST",
  "successor_ticker": "MCHB",
  "marketplace_effective_on": "2025-09-02",
  "foreign_security_name": "Mechanics Bank",
  "foreign_market": "OTC",
  "supported_domain": "Nasdaq HomeStreet HMST history followed by Mechanics Bancorp MCHB Class A",
  "reuse_reference": "https://www.nasdaqtrader.com/TraderNews.aspx?id=dn2025-25",
  "merger_reference": "https://www.sec.gov/Archives/edgar/data/1518715/000114036125033560/ef20054890_8k.htm",
  "symbol_history_fingerprint": "<reviewed live primary-interval SHA-256>"
}
```

Both references must also appear in `evidence.references`; the reuse reference must be a Nasdaq data technical notice and the SEC reference must identify the reviewed CIK. Every source ID belongs to this disposition once, every payload ticker must match `source_ticker`, every event must be a positive USD cash dividend before the reuse date, and the complete original source fingerprint must match. This disposition does not cover post-boundary MCHB dividends or other action families.

Before preparing the review, separately authorize and repair any incorrect historical primary-symbol intervals. Each preflight, apply and resolver load checks the actual FIGI, CIK, current Nasdaq symbol and all relevant live primary intervals. It requires exactly the reviewed predecessor/successor chain: HMST covers the source dates and stored-history start, ends the day before reuse, and the successor MCHB starts on the boundary with an open end. HMST must be uniquely primary on each event date, and MCHB on the reuse date, including aliases on other instruments. An old primary MCHB interval on HomeStreet rejects the review. The `symbol_history_fingerprint(intervals)` helper hashes instrument, exchange, symbol, currency, inclusive interval bounds and primary status; row IDs and synchronization times are excluded. Obtain the reviewed live hash from `load_applicability_context(connection, resolutions)[instrument_id]["symbol_history_fingerprint"]` only after the interval repair is reviewed. Source changes/moves, identity changes, interval changes, missing scope or alias ambiguity block execution and require a fresh review.

Once a ticker-reuse review establishes the boundary, another pre-boundary source group carrying the foreign ticker requires its own review, even for a singleton or a date before stored prices. It cannot inherit an existing group's disposition or become automatically executable. Genuine predecessor-ticker events and successor events after the boundary retain ordinary resolution rules.

Audit records use `reviewed_out_of_scope` and `unsupported_legacy` with reason `ticker_reuse_wrong_security` and the supported Nasdaq history. Full/forward price preparation and raw execution share the resolver. Raw execution needs a complete window inside that history; no legacy OTC entitlement is introduced. A price-series rebuild and the full quality gate remain separate required steps. No raw observations are deleted, reassigned or edited by the disposition.

## Explicit schema installation

There is no Alembic migration or automatic startup DDL. This additive table does not modify vendor rows. Use the repository virtual environment; keep both Paper scheduler switches false.

```bash
PYTHONPATH=backend:. .venv/bin/python backend/utils/resolve_corporate_actions.py --install-schema
PYTHONPATH=backend:. .venv/bin/python backend/utils/resolve_corporate_actions.py --install-schema --apply --expected-database hzy
```

The first command reports database, schema, server address/port and source/resolution counts. Review the exact target before apply. Apply requires the expected database and `public` schema. Creation is idempotent; no existing table is dropped. Deploy the schema before code that consumes resolutions, including the research preflight and market quality checks. Other installations must substitute their reviewed database name.

## Audit and evidence manifest

```bash
PYTHONPATH=backend:. .venv/bin/python backend/utils/resolve_corporate_actions.py
PYTHONPATH=backend:. .venv/bin/python backend/utils/resolve_corporate_actions.py --instrument-id 4611
PYTHONPATH=backend:. .venv/bin/python backend/utils/resolve_corporate_actions.py --require-resolved
PYTHONPATH=backend:. .venv/bin/python backend/utils/resolve_corporate_actions.py --manifest reviewed-actions.json
```

These commands are read-only. `--require-resolved` exits nonzero for unresolved groups or missing schema. The audit includes suspicious/resolved groups, full current sources and exact fingerprints. Construct a manifest from that output, then independently verify its economic interpretation. Do not infer approval from matching fields alone. The following is a format example, not evidence for a real event:

```json
{
  "target": {"database": "hzy", "schema": "public", "address": "127.0.0.1", "port": 5432},
  "resolutions": [{
    "instrument_id": 4611,
    "ex_date": "2025-06-02",
    "action_family": "split",
    "source_fingerprint": "<exact fingerprint from audit>",
    "canonical_actions": [{
      "source_ids": [293, 297], "action_type": "reverse_split",
      "split_from": "100", "split_to": "1", "currency": "USD"
    }],
    "reviewed_by": "<reviewer>",
    "evidence": {"reason": "<economic interpretation>", "references": ["<verified issuer filing or retained evidence>"]}
  }]
}
```

Cash actions use `cash_amount` instead of split fields. Represent money/ratios as decimal strings. To retain independent events, put them in separate canonical actions with disjoint source IDs. The manifest must match the exact live target and current complete source group.

## Controlled application and rebuild

Before applying, record scoped full-history row impact, confirm no active backtests/research/scans, and back up affected market tables and the existing resolutions. The resolution tool's targeted JSON backup is not a substitute for a market-data backup.

Within the existing official `MaintenanceWindow` and its child-process owner token:

```bash
PYTHONPATH=backend:. .venv/bin/python backend/utils/resolve_corporate_actions.py --manifest reviewed-actions.json --apply --expected-database hzy --backup action-resolution-before.json
```

Apply requires the actual active maintenance owner, locks source and resolution tables, revalidates every source fingerprint, creates a new mode-0600 backup without overwriting files, and inserts only new resolution rows in one transaction. An identical retry reports `already_applied`; use a new backup filename. A validation failure rolls back database writes. The command does not itself publish market readiness or finish maintenance.

For each affected identity, use the existing tools in that same maintenance window:

```bash
PYTHONPATH=backend:. .venv/bin/python backend/utils/backfill_adjusted_prices.py --instrument-id 4611 --dry-run
PYTHONPATH=backend:. .venv/bin/python backend/utils/backfill_adjusted_prices.py --instrument-id 4611
PYTHONPATH=backend:. .venv/bin/python backend/utils/backfill_daily_features.py --instrument-id 4611 --market US --repair-stale
PYTHONPATH=backend:. .venv/bin/python backend/utils/check_market_data_quality.py --market US --strict --json
```

Repeat `--instrument-id` for a scoped set. Adjustments always compare the complete price history, including dates outside the ingestion window. Feature repair rebuilds complete histories whose adjusted bars changed. Nonfinite/zero adjusted prices fail rather than being clipped. Legitimate large finite prices are not automatically treated as duplicate events.

Use the existing maintenance coordinator to invalidate derived caches/materializations and finish only after the quality gate for its declared scope. Only `full` completion can publish Signal ready sessions; `forward_only` never does. Preserve WARN separately from critical failures. Failure keeps maintenance blocked. Restore to an isolated database first when assessing rollback; do not truncate or delete raw tables. Preserve old frozen research snapshots as evidence but create new snapshots before retrying research against repaired data.
