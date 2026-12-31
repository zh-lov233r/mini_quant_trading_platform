#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <optional>
#include <set>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

namespace quant_kernel::execution_profile {

struct Rule {
    std::string_view type;
    std::string_view name;
    bool rank;
    bool size;
    bool conditional;
};

inline constexpr Rule choices[] = {
    {"momentum_breakout", "entry_always", false, true, false},
    {"head_shoulders_bottom", "joint_always", true, true, false},
    {"head_shoulders_bottom", "joint_normal", true, true, true},
    {"double_bottom", "joint_range", true, true, true},
    {"double_bottom", "joint_normal", true, true, true},
    {"double_bottom", "rank_range", true, false, true},
    {"double_bottom", "rank_normal", true, false, true},
};

inline std::vector<std::string> options(const std::string& type) {
    std::vector<std::string> names;
    for (const auto& item : choices) {
        if (item.type == type) names.emplace_back(item.name);
    }
    if (!names.empty()) names.insert(names.begin(), "off");
    return names;
}

inline const Rule* find(const std::string& type, const pybind11::dict& signal) {
    if (!signal.contains("execution_profile")) return nullptr;
    const auto name = pybind11::cast<std::string>(signal["execution_profile"]);
    if (name == "off") return nullptr;
    for (const auto& rule : choices) {
        if (rule.type == type && rule.name == name) return &rule;
    }
    throw std::invalid_argument("signal.execution_profile is unavailable for " + type);
}

struct Calendar {
    const Rule* rule = nullptr;
    std::set<std::int64_t> dates;

    bool active(std::int64_t day) const {
        return rule && (!rule->conditional || dates.contains(day));
    }
};

inline Calendar calendar(const std::string& type, const pybind11::dict& signal, const pybind11::dict& runtime) {
    Calendar result{find(type, signal), {}};
    if (result.rule && result.rule->conditional) {
        if (!runtime.contains("profile_signal_dates"))
            throw std::invalid_argument("Conditional execution profile requires frozen SPY signal dates");
        for (const auto value : pybind11::cast<pybind11::list>(runtime["profile_signal_dates"]))
            result.dates.insert(pybind11::cast<std::int64_t>(value));
    }
    return result;
}

struct Bar {
    double close, high, low, volume, average_volume, atr;
};

inline std::optional<double> rank(const Rule& rule, const Bar& bar, int stage, double strength) {
    if (!rule.rank || !std::isfinite(bar.volume) || !(bar.high > bar.low && bar.atr > 0. && bar.close > 0. && bar.average_volume > 0.))
        return std::nullopt;
    const double relative_volume = std::clamp(bar.volume / bar.average_volume / 2., 0., 1.);
    const double quality = rule.type == "double_bottom" && stage == 1 ? 1. - relative_volume : relative_volume;
    return .75 * strength + 25. * quality;
}

inline double budget_scale(const Rule& rule, const Bar& bar, int stage) {
    if (!rule.size || !(bar.atr > 0. && bar.close > 0.)) return 1.;
    if (rule.type == "double_bottom") return 1.;  // Its budget depends on the next open.
    if (rule.type == "head_shoulders_bottom") return stage == 1 ? .65 : 1.;
    return std::clamp(.035 * bar.close / bar.atr, .4, 1.);
}

inline double opening_scale(double signal_close, double signal_atr, double open) {
    return signal_atr > 0. && (open - signal_close) / signal_atr > .75 ? .6 : 1.;
}

}  // namespace quant_kernel::execution_profile
