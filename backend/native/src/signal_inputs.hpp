#pragma once

#include <array>
#include <limits>
#include <vector>

namespace quant_kernel {
// Optional T-close evidence for the independent batch signal calculation.
// Never contains the final action, normalized scores, threshold result or rank.
struct SignalInputs {
    static constexpr double missing = std::numeric_limits<double>::quiet_NaN();
    // Extra geometry for held positions. Missing levels cannot trigger a stop.
    double invalidation = missing, atr = missing, anchor = missing, target = missing;
    double right_bottom = missing, failure = missing, downtrend = 0;
    using Factors = std::array<double, 25>;  // count, then up to six (value, weight, gate, ideal)
    std::vector<Factors> setups;
    int selected = 0;  // CPU witness only

    template<class Components>
    void add(const Components& components) {
        auto& values = setups.emplace_back();
        values[0] = static_cast<double>(components.size());
        unsigned i = 1;
        for (const auto& c : components) {
            values.at(i++) = c.raw_value;
            values.at(i++) = c.weight;
            values.at(i++) = c.gate;
            values.at(i++) = c.ideal;
        }
    }
};
}
