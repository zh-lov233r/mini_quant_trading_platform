import copy
from datetime import date
from decimal import Decimal
import unittest
from unittest.mock import patch

from src.services.corporate_action_service import (
    CorporateActionResolutionError, analyze_corporate_actions, resolve_corporate_actions,
    source_fingerprint, symbol_history_fingerprint, validate_resolution, reuse_review_fingerprint,
)
from backend.utils import backfill_adjusted_prices as adjusted
from backend.utils import run_daily_market_backfill as maintenance


def source(identity, *, action_type="reverse_split", split_from="100", split_to="1", **kwargs):
    return dict(id=identity, instrument_id=4611, ex_date=date(2025, 6, 2), action_type=action_type,
                split_from=Decimal(split_from), split_to=Decimal(split_to), cash_amount=None, currency="USD",
                vendor_source="massive", vendor_event_id=f"vendor-{identity}",
                vendor_payload={"ticker": "MULN" if identity == 1 else "BINI"}, **kwargs)


def review(sources, events=None):
    return dict(instrument_id=4611, ex_date="2025-06-02", action_family="split",
                source_fingerprint=source_fingerprint(sources),
                canonical_actions=events or [dict(source_ids=[item["id"] for item in sources],
                    action_type="reverse_split", split_from="100", split_to="1", currency="USD")],
                reviewed_by="test-reviewer", evidence=dict(reason="One economic split in issuer filing",
                    references=["https://example.test/issuer/filing"]))


def prelisting_case():
    sources = [source(1756, action_type="stock_dividend", split_from="1", split_to="4"),
               source(1757, split_from="9.72", split_to="1")]
    for item in sources:
        item.update(instrument_id=2725, ex_date=date(2020, 8, 18))
    economic = "https://www.sec.gov/Archives/edgar/data/1595527/000110465920090723/tm2026540d1_8k.htm"
    listing = "https://www.sec.gov/Archives/edgar/data/1595527/000159552722000007/ex44nycr-descriptionofsecu.htm"
    approved = dict(review(sources), instrument_id=2725, ex_date="2020-08-18", canonical_actions=[])
    approved["evidence"] = dict(reason="Legacy common recapitalized before only Class A began listed trading",
        references=[economic, listing], applicability=dict(kind="prelisting_multiclass_recapitalization",
            source_ids=[1756, 1757], instrument_id=2725, share_class_figi="BBG00V4VSCS1", cik="0001595527",
            security_class="A", economic_date="2020-08-05", listed_from="2020-08-18",
            old_shares="9.72", class_a_shares="1", class_b_shares="3",
            economic_reference=economic, listing_reference=listing))
    context = {2725: dict(share_class_figi="BBG00V4VSCS1", cik="0001595527", share_class=None,
        listed_at=date(2020, 5, 28), first_observation=date(2020, 8, 18), position_start=None, position_end=None)}
    return sources, approved, context


