"""Shared portfolio accounting. Monetary flows are signed from the cash account."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import math


@dataclass(slots=True)
class Costs:
    bps: float = 1.0
    minimum: float = 1.0
    slippage: float = 2.0
    policy: str = "capped"

    def commission(self, amount: float) -> float:
        return max(amount * self.bps / 10000, self.minimum) if amount > 0 else 0.0

    def buy(self, budget: float, mark: float) -> float:
        price = mark * (1 + self.slippage / 10000)
        if budget <= self.minimum:
            return 0.0
        q = budget / (price * (1 + self.bps / 10000))
        if q * price * self.bps / 10000 >= self.minimum:
            return q
        return (budget - self.minimum) / price


def allocate(demand, gaps, available, method):
    """Capped proportional allocation. Redistribute residual cash among unsatisfied members."""
    if available >= sum(demand):
        return demand.copy()
    funds = [0.] * len(demand)
    active = [i for i, value in enumerate(demand) if value > 0]
    if method == "priority":
        for i in active:
            funds[i] = min(demand[i], available)
            available -= funds[i]
        return funds
    while available > 0 and active:
        weights = gaps if method == "target" and any(gaps[i] > 0 for i in active) else demand
        total = sum(weights[i] for i in active)
        filled = []
        for i in active:
            part = available * weights[i] / total
            if part >= demand[i]:
                filled.append(i)
            funds[i] = min(demand[i], part)
        if not filled:
            break
        available -= sum(funds[i] for i in filled)
        active = [i for i in active if i not in filled]
    return funds


@dataclass(slots=True)
class Lot:
    qty: float
    cost: float
    received: float = 0.0


@dataclass(slots=True)
class Inventory:
    """Open FIFO batches, with the original cost even after a partial exit."""
    lots: deque[Lot] = field(default_factory=deque)
    realized: float = 0.
    closed: int = 0
    wins: int = 0
    gains: float = 0.
    losses: float = 0.
    cycle: float = 0.
    cycles: int = 0
    winning_cycles: int = 0

    def buy(self, qty, cost):
        self.lots.append(Lot(qty, cost))
        self.cycle -= cost

    def split(self, factor):
        for lot in self.lots:
            lot.qty *= factor

    def sell(self, qty, proceeds, final):
        self.cycle += proceeds
        remaining = qty
        cash = proceeds
        while self.lots and (remaining > 0 or final):
            lot = self.lots[0]
            whole = final or remaining >= lot.qty
            sold = lot.qty if whole else remaining
            portion = cash if sold >= remaining or (final and len(self.lots) == 1) else cash * sold / remaining
            basis = lot.cost * sold / lot.qty
            self.realized += portion - basis
            lot.received += portion - basis
            remaining -= sold
            cash -= portion
            if not whole:
                lot.qty -= sold
                lot.cost -= basis
                break
            pnl = lot.received
            self.closed += 1
            if abs(pnl) > 8 * math.ulp(max(lot.cost, abs(portion))):
                self.wins += pnl > 0
                self.gains += max(pnl, 0.)
                self.losses += max(-pnl, 0.)
            self.lots.popleft()
        if abs(remaining) > 1e-9 * max(1., qty):
            raise ArithmeticError("sale exceeds available inventory")
        if final:
            self.cycles += 1
            self.winning_cycles += self.cycle > 0
            self.cycle = 0.


@dataclass(slots=True)
class Order:
    member: int
    instrument: int
    qty: float
    mark: float
    reason: str
    signal_day: int
    stage: int = 0
    internal: float = 0.
    commission: float = 0.
    charged: float = 0.
    slippage: float = 0.
    flow: float = 0.
    external_id: int = 0
    stock_notional: float = 0.
    deferred: float = 0.

    def settle(self, costs, key, cash_leg=0.):
        stock = abs(self.qty) * (self.mark - cash_leg)
        self.slippage = stock * costs.slippage / 10000
        self.stock_notional = stock + (self.slippage if self.qty > 0 else -self.slippage)
        self.commission = costs.commission(self.stock_notional)
        self.charged = (min(self.stock_notional, self.commission)
                        if self.qty < 0 and costs.policy == "capped" else self.commission)
        self.deferred = abs(self.qty) * cash_leg
        self.flow = -self.qty * self.mark - self.slippage - self.charged
        self.external_id = key if self.stock_notional else 0


def settle_orders(orders, costs, net):
    """Match eligible shares at the unslipped open, then price each residual order once."""
    if not net:
        for k, order in enumerate(orders, 1):
            order.settle(costs, k)
        return
    groups = {}
    for order in orders:
        groups.setdefault(order.instrument, []).append(order)
    for k, (instrument, group) in enumerate(groups.items(), 1):
        if len(group) == 1:
            group[0].settle(costs, k)
            continue
        buys = sum(o.qty for o in group if o.qty > 0)
        sales = -sum(o.qty for o in group if o.qty < 0)
        residual = buys - sales
        cross = min(buys, sales)
        mark = group[0].mark
        external = Order(-1, instrument, residual, mark, "", 0)
        external.settle(costs, k)
        for order in group:
            if order.mark != mark:
                raise ValueError("conflicting opening prices for one security")
            side_qty = buys if order.qty > 0 else sales
            fraction = abs(order.qty) / side_qty
            order.internal = cross * fraction
            if residual * order.qty > 0:
                order.external_id = k
                order.stock_notional = external.stock_notional * fraction
                order.slippage = external.slippage * fraction
                order.commission = external.commission * fraction
                order.charged = external.charged * fraction
            order.flow = -order.qty * mark - order.slippage - order.charged
