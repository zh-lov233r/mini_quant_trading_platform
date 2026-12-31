#pragma once
#include <limits>
#include <optional>

namespace quant_kernel::market {
// Pure market predicates shared by daily execution, backtests and observations.
inline int crossover(double previous_fast, double previous_slow, double fast, double slow) {
    if (previous_fast <= previous_slow && fast > slow) return 1;
    if (previous_fast >= previous_slow && fast < slow) return -1;
    return 0;
}
inline int deviation(double zscore, double entry) {
    if (zscore <= -entry) return 1;
    if (zscore >= entry) return -1;
    return 0;
}
// Entry needs all three confirmations. An exit may rely on a single available
// indicator, and the price stops do not depend on the indicators at all.
struct Momentum {
    double close;
    std::optional<double> sma, return_20d, threshold, extension, volume_ratio;

    Momentum(double price, std::optional<double> average, std::optional<double> ret,
             std::optional<double> volume, std::optional<double> average_volume, double buffer)
        : close(price), sma(average), return_20d(ret) {
        if (sma && *sma > 0.0) {
            threshold = *sma * (1.0 + buffer);
            extension = close / *sma - 1.0;
        }
        if (volume && average_volume && *average_volume > 0.0) volume_ratio = *volume / *average_volume;
    }

    bool breakout(double minimum_return, double volume_multiplier) const {
        return threshold && close >= *threshold && return_20d && *return_20d >= minimum_return
            && volume_ratio && *volume_ratio >= volume_multiplier;
    }

    bool failed(double exit_return) const {
        return (sma && *sma > 0.0 && close < *sma) || (return_20d && *return_20d <= exit_return);
    }

    double score() const {
        return return_20d && extension && volume_ratio ? *return_20d + *extension + *volume_ratio
            : std::numeric_limits<double>::quiet_NaN();
    }
};
}
