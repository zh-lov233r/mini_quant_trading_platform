"""Portfolio metrics calculated before any display sampling."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
import math

import numpy as np


def performance(nav, returns):
    if not len(returns):
        return {}
    high = np.maximum.accumulate(nav)
    drawdown = 1 - nav/high
    volatility = float(np.std(returns))
    periods = len(returns)
    annual = float((nav[-1]/nav[0])**(252/periods)-1) if nav[-1]>0 and nav[0]>0 else None
    longest = 0
    current = 0
    for dd in drawdown:
        current = current+1 if dd > 1e-12 else 0
        longest = max(longest, current)
    loss = float(drawdown.max())
    tail = max(1,math.ceil(.05*periods))
    result = dict(total=float(nav[-1]/nav[0]-1),annual=annual,drawdown=loss,
                  volatility=volatility*math.sqrt(252),sharpe=float(np.mean(returns))*math.sqrt(252)/volatility if volatility else None,
                  calmar=annual/loss if annual is not None and loss else None,underwater=longest,unrecovered=current,
                  tail05=float(np.partition(returns,tail-1)[:tail].mean()),worst_day=float(returns.min()))
    for w in (20,63,252):
        rolling = nav[w:]/nav[:-w]-1 if len(nav)>w and np.all(nav[:-w]>0) else []
        result["worst_"+str(w)] = float(np.min(rolling)) if len(rolling) else None
        if w == 252:
            result["positive_252"] = float(np.mean(rolling>0)) if len(rolling) else None
    return result


def member_risk(replay):
    """Realized contribution to account variance, using transfer-adjusted daily P&L."""
    days = replay.daily
    keys = [member.key for member in replay.members]
    changes = []
    for before, after in zip(days, days[1:]):
        if before["equity"] <= 0:
            continue
        reset = (replay.policy.year == "reset"
                 and date.fromordinal(before["day"]).year != date.fromordinal(after["day"]).year)
        if reset:
            changes.append(np.zeros(len(keys)))
        else:
            changes.append((np.asarray(after["member"]) - before["member"]) / before["equity"])
    result = dict(keys=keys, observations=len(changes), share=[None] * len(keys), correlation=[])
    if len(changes) < 2:
        return result
    covariance = np.atleast_2d(np.cov(changes, rowvar=False, ddof=0))
    variance = covariance.sum()
    if variance > 0:
        result["share"] = (covariance.sum(axis=1) / variance).tolist()
    scale = np.sqrt(np.maximum(np.diag(covariance), 0.))
    for i in range(len(keys)):
        result["correlation"].append([
            float(np.clip(covariance[i, j] / (scale[i] * scale[j]), -1., 1.))
            if scale[i] and scale[j] else None for j in range(len(keys))
        ])
    return result


def portfolio_summary(replay):
    days = replay.daily
    nav = np.array([x["linked"] for x in days])
    spy = np.array([x["spy"] for x in days])
    returns = np.divide(np.diff(nav),nav[:-1],out=np.zeros(len(nav)-1),where=nav[:-1]>0)
    bench = np.diff(spy)/spy[:-1]
    stats = performance(nav,returns)
    if replay.exhausted:
        for metric in ("sharpe","calmar","volatility","annual","tail05","positive_252"):
            stats[metric] = None
    stats["depleted_on"] = date.fromordinal(replay.exhausted).isoformat() if replay.exhausted else None
    def total(key):
        return sum(d[key] for d in days)
    def count(key):
        return sum(x[key] for x in replay.member_totals)
    stats.update(
        final=float(nav[-1]),exposure=sum(d["gross"]/d["equity"] for d in days if d["equity"]>0)/len(days),
        max_names=max(d["count"] for d in days),overlap_days=sum(d["overlap"]>0 for d in days),
        max_weight=max(d["peak"] for d in days),breach_days=sum(d["breach"]>0 for d in days),
        fees=total("fees"),waived=total("waived"),slippage=total("slippage"),crossed=total("crossed"),
        paid=total("paid"),incurred=total("incurred"),repaid=total("repaid"),
        peak_debt=max(d["debt"] for d in days), reserved_mean=total("reserved")/len(days),
        turnover=sum(d["traded"]/d["equity"] for d in days if d["equity"]>0)*252/len(days),
        funding=total("used")/total("requested") if total("requested") else None,
        win_rate=count("wins")/count("closed") if count("closed") else None,
        profit_factor=count("gains")/count("losses") if count("losses") else None,
        cycle_win_rate=count("winning_cycles")/count("cycles") if count("cycles") else None,
        closed=count("closed"),cycles=count("cycles"),beat_spy=float(nav[-1]/nav[0])>float(spy[-1]/spy[0]))
    by_year = {}
    regimes = defaultdict(list)
    for i in range(1,len(days)):
        yr = date.fromordinal(days[i]["day"]).year
        by_year.setdefault(yr,[]).append(i)
        if i<64:
            continue
        trend = spy[i-1]/spy[i-64]-1
        vol = np.std(bench[i-21:i-1])*math.sqrt(252)
        regimes["up" if trend>.05 else "down" if trend<-.05 else "range"].append(i-1)
        regimes["high" if vol>=.25 else "normal"].append(i-1)
    years = {str(y):dict(**performance(nav[ix[0]-1:ix[-1]+1],returns[ix[0]-1:ix[-1]]),
                         spy=float(spy[ix[-1]]/spy[ix[0]-1]-1)) for y,ix in by_year.items() if nav[ix[0]-1]>0}
    states = {}
    for name,ix in regimes.items():
        parts = np.split(returns[ix],np.flatnonzero(np.diff(ix)>1)+1)
        contributions = [float(x.sum()) for x in parts]
        states[name] = dict(days=len(ix),episodes=len(parts),mean=float(returns[ix].mean()),
                            spy_mean=float(bench[ix].mean()),worst=float(returns[ix].min()),
                            largest_segment=max(contributions,key=abs),positive_segments=sum(x>0 for x in contributions))
    return dict(metrics=stats,spy=performance(spy,bench),counts=dict(replay.counts),
                years=years,regimes=states,members=replay.member_totals)