def ticker_reuse_case():
    item = source(74533)
    item.update(instrument_id=2342, action_type='cash_dividend', ex_date=date(2021, 7, 30),
                cash_amount=Decimal('2569'), split_from=None, split_to=None, vendor_payload={'ticker': 'MCHB'})
    primary = [dict(instrument_id=2342, exchange='XNAS', symbol='HMST', currency='USD',
                    valid_from=date(1900, 1, 1), valid_to=date(2025, 9, 1), is_primary=True),
               dict(instrument_id=2342, exchange='XNAS', symbol='MCHB', currency='USD',
                    valid_from=date(2025, 9, 2), valid_to=None, is_primary=True)]
    reuse = 'https://www.nasdaqtrader.com/TraderNews.aspx?id=dn2025-25'
    merger = 'https://www.sec.gov/Archives/edgar/data/1518715/000114036125033560/ef20054890_8k.htm'
    approved = dict(review([item]), instrument_id=2342, ex_date='2021-07-30', action_family='cash_dividend', canonical_actions=[])
    approved['evidence'] = dict(reason='Nasdaq explicitly separates former OTC MCHB from the Nasdaq HMST successor',
        references=[reuse, merger], applicability=dict(kind='ticker_reuse_wrong_security', source_ids=[74533],
            instrument_id=2342, share_class_figi='BBG001V190V6', cik='0001518715', source_ticker='MCHB',
            predecessor_ticker='HMST', successor_ticker='MCHB', marketplace_effective_on='2025-09-02',
            foreign_security_name='Mechanics Bank', foreign_market='OTC',
            supported_domain='Nasdaq HomeStreet HMST history followed by Mechanics Bancorp MCHB Class A',
            reuse_reference=reuse, merger_reference=merger, symbol_history_fingerprint=symbol_history_fingerprint(primary)))
    context = {2342: dict(share_class_figi='BBG001V190V6', cik='0001518715', share_class=None,
        listed_at=date(2025, 9, 2), exchange='XNAS', ticker_canonical='MCHB',
        first_observation=date(2016, 3, 18), primary_intervals=primary, position_start=None, position_end=None)}
    return [item], approved, context


