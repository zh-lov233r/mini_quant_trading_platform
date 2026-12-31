"""Daily long-only portfolio execution using strategy signals from the native kernel."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
import math

import numpy as np

from .portfolio_accounting import Costs, Inventory, Order, allocate, settle_orders
from .portfolio_market import Market


@dataclass(slots=True)
class Policy:
    capital: float = 100000.
    weights: tuple[float, ...] = ()
    pool: str = "shared"
    execution: str = "separate"
    allocation: str = "target"
    year: str = "remove"
    weighting: str = "drift"
    cadence: str = "monthly"
    adjustment: str = "natural"
    concentration: str = "monitor"
    limit: float = .10
    exposure: float = 1.
    names: int = 0
    brake: str = "none"
    threshold: float = .12
    costs: Costs = field(default_factory=Costs)


def equal_weights(kinds, by_class=True):
    counts = Counter(kinds)
    return tuple(1 / (len(counts) * counts[k]) if by_class else 1 / len(kinds) for k in kinds)


def reference_values(market, policy, checkpoint=None):
    """Separate reference sleeves for trailing volatility, linked across annual resets."""
    control = replace(policy, pool="independent", execution="separate", allocation="target",
                      weighting="drift", adjustment="natural", concentration="monitor",
                      brake="none", names=0, exposure=1., costs=replace(policy.costs, policy="capped"))
    history = Replay(market, control).run(checkpoint=checkpoint)
    reference = np.asarray([d["member"] for d in history.daily])
    if policy.year == "reset":
        for i in range(1,len(reference)):
            if market.days[i].period != market.days[i-1].period:
                reference[i:] *= reference[i-1]/reference[i]
    return reference


def risk_budget_weights(returns, base):
    """Long-only risk budgeting with a regularized trailing covariance."""
    cov = np.atleast_2d(np.cov(returns, rowvar=False))
    cov = .95 * cov + .05 * np.diag(np.diag(cov))
    budget = base / base.sum()
    x = np.sqrt(budget / np.diag(cov))
    for _ in range(250):
        for i, weight in enumerate(x):
            cross = cov[i] @ x - cov[i, i] * weight
            x[i] = 2 * budget[i] / (cross + math.sqrt(cross * cross + 4 * cov[i, i] * budget[i]))
        if np.max(np.abs(x * (cov @ x) - budget)) < 1e-8:
            break
    return x * (base.sum() / x.sum())


def targets(market, policy, reference=None):
    """Return targets indexed by effective open. The slice ends at the prior close."""
    if policy.weighting == "drift":
        return {}
    spy = np.array([d.spy for d in market.days])
    returns = np.diff(spy) / spy[:-1]
    base = np.asarray(policy.weights)
    schedule = {}
    for i in range(1, len(spy)):
        today, yesterday = market.days[i].date, market.days[i - 1].date
        if today.month == yesterday.month or (policy.cadence == "quarterly" and today.month not in (1, 4, 7, 10)):
            continue
        if policy.year == "reset" and today.year != yesterday.year:
            continue
        weights = base.copy()
        if policy.weighting in ("inverse", "combined", "risk_budget") and i >= 64:
            history = reference[i - 64:i]
            vol = np.std(np.diff(history, axis=0) / history[:-1], axis=0) * math.sqrt(252)
            # Do not reward near-zero volatility or a mostly dormant reference.
            if np.all(np.isfinite(vol)) and np.all(vol > 0) and np.all(np.count_nonzero(np.diff(history, axis=0), axis=0) >= 10):
                if policy.weighting == "risk_budget":
                    weights = risk_budget_weights(np.diff(history, axis=0) / history[:-1], base)
                else:
                    risk = base / np.maximum(vol, .05)
                    weights = risk * (base.sum() / risk.sum())
        if policy.weighting in ("market", "combined") and i >= 21:
            if np.std(returns[i - 21:i - 1]) * math.sqrt(252) >= .25:
                weights *= min(.8 / weights.sum(), 1.)
        schedule[i] = tuple(float(x) for x in weights)
    return schedule


@dataclass(slots=True)
class Position:
    quantity: float
    average: float
    mark: float
    symbol: str
    opened: int
    stage: int


@dataclass(slots=True)
class Sleeve:
    cash: float
    positions: dict[int, Position] = field(default_factory=dict)
    inventory: dict[int, Inventory] = field(default_factory=dict)
    pending: list = field(default_factory=list)
    transfers: float = 0.
    fees: float = 0.
    slippage: float = 0.
    requested: float = 0.
    assigned: float = 0.
    spent: float = 0.


class Replay:
    def __init__(self, market: Market, policy: Policy, schedule=None, detail=False):
        self.market = market
        self.policy = policy
        self.schedule = schedule if schedule is not None else targets(market, policy)
        self.detail = detail
        self.members = market.members
        self.n = len(self.members)
        self.order = sorted(range(self.n), key=lambda i: (self.members[i].priority, self.members[i].key))
        if len(policy.weights) != self.n or min(policy.weights) < 0 or not 0 < sum(policy.weights) <= 1 + 1e-10:
            raise ValueError("member weights must be nonnegative and total in (0, 1]")
        self.shared = policy.pool == "shared"
        if not self.shared and policy.execution != "separate":
            raise ValueError("independent accounts cannot cross orders")
        self.costs = policy.costs
        self.daily, self.fills, self.signals, self.positions, self.allocations, self.rejections = [], [], [], [], [], []
        self.counts = Counter()
        self.member_totals = []
        self.fill_hashes = []
        self.exhausted = None
        self.account_peak = self.chain = policy.capital
        self.last_equity = policy.capital
        self.period = -1

    def start(self, index):
        p = self.policy
        self.weights = self.schedule.get(index, p.weights)
        self.accounts = [Sleeve(p.capital * w) for w in self.weights]
        self.reserve = max(0., p.capital - sum(s.cash for s in self.accounts))
        self.basis = [s.cash for s in self.accounts]
        self.books = {}
        self.delist = {}
        self.peak = self.last_equity = p.capital
        self.trigger = -1000
        self.armed = True
        self.trim = set()
        self.adjust = set()
        self.halted = False
        self.previous = {}
        for member in self.members:
            member.signals.reset(index)

    def balances(self):
        values = [s.cash for s in self.accounts]
        if self.shared:
            cash = sum(values) + self.reserve
            return (0., 0.) if abs(cash)<1e-9 else (max(cash, 0.), max(-cash, 0.))
        return self.reserve + sum(max(x, 0.) for x in values), sum(max(-x, 0.) for x in values)

    def reject(self, i, asset, why, amount=0.):
        self.counts[why] += 1
        if self.detail:
            self.rejections.append((self.day.ordinal, self.members[i].key, asset, why, amount))

    def apply(self, order, account=True):
        i, asset, qty = order.member, order.instrument, order.qty
        s = self.accounts[i]
        # The two legs of an internal transfer do not change external cash.
        bucket = 0 if self.shared else i
        opening = self.liquid[bucket]
        flow = order.flow - order.deferred + math.copysign(order.internal * order.mark, qty)
        closing = opening + flow
        self.liquid[bucket] = closing
        new_debt = max(0., -closing) - max(0., -opening)
        unpaid = min(order.charged, new_debt) if new_debt > 1e-9 else 0.
        repaid = max(0., -new_debt)
        self.unpaid += unpaid
        pos = s.positions.get(asset)
        before = pos.quantity if pos else 0.
        after = before + qty
        if after < 0:
            raise ArithmeticError("negative position")
        inv = s.inventory.setdefault(asset, Inventory())
        if qty > 0:
            inv.buy(qty, -order.flow)
            average = ((pos.average * before if pos else 0.) + qty * order.mark + order.slippage) / after
            pos = Position(after, average, order.mark, self.day.quotes[asset][2],
                           pos.opened if pos else self.index, order.stage)
            s.positions[asset] = pos
            s.spent -= order.flow
            self.used[i] -= order.flow
        else:
            inv.sell(-qty, order.flow, after == 0)
            pos.quantity = after
            if after == 0:
                del s.positions[asset]
        self.members[i].signals.fill(asset, after, pos.average, qty > 0)
        s.cash += order.flow - order.deferred
        self.deferred[i] += order.deferred
        s.fees += order.charged
        s.slippage += order.slippage
        self.fees += order.charged
        self.waived += order.commission - order.charged
        self.slip += order.slippage
        self.traded += order.stock_notional
        self.crossed += order.internal * order.mark if qty > 0 else 0.
        self.counts["fills"] += 1
        if account:
            self.post_external(asset, qty, order.flow)
        self.fill_hash.update(json.dumps([
            self.members[i].key,asset,order.signal_day,order.external_id,order.reason,order.stage,
            qty,before,after,pos.average,order.mark,order.internal,order.stock_notional,order.flow,
            order.commission,order.charged,order.slippage,unpaid,repaid,order.deferred,
        ],separators=(",",":"),allow_nan=False).encode())
        if self.detail:
            self.fills.append(dict(day=self.day.ordinal, member=self.members[i].key, instrument=asset,
                symbol=pos.symbol, qty=qty, before=before, after=after, average=pos.average, mark=order.mark,
                nominal=order.commission, fee=order.charged, waived=order.commission-order.charged,
                deferred=order.deferred, slippage=order.slippage, flow=order.flow,
                internal=order.internal, external_id=order.external_id, notional=order.stock_notional,
                paid=order.charged-unpaid, incurred=unpaid, repaid=repaid,
                outstanding=max(0., -closing) if closing < -1e-9 else 0.,
                reason=order.reason, signal_day=order.signal_day, stage=order.stage))

    def post_external(self, asset, qty, flow):
        book = self.books.setdefault(asset, Inventory())
        if qty > 0:
            book.buy(qty, -flow)
        elif qty < 0:
            book.sell(-qty, flow, not any(asset in s.positions for s in self.accounts))

    def actions(self):
        d = self.day
        self.delist.update(d.delisted)
        for asset, ratio in d.splits.items():
            if asset in self.books:
                self.books[asset].split(ratio)
            for s in self.accounts:
                if asset in s.positions:
                    pos = s.positions[asset]
                    pos.quantity *= ratio
                    pos.average /= ratio
                    pos.mark /= ratio
                    s.inventory[asset].split(ratio)
        for i, s in enumerate(self.accounts):
            self.members[i].signals.open(d.ordinal)
            for asset in list(s.positions):
                event = d.settlements.get(asset)
                if event:
                    if asset in d.quotes:
                        raise ValueError("market quote conflicts with corporate exit")
                    order = Order(i, asset, -s.positions[asset].quantity, event["price"], event["kind"], 0)
                    order.settle(self.costs, -(1+self.counts["fills"]), event["price"] if event["kind"] == "cash"
                                 else event.get("cash_component", 0.))
                    self.apply(order)
                elif asset not in d.quotes and asset in self.delist and d.ordinal > self.delist[asset]:
                    if asset not in self.future_events:
                        raise ValueError(f"unresolved delisting for {asset} on {d.date}")

    def exposure(self):
        totals = []
        names = defaultdict(float)
        for s in self.accounts:
            value = 0.
            for asset, pos in s.positions.items():
                amount = pos.mark * pos.quantity
                value += amount
                names[asset] += amount
            totals.append(value)
        return totals, names

    def reductions(self, equity, phase):
        p = self.policy
        orders = []
        remaining = [0.] * self.n
        by_asset = defaultdict(float)
        eligible = []
        for i, s in enumerate(self.accounts):
            exits = {x[0]: x[6] for x in s.pending if not x[1] and x[2]}
            for asset, pos in sorted(s.positions.items()):
                reason = exits.get(asset)
                if asset not in self.day.active and p.year == "remove":
                    reason = reason or "roster_exit"
                mark = self.day.quotes.get(asset, (0.,))[0]
                if reason and mark:
                    orders.append(Order(i, asset, -pos.quantity, mark, reason, self.prior))
                    continue
                if reason:
                    self.reject(i, asset, "exit_missing_open")
                amount = pos.mark * pos.quantity
                remaining[i] += amount
                by_asset[asset] += amount
                eligible.append((i, asset, pos, mark))
        total = sum(remaining)
        for i, asset, pos, mark in eligible:
            constraints = []
            if i in self.adjust and remaining[i] > self.weights[i]*equity:
                constraints.append(("rebalance", self.weights[i] * equity / remaining[i]))
            if asset in self.trim and by_asset[asset] > p.limit*equity:
                constraints.append(("concentration", p.limit*equity/by_asset[asset]))
            if phase < 1 and total > phase * equity:
                constraints.append(("drawdown", phase * equity / total))
            if not constraints:
                continue
            keep = max(0., min(v for _, v in constraints))
            if 1 - keep < 1e-10:
                continue
            if not mark:
                self.reject(i, asset, "trim_missing_open")
                continue
            orders.append(Order(i, asset, -pos.quantity*(1-keep), mark,
                                "+".join(k for k, _ in constraints), self.prior))
        return orders

    def purchases(self, sells, phase, pause):
        p, costs = self.policy, self.costs
        gross, names = self.exposure()
        cash = [s.cash for s in self.accounts]
        reduced = {}
        for order in sells:
            order.settle(costs, 0)
            cash[order.member] += order.flow
            value = -order.qty * order.mark
            gross[order.member] -= value
            names[order.instrument] -= value
            reduced[order.member, order.instrument] = -order.qty
        gross = [max(0., x) for x in gross]
        names = {k: v for k,v in names.items() if v > 1e-8}
        values = [cash[i]+gross[i]+self.deferred[i] for i in range(self.n)]
        equity = self.reserve + sum(values)
        dynamic = p.weighting != "drift" or bool(self.schedule)
        if dynamic and not self.shared and self.index in self.schedule:
            # Cash transfers change the sleeve budget, never the portfolio P&L.
            for i,s in enumerate(self.accounts):
                surplus = min(max(cash[i],0.), max(0., values[i]-equity*self.weights[i]))
                self.reserve += surplus
                s.cash -= surplus
                self.liquid[i] -= surplus
                cash[i] -= surplus
                values[i] -= surplus
                s.transfers -= surplus
            for i in self.order:
                amount = min(self.reserve, max(0., equity*self.weights[i]-values[i]))
                self.reserve -= amount
                self.accounts[i].cash += amount
                self.liquid[i] += amount
                self.accounts[i].transfers += amount
                cash[i] += amount
                values[i] += amount
        bases = [equity*w for w in self.weights] if dynamic else values
        gaps = [max(equity*w-g, 0.) for w,g in zip(self.weights,gross)]
        proposals = [[] for _ in self.members]
        demand = [0.] * self.n
        room = max(0., min(p.exposure, phase, sum(self.weights) if dynamic else 1.)*equity - sum(gross))
        if self.shared and not dynamic:
            room = min(room, max(0., sum(cash)))
        reserved = set(names)
        for i in self.order:
            member, s = self.members[i], self.accounts[i]
            slots = sum(pos.quantity > reduced.get((i,k),0.) for k,pos in s.positions.items())
            for asset, buy, valid, score, size, stage, reason, meta, vintage in s.pending:
                if not buy or not valid:
                    continue
                if not self.weights[i]:
                    self.reject(i,asset,"member_retired")
                    continue
                if pause or self.halted or equity <= 0:
                    self.reject(i,asset,"paused")
                    continue
                if asset not in self.day.active or asset in self.day.settlements:
                    self.reject(i,asset,"out_of_pool")
                    continue
                mark = self.day.quotes.get(asset, (0.,))[0]
                if not mark:
                    self.reject(i,asset,"entry_missing_open")
                    continue
                if (i,asset) in reduced:
                    self.reject(i,asset,"already_reduced")
                    continue
                pos = s.positions.get(asset)
                if pos is None and slots >= member.caps[self.day.period]:
                    self.reject(i,asset,"sleeve_count")
                    continue
                if asset not in reserved and p.names and len(reserved) >= p.names:
                    self.reject(i,asset,"name_count")
                    continue
                if member.opening_profile:
                    size *= member.signals.opening_scale(asset, mark)
                desired = max(0., bases[i]*size - (pos.quantity*mark if pos else 0.))
                if member.kind == "support_resistance":
                    stock, why = member.signals.support_limit(asset,mark,bases[i],
                        max(0., sum(cash) if self.shared else cash[i]), costs.bps, costs.minimum, costs.slippage)
                    if why:
                        self.reject(i,asset,why)
                        continue
                    notional = stock*mark*(1 + costs.slippage/10000)
                    # SR's native position cap is stock notional. The risk
                    # calculation separately includes both entry and exit fees.
                    desired = notional + costs.commission(notional)
                if dynamic:
                    room_left = max(0.,gaps[i]-demand[i])
                    if desired > room_left:
                        self.reject(i,asset,"weight_limit",desired-room_left)
                        desired = room_left
                if p.concentration != "monitor":
                    cap = max(0.,equity*p.limit-names.get(asset,0.))
                    if desired > cap:
                        self.reject(i,asset,"single_limit",desired-cap)
                        desired = cap
                if desired <= costs.minimum:
                    self.reject(i,asset,"below_minimum",desired)
                    continue
                proposals[i].append((asset,mark,desired,reason,stage))
                demand[i] += desired
                reserved.add(asset)
                if not pos:
                    slots += 1
        minimum = costs.minimum if costs.policy == "reserve" else 0.
        projected = [({k for k,pos in s.positions.items() if pos.quantity > reduced.get((i,k),0.)}
                      | {a for a,*_ in proposals[i]}) for i,s in enumerate(self.accounts)]
        if self.shared:
            reserve_orders = len(reserved) if p.execution == "net" else sum(map(len,projected))
            available = min(room,max(0.,sum(cash)-minimum*reserve_orders))
            budget = [0.] * self.n
            grants = allocate([demand[i] for i in self.order],[gaps[i] for i in self.order],available,p.allocation)
            for i,value in zip(self.order, grants):
                budget[i] = value
        else:
            requested = [min(demand[i],max(0.,cash[i]-minimum*len(projected[i]))) for i in range(self.n)]
            budget = allocate(requested,gaps,room,"proportional")
        # Reserve the simultaneous pro-rata share for each name before any
        # unused budget flows down the signal ranking to the next name.
        limits = {}
        if p.concentration != "monitor":
            requests = defaultdict(dict)
            for i, items in enumerate(proposals):
                left = budget[i]
                for asset,mark,desired,reason,stage in items:
                    amount = min(desired, left)
                    requests[asset][i] = amount
                    left -= amount
            for asset, amounts in requests.items():
                capacity = max(0.,equity*p.limit-names.get(asset,0.))
                total = sum(amounts.values())
                ratio = capacity/total if capacity < total else 1.
                limits[asset] = [max(0.,capacity-total), {i:v*ratio for i,v in amounts.items()}]
        buys = []
        for i, items in enumerate(proposals):
            left = budget[i]
            for asset,mark,desired,reason,stage in items:
                amount = min(desired, left)
                if asset in limits:
                    spare, shares = limits[asset]
                    amount = min(amount,spare+shares[i])
                    limits[asset][0] = spare+shares[i]-amount
                if amount <= costs.minimum:
                    self.reject(i,asset,"cash_or_limit",desired)
                    continue
                if self.members[i].kind == "support_resistance":
                    quantity, why = self.members[i].signals.support_limit(
                        asset,mark,bases[i],amount,costs.bps,costs.minimum,costs.slippage)
                    if why:
                        self.reject(i,asset,why,desired)
                        continue
                else:
                    quantity = costs.buy(amount, mark)
                if amount+1e-8 < desired:
                    self.reject(i,asset,"scaled",desired-amount)
                buys.append(Order(i,asset,quantity,mark,reason,self.prior,stage))
                left -= amount
            self.accounts[i].requested += demand[i]
            self.accounts[i].assigned += budget[i]
        self.requested, self.assigned = demand,budget
        self.counts["scarce"] += int(sum(demand) > sum(budget)+1e-7)
        self.reserved = minimum*len(set(names) | {o.instrument for o in buys}) if p.execution == "net" else (
            minimum*sum(len(({k for k,pos in s.positions.items() if pos.quantity > reduced.get((i,k),0.)}
                            | {o.instrument for o in buys if o.member==i})) for i,s in enumerate(self.accounts)))
        return buys

    def execute(self, orders):
        net = self.policy.execution == "net"
        # Preliminary sale proceeds used for sizing are conservative. Only this
        # final settlement is posted, so crossed shares never create cash.
        for order in orders:
            order.commission = order.charged = order.slippage = order.stock_notional = 0.
            order.external_id = 0
        settle_orders(orders,self.costs,net)
        external = {}
        for order in orders:
            self.apply(order,account=not net)
            if net:
                pair = external.setdefault(order.instrument,[0.,0.])
                pair[0] += order.qty
                pair[1] += order.flow
        for asset,(qty,flow) in external.items():
            if qty:
                self.post_external(asset,qty,flow)
        self.counts["external"] += len({o.external_id for o in orders if o.external_id})
        if self.crossed > 0:
            self.counts["cross_days"] += 1
        self.counts["opposed_days"] += int(bool({o.instrument for o in orders if o.qty>0}
                                                 & {o.instrument for o in orders if o.qty<0}))

    def close(self, i, account):
        member = self.members[i]
        for asset,pos in account.positions.items():
            quote = self.day.quotes.get(asset)
            if quote:
                pos.mark = quote[1] or self.previous.get((i,asset),pos.mark)
                pos.symbol = quote[2]
            if self.detail:
                self.positions.append((self.day.ordinal, member.key, asset, pos.symbol,
                                       pos.quantity,pos.mark,pos.average,pos.stage))
        account.cash += self.deferred[i]
        if abs(account.cash) < 1e-10:
            account.cash = 0.
        signals = member.signals.close(self.detail)
        signals.sort(key=lambda x: (x[1], -x[3], x[0]))
        if self.detail:
            for x in signals:
                self.signals.append((self.day.ordinal,member.key,*x))
        account.pending = [x for x in signals if x[2] and (self.weights[i] > 0 or not x[1])]

    def snapshot(self):
        d = self.day
        p = self.policy
        gross, names = self.exposure()
        cash, debt = self.balances()
        exposure = sum(gross)
        equity = exposure + cash - debt
        if not math.isfinite(equity) or (p.costs.policy == "capped" and debt > 1e-6):
            raise ArithmeticError(f"invalid account balance {d.date} {cash} {debt}")
        if equity <= 0:
            self.halted = True
            if not self.exhausted:
                self.exhausted = d.ordinal
        if self.last_equity > 0:
            self.chain *= equity / self.last_equity
        else:
            self.chain += equity-self.last_equity
        self.account_peak = max(self.account_peak,self.chain)
        self.peak = max(self.peak,equity)
        dd = 1-equity/self.peak
        self.last_equity = equity
        if dd < p.threshold * .5:
            self.armed = True
        if p.brake != "none" and self.armed and dd >= p.threshold and self.index-self.trigger >= 20:
            self.trigger = self.index
            self.armed = False
            self.counts["drawdown_trigger"] += 1
        exceeds = {asset for asset,amount in names.items() if amount > equity*p.limit+1e-7}
        self.trim = exceeds if p.concentration == "trim" else set()
        self.adjust = {i for i in self.adjust if gross[i] > self.weights[i]*equity+1e-7}
        closed = []
        for i,s in enumerate(self.accounts):
            value = s.cash+gross[i]-s.transfers
            closed.append(value)
            if self.detail:
                self.allocations.append((d.ordinal,self.members[i].key,self.weights[i],gross[i],
                    self.requested[i],self.assigned[i],self.used[i],s.cash,s.transfers,value-self.basis[i],
                    s.fees,s.slippage))
        if abs(sum(closed)-sum(self.basis)+p.capital-equity)>1e-6:
            raise ArithmeticError("member P&L does not reconcile")
        if self.detail:
            for asset, book in self.books.items():
                if not book.lots and asset not in names:
                    continue
                actual = sum(s.positions[asset].quantity for s in self.accounts if asset in s.positions)
                if not math.isclose(sum(l.qty for l in book.lots),actual,abs_tol=1e-7,rel_tol=1e-9):
                    raise ArithmeticError("external and member inventory differ")
        self.daily.append(dict(day=d.ordinal, equity=equity, linked=self.chain, cash=cash, debt=debt,
            gross=exposure, count=len(names), peak=max(names.values(),default=0.)/equity if equity>0 else 0.,
            breach=len(exceeds), overlap=sum(len(s.positions) for s in self.accounts)-len(names),
            dd=1-self.chain/self.account_peak, spy=d.spy, fees=self.fees, waived=self.waived,
            slippage=self.slip, traded=self.traded, crossed=self.crossed, reserved=self.reserved,
            paid=self.fees-self.unpaid, incurred=self.unpaid, repaid=max(0.,self.start_debt+self.unpaid-debt),
            requested=sum(self.requested), assigned=sum(self.assigned), used=sum(self.used),
            member=closed, weights=self.weights, invested=gross))

    def summarize_members(self):
        for i,s in enumerate(self.accounts):
            def total(key):
                return sum(getattr(book,key) for book in s.inventory.values())
            self.member_totals.append(dict(member=self.members[i].key,period=self.period,
                pnl=self.daily[-1]["member"][i]-self.basis[i], fees=s.fees, slippage=s.slippage,
                requested=s.requested,assigned=s.assigned,used=s.spent,closed=total("closed"),
                wins=total("wins"),gains=total("gains"),losses=total("losses"),
                cycles=total("cycles"),winning_cycles=total("winning_cycles")))

    def run(self, start=0, end=None, checkpoint=None):
        p = self.policy
        days = self.market.days
        end = len(days) if end is None else end
        self.future_events = {a for d in days[start:end] for a in d.settlements}
        for idx in range(start,end):
            self.day, self.index = days[idx],idx
            if checkpoint and (idx-start)%21 == 0:
                checkpoint(idx-start,end-start)
            if idx == start or (self.period != self.day.period and p.year == "reset"):
                if idx != start:
                    self.summarize_members()
                self.start(idx)
            self.prior = days[idx-1].ordinal if idx>start else 0
            self.period = self.day.period
            if idx in self.schedule and idx > start:
                self.weights = self.schedule[idx]
                if p.adjustment == "active":
                    self.adjust = {i for i,w in enumerate(self.weights) if w>0}
            self.deferred = [0.] * self.n
            self.used = [0.] * self.n
            self.traded = self.crossed = self.fees = self.slip = self.waived = 0.
            self.unpaid = 0.
            self.fill_hash = sha256()
            self.start_debt = self.balances()[1]
            self.liquid = [s.cash for s in self.accounts]
            if self.shared:
                self.liquid = [sum(self.liquid)+self.reserve]
            self.actions()
            self.previous = {}
            for i,s in enumerate(self.accounts):
                for asset,pos in s.positions.items():
                    self.previous[i,asset] = pos.mark
                    pos.mark = self.day.quotes.get(asset,(0.,))[0] or pos.mark
            gross,_ = self.exposure()
            cash,debt = self.balances()
            equity = cash - debt + sum(gross) + sum(self.deferred)
            phase = 1.
            distance = idx-self.trigger
            pause = p.brake == "pause" and 0 < distance <= 10
            if p.brake == "reduce" and 0 < distance <= 20:
                phase = .5 if distance <= 10 else .75
            self.counts["brake_days"] += int(phase < 1 or pause)
            sales = self.reductions(equity,phase)
            buys = self.purchases(sales,phase,pause)
            self.execute(sales+buys)
            for i,s in enumerate(self.accounts):
                self.close(i,s)
            self.snapshot()
            self.fill_hashes.append(self.fill_hash.hexdigest())
        self.summarize_members()
        return self
