"""Research configurations expressed as explicit overrides of a member's starting parameters."""
from __future__ import annotations


def execution_profile(key, grade, zh, en):
    return dict(key=key, grade=grade, label_zh=zh, label_en=en,
                scale={}, values={"signal.execution_profile": key})


PRESETS = {
    "momentum_breakout": [
        dict(key="smaller_position", grade="C", label_zh="单股预算降至原值的 80%",
             label_en="Use 80% of the original position budget",
             scale={"risk.position_size_pct": .8}, values={}),
        execution_profile("entry_always", "C", "按 ATR 缩减动量入场预算", "Scale momentum entry budgets by ATR"),
    ],
    "double_bottom": [
        execution_profile("rank_range", "D", "SPY 震荡期按分阶段成交量排序", "Rank by stage volume in a range"),
        execution_profile("rank_normal", "D", "SPY 常规波动期按分阶段成交量排序", "Rank by stage volume at normal volatility"),
        execution_profile("joint_range", "D", "SPY 震荡期按成交量排序，并缩减高开预算", "Rank by stage volume and reduce gap-up budgets in a range"),
        execution_profile("joint_normal", "D", "SPY 常规波动期按成交量排序，并缩减高开预算", "Rank by stage volume and reduce gap-up budgets at normal volatility"),
    ],
    "head_shoulders_bottom": [
        execution_profile("joint_always", "A", "成交量排序与首阶段缩仓（配合滚动选参）", "Rank by volume and reduce first-stage size with rolling selection"),
        execution_profile("joint_normal", "D", "SPY 常规波动期按成交量排序并缩减首阶段预算", "Rank by volume and reduce first-stage size at normal volatility"),
    ],
}


def preset_overrides(params, preset):
    result = dict(preset["values"])
    for path, multiplier in preset["scale"].items():
        group, name = path.split(".")
        result[path] = round(params[group][name] * multiplier, 6)
    return result