class CorporateActionResolutionTests(unittest.TestCase):
    def test_reassessment_bound_to_both_live_history_and_original_observations(self):
        sources, original, context = ticker_reuse_case()
        revised = copy.deepcopy(original)
        raw = original["source_fingerprint"]
        primary = context[2342]["primary_intervals"]
        primary[0]["valid_from"] = date(2012, 2, 13)
        history = symbol_history_fingerprint(primary)
        revised["evidence"].update(reassessed_source=raw)
        revised["evidence"]["applicability"]["symbol_history_fingerprint"] = history
        revised["source_fingerprint"] = reuse_review_fingerprint(raw, history)
        def audit(reviews):
            return analyze_corporate_actions(sources, reviews, applicability_context=context)
        self.assertTrue(audit([original])["issues"])
        self.assertTrue(audit([revised])["issues"])
        for reviews in ([original, revised], [revised, original]):
            report = audit(reviews)
            self.assertEqual((report["actions"], report["issues"]), ([], []))
        primary[0]["valid_from"] = date(2012, 2, 14)
        self.assertTrue(audit([original, revised])["issues"])
        primary[0]["valid_from"] = date(2012, 2, 13)
        sources[0]["cash_amount"] = Decimal("100")
        self.assertTrue(audit([original, revised])["issues"])

    def test_ticker_reuse_disposition_preserves_foreign_source_without_zero_dividend_or_wrong_price_factor(self):
        sources, approved, context = ticker_reuse_case()
        before = copy.deepcopy(sources)
        ordinary = copy.deepcopy(sources[0])
        ordinary.update(id=75000, ex_date=date(2021, 8, 2), cash_amount=Decimal('.25'), vendor_payload={'ticker': 'HMST'})
        report = analyze_corporate_actions(sources + [ordinary], [approved], applicability_context=context)
        self.assertEqual(report['issues'], [])
        self.assertEqual([(a['source_ids'], a['cash_amount']) for a in report['actions']], [([75000], Decimal('.25'))])
        audit = report['reviewed_out_of_scope'][0]
        self.assertEqual(audit['reason'], 'ticker_reuse_wrong_security')
        self.assertIn('HomeStreet', audit['supported_domain'])
        self.assertNotIn('master_listed_at_conflict', audit)
        self.assertEqual(sources, before)
        bars = [adjusted.BarRow(date(2021, 7, 29), 37.24, 37.24, 37.24, 37.24),
                adjusted.BarRow(date(2021, 7, 30), 37.71, 37.71, 37.71, 37.71)]
        with self.assertRaisesRegex(ValueError, 'finite and positive'):
            adjusted._compute_adjusted_rows(2342, bars, [adjusted.ActionRow(date(2021, 7, 30), 'cash_dividend', None, None, 2569)])
        rows = adjusted._compute_adjusted_rows(2342, bars, [])
        self.assertEqual([(row[7], row[11]) for row in rows], [(37.24, 37.24), (37.71, 37.71)])

    def test_ticker_reuse_rejects_identity_primary_chain_fingerprint_and_missing_execution_scope(self):
        sources, approved, context = ticker_reuse_case()
        self.assertTrue(analyze_corporate_actions(sources, [approved])['issues'])
        for changes in (dict(share_class_figi='BBG000000001'), dict(cik='0000000001'), dict(exchange='XNYS'),
                        dict(ticker_canonical='HMST'), dict(position_context_required=True)):
            live = copy.deepcopy(context)
            live[2342].update(changes)
            self.assertTrue(analyze_corporate_actions(sources, [approved], applicability_context=live)['issues'])
        live = copy.deepcopy(context)
        live[2342]['primary_intervals'][0]['symbol'] = 'MCHB'
        self.assertTrue(analyze_corporate_actions(sources, [approved], applicability_context=live)['issues'])
        live = copy.deepcopy(context)
        live[2342]['primary_intervals'][0]['valid_from'] = date(2010, 1, 1)
        self.assertIn('symbol-history scope changed', analyze_corporate_actions(sources, [approved], applicability_context=live)['issues'][0]['message'])
        live = copy.deepcopy(context)
        duplicate = dict(live[2342]['primary_intervals'][0], instrument_id=9999)
        live[2342]['primary_intervals'].append(duplicate)
        duplicate_review = copy.deepcopy(approved)
        duplicate_review['evidence']['applicability']['symbol_history_fingerprint'] = symbol_history_fingerprint(live[2342]['primary_intervals'])
        self.assertIn('uniquely primary', analyze_corporate_actions(sources, [duplicate_review], applicability_context=live)['issues'][0]['message'])

    def test_ticker_reuse_requires_exact_payload_ticker_preboundary_date_and_retained_primary_references(self):
        sources, approved, context = ticker_reuse_case()
        for changes in (dict(vendor_payload={'ticker': 'HMST'}), dict(currency='EUR'), dict(ex_date=date(2025, 9, 2))):
            changed = copy.deepcopy(sources)
            changed[0].update(changes)
            current = copy.deepcopy(approved)
            current.update(ex_date=changed[0]['ex_date'], source_fingerprint=source_fingerprint(changed))
            self.assertTrue(analyze_corporate_actions(changed, [current], applicability_context=context)['issues'])
        for field, value in (('source_ids', []), ('marketplace_effective_on', '2025-09-03'),
                             ('reuse_reference', 'https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2025-484'),
                             ('merger_reference', 'https://www.sec.gov/Archives/edgar/data/999/000114036125033560/ef20054890_8k.htm')):
            current = copy.deepcopy(approved)
            current['evidence']['applicability'][field] = value
            if isinstance(value, str):
                current['evidence']['references'].append(value)
            self.assertTrue(analyze_corporate_actions(sources, [current], applicability_context=context)['issues'])

    def test_known_ticker_reuse_requires_new_foreign_groups_but_retains_real_predecessor_and_successor_events(self):
        sources, approved, context = ticker_reuse_case()
        foreign = dict(sources[0], id=74532, ex_date=date(2010, 6, 1), cash_amount=Decimal('.1'))
        own_old = dict(sources[0], id=74534, ex_date=date(2021, 6, 1), cash_amount=Decimal('.25'), vendor_payload={'ticker': 'HMST'})
        own_new = dict(sources[0], id=74535, ex_date=date(2025, 9, 3), cash_amount=Decimal('.25'))
        report = analyze_corporate_actions(sources + [foreign, own_old, own_new], [approved], applicability_context=context)
        self.assertEqual([(item['source_ids'], item['error_code']) for item in report['issues']],
                         [([74532], 'corporate_action_resolution_required')])
        self.assertEqual([item['source_ids'] for item in report['actions']], [[74534], [74535]])

    def test_prelisting_class_a_disposition_preserves_listed_price_domain(self):
        sources, approved, context = prelisting_case()
        with self.assertRaisesRegex(CorporateActionResolutionError, "invalid_resolution"):
            resolve_corporate_actions(sources, [approved])
        report = analyze_corporate_actions(sources, [approved], applicability_context=context)
        self.assertEqual(report["issues"], [])
        self.assertEqual(report["actions"], [])
        self.assertEqual(report["unsupported_legacy"][0]["supported_domain"], "stored_listed_class_a_fa_ba")
        self.assertTrue(report["unsupported_legacy"][0]["master_listed_at_conflict"])
        bars = [adjusted.BarRow(date(2020, 8, 18), 17.6, 17.6, 17.6, 17.6),
                adjusted.BarRow(date(2020, 8, 19), 35.2, 35.2, 35.2, 35.2)]
        later = adjusted.ActionRow(date(2020, 8, 19), "reverse_split", 2, 1, None)
        raw_events = [adjusted.ActionRow(item["ex_date"], item["action_type"],
            float(item["split_from"]), float(item["split_to"]), None) for item in sources]
        unreviewed = adjusted._compute_adjusted_rows(2725, bars, raw_events + [later])
        reviewed = adjusted._compute_adjusted_rows(2725, bars, [later])
        self.assertEqual([row[7] for row in reviewed], [row[7] for row in unreviewed])
        self.assertEqual((reviewed[0][3], reviewed[0][11], reviewed[1][11]), (1, 17.6, 17.6))
        self.assertEqual(unreviewed[0][11], 17.6)

    def test_prelisting_disposition_rejects_source_identity_history_and_legacy_scope_changes(self):
        sources, approved, context = prelisting_case()
        changed = copy.deepcopy(sources)
        changed[0]["vendor_payload"]["revision"] = True
        self.assertEqual(analyze_corporate_actions(changed, [approved], applicability_context=context)["issues"][0]["error_code"],
                         "corporate_action_resolution_stale")
        for dates in ((date(2020, 8, 19), date(2020, 8, 20)), (date(2020, 8, 18), date(2020, 8, 20))):
            moved = copy.deepcopy(sources)
            moved[0]['ex_date'], moved[1]['ex_date'] = dates
            moved_report = analyze_corporate_actions(moved, [approved], applicability_context=context)
            self.assertEqual(moved_report['issues'][0]['error_code'], 'corporate_action_resolution_stale')
            self.assertEqual(moved_report['actions'], [])
        for values in (dict(share_class_figi="BBG000000001"), dict(cik="0000000001"), dict(share_class="B"),
                       dict(first_observation=date(2020, 8, 4)), dict(first_observation=None),
                       dict(position_start=date(2020, 8, 5), position_end=date(2020, 8, 20)),
                       dict(position_context_required=True)):
            with self.subTest(values=values):
                live = copy.deepcopy(context)
                live[2725].update(values)
                result = analyze_corporate_actions(sources, [approved], applicability_context=live)
                self.assertEqual(result["issues"][0]["error_code"], "corporate_action_invalid_resolution")
                self.assertEqual(result["actions"], [])

    def test_empty_dispositions_require_full_source_coverage_sec_facts_and_no_fabricated_event(self):
        sources, approved, context = prelisting_case()
        for mutate in (
            lambda value: value["evidence"].pop("applicability"),
            lambda value: value["evidence"]["applicability"].update(source_ids=[1756]),
            lambda value: value["evidence"]["applicability"].update(source_ids=[1756, 1756, 1757]),
            lambda value: value["evidence"]["applicability"].update(economic_date="2020-08-18"),
            lambda value: value["evidence"]["applicability"].update(class_b_shares="4"),
            lambda value: value["evidence"]["applicability"].update(listing_reference="https://example.test/filing"),
            lambda value: value.update(canonical_actions=[dict(source_ids=[1756, 1757], action_type="split",
                split_from="1", split_to="1", currency="USD")]),
        ):
            invalid = copy.deepcopy(approved)
            mutate(invalid)
            with self.assertRaises((KeyError, ValueError)):
                validate_resolution(invalid, sources, applicability_context=context[2725])

    def test_alias_observations_remain_raw_but_apply_one_economic_split(self):
        sources = [source(1), source(2)]
        original = copy.deepcopy(sources)
        with self.assertRaises(CorporateActionResolutionError) as error:
            resolve_corporate_actions(sources, [])
        self.assertEqual(error.exception.issues[0]["error_code"], "corporate_action_resolution_required")
        actions = resolve_corporate_actions(sources, [review(sources)])
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["source_ids"], [1, 2])
        self.assertEqual(sources, original)
        bars = [adjusted.BarRow(date(2025, 5, 30), .5, .5, .5, .5),
                adjusted.BarRow(date(2025, 6, 2), 50, 50, 50, 50)]
        events = [adjusted.ActionRow(a["ex_date"], a["action_type"], float(a["split_from"]),
                                   float(a["split_to"]), None) for a in actions]
        result = adjusted._compute_adjusted_rows(4611, bars, events)
        self.assertEqual(result[0][7], 50)
        self.assertEqual(result[1][7], 50)

    def test_fingerprint_changes_with_payload_or_group_membership_but_not_sync_timestamp(self):
        sources = [source(1), source(2)]
        approved = review(sources)
        repeated = copy.deepcopy(sources)
        repeated[0]["updated_at"] = "2026-10-05T12:00:00Z"
        self.assertEqual(len(resolve_corporate_actions(repeated, [approved])), 1)
        for changed in ([*sources, source(3)], [source(1), source(2, split_from="50")]):
            report = analyze_corporate_actions(changed, [approved])
            self.assertEqual(report["issues"][0]["error_code"], "corporate_action_resolution_stale")
            self.assertEqual(report["actions"], [])
        changed_payload = copy.deepcopy(sources)
        changed_payload[0]["vendor_payload"]["correction"] = "revised"
        self.assertNotEqual(source_fingerprint(changed_payload), approved["source_fingerprint"])
        self.assertEqual(source_fingerprint(list(reversed(sources))), approved["source_fingerprint"])

    def test_conflicting_ratio_requires_review_without_choosing_smallest_id(self):
        sources = [source(1), source(2, split_from="50")]
        self.assertTrue(analyze_corporate_actions(sources, [])["issues"])
        decision = review(sources)
        decision["canonical_actions"][0]["split_from"] = "50"
        self.assertEqual(resolve_corporate_actions(sources, [decision])[0]["split_from"], Decimal(50))

    def test_distinct_cash_dividends_remain_additive_and_equal_cash_requires_review(self):
        cash = [source(1), source(2)]
        for item, amount in zip(cash, (".2", ".3")):
            item.update(action_type="cash_dividend", cash_amount=Decimal(amount), split_from=None, split_to=None)
        self.assertEqual([a["cash_amount"] for a in resolve_corporate_actions(cash, [])], [Decimal(".2"), Decimal(".3")])
        cash[1]["cash_amount"] = Decimal(".2")
        self.assertTrue(analyze_corporate_actions(cash, [])["issues"])
        decision = review(cash)
        decision["action_family"] = "cash_dividend"
        decision["canonical_actions"] = [dict(source_ids=[item["id"]], action_type="cash_dividend",
                                               cash_amount=".2", currency="USD") for item in cash]
        actions = resolve_corporate_actions(cash, [decision])
        self.assertEqual(sum(a["cash_amount"] for a in actions), Decimal(".4"))

    def test_review_must_partition_all_sources_and_include_audit_evidence(self):
        sources = [source(1), source(2)]
        for ids in ([1], [1, 1], [1, 2, 3]):
            bad = review(sources)
            bad["canonical_actions"][0]["source_ids"] = ids
            with self.assertRaisesRegex(ValueError, "partition"):
                validate_resolution(bad, sources)
        bad = review(sources)
        bad["evidence"]["references"] = []
        with self.assertRaisesRegex(ValueError, "evidence"):
            validate_resolution(bad, sources)

    def test_stock_cash_election_binds_both_families_and_invalidates_together(self):
        stock = [source(1, action_type="stock_dividend", split_from="1", split_to="1.0343"),
                 source(2, action_type="stock_dividend", split_from="1", split_to="1.0279")]
        cash = source(3)
        cash.update(action_type="cash_dividend", split_from=None, split_to=None, cash_amount=Decimal(".3735"))
        sources = stock + [cash]
        stock_review = review(stock)
        stock_review["canonical_actions"] = [dict(source_ids=[1, 2], action_type="stock_dividend",
                                                   split_from="1", split_to="1.0279", currency="USD")]
        cash_review = dict(review([cash]), action_family="cash_dividend", canonical_actions=[
            dict(source_ids=[3], action_type="cash_dividend", cash_amount=".3735", currency="USD")])
        for item in (stock_review, cash_review):
            item["evidence"].update(joint_source_fingerprint=source_fingerprint(sources),
                                    policy="cash_election", policy_authorized_on="2026-10-04")
        partial = analyze_corporate_actions(sources, [stock_review])
        self.assertEqual(len(partial["issues"]), 2)
        self.assertEqual(partial["actions"], [])
        actions = resolve_corporate_actions(sources, [stock_review, cash_review])
        self.assertEqual(len(actions), 2)
        self.assertEqual(next(a["split_to"] for a in actions if a["action_type"] == "stock_dividend"), Decimal("1.0279"))
        for family_index in (0, 2):
            changed = copy.deepcopy(sources)
            changed[family_index]["vendor_payload"]["correction"] = True
            result = analyze_corporate_actions(changed, [stock_review, cash_review])
            self.assertEqual(len(result["issues"]), 2)
            self.assertEqual({issue["error_code"] for issue in result["issues"]},
                             {"corporate_action_joint_resolution_stale"})
            self.assertEqual(result["actions"], [])
        cash_review["evidence"]["policy"] = "stock_election"
        self.assertEqual(len(analyze_corporate_actions(sources, [stock_review, cash_review])["issues"]), 2)
        ordinary = [stock[0], cash]
        self.assertEqual(len(resolve_corporate_actions(ordinary, [])), 2)

    def test_different_instruments_and_dates_do_not_merge(self):
        sources = [source(1), source(2), source(3)]
        sources[1]["instrument_id"] = 6000
        sources[2]["ex_date"] = date(2025, 7, 2)
        self.assertEqual(len(resolve_corporate_actions(sources, [])), 3)

    def test_non_finite_or_zero_economics_and_adjusted_overflow_are_rejected(self):
        for invalid in ("0", "NaN", "Infinity"):
            report = analyze_corporate_actions([source(1, split_from=invalid)], [])
            self.assertEqual(report["issues"][0]["error_code"], "corporate_action_invalid_source")
        with self.assertRaisesRegex(ValueError, "finite and positive"):
            adjusted._safe_price(1e300, 1e100)
        self.assertEqual(adjusted._safe_price(1e18, 100), 1e20)

    def test_maintenance_checks_resolution_before_adjusting_any_prices(self):
        with patch.object(maintenance, "_run_step") as run:
            maintenance._run_adjusted_price_refresh([], database_url="postgresql://local/test")
        self.assertEqual([call.args[0] for call in run.call_args_list],
                         ["check-corporate-action-resolutions", "refresh-adjusted-prices"])
        with patch.object(maintenance, "_run_step", side_effect=RuntimeError("unresolved")) as run:
            with self.assertRaisesRegex(RuntimeError, "unresolved"):
                maintenance._run_adjusted_price_refresh([], database_url="postgresql://local/test")
        self.assertEqual(run.call_count, 1)


if __name__ == "__main__":
    unittest.main()
