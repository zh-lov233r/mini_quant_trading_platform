from datetime import date
import unittest

from src.services.portfolio_accounting import Costs, Inventory, Order, allocate, settle_orders
from src.services.portfolio_engine import Policy, Replay, equal_weights, targets
from src.services.portfolio_metrics import portfolio_summary
from src.services.portfolio_market import Day, Market, Member


class ScriptedSignals:
    def __init__(self, decisions):
        self.decisions = decisions

    def reset(self, index):
        self.index = index

    def open(self, day):
        self.date = day

    def fill(self, asset, qty, average, buy):
        self.last = (asset, qty, average, buy)

    def close(self, detail):
        rows = [(abs(asset), asset > 0, True, 75., size, 1, "rule", "", 0)
                for asset, size in self.decisions.get(self.index, ())]
        self.index += 1
        return rows


def fixture(prices, *scripts):
    market = Market()
    for day, quotes in enumerate(prices):
        market.days.append(Day(date(2020,1,2).toordinal()+day, 0, 100.,
            frozenset(quotes), {k:(p,p,str(k)) for k,p in quotes.items()}))
    for i, script in enumerate(scripts):
        market.members.append(Member(str(i), "trend", [4, 4], ScriptedSignals(script), i))
    return market


class PortfolioTests(unittest.TestCase):
    def test_first_open_uses_the_target_frozen_before_the_validation_window(self):
        market = fixture([{1: 10.}] * 4, {1: [(1, 1.)]}, {})
        policy = Policy(capital=1000., weights=(.5, .5), costs=Costs(0., 0., 0.))
        trace = Replay(market, policy, {1: (.2, .6)}, detail=True).run(start=1)
        self.assertEqual(trace.basis, [200., 600.])
        self.assertEqual(trace.reserve, 200.)
        self.assertEqual(trace.daily[0]["weights"], (.2, .6))
        self.assertEqual(trace.fills[0]["qty"], 20.)

    def test_offsetting_member_pnl_has_negative_variance_share(self):
        from types import SimpleNamespace
        from src.services.portfolio_metrics import member_risk
        day=date(2020,1,6).toordinal()
        replay=SimpleNamespace(members=[SimpleNamespace(key=k) for k in ("a","b","idle")],policy=Policy(),
            daily=[dict(day=day+i, equity=sum(values), member=values)
                   for i,values in enumerate(([50.,50.,0.],[54.,48.,0.],[50.,50.,0.]))])
        result=member_risk(replay)
        self.assertAlmostEqual(result["share"][0],2.)
        self.assertAlmostEqual(result["share"][1],-1.)
        self.assertAlmostEqual(result["correlation"][0][1],-1.)
        self.assertIsNone(result["correlation"][0][2])

    def test_equal_risk_budget_with_orthogonal_sleeves(self):
        import numpy as np
        from src.services.portfolio_engine import risk_budget_weights
        returns = np.array([[1, 2], [-1, 2], [1, -2], [-1, -2]]) * .01
        weights = risk_budget_weights(returns, np.array([.4, .4]))
        np.testing.assert_allclose(weights, [8/15, 4/15], atol=1e-8)

    def test_removed_member_exits_naturally_and_cannot_add(self):
        prices=[{1:10.,2:20.} for _ in range(6)]
        m=fixture(prices,{0:[(1,.2)],1:[(2,.2)],2:[(-1,1.)]}, {})
        p=Policy(weights=(.5,.5),adjustment="active",costs=Costs(0,0,0))
        tr=Replay(m,p,{2:(0.,1.)},detail=True).run()
        trades=[(f["day"]-m.days[0].ordinal,f["instrument"],f["qty"]>0) for f in tr.fills]
        self.assertEqual(trades,[(1,1,True),(3,1,False)])
        self.assertEqual(tr.counts["member_retired"],1)

    def test_demand_priority_and_residual(self):
        for mode,want in (("target",[5000,5000]),("proportional",[6000,4000]),("priority",[9000,1000])):
            self.assertEqual(allocate([9000,6000],[10000,10000],10000,mode),want)
        self.assertEqual(allocate([100,900,500],[200,100,300],500,"target"),[100,100,300])
        self.assertEqual(equal_weights(["a","b","c","c","c"]), (1/3,1/3,1/9,1/9,1/9))
        self.assertEqual(equal_weights(["a","b","c","c","c"], False),(.2,)*5)

    def test_partial_exit_uses_complete_batches(self):
        book = Inventory()
        book.buy(10,100)
        book.buy(10,200)
        book.sell(5,70,False)
        self.assertEqual(book.closed,0)
        book.sell(15,240,True)
        self.assertEqual((book.closed,book.wins,book.gains,book.losses),(2,1,50,40))
        self.assertEqual((book.cycles,book.winning_cycles,book.realized),(1,1,10))

    def test_partial_cross_is_one_external_fee(self):
        orders = [Order(i,1,q,10,"rule",1) for i,q in enumerate((-50,-50,60))]
        settle_orders(orders,Costs(0,1,10),True)
        self.assertEqual([o.internal for o in orders],[30,30,60])
        self.assertEqual([o.charged for o in orders],[.5,.5,0])
        self.assertAlmostEqual(sum(o.flow for o in orders),398.6)
        orders = [Order(i,1,q,10,"rule",1) for i,q in enumerate((-100,100))]
        settle_orders(orders,Costs(),True)
        self.assertEqual(sum(o.slippage+o.charged for o in orders),0)

    def test_cross_carries_account_basis_but_resets_member_stop_cost(self):
        m = fixture([{1:p} for p in (8,8,10,9)],{0:[(1,.8)],1:[(-1,1)]},{1:[(1,.6)]})
        r = Replay(m,Policy(capital=2000,weights=(.5,.5),execution="net",costs=Costs(0,0,0)),detail=True).run()
        self.assertEqual([f["internal"] for f in r.fills],[0,60,60])
        self.assertEqual(m.members[1].signals.last,(1,60,10,True))
        self.assertEqual(r.books[1].lots[0].cost,480)
        self.assertEqual([v["pnl"] for v in r.member_totals],[200,-60])
        self.assertEqual(r.daily[-1]["equity"],2140)

    def test_sale_debt_capped_or_signed(self):
        for mode,fee,debt in (("capped",.25,0),("full",1,.75)):
            market = fixture([{1:p} for p in (10,10,.25)], {0:[(1,1)],1:[(-1,1)]})
            r = Replay(market,Policy(capital=11,weights=(1.,),costs=Costs(0,1,0,mode)),detail=True).run()
            self.assertEqual(r.fills[-1]["fee"],fee)
            self.assertEqual(r.daily[-1]["debt"],debt)
            self.assertEqual(r.daily[-1]["equity"],-debt)
            self.assertEqual(r.daily[-1]["cash"],0)
            metrics = portfolio_summary(r)["metrics"]
            self.assertEqual(metrics["depleted_on"],"2020-01-04")
            self.assertIsNone(metrics["annual"])
            self.assertEqual(metrics["paid"],1.25)

    def test_concentration_and_exit_never_double_sell(self):
        market = fixture([{1:p} for p in (10,10,20,20)],{0:[(1,1)],2:[(-1,1)]})
        r = Replay(market,Policy(capital=1000,weights=(1.,),concentration="trim",limit=.1,
                                costs=Costs(0,0,0)),detail=True).run()
        self.assertEqual([f["qty"] for f in r.fills],[10,-10])
        self.assertEqual(r.daily[-1]["cash"],1100)
        self.assertEqual(r.daily[2]["breach"],1)

    def test_mandatory_roster_sale_survives_missing_open(self):
        m = fixture([{1:10},{1:10},{2:20},{1:9,2:20}],{0:[(1,1)]})
        for d in m.days[2:]:
            d.period=1
            d.active=frozenset({2})
        r=Replay(m,Policy(capital=100,weights=(1.,),costs=Costs(0,0,0)),detail=True).run()
        self.assertEqual(r.counts["exit_missing_open"],1)
        self.assertEqual(r.fills[-1]["reason"],"roster_exit")
        self.assertEqual(r.daily[-1]["cash"],90)

    def test_unpaid_fee_is_settled_once_and_blocks_buys_until_cash_arrives(self):
        m = fixture([{1:10,2:10,3:1},{1:10,2:10,3:1},{1:.25,2:10,3:1},{3:1},{3:1}],
                    {0:[(1,.5),(2,.5)],1:[(-1,1),(3,.2)],2:[(3,.2)],3:[(3,.2)]})
        m.days[3].settlements[2] = {"price":10., "kind":"cash"}
        for d in m.days[3:]:
            d.period = 1
        r = Replay(m,Policy(capital=22,weights=(1.,),costs=Costs(0,1,0,"full")),detail=True).run()
        self.assertEqual([f["instrument"] for f in r.fills],[1,2,1,2,3])
        self.assertEqual((r.fills[2]["paid"],r.fills[2]["incurred"]),(.25,.75))
        self.assertEqual([r.daily[2][k] for k in ("debt","cash","equity")],[.75,0,9.25])
        self.assertEqual([r.daily[3][k] for k in ("debt","cash","repaid","equity")],[0,9.25,.75,9.25])
        self.assertEqual(r.daily[-1]["equity"],8.25)

    def test_shared_cap_applies_to_subsequent_candidates_after_scaling(self):
        m=fixture([{1:10,2:10}]*2,{0:[(1,1.),(2,1.)]},{0:[(1,1.),(2,1.)]})
        r=Replay(m,Policy(capital=100,weights=(.5,.5),concentration="block",limit=.4,
                          costs=Costs(0,0,0)),detail=True).run()
        for asset in (1,2):
            self.assertAlmostEqual(sum(f["qty"] for f in r.fills if f["instrument"]==asset),4.)
        self.assertAlmostEqual(r.daily[-1]["cash"],20.)

    def test_reserve_by_external_order_after_replacement(self):
        for mode, reserve in (("net",1),("separate",2)):
            m=fixture([{1:10,2:10}]*3,{0:[(1,1.)],1:[(-1,1.),(2,1.)]},
                      {0:[(1,1.)],1:[(-1,1.),(2,1.)]})
            r=Replay(m,Policy(capital=100,weights=(.5,.5),execution=mode,
                              costs=Costs(0,1,0,"reserve")),detail=True).run()
            self.assertEqual([d["reserved"] for d in r.daily],[0,reserve,reserve])
            self.assertGreaterEqual(r.daily[-1]["cash"],reserve-1e-9)

    def test_unconstrained_modes_and_member_order_match(self):
        for mode in ("net","separate"):
            for allocation in ("target","priority","proportional"):
                m=fixture([{1:10,2:20}]*2,{0:[(1,.5)]},{0:[(2,.5)]})
                if mode=="net":
                    m.members.reverse()
                r=Replay(m,Policy(capital=200,weights=(.5,.5),execution=mode,allocation=allocation,
                                  costs=Costs(0,1,0)),detail=True).run()
                self.assertEqual(sorted((f["member"],f["qty"]) for f in r.fills),[("0",4.9),("1",2.45)])
                self.assertEqual(r.daily[-1]["equity"],198)
                self.assertEqual(r.daily[-1]["cash"],100)

    def test_staged_drawdown_recovery_uses_only_previous_closes(self):
        prices=[{1:p} for p in [10,10]+[8]*23]
        m=fixture(prices,{0:[(1,1.)],**{i:[(1,1.)] for i in range(2,24)}})
        result=Replay(m,Policy(capital=100,weights=(1.,),brake="reduce",
                               threshold=.12,costs=Costs(0,0,0)),detail=True).run()
        self.assertEqual([r["gross"] for r in result.daily[2:24]],[80]+[40]*10+[60]*10+[80])
        self.assertEqual(result.counts["drawdown_trigger"],1)
        self.assertEqual(result.counts["brake_days"],20)
        self.assertEqual(result.fills[1]["reason"],"drawdown")
        self.assertEqual(result.daily[-1]["equity"],80)

    def test_market_schedule_excludes_execution_close(self):
        m=fixture([{1:1}]*32,{})
        p=Policy(weights=(1.,),weighting="market")
        m.days[30].spy=10.
        self.assertEqual(targets(m,p),{30:(1.,)})
        m.days[29].spy=80.
        self.assertEqual(targets(m,p),{30:(.8,)})
        p.cadence="quarterly"
        self.assertEqual(targets(m,p),{})

    def test_cash_reserve_and_independent_transfers_conserve_member_pnl(self):
        m=fixture([{1:10,2:5}]*4,{0:[(1,.8)]},{0:[(2,.2)]})
        p=Policy(capital=100,weights=(.5,.5),pool="independent",weighting="equal",
                 adjustment="active",costs=Costs(0,0,0))
        r=Replay(m,p,{2:(.2,.6)},detail=True).run()
        self.assertEqual([f["qty"] for f in r.fills],[4,2,-2])
        self.assertEqual([s.transfers for s in r.accounts],[-30,10])
        self.assertEqual(r.reserve,20)
        self.assertEqual([s["pnl"] for s in r.member_totals],[0,0])

    def test_one_stock_uses_one_slot_across_members(self):
        m=fixture([{1:10,2:10}]*2,{0:[(1,.6)]},{0:[(1,.4),(2,.5)]})
        r=Replay(m,Policy(capital=100,weights=(.5,.5),names=1,costs=Costs(0,0,0)),detail=True).run()
        self.assertEqual([r.daily[-1][k] for k in ("gross","count","overlap")],[50.,1,1])
        self.assertEqual(r.counts["name_count"],1)
        self.assertEqual(r.daily[-1]["cash"],50)
