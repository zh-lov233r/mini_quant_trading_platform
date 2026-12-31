#include "market_conditions.hpp"
#include "backtest_kernel.hpp"
#include "execution_profile.hpp"
#include "native_utils.hpp"
#include "pattern_kernel.hpp"
#include "support_resistance_kernel.hpp"

#include <pybind11/numpy.h>
#include <pybind11/stl.h>

#include <algorithm>
#include <array>
#include <coroutine>
#include <cstring>
#include <bit>
#include <cctype>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstdint>
#include <exception>
#include <functional>
#include <iomanip>
#include <limits>
#include <locale>
#include <map>
#include <memory>
#include <memory_resource>
#include <mutex>
#include <optional>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>
#include <tuple>
#include <unordered_map>
#include <utility>
#include <vector>

namespace py = pybind11;

namespace quant_kernel {
namespace {

constexpr std::int64_t kDateSentinel = std::numeric_limits<std::int64_t>::min();
constexpr std::size_t kIntegerColumns = 9;
constexpr std::size_t kFloatColumns = 35;
constexpr std::size_t kRowsPerThreadThreshold = 64;
constexpr int kMaximumThreadCount = 16;

using SteadyClock = std::chrono::steady_clock;

double elapsed_milliseconds(const SteadyClock::time_point started) {
    return std::chrono::duration<double, std::milli>(SteadyClock::now() - started).count();
}

class DayParallelExecutor {
public:
    explicit DayParallelExecutor(const std::size_t thread_count)
        : thread_count_(std::max<std::size_t>(thread_count, 1)) {
        workers_.reserve(thread_count_ - 1);
        try {
            for (std::size_t worker = 1; worker < thread_count_; ++worker) {
                workers_.emplace_back([this, worker] { worker_loop(worker); });
            }
        } catch (...) {
            {
                std::lock_guard lock(mutex_);
                stopping_ = true;
            }
            work_ready_.notify_all();
            for (std::thread& worker : workers_) {
                if (worker.joinable()) worker.join();
            }
            throw;
        }
    }

    DayParallelExecutor(const DayParallelExecutor&) = delete;
    DayParallelExecutor& operator=(const DayParallelExecutor&) = delete;

    ~DayParallelExecutor() {
        {
            std::lock_guard lock(mutex_);
            stopping_ = true;
        }
        work_ready_.notify_all();
        for (std::thread& worker : workers_) {
            if (worker.joinable()) worker.join();
        }
    }

    std::size_t thread_count() const { return thread_count_; }

    template <typename Function>
    bool for_each(const py::ssize_t begin, const py::ssize_t end, Function&& function,
                  std::size_t minimum_rows = kRowsPerThreadThreshold) {
        const py::ssize_t count = end - begin;
        if (thread_count_ == 1
            || count < static_cast<py::ssize_t>(thread_count_ * minimum_rows)) {
            for (py::ssize_t row = begin; row < end; ++row) function(row);
            return false;
        }

        std::vector<std::exception_ptr> errors(static_cast<std::size_t>(count));
        std::function<void(py::ssize_t)> safe_function = [&, begin](const py::ssize_t row) {
            try {
                function(row);
            } catch (...) {
                errors[static_cast<std::size_t>(row - begin)] = std::current_exception();
            }
        };
        {
            std::lock_guard lock(mutex_);
            begin_ = begin;
            end_ = end;
            function_ = safe_function;
            unfinished_workers_ = workers_.size();
            ++generation_;
        }
        work_ready_.notify_all();
        run_chunk(0, begin, end, safe_function);
        {
            std::unique_lock lock(mutex_);
            work_done_.wait(lock, [this] { return unfinished_workers_ == 0; });
            function_ = {};
        }
        for (const std::exception_ptr& error : errors) {
            if (error) std::rethrow_exception(error);
        }
        return true;
    }

private:
    void run_chunk(
        const std::size_t worker,
        const py::ssize_t begin,
        const py::ssize_t end,
        const std::function<void(py::ssize_t)>& function
    ) const {
        const py::ssize_t count = end - begin;
        const py::ssize_t first = begin + count * static_cast<py::ssize_t>(worker)
            / static_cast<py::ssize_t>(thread_count_);
        const py::ssize_t last = begin + count * static_cast<py::ssize_t>(worker + 1)
            / static_cast<py::ssize_t>(thread_count_);
        for (py::ssize_t row = first; row < last; ++row) function(row);
    }

    void worker_loop(const std::size_t worker) {
        std::size_t observed_generation = 0;
        while (true) {
            py::ssize_t begin;
            py::ssize_t end;
            std::function<void(py::ssize_t)> function;
            {
                std::unique_lock lock(mutex_);
                work_ready_.wait(lock, [this, observed_generation] {
                    return stopping_ || generation_ != observed_generation;
                });
                if (stopping_) return;
                observed_generation = generation_;
                begin = begin_;
                end = end_;
                function = function_;
            }
            run_chunk(worker, begin, end, function);
            {
                std::lock_guard lock(mutex_);
                --unfinished_workers_;
                if (unfinished_workers_ == 0) work_done_.notify_one();
            }
        }
    }

    std::size_t thread_count_;
    std::mutex mutex_;
    std::condition_variable work_ready_;
    std::condition_variable work_done_;
    py::ssize_t begin_ = 0;
    py::ssize_t end_ = 0;
    std::function<void(py::ssize_t)> function_;
    std::size_t unfinished_workers_ = 0;
    std::size_t generation_ = 0;
    bool stopping_ = false;
    std::vector<std::thread> workers_;
};

enum IntegerColumn : std::size_t {
    kSessionIndex = 0,
    kInstrumentId = 1,
    kTimestampUs = 2,
    kDateOrdinal = 3,
    kSymbolId = 4,
    kAssetTypeId = 5,
    kExchangeId = 6,
    kListedOrdinal = 7,
    kDelistedOrdinal = 8,
};

enum FloatColumn : std::size_t {
    kOpen = 0,
    kHigh = 1,
    kLow = 2,
    kClose = 3,
    kCloseUnadjusted = 4,
    kVolume = 5,
    kAtr14 = 6,
    kVolumeSma20 = 7,
    kDollarVolume20 = 8,
    kReturn20d = 9,
    kReturn60d = 10,
    kSma10 = 11,
    kSma20 = 12,
    kSma50 = 13,
    kSma100 = 14,
    kSma200 = 15,
    kEma12 = 16,
    kEma15 = 17,
    kEma20 = 18,
    kEma50 = 19,
    kRsi2 = 20,
    kRsi5 = 21,
    kRsi14 = 22,
    kZscore5 = 23,
    kZscore10 = 24,
    kZscore20 = 25,
    kPrevSma10 = 26,
    kPrevSma20 = 27,
    kPrevSma50 = 28,
    kPrevSma100 = 29,
    kPrevSma200 = 30,
    kPrevEma12 = 31,
    kPrevEma15 = 32,
    kPrevEma20 = 33,
    kPrevEma50 = 34,
};

enum class StrategyKind {
    Trend,
    MeanReversion,
    MomentumBreakout,
    IslandReversal,
    DoubleBottom,
    HeadShouldersBottom,
    RoundedBottom,
    VReversal,
    SupportResistance,
};
enum class Action : std::int8_t { Sell = -1, Buy = 1 };

class BacktestCancelled final : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

template <typename T>
struct MatrixView {
    const char* data;
    py::ssize_t rows;
    py::ssize_t columns;
    py::ssize_t row_stride;
    py::ssize_t column_stride;

    T at(py::ssize_t row, std::size_t column) const {
        return *reinterpret_cast<const T*>(
            data + row * row_stride + static_cast<py::ssize_t>(column) * column_stride
        );
    }
};

struct MergerSettlement {
    std::int64_t date;
    std::string symbol;
    std::string kind;
    double price;
    double cash_component;

    bool operator==(const MergerSettlement&) const = default;
};

struct DatasetView {
    py::array integers_owner;
    py::array floats_owner;
    MatrixView<std::int64_t> integers;
    MatrixView<double> floats;
    std::vector<std::string> symbols;
    std::vector<std::string> asset_types;
    std::vector<std::string> exchanges;
    std::vector<std::int32_t> history_sessions;
    std::map<std::int64_t, std::map<std::int64_t, double>> split_adjustments;
    std::map<std::int64_t, MergerSettlement> mergers;
    py::dict support_resistance_hydration;
    py::object frozen_geometry = py::none();
    support_resistance::RiskContext support_risk_context;

    bool before_listing(py::ssize_t row) const {
        // A missing listing date is the minimum int64 sentinel.
        return integers.at(row, kDateOrdinal) < integers.at(row, kListedOrdinal);
    }
};

struct SessionRange {
    py::ssize_t begin;
    py::ssize_t end;
    std::int64_t session_index;
    std::int64_t date_ordinal;
    std::int64_t timestamp_us;
};

struct CostConfig {
    double commission_bps = 1.0;
    double commission_min = 1.0;
    double slippage_bps = 5.0;
};

struct UniversePolicy {
    std::set<std::string> asset_types;
    std::set<std::string> exchanges;
    double minimum_unadjusted_close;
    double minimum_dollar_volume_20;
    std::int32_t minimum_history_sessions;
};

enum class UniverseExclusion {
    None,
    AssetType,
    Exchange,
    BeforeListing,
    AfterDelisting,
    Price,
    Liquidity,
    History,
};

struct StrategyConfig {
    StrategyKind kind;
    execution_profile::Calendar profile;
    double minimum_strength = 50.0;
    int max_positions = 10;
    double position_size_pct = 0.1;

    std::size_t fast_column = 0;
    std::size_t slow_column = 0;
    std::size_t previous_fast_column = 0;
    std::size_t previous_slow_column = 0;
    std::string fast_key;
    std::string slow_key;
    double volume_multiplier = 0.0;
    double stop_loss_pct = 0.0;
    double stop_loss_atr = 0.0;
    double take_profit_atr = 0.0;

    std::size_t zscore_column = 0;
    int zscore_lookback = 0;
    double zscore_entry = 0.0;
    double zscore_exit = 0.0;
    double take_profit_pct = 0.0;
    int max_holding_days = 0;

    double minimum_return_20d = 0.0;
    double breakout_buffer_pct = 0.0;
    double exit_return_20d = 0.0;

    std::optional<PatternConfig> pattern;
    support_resistance::Config support_resistance;
};

struct Position {
    double quantity;
    double average_entry_price;
    std::int64_t entry_session;
    std::int32_t symbol_id;
    std::int64_t entry_date_ordinal;
    std::optional<PatternSetup> pattern_setup;
    std::vector<std::string> entry_history_json;
    std::string_view entry_signal_features_json;
    std::optional<support_resistance::JsonObject> support_entry_signal_features;
};

struct StrengthComponentAudit {
    std::string key;
    double raw_value;
    double normalized_score;
    double weight;
    double gate = 0., ideal = 0.;
};

struct SignalRecord {
    std::int64_t session_index;
    std::int64_t instrument_id;
    std::int64_t timestamp_us;
    std::int32_t symbol_id;
    Action action;
    double score;
    double strength_score = std::numeric_limits<double>::quiet_NaN();
    std::int32_t strength_rank = 0;
    bool passes_threshold = true;
    std::string reason;
    py::ssize_t dataset_row = 0;
    double position = 0.0;
    double average_entry_price = std::numeric_limits<double>::quiet_NaN();
    std::int64_t position_holding_days = -1;
    bool trend_crossover = false;
    std::string strength_model_version;
    std::vector<StrengthComponentAudit> strength_components;
    std::string metadata_json;
    std::size_t metadata_index = 0;
    std::optional<PatternSetup> pattern_setup;
    std::string pattern_setup_json;
    std::string strength_json;
    std::int64_t date_ordinal = 0;
    bool has_entry_channel = false;
    double entry_channel_lower = std::numeric_limits<double>::quiet_NaN();
    double entry_channel_upper = std::numeric_limits<double>::quiet_NaN();
    double entry_channel_lower_slope = 0.0;
    double entry_channel_upper_slope = 0.0;
    std::string support_setup;
    std::string support_entry_channel_json;
    support_resistance::JsonObject support_metadata;
    std::optional<support_resistance::EntryChannel> support_entry_channel;
    std::optional<support_resistance::Setup> support_setup_kind;
    std::string event_risk_json;
    bool event_risk_blocked = false;
    bool event_risk_exit = false;
    std::optional<double> profile_rank;
    double budget_scale = 1.;
    double profile_close = 0., profile_atr = 0.;
};

struct EventRiskGate {
    bool block_entry;
    bool exit_position;
    std::vector<std::pair<std::int64_t, std::int64_t>> ranges;
    std::string metadata_json;
};

struct SupportAuditRecord {
    std::int32_t date_ordinal = 0;
    std::string event_type;
    std::string zone_key;
    std::string setup;
    double score = std::numeric_limits<double>::quiet_NaN();
    std::int64_t posterior_sample_count = -1;
    double lower_price = std::numeric_limits<double>::quiet_NaN();
    double upper_price = std::numeric_limits<double>::quiet_NaN();
    std::string payload_json;
};

struct KernelResult {
    // One arena per result. Views never outlive the result and remain stable
    // across vector growth, staged entries and input chunk boundaries.
    std::pmr::monotonic_buffer_resource text;
    std::size_t text_bytes = 0;
    std::string_view store(std::string_view value) {
        if (value.empty()) return "";
        auto* bytes = static_cast<char*>(text.allocate(value.size(), 1));
        std::memcpy(bytes, value.data(), value.size());
        text_bytes += value.size();
        return {bytes, value.size()};
    }

    bool event_risk_enabled = false;
    std::int64_t event_risk_blocked_entries = 0;
    std::int64_t event_risk_exit_signals = 0;
    double initial_cash = 0.0;
    double final_equity = 0.0;
    double total_return = 0.0;
    double max_drawdown = 0.0;
    double total_fees = 0.0;
    double total_slippage = 0.0;
    double delisting_zero_write_off = 0.0;
    std::int64_t trading_days = 0;
    std::int32_t intra_run_threads = 1;
    std::int64_t parallel_sessions = 0;
    std::int64_t serial_sessions = 0;
    double warmup_ms = 0.0;
    double signal_generation_ms = 0.0;
    std::vector<std::string> symbols;

    std::vector<std::int64_t> signal_session_index;
    std::vector<std::int64_t> signal_instrument_id;
    std::vector<std::int64_t> signal_timestamp_us;
    std::vector<std::int32_t> signal_symbol_id;
    std::vector<std::int8_t> signal_action;
    std::vector<double> signal_score;
    std::vector<double> signal_strength_score;
    std::vector<std::int32_t> signal_strength_rank;
    std::vector<std::uint8_t> signal_passes_threshold;
    std::vector<std::string> signal_reason;
    std::vector<std::string_view> signal_metadata_json;

    std::vector<std::int64_t> trade_session_index;
    std::vector<std::int64_t> trade_signal_session_index;
    std::vector<std::int64_t> trade_instrument_id;
    std::vector<std::int32_t> trade_symbol_id;
    std::vector<std::int8_t> trade_side;
    std::vector<double> trade_quantity;
    std::vector<double> trade_price;
    std::vector<double> trade_fee;
    std::vector<double> trade_reference_price;
    std::vector<double> trade_slippage_cost;
    std::vector<std::int64_t> trade_execution_timestamp_us;
    std::vector<std::int64_t> trade_signal_timestamp_us;
    std::vector<std::int64_t> trade_execution_date_ordinal;
    std::vector<std::string> trade_reason;
    std::vector<std::string_view> trade_entry_signal_features_json;
    std::vector<std::string> trade_setup_id;
    std::vector<std::int8_t> trade_stage_index;
    std::vector<std::string> trade_stage_key;
    std::vector<double> trade_position_quantity_before;
    std::vector<double> trade_position_quantity_after;
    std::vector<double> trade_position_average_entry_price_after;
    std::vector<double> trade_stage_target_pct;
    std::vector<double> trade_slippage_bps;
    std::vector<double> trade_gross_notional;
    std::vector<double> trade_net_cash_flow;

    std::vector<std::int64_t> equity_session_index;
    std::vector<std::int64_t> equity_timestamp_us;
    std::vector<double> equity_cash;
    std::vector<double> equity_value;
    std::vector<double> equity_drawdown;
    std::vector<double> equity_gross_exposure;
    std::vector<std::int32_t> equity_holdings_count;
    std::vector<std::string_view> equity_positions_json;
    std::vector<std::string_view> equity_metrics_json;

    std::vector<std::int64_t> position_session_index;
    std::vector<std::int64_t> position_instrument_id;
    std::vector<std::int32_t> position_symbol_id;
    std::vector<double> position_quantity;
    std::vector<double> position_average_entry_price;
    std::vector<double> position_close;
    std::vector<double> position_market_value;
    std::vector<std::int64_t> position_entry_date_ordinal;
    std::vector<std::string_view> position_entry_signal_features_json;

    bool has_universe_membership = false;
    std::vector<std::int64_t> universe_session_index;
    std::vector<std::int64_t> universe_date_ordinal;
    std::vector<std::int32_t> universe_eligible_count;
    std::vector<std::int32_t> universe_excluded_asset_type;
    std::vector<std::int32_t> universe_excluded_exchange;
    std::vector<std::int32_t> universe_excluded_before_listing;
    std::vector<std::int32_t> universe_excluded_after_delisting;
    std::vector<std::int32_t> universe_excluded_price;
    std::vector<std::int32_t> universe_excluded_liquidity;
    std::vector<std::int32_t> universe_excluded_history;

    std::vector<std::int64_t> support_event_instrument_id;
    std::vector<std::int32_t> support_event_symbol_id;
    std::vector<std::uint8_t> support_event_materialization;
    std::vector<std::int32_t> support_event_date_ordinal;
    std::vector<std::string> support_event_type;
    std::vector<std::string> support_event_zone_key;
    std::vector<std::string> support_event_setup;
    std::vector<double> support_event_score;
    std::vector<std::int64_t> support_event_posterior_sample_count;
    std::vector<double> support_event_lower_price;
    std::vector<double> support_event_upper_price;
    std::vector<std::string_view> support_event_json;
    std::vector<std::int64_t> support_zone_instrument_id;
    std::vector<std::int32_t> support_zone_symbol_id;
    std::vector<std::string_view> support_zone_version_json;
    std::vector<std::int64_t> support_regime_instrument_id;
    std::vector<std::int32_t> support_regime_symbol_id;
    std::vector<std::string_view> support_regime_version_json;
};

// Compare the backing vectors without materializing large Python strings.
// The Python diagnostic walk is used only to localize a mismatch.
template<class T>
bool ledger_equal(const T& a, const T& b) { return a == b; }

bool ledger_equal(double a, double b) { return std::isfinite(a) && a == b; }

bool ledger_equal(const std::vector<double>& a, const std::vector<double>& b) {
    return a.size() == b.size() && std::equal(a.begin(), a.end(), b.begin(), [](double x, double y) {
        return ledger_equal(x, y) || (std::isnan(x) && std::isnan(y));
    });
}

bool same_ledger(const KernelResult& a, const KernelResult& b) {
    return ledger_equal(a.event_risk_enabled, b.event_risk_enabled)
        && ledger_equal(a.event_risk_blocked_entries, b.event_risk_blocked_entries)
        && ledger_equal(a.event_risk_exit_signals, b.event_risk_exit_signals)
        && ledger_equal(a.initial_cash, b.initial_cash)
        && ledger_equal(a.final_equity, b.final_equity)
        && ledger_equal(a.total_return, b.total_return)
        && ledger_equal(a.max_drawdown, b.max_drawdown)
        && ledger_equal(a.total_fees, b.total_fees)
        && ledger_equal(a.total_slippage, b.total_slippage)
        && ledger_equal(a.delisting_zero_write_off, b.delisting_zero_write_off)
        && ledger_equal(a.trading_days, b.trading_days)
        && ledger_equal(a.has_universe_membership, b.has_universe_membership)
        && ledger_equal(a.symbols, b.symbols)
        && ledger_equal(a.signal_session_index, b.signal_session_index)
        && ledger_equal(a.signal_instrument_id, b.signal_instrument_id)
        && ledger_equal(a.signal_timestamp_us, b.signal_timestamp_us)
        && ledger_equal(a.signal_symbol_id, b.signal_symbol_id)
        && ledger_equal(a.signal_action, b.signal_action)
        && ledger_equal(a.signal_score, b.signal_score)
        && ledger_equal(a.signal_strength_score, b.signal_strength_score)
        && ledger_equal(a.signal_strength_rank, b.signal_strength_rank)
        && ledger_equal(a.signal_passes_threshold, b.signal_passes_threshold)
        && ledger_equal(a.signal_reason, b.signal_reason)
        && ledger_equal(a.signal_metadata_json, b.signal_metadata_json)
        && ledger_equal(a.trade_session_index, b.trade_session_index)
        && ledger_equal(a.trade_signal_session_index, b.trade_signal_session_index)
        && ledger_equal(a.trade_instrument_id, b.trade_instrument_id)
        && ledger_equal(a.trade_symbol_id, b.trade_symbol_id)
        && ledger_equal(a.trade_side, b.trade_side)
        && ledger_equal(a.trade_quantity, b.trade_quantity)
        && ledger_equal(a.trade_price, b.trade_price)
        && ledger_equal(a.trade_fee, b.trade_fee)
        && ledger_equal(a.trade_reference_price, b.trade_reference_price)
        && ledger_equal(a.trade_slippage_cost, b.trade_slippage_cost)
        && ledger_equal(a.trade_execution_timestamp_us, b.trade_execution_timestamp_us)
        && ledger_equal(a.trade_signal_timestamp_us, b.trade_signal_timestamp_us)
        && ledger_equal(a.trade_execution_date_ordinal, b.trade_execution_date_ordinal)
        && ledger_equal(a.trade_reason, b.trade_reason)
        && ledger_equal(a.trade_entry_signal_features_json, b.trade_entry_signal_features_json)
        && ledger_equal(a.trade_setup_id, b.trade_setup_id)
        && ledger_equal(a.trade_stage_index, b.trade_stage_index)
        && ledger_equal(a.trade_stage_key, b.trade_stage_key)
        && ledger_equal(a.trade_position_quantity_before, b.trade_position_quantity_before)
        && ledger_equal(a.trade_position_quantity_after, b.trade_position_quantity_after)
        && ledger_equal(a.trade_position_average_entry_price_after, b.trade_position_average_entry_price_after)
        && ledger_equal(a.trade_stage_target_pct, b.trade_stage_target_pct)
        && ledger_equal(a.trade_slippage_bps, b.trade_slippage_bps)
        && ledger_equal(a.trade_gross_notional, b.trade_gross_notional)
        && ledger_equal(a.trade_net_cash_flow, b.trade_net_cash_flow)
        && ledger_equal(a.equity_session_index, b.equity_session_index)
        && ledger_equal(a.equity_timestamp_us, b.equity_timestamp_us)
        && ledger_equal(a.equity_cash, b.equity_cash)
        && ledger_equal(a.equity_value, b.equity_value)
        && ledger_equal(a.equity_drawdown, b.equity_drawdown)
        && ledger_equal(a.equity_gross_exposure, b.equity_gross_exposure)
        && ledger_equal(a.equity_holdings_count, b.equity_holdings_count)
        && ledger_equal(a.equity_positions_json, b.equity_positions_json)
        && ledger_equal(a.equity_metrics_json, b.equity_metrics_json)
        && ledger_equal(a.position_session_index, b.position_session_index)
        && ledger_equal(a.position_instrument_id, b.position_instrument_id)
        && ledger_equal(a.position_symbol_id, b.position_symbol_id)
        && ledger_equal(a.position_quantity, b.position_quantity)
        && ledger_equal(a.position_average_entry_price, b.position_average_entry_price)
        && ledger_equal(a.position_close, b.position_close)
        && ledger_equal(a.position_market_value, b.position_market_value)
        && ledger_equal(a.position_entry_date_ordinal, b.position_entry_date_ordinal)
        && ledger_equal(a.position_entry_signal_features_json, b.position_entry_signal_features_json)
        && ledger_equal(a.universe_session_index, b.universe_session_index)
        && ledger_equal(a.universe_date_ordinal, b.universe_date_ordinal)
        && ledger_equal(a.universe_eligible_count, b.universe_eligible_count)
        && ledger_equal(a.universe_excluded_asset_type, b.universe_excluded_asset_type)
        && ledger_equal(a.universe_excluded_exchange, b.universe_excluded_exchange)
        && ledger_equal(a.universe_excluded_before_listing, b.universe_excluded_before_listing)
        && ledger_equal(a.universe_excluded_after_delisting, b.universe_excluded_after_delisting)
        && ledger_equal(a.universe_excluded_price, b.universe_excluded_price)
        && ledger_equal(a.universe_excluded_liquidity, b.universe_excluded_liquidity)
        && ledger_equal(a.universe_excluded_history, b.universe_excluded_history)
        && ledger_equal(a.support_event_instrument_id, b.support_event_instrument_id)
        && ledger_equal(a.support_event_symbol_id, b.support_event_symbol_id)
        && ledger_equal(a.support_event_materialization, b.support_event_materialization)
        && ledger_equal(a.support_event_date_ordinal, b.support_event_date_ordinal)
        && ledger_equal(a.support_event_type, b.support_event_type)
        && ledger_equal(a.support_event_zone_key, b.support_event_zone_key)
        && ledger_equal(a.support_event_setup, b.support_event_setup)
        && ledger_equal(a.support_event_score, b.support_event_score)
        && ledger_equal(a.support_event_posterior_sample_count, b.support_event_posterior_sample_count)
        && ledger_equal(a.support_event_lower_price, b.support_event_lower_price)
        && ledger_equal(a.support_event_upper_price, b.support_event_upper_price)
        && ledger_equal(a.support_event_json, b.support_event_json)
        && ledger_equal(a.support_zone_instrument_id, b.support_zone_instrument_id)
        && ledger_equal(a.support_zone_symbol_id, b.support_zone_symbol_id)
        && ledger_equal(a.support_zone_version_json, b.support_zone_version_json)
        && ledger_equal(a.support_regime_instrument_id, b.support_regime_instrument_id)
        && ledger_equal(a.support_regime_symbol_id, b.support_regime_symbol_id)
        && ledger_equal(a.support_regime_version_json, b.support_regime_version_json);
}

py::dict required_dict(const py::dict& parent, const char* key) {
    if (!parent.contains(key) || !py::isinstance<py::dict>(parent[key])) {
        throw std::invalid_argument(std::string("missing object: ") + key);
    }
    return py::cast<py::dict>(parent[key]);
}

double number_or(const py::dict& value, const char* key, double fallback) {
    return value.contains(key) && !value[key].is_none() ? py::cast<double>(value[key]) : fallback;
}

int integer_or(const py::dict& value, const char* key, int fallback) {
    return value.contains(key) && !value[key].is_none() ? py::cast<int>(value[key]) : fallback;
}

std::string upper_trimmed(std::string value) {
    const auto first = std::find_if_not(value.begin(), value.end(), [](unsigned char character) {
        return std::isspace(character) != 0;
    });
    const auto last = std::find_if_not(value.rbegin(), value.rend(), [](unsigned char character) {
        return std::isspace(character) != 0;
    }).base();
    if (first >= last) return {};
    std::string result(first, last);
    std::transform(result.begin(), result.end(), result.begin(), [](unsigned char character) {
        return static_cast<char>(std::toupper(character));
    });
    return result;
}

std::set<std::string> normalized_string_set(
    const py::dict& value,
    const char* key,
    const std::vector<std::string>& fallback
) {
    std::set<std::string> result;
    if (!value.contains(key)) {
        result.insert(fallback.begin(), fallback.end());
        return result;
    }
    for (const py::handle raw : py::reinterpret_borrow<py::iterable>(value[key])) {
        const std::string normalized = upper_trimmed(py::cast<std::string>(py::str(raw)));
        if (!normalized.empty()) result.insert(normalized);
    }
    return result;
}

std::optional<UniversePolicy> parse_universe_policy(const py::dict& runtime) {
    const py::dict params = required_dict(runtime, "params");
    if (!params.contains("universe") || !py::isinstance<py::dict>(params["universe"])) {
        return std::nullopt;
    }
    const py::dict universe = py::cast<py::dict>(params["universe"]);
    if (!universe.contains("policy") || universe["policy"].is_none()) return std::nullopt;
    if (!py::isinstance<py::dict>(universe["policy"])) {
        throw std::invalid_argument("universe.policy must be an object");
    }
    const py::dict value = py::cast<py::dict>(universe["policy"]);
    const std::string type = value.contains("type") && !value["type"].is_none()
        ? py::cast<std::string>(py::str(value["type"])) : "point_in_time_liquid";
    const std::string membership_as_of = value.contains("membershipAsOf")
        && !value["membershipAsOf"].is_none()
        ? py::cast<std::string>(py::str(value["membershipAsOf"])) : "signal_close";
    const std::string existing_position_policy = value.contains("existingPositionPolicy")
        && !value["existingPositionPolicy"].is_none()
        ? py::cast<std::string>(py::str(value["existingPositionPolicy"])) : "exit_only";
    const std::string delisting_value_policy = value.contains("delistingValuePolicy")
        && !value["delistingValuePolicy"].is_none()
        ? py::cast<std::string>(py::str(value["delistingValuePolicy"]))
        : "zero_with_last_close_sensitivity";
    UniversePolicy policy{
        normalized_string_set(value, "assetTypes", {"CS"}),
        normalized_string_set(value, "exchanges", {"XNAS", "XNYS", "XASE"}),
        number_or(value, "minUnadjustedClose", 5.0),
        number_or(value, "minDollarVolume20", 10'000'000.0),
        static_cast<std::int32_t>(integer_or(value, "minHistorySessions", 200)),
    };
    if (type != "point_in_time_liquid") {
        throw std::invalid_argument("unsupported universePolicy type");
    }
    if (policy.asset_types.empty() || policy.exchanges.empty()) {
        throw std::invalid_argument("universePolicy assetTypes and exchanges must be non-empty");
    }
    if (!std::isfinite(policy.minimum_unadjusted_close)
        || !std::isfinite(policy.minimum_dollar_volume_20)
        || policy.minimum_unadjusted_close <= 0.0 || policy.minimum_dollar_volume_20 <= 0.0) {
        throw std::invalid_argument("universePolicy price and liquidity thresholds must be positive");
    }
    if (policy.minimum_history_sessions < 20 || policy.minimum_history_sessions > 252) {
        throw std::invalid_argument("universePolicy minHistorySessions must be between 20 and 252");
    }
    if (membership_as_of != "signal_close") {
        throw std::invalid_argument("universePolicy membershipAsOf must be signal_close");
    }
    if (existing_position_policy != "exit_only") {
        throw std::invalid_argument("universePolicy existingPositionPolicy must be exit_only");
    }
    if (delisting_value_policy != "zero_with_last_close_sensitivity") {
        throw std::invalid_argument(
            "universePolicy delistingValuePolicy must be zero_with_last_close_sensitivity"
        );
    }
    return policy;
}

std::size_t float_column(const std::string& name) {
    static const std::unordered_map<std::string, std::size_t> columns = {
        {"sma_10", kSma10}, {"sma_20", kSma20}, {"sma_50", kSma50},
        {"sma_100", kSma100}, {"sma_200", kSma200}, {"ema_12", kEma12},
        {"ema_15", kEma15}, {"ema_20", kEma20}, {"ema_50", kEma50},
        {"prev_sma_10", kPrevSma10}, {"prev_sma_20", kPrevSma20},
        {"prev_sma_50", kPrevSma50}, {"prev_sma_100", kPrevSma100},
        {"prev_sma_200", kPrevSma200}, {"prev_ema_12", kPrevEma12},
        {"prev_ema_15", kPrevEma15}, {"prev_ema_20", kPrevEma20},
        {"prev_ema_50", kPrevEma50}, {"zscore_5", kZscore5},
        {"zscore_10", kZscore10}, {"zscore_20", kZscore20},
    };
    const auto found = columns.find(name);
    if (found == columns.end()) throw std::invalid_argument("prepared dataset does not contain " + name);
    return found->second;
}

StrategyConfig parse_strategy(const py::dict& runtime) {
    const std::string type = py::cast<std::string>(runtime["strategy_type"]);
    const py::dict params = required_dict(runtime, "params");
    const py::dict signal = required_dict(params, "signal");
    const py::dict risk = required_dict(params, "risk");
    StrategyConfig config{};
    config.profile = execution_profile::calendar(type, signal, runtime);
    config.minimum_strength = number_or(signal, "min_strength_score", 50.0);
    config.max_positions = integer_or(risk, "max_positions", 10);
    config.position_size_pct = number_or(risk, "position_size_pct", 0.1);
    if (!std::isfinite(config.minimum_strength)
        || config.minimum_strength < 0.0 || config.minimum_strength > 100.0) {
        throw std::invalid_argument("signal.min_strength_score must be within [0, 100]");
    }
    if (config.max_positions <= 0 || !std::isfinite(config.position_size_pct)
        || config.position_size_pct <= 0.0 || config.position_size_pct > 1.0) {
        throw std::invalid_argument("invalid native portfolio risk configuration");
    }

    config.stop_loss_pct = number_or(risk, "stop_loss_pct", 0.0);
    if (type == "trend") {
        config.kind = StrategyKind::Trend;
        const py::dict fast = required_dict(signal, "fast_indicator");
        const py::dict slow = required_dict(signal, "slow_indicator");
        config.fast_key = py::cast<std::string>(fast["kind"]) + "_" + std::to_string(py::cast<int>(fast["window"]));
        config.slow_key = py::cast<std::string>(slow["kind"]) + "_" + std::to_string(py::cast<int>(slow["window"]));
        config.fast_column = float_column(config.fast_key);
        config.slow_column = float_column(config.slow_key);
        config.previous_fast_column = float_column("prev_" + config.fast_key);
        config.previous_slow_column = float_column("prev_" + config.slow_key);
        config.volume_multiplier = py::cast<double>(signal["volume_multiplier"]);
        config.stop_loss_atr = py::cast<double>(risk["stop_loss_atr"]);
        config.take_profit_atr = py::cast<double>(risk["take_profit_atr"]);
    } else if (type == "mean_reversion") {
        config.kind = StrategyKind::MeanReversion;
        config.zscore_lookback = py::cast<int>(signal["lookback_window"]);
        config.zscore_column = float_column("zscore_" + std::to_string(config.zscore_lookback));
        config.zscore_entry = py::cast<double>(signal["zscore_entry"]);
        config.zscore_exit = py::cast<double>(signal["zscore_exit"]);
        config.take_profit_pct = py::cast<double>(risk["take_profit_pct"]);
        config.max_holding_days = integer_or(risk, "max_holding_days", 0);
    } else if (type == "momentum_breakout") {
        config.kind = StrategyKind::MomentumBreakout;
        config.minimum_return_20d = py::cast<double>(signal["minimum_return_20d"]);
        config.breakout_buffer_pct = py::cast<double>(signal["breakout_buffer_pct"]);
        config.volume_multiplier = py::cast<double>(signal["volume_multiplier"]);
        config.exit_return_20d = py::cast<double>(signal["exit_return_20d"]);
        config.take_profit_pct = py::cast<double>(risk["take_profit_pct"]);
    } else if (type == "island_reversal" || type == "double_bottom"
        || type == "head_shoulders_bottom" || type == "rounded_bottom"
        || type == "v_reversal") {
        config.pattern = parse_pattern_config(runtime);
        config.minimum_strength = config.pattern->minimum_strength;
        config.max_positions = config.pattern->risk.max_positions;
        config.position_size_pct = config.pattern->risk.position_size_pct;
        if (type == "island_reversal") config.kind = StrategyKind::IslandReversal;
        else if (type == "double_bottom") config.kind = StrategyKind::DoubleBottom;
        else if (type == "head_shoulders_bottom") config.kind = StrategyKind::HeadShouldersBottom;
        else if (type == "rounded_bottom") config.kind = StrategyKind::RoundedBottom;
        else config.kind = StrategyKind::VReversal;
    } else if (type == "support_resistance") {
        config.kind = StrategyKind::SupportResistance;
        config.support_resistance = parse_support_resistance_config(signal, risk);
    } else {
        throw std::invalid_argument("native full backtest is not implemented: " + type);
    }
    return config;
}

std::int64_t ordinal_value(const py::handle& value) {
    if (py::isinstance<py::int_>(value)) return py::cast<std::int64_t>(value);
    if (py::isinstance<py::str>(value)) {
        return py::cast<std::int64_t>(
            py::module_::import("datetime").attr("date").attr("fromisoformat")(value).attr("toordinal")()
        );
    }
    if (py::hasattr(value, "toordinal")) return py::cast<std::int64_t>(value.attr("toordinal")());
    throw std::invalid_argument("backtest date must be an ordinal, date, or ISO date");
}

std::int64_t option_ordinal(
    const py::dict& options,
    const char* ordinal_key,
    const char* date_key,
    std::int64_t fallback
) {
    if (options.contains(ordinal_key) && !options[ordinal_key].is_none()) {
        return ordinal_value(options[ordinal_key]);
    }
    if (options.contains(date_key) && !options[date_key].is_none()) {
        return ordinal_value(options[date_key]);
    }
    return fallback;
}

template <typename T>
MatrixView<T> matrix_view(const py::array& array, std::size_t expected_columns, const char* label) {
    if (!array.dtype().is(py::dtype::of<T>())) {
        throw std::invalid_argument(std::string(label) + " dtype is invalid");
    }
    const py::buffer_info info = array.request();
    if (info.ndim != 2 || info.shape[1] != static_cast<py::ssize_t>(expected_columns)) {
        throw std::invalid_argument(std::string(label) + " shape is invalid");
    }
    if (info.shape[0] > 1 && info.strides[0] != static_cast<py::ssize_t>(sizeof(T))) {
        throw std::invalid_argument(std::string(label) + " must use Fortran column-major storage");
    }
    if (info.shape[1] > 1
        && info.strides[1] != info.shape[0] * static_cast<py::ssize_t>(sizeof(T))) {
        throw std::invalid_argument(std::string(label) + " must use Fortran column-major storage");
    }
    return {
        static_cast<const char*>(info.ptr), info.shape[0], info.shape[1],
        info.strides[0], info.strides[1]
    };
}

DatasetView parse_dataset(const py::object& dataset) {
    DatasetView view;
    view.integers_owner = py::cast<py::array>(dataset.attr("integers"));
    view.floats_owner = py::cast<py::array>(dataset.attr("floats"));
    view.integers = matrix_view<std::int64_t>(view.integers_owner, kIntegerColumns, "dataset.integers");
    view.floats = matrix_view<double>(view.floats_owner, kFloatColumns, "dataset.floats");
    if (view.integers.rows != view.floats.rows) {
        throw std::invalid_argument("prepared dataset integer/float row count differs");
    }
    const py::dict sidecar = py::cast<py::dict>(dataset.attr("sidecar"));
    if (sidecar.contains("symbols")) view.symbols = py::cast<std::vector<std::string>>(sidecar["symbols"]);
    if (sidecar.contains("asset_types")) {
        view.asset_types = py::cast<std::vector<std::string>>(sidecar["asset_types"]);
        for (std::string& value : view.asset_types) value = upper_trimmed(std::move(value));
    }
    if (sidecar.contains("exchanges")) {
        view.exchanges = py::cast<std::vector<std::string>>(sidecar["exchanges"]);
        for (std::string& value : view.exchanges) value = upper_trimmed(std::move(value));
    }
    if (view.symbols.empty() && view.integers.rows > 0) {
        throw std::invalid_argument("prepared dataset symbol mapping is missing");
    }
    if (sidecar.contains("corporate_actions") && !sidecar["corporate_actions"].is_none()) {
        for (const py::handle raw : py::reinterpret_borrow<py::iterable>(sidecar["corporate_actions"])) {
            const py::sequence item = py::cast<py::sequence>(raw);
            if (py::len(item) != 3) throw std::invalid_argument("split adjustment must have three fields");
            const std::int64_t day = ordinal_value(item[0]);
            const std::int64_t instrument_id = py::cast<std::int64_t>(item[1]);
            const double factor = py::cast<double>(item[2]);
            if (!std::isfinite(factor) || factor <= 0.0) {
                throw std::invalid_argument("split adjustment factor must be positive and finite");
            }
            double& combined = view.split_adjustments[day][instrument_id];
            combined = combined == 0.0 ? factor : combined * factor;
            if (!std::isfinite(combined) || combined <= 0.0) {
                throw std::invalid_argument("combined split adjustment must be positive and finite");
            }
        }
    }
    if (sidecar.contains("merger_settlements")) {
        if (!py::isinstance<py::list>(sidecar["merger_settlements"])) {
            throw std::invalid_argument("merger_settlements must be a list");
        }
        for (const py::handle raw : py::cast<py::list>(sidecar["merger_settlements"])) {
            if (!py::isinstance<py::dict>(raw)) {
                throw std::invalid_argument("merger settlement must be an object");
            }
            const auto item = py::reinterpret_borrow<py::dict>(raw);
            if (!item.contains("date") || !py::isinstance<py::str>(item["date"])
                || !item.contains("instrument_id") || !py::isinstance<py::int_>(item["instrument_id"])
                || py::isinstance<py::bool_>(item["instrument_id"])
                || !item.contains("symbol") || !py::isinstance<py::str>(item["symbol"])
                || !item.contains("kind") || !py::isinstance<py::str>(item["kind"])
                || !item.contains("price") || py::isinstance<py::bool_>(item["price"])
                || !(py::isinstance<py::float_>(item["price"]) || py::isinstance<py::int_>(item["price"]))) {
                throw std::invalid_argument("invalid merger settlement fields");
            }
            const auto day = py::cast<std::string>(item["date"]);
            const auto instrument = py::cast<std::int64_t>(item["instrument_id"]);
            const auto symbol = py::cast<std::string>(item["symbol"]);
            const auto kind = py::cast<std::string>(item["kind"]);
            const double price = py::cast<double>(item["price"]);
            if (day.size() != 10 || day[4] != '-' || day[7] != '-' || instrument <= 0
                || symbol.empty() || symbol != upper_trimmed(symbol)
                || (kind != "cash" && kind != "stock" && kind != "mixed" && kind != "otc")
                || !std::isfinite(price) || price <= 0.0) {
                throw std::invalid_argument("invalid merger settlement terms");
            }
            double cash_component = 0.0;
            if (kind == "mixed") {
                if (!item.contains("cash_component") || py::isinstance<py::bool_>(item["cash_component"])
                    || !(py::isinstance<py::float_>(item["cash_component"]) || py::isinstance<py::int_>(item["cash_component"])))
                    throw std::invalid_argument("missing mixed merger cash component");
                cash_component = py::cast<double>(item["cash_component"]);
                if (!(cash_component > 0 && cash_component < price))
                    throw std::invalid_argument("invalid mixed merger cash component");
            }
            const MergerSettlement merger{ordinal_value(item["date"]), symbol, kind, price, cash_component};
            if (!view.mergers.emplace(instrument, merger).second) {
                throw std::invalid_argument("duplicate merger settlement for one instrument");
            }
        }
    }
    if (sidecar.contains("support_resistance_hydration")
        && py::isinstance<py::dict>(sidecar["support_resistance_hydration"])) {
        view.support_resistance_hydration = py::cast<py::dict>(
            sidecar["support_resistance_hydration"]
        );
    }
    if (sidecar.contains("frozen_sr_geometry")) view.frozen_geometry = sidecar["frozen_sr_geometry"];
    if (sidecar.contains("support_risk_context")) {
        view.support_risk_context = parse_support_risk_context(py::cast<py::dict>(sidecar["support_risk_context"]));
    }
    return view;
}

std::vector<SessionRange> session_ranges(
    const DatasetView& dataset,
    std::int64_t start_ordinal,
    std::int64_t end_ordinal
) {
    std::vector<SessionRange> sessions;
    std::int64_t previous_session = std::numeric_limits<std::int64_t>::min();
    std::int64_t previous_instrument = std::numeric_limits<std::int64_t>::min();
    for (py::ssize_t row = 0; row < dataset.integers.rows; ++row) {
        const std::int64_t ordinal = dataset.integers.at(row, kDateOrdinal);
        if (ordinal == kDateSentinel) continue;
        const std::int64_t session = dataset.integers.at(row, kSessionIndex);
        const std::int64_t instrument = dataset.integers.at(row, kInstrumentId);
        if (session < previous_session || (session == previous_session && instrument <= previous_instrument)) {
            throw std::invalid_argument("prepared dataset must be sorted by session_index and instrument_id");
        }
        if (session != previous_session) previous_instrument = std::numeric_limits<std::int64_t>::min();
        previous_session = session;
        previous_instrument = instrument;
        if (ordinal < start_ordinal || ordinal > end_ordinal) continue;
        if (sessions.empty() || sessions.back().session_index != session) {
            sessions.push_back({
                row, row + 1, session, ordinal, dataset.integers.at(row, kTimestampUs)
            });
        } else {
            if (sessions.back().date_ordinal != ordinal) {
                throw std::invalid_argument("one prepared session contains multiple trade dates");
            }
            sessions.back().end = row + 1;
        }
    }
    if (sessions.empty()) throw std::invalid_argument("prepared dataset has no rows inside the backtest window");
    return sessions;
}

void attach_history_sessions(
    DatasetView& dataset,
    const std::vector<SessionRange>& sessions,
    std::unordered_map<std::int64_t, std::int32_t>& history_by_instrument
) {
    dataset.history_sessions.assign(static_cast<std::size_t>(dataset.integers.rows), 0);
    for (const SessionRange& session : sessions) {
        for (py::ssize_t row = session.begin; row < session.end; ++row) {
            const std::int64_t instrument = dataset.integers.at(row, kInstrumentId);
            if (dataset.before_listing(row)) continue;
            dataset.history_sessions[static_cast<std::size_t>(row)] =
                ++history_by_instrument[instrument];
        }
    }
}

std::optional<double> finite(double value) {
    return std::isfinite(value) ? std::optional<double>(value) : std::nullopt;
}

const std::string& dictionary_value(
    const std::vector<std::string>& values,
    std::int64_t index
) {
    static const std::string empty;
    if (index < 0 || static_cast<std::size_t>(index) >= values.size()) return empty;
    return values[static_cast<std::size_t>(index)];
}

UniverseExclusion universe_exclusion(
    const DatasetView& dataset,
    py::ssize_t row,
    const UniversePolicy& policy
) {
    const std::string& asset_type = dictionary_value(
        dataset.asset_types, dataset.integers.at(row, kAssetTypeId)
    );
    if (!policy.asset_types.contains(asset_type)) return UniverseExclusion::AssetType;
    const std::string& exchange = dictionary_value(
        dataset.exchanges, dataset.integers.at(row, kExchangeId)
    );
    if (!policy.exchanges.contains(exchange)) return UniverseExclusion::Exchange;
    const std::int64_t trade_date = dataset.integers.at(row, kDateOrdinal);
    if (dataset.before_listing(row)) return UniverseExclusion::BeforeListing;
    const std::int64_t delisted = dataset.integers.at(row, kDelistedOrdinal);
    if (delisted != kDateSentinel && trade_date > delisted) {
        return UniverseExclusion::AfterDelisting;
    }
    const double unadjusted_close = dataset.floats.at(row, kCloseUnadjusted);
    if (!std::isfinite(unadjusted_close)
        || unadjusted_close < policy.minimum_unadjusted_close) {
        return UniverseExclusion::Price;
    }
    const double dollar_volume = dataset.floats.at(row, kDollarVolume20);
    if (!std::isfinite(dollar_volume)
        || dollar_volume < policy.minimum_dollar_volume_20) {
        return UniverseExclusion::Liquidity;
    }
    if (dataset.history_sessions[static_cast<std::size_t>(row)]
        < policy.minimum_history_sessions) {
        return UniverseExclusion::History;
    }
    return UniverseExclusion::None;
}

void append_universe_membership(
    KernelResult& result,
    const SessionRange& session,
    const std::vector<UniverseExclusion>& exclusions
) {
    std::int32_t eligible = 0;
    std::int32_t asset_type = 0;
    std::int32_t exchange = 0;
    std::int32_t before_listing = 0;
    std::int32_t after_delisting = 0;
    std::int32_t price = 0;
    std::int32_t liquidity = 0;
    std::int32_t history = 0;
    for (const UniverseExclusion exclusion : exclusions) {
        switch (exclusion) {
            case UniverseExclusion::None: ++eligible; break;
            case UniverseExclusion::AssetType: ++asset_type; break;
            case UniverseExclusion::Exchange: ++exchange; break;
            case UniverseExclusion::BeforeListing: ++before_listing; break;
            case UniverseExclusion::AfterDelisting: ++after_delisting; break;
            case UniverseExclusion::Price: ++price; break;
            case UniverseExclusion::Liquidity: ++liquidity; break;
            case UniverseExclusion::History: ++history; break;
        }
    }
    result.universe_session_index.push_back(session.session_index);
    result.universe_date_ordinal.push_back(session.date_ordinal);
    result.universe_eligible_count.push_back(eligible);
    result.universe_excluded_asset_type.push_back(asset_type);
    result.universe_excluded_exchange.push_back(exchange);
    result.universe_excluded_before_listing.push_back(before_listing);
    result.universe_excluded_after_delisting.push_back(after_delisting);
    result.universe_excluded_price.push_back(price);
    result.universe_excluded_liquidity.push_back(liquidity);
    result.universe_excluded_history.push_back(history);
}

double rounded_two(double value) {
    if (!std::isfinite(value) || value == 0.0) return value;

    const bool negative = value < 0.0;
    const std::uint64_t bits = std::bit_cast<std::uint64_t>(std::abs(value));
    const std::uint64_t exponent_bits = (bits >> 52U) & 0x7ffU;
    const std::uint64_t fraction = bits & ((std::uint64_t{1} << 52U) - 1U);
    const std::uint64_t significand = exponent_bits == 0
        ? fraction
        : fraction | (std::uint64_t{1} << 52U);
    const int exponent = exponent_bits == 0
        ? 1 - 1023 - 52
        : static_cast<int>(exponent_bits) - 1023 - 52;
    const std::uint64_t scaled_significand = significand * 100U;

    std::uint64_t cents = 0;
    if (exponent >= 0) {
        cents = scaled_significand << exponent;
    } else {
        const unsigned shift = static_cast<unsigned>(-exponent);
        if (shift < 64U) {
            const std::uint64_t quotient = scaled_significand >> shift;
            const std::uint64_t remainder = scaled_significand
                & ((std::uint64_t{1} << shift) - 1U);
            const std::uint64_t halfway = std::uint64_t{1} << (shift - 1U);
            cents = quotient
                + (remainder > halfway || (remainder == halfway && (quotient & 1U)) ? 1U : 0U);
        }
    }
    const double rounded = static_cast<double>(cents) / 100.0;
    return negative ? -rounded : rounded;
}

double rise_score(double value, double gate, double cap) {
    if (!std::isfinite(value) || cap <= gate) throw std::invalid_argument("invalid signal strength input");
    return rounded_two(100.0 * std::clamp((value - gate) / (cap - gate), 0.0, 1.0));
}

StrengthComponentAudit rise_component(
    std::string key,
    double raw_value,
    double weight,
    double gate,
    double cap
) {
    return {
        std::move(key), raw_value, rise_score(raw_value, gate, cap), weight, gate, cap
    };
}

double fall_score(double value, double gate, double ideal) {
    if (!std::isfinite(value) || gate <= ideal) throw std::invalid_argument("invalid signal strength input");
    return rounded_two(100.0 * std::clamp((gate - value) / (gate - ideal), 0.0, 1.0));
}

StrengthComponentAudit fall_component(
    std::string key,
    double raw_value,
    double weight,
    double gate,
    double ideal
) {
    return {std::move(key), raw_value, fall_score(raw_value, gate, ideal), weight, gate, ideal};
}

double weighted_strength(const std::vector<StrengthComponentAudit>& components) {
    double score = 0.0;
    double weight = 0.0;
    for (const StrengthComponentAudit& component : components) {
        score += component.normalized_score * component.weight;
        weight += component.weight;
    }
    return rounded_two(score / weight);
}

bool is_pattern_strategy(const StrategyConfig& config) {
    return config.pattern.has_value();
}

PatternBar dataset_pattern_bar(const DatasetView& dataset, py::ssize_t row) {
    const auto value = [&](std::size_t column) -> std::optional<double> {
        const double raw = dataset.floats.at(row, column);
        return std::isfinite(raw) ? std::optional<double>(raw) : std::nullopt;
    };
    return PatternBar{
        dataset.integers.at(row, kDateOrdinal),
        value(kOpen), value(kHigh), value(kLow), value(kClose), value(kVolume), value(kAtr14),
        value(kVolumeSma20),
    };
}

double required_pattern_number(const PatternObject& values, const std::string& key) {
    const auto value = pattern_number(values, key);
    if (!value || !std::isfinite(*value)) {
        throw std::invalid_argument("pattern BUY signal is missing finite strength input: " + key);
    }
    return *value;
}

void attach_pattern_strength(
    SignalRecord& result,
    const PatternConfig& config,
    const PatternDecision& decision
) {
    if (result.action != Action::Buy) return;
    const PatternObject& inputs = decision.strength_inputs;
    if (config.kind == PatternKind::IslandReversal) {
        const auto& signal = std::get<IslandConfig>(config.signal);
        const std::string stage = pattern_text(inputs, "stage").value_or("");
        result.strength_model_version = "island_reversal:" + stage + ":v1";
        if (stage == "exhaustion_gap") {
            result.strength_components = {
                rise_component(
                    "left_gap_pct", required_pattern_number(inputs, "left_gap_pct"), 0.60,
                    signal.left_gap_min_pct, signal.left_gap_min_pct * 2.0
                ),
                fall_component(
                    "left_volume_ratio", required_pattern_number(inputs, "left_volume_ratio"), 0.40,
                    signal.left_volume_ratio_max, 0.0
                ),
            };
        } else {
            const bool breakout = stage == "breakout" || stage == "upside_gap";
            result.strength_components = {
                rise_component(
                    "left_gap_pct", required_pattern_number(inputs, "left_gap_pct"), breakout ? 0.30 : 0.15,
                    signal.left_gap_min_pct, signal.left_gap_min_pct * 2.0
                ),
                rise_component(
                    "right_gap_pct", required_pattern_number(inputs, "right_gap_pct"), breakout ? 0.40 : 0.20,
                    signal.right_gap_min_pct, signal.right_gap_min_pct * 2.0
                ),
                rise_component(
                    "breakout_volume_ratio", required_pattern_number(inputs, "breakout_volume_ratio"), breakout ? 0.30 : 0.20,
                    signal.right_volume_ratio_min, signal.right_volume_ratio_min * 2.0
                ),
            };
            if (!breakout) {
                result.strength_components.push_back(fall_component(
                    "retest_volume_ratio", required_pattern_number(inputs, "retest_volume_ratio"), 0.25,
                    signal.retest_volume_ratio_max, 0.0
                ));
                result.strength_components.push_back(rise_component(
                    "hold_margin_atr", required_pattern_number(inputs, "hold_margin_atr"), 0.20, 0.0, 1.0
                ));
            }
        }
    } else if (config.kind == PatternKind::DoubleBottom) {
        const auto& signal = std::get<DoubleBottomConfig>(config.signal);
        const std::string stage = pattern_text(inputs, "stage").value_or("retest");
        result.strength_model_version = "double_bottom:" + stage + ":v1";
        if (stage == "second_bottom") {
            result.strength_components = {
                fall_component("bottom_distance_pct", required_pattern_number(inputs, "bottom_distance_pct"), 0.40, signal.bottom_tolerance_pct, 0.0),
                rise_component("rebound_up_day_ratio", required_pattern_number(inputs, "rebound_up_day_ratio"), 0.30, signal.rebound_up_day_ratio_min, 1.0),
                fall_component("current_volume_ratio", required_pattern_number(inputs, "current_volume_ratio"), 0.30, signal.second_bottom_volume_ratio_max, 0.0),
            };
        } else if (stage == "right_side_pullback") {
            result.strength_components = {
                fall_component("bottom_distance_pct", required_pattern_number(inputs, "bottom_distance_pct"), 0.25, signal.bottom_tolerance_pct, 0.0),
                rise_component("rebound_up_day_ratio", required_pattern_number(inputs, "rebound_up_day_ratio"), 0.25, signal.rebound_up_day_ratio_min, 1.0),
                fall_component("current_volume_ratio", required_pattern_number(inputs, "current_volume_ratio"), 0.25, signal.second_bottom_volume_ratio_max, 0.0),
                rise_component("pullback_hold_pct", required_pattern_number(inputs, "pullback_hold_pct"), 0.25, 0.0, 1.0),
            };
        } else if (stage == "neckline_breakout") {
            result.strength_components = {
                fall_component("bottom_distance_pct", required_pattern_number(inputs, "bottom_distance_pct"), 0.25, signal.bottom_tolerance_pct, 0.0),
                rise_component("rebound_up_day_ratio", required_pattern_number(inputs, "rebound_up_day_ratio"), 0.25, signal.rebound_up_day_ratio_min, 1.0),
                rise_component("breakout_volume_ratio", required_pattern_number(inputs, "breakout_volume_ratio"), 0.25, signal.breakout_volume_ratio_min, signal.breakout_volume_ratio_min * 2.0),
                rise_component("breakout_extension_pct", required_pattern_number(inputs, "breakout_extension_pct"), 0.25, signal.breakout_buffer_pct, signal.breakout_buffer_pct * 2.0),
            };
        } else {
            result.strength_components = {
                fall_component("bottom_distance_pct", required_pattern_number(inputs, "bottom_distance_pct"), 0.25, signal.bottom_tolerance_pct, 0.0),
                rise_component("rebound_up_day_ratio", required_pattern_number(inputs, "rebound_up_day_ratio"), 0.20, signal.rebound_up_day_ratio_min, 1.0),
                rise_component("breakout_volume_ratio", required_pattern_number(inputs, "breakout_volume_ratio"), 0.20, signal.breakout_volume_ratio_min, signal.breakout_volume_ratio_min * 2.0),
                rise_component("breakout_extension_pct", required_pattern_number(inputs, "breakout_extension_pct"), 0.15, signal.breakout_buffer_pct, signal.breakout_buffer_pct * 2.0),
                fall_component("retest_volume_ratio", required_pattern_number(inputs, "retest_volume_ratio"), 0.20, signal.retest_volume_ratio_max, 0.0),
            };
        }
    } else {
        result.strength_model_version = pattern_strength_model(config.strategy_type, decision.setup.stage_key);
        result.strength_components = {
            rise_component("structure_quality", required_pattern_number(inputs, "structure_quality"), 0.25, 0.0, 1.0),
            rise_component("price_confirmation", required_pattern_number(inputs, "price_confirmation"), 0.25, 0.0, 1.0),
            rise_component("volume_quality", required_pattern_number(inputs, "volume_quality"), 0.25, 0.0, 1.0),
            rise_component("stage_confirmation", required_pattern_number(inputs, "stage_confirmation"), 0.25, 0.0, 1.0),
        };
    }
    result.strength_score = weighted_strength(result.strength_components);
    result.passes_threshold = result.strength_score >= config.minimum_strength;
}

std::optional<SignalRecord> evaluate_pattern_signal(
    const DatasetView& dataset,
    py::ssize_t row,
    const StrategyConfig& strategy,
    const std::string& signal_config_json,
    const PatternState& state,
    const Position* position,
    std::int64_t output_session_index,
    SignalInputs* inputs = nullptr
) {
    const PatternConfig& config = *strategy.pattern;
    const std::int32_t symbol_id = static_cast<std::int32_t>(dataset.integers.at(row, kSymbolId));
    if (symbol_id < 0 || static_cast<std::size_t>(symbol_id) >= dataset.symbols.size()) {
        throw std::invalid_argument("prepared dataset symbol_id is out of range");
    }
    const PatternPositionView position_view{
        position ? position->quantity : 0.0,
        position ? std::optional<double>(position->average_entry_price) : std::nullopt,
        position && position->pattern_setup ? &*position->pattern_setup : nullptr, inputs,
    };
    auto decision = evaluate_pattern(
        config, dataset.symbols[static_cast<std::size_t>(symbol_id)], state, position_view
    );
    if (!decision) return std::nullopt;
    SignalRecord result{
        output_session_index, dataset.integers.at(row, kInstrumentId),
        dataset.integers.at(row, kTimestampUs), symbol_id,
        decision->buy ? Action::Buy : Action::Sell,
        decision->score.value_or(std::numeric_limits<double>::quiet_NaN()),
        std::numeric_limits<double>::quiet_NaN(), 0, true, decision->reason,
    };
    result.dataset_row = row;
    result.date_ordinal = dataset.integers.at(row, kDateOrdinal);
    result.position = position_view.quantity;
    result.average_entry_price = position_view.average_entry_price.value_or(
        std::numeric_limits<double>::quiet_NaN()
    );
    result.pattern_setup_json = pattern_setup_json(decision->setup);
    attach_pattern_strength(result, config, *decision);
    result.metadata_json = pattern_metadata_json(
        state.bars.back(), position_view, decision->strength_inputs, result.pattern_setup_json, signal_config_json
    );
    result.pattern_setup = std::move(decision->setup);
    return result;
}

std::string percent_reason(const std::string& prefix, double value, const std::string& suffix) {
    std::ostringstream output;
    output << prefix << std::fixed << std::setprecision(1) << value * 100.0 << "%" << suffix;
    return output.str();
}

market::Momentum momentum_inputs(const DatasetView& dataset, py::ssize_t row, double buffer) {
    return {dataset.floats.at(row, kClose), finite(dataset.floats.at(row, kSma20)),
            finite(dataset.floats.at(row, kReturn20d)), finite(dataset.floats.at(row, kVolume)),
            finite(dataset.floats.at(row, kVolumeSma20)), buffer};
}

std::optional<SignalRecord> evaluate_signal(
    const DatasetView& dataset,
    py::ssize_t row,
    const StrategyConfig& config,
    const Position* position,
    std::int64_t processed_session,
    std::int64_t output_session_index
) {
    const std::int64_t instrument = dataset.integers.at(row, kInstrumentId);
    const std::int32_t symbol = static_cast<std::int32_t>(dataset.integers.at(row, kSymbolId));
    if (symbol < 0 || static_cast<std::size_t>(symbol) >= dataset.symbols.size()) {
        throw std::invalid_argument("prepared dataset symbol_id is out of range");
    }
    const double quantity = position == nullptr ? 0.0 : position->quantity;
    const std::optional<double> average_entry = position == nullptr
        ? std::nullopt : std::optional<double>(position->average_entry_price);
    const std::optional<double> close = finite(dataset.floats.at(row, kClose));
    const std::optional<double> atr = finite(dataset.floats.at(row, kAtr14));
    std::optional<Action> action;
    std::string reason;
    double raw_score = 0.0;
    double strength_score = std::numeric_limits<double>::quiet_NaN();
    bool trend_crossover = false;
    std::int64_t position_holding_days = -1;
    std::string strength_model_version;
    std::vector<StrengthComponentAudit> strength_components;

    if (config.kind == StrategyKind::Trend) {
        if (quantity > 0.0 && close && average_entry && *average_entry > 0.0
            && *close <= *average_entry * (1.0 - config.stop_loss_pct)) {
            action = Action::Sell;
            reason = "price fell below the fixed stop-loss threshold";
            raw_score = std::abs((*average_entry - *close) / *average_entry);
        } else if (quantity > 0.0 && close && average_entry && *average_entry > 0.0
            && atr && *atr > 0.0 && *close <= *average_entry - config.stop_loss_atr * *atr) {
            action = Action::Sell;
            reason = "price hit the ATR stop-loss threshold";
            raw_score = std::abs((*average_entry - *close) / *average_entry);
        } else if (quantity > 0.0 && close && average_entry && *average_entry > 0.0
            && atr && *atr > 0.0 && *close >= *average_entry + config.take_profit_atr * *atr) {
            action = Action::Sell;
            reason = "price reached the ATR take-profit threshold";
            raw_score = std::abs((*close - *average_entry) / *average_entry);
        } else {
            const double volume = dataset.floats.at(row, kVolume);
            const double average_volume = dataset.floats.at(row, kVolumeSma20);
            if (!std::isfinite(volume) || !std::isfinite(average_volume) || average_volume <= 0.0
                || volume < config.volume_multiplier * average_volume) return std::nullopt;
            const double fast = dataset.floats.at(row, config.fast_column);
            const double slow = dataset.floats.at(row, config.slow_column);
            const double previous_fast = dataset.floats.at(row, config.previous_fast_column);
            const double previous_slow = dataset.floats.at(row, config.previous_slow_column);
            if (!std::isfinite(fast) || !std::isfinite(slow)
                || !std::isfinite(previous_fast) || !std::isfinite(previous_slow)) return std::nullopt;
            if (market::crossover(previous_fast, previous_slow, fast, slow) == 1) {
                action = Action::Buy;
                reason = config.fast_key + " crossed above " + config.slow_key;
            } else if (market::crossover(previous_fast, previous_slow, fast, slow) == -1) {
                action = Action::Sell;
                reason = config.fast_key + " crossed below " + config.slow_key;
            } else {
                return std::nullopt;
            }
            trend_crossover = true;
            raw_score = std::abs(fast - slow);
            if (*action == Action::Buy) {
                if (!atr || *atr <= 0.0) throw std::invalid_argument("trend BUY signal is missing finite ATR strength input");
                const double separation = (fast - slow) / *atr;
                const double impulse = ((fast - slow) - (previous_fast - previous_slow)) / *atr;
                const double volume_ratio = volume / average_volume;
                strength_model_version = "trend:v1";
                strength_components = {
                    rise_component("separation_atr", separation, 0.60, 0.0, 0.5),
                    rise_component("crossover_impulse_atr", impulse, 0.20, 0.0, 0.5),
                    rise_component(
                        "volume_ratio", volume_ratio, 0.20,
                        config.volume_multiplier, config.volume_multiplier * 2.0
                    ),
                };
                strength_score = weighted_strength(strength_components);
            }
        }
    } else if (config.kind == StrategyKind::MeanReversion) {
        const std::optional<double> zscore = finite(dataset.floats.at(row, config.zscore_column));
        const std::int64_t holding_days = position == nullptr
            ? 0 : std::max<std::int64_t>(processed_session - position->entry_session, 0);
        if (position != nullptr) position_holding_days = holding_days;
        if (quantity > 0.0 && close && average_entry && *average_entry > 0.0
            && *close <= *average_entry * (1.0 - config.stop_loss_pct)) {
            action = Action::Sell;
            reason = percent_reason("price fell below the ", config.stop_loss_pct, " stop-loss threshold");
        } else if (quantity > 0.0 && close && average_entry && *average_entry > 0.0
            && *close >= *average_entry * (1.0 + config.take_profit_pct)) {
            action = Action::Sell;
            reason = percent_reason("price reached the ", config.take_profit_pct, " take-profit threshold");
        } else if (quantity > 0.0 && config.max_holding_days > 0
            && holding_days >= config.max_holding_days) {
            action = Action::Sell;
            reason = "position reached the " + std::to_string(config.max_holding_days) + "-day max holding period";
        } else if (quantity > 0.0 && zscore && *zscore >= -config.zscore_exit) {
            action = Action::Sell;
            reason = "zscore_" + std::to_string(config.zscore_lookback) + " reverted above exit threshold";
        } else if (!zscore) {
            return std::nullopt;
        } else if (market::deviation(*zscore, config.zscore_entry) == 1) {
            action = Action::Buy;
            reason = "zscore_" + std::to_string(config.zscore_lookback) + " below negative entry threshold";
        } else if (market::deviation(*zscore, config.zscore_entry) == -1) {
            action = Action::Sell;
            reason = "zscore_" + std::to_string(config.zscore_lookback) + " above positive entry threshold";
        } else {
            return std::nullopt;
        }
        raw_score = zscore ? std::abs(*zscore) : 0.0;
        if (*action == Action::Buy) {
            strength_model_version = "mean_reversion:v1";
            strength_components = {
                rise_component(
                    "absolute_zscore", std::abs(*zscore), 1.0,
                    config.zscore_entry, config.zscore_entry * 2.0
                )
            };
            strength_score = weighted_strength(strength_components);
        }
    } else {
        if (!close) return std::nullopt;
        const auto momentum = momentum_inputs(dataset, row, config.breakout_buffer_pct);
        if (quantity > 0.0 && average_entry && *average_entry > 0.0
            && *close <= *average_entry * (1.0 - config.stop_loss_pct)) {
            action = Action::Sell;
            reason = percent_reason("price fell below the ", config.stop_loss_pct, " stop-loss threshold");
        } else if (quantity > 0.0 && average_entry && *average_entry > 0.0
            && *close >= *average_entry * (1.0 + config.take_profit_pct)) {
            action = Action::Sell;
            reason = percent_reason("price reached the ", config.take_profit_pct, " take-profit threshold");
        } else if (quantity > 0.0 && momentum.failed(config.exit_return_20d)) {
            action = Action::Sell;
            reason = "20-day momentum or SMA20 support failed";
        } else if (quantity <= 0.0 && momentum.breakout(config.minimum_return_20d, config.volume_multiplier)) {
            action = Action::Buy;
            reason = "adjusted close confirmed a volume-backed 20-day momentum breakout";
        } else {
            return std::nullopt;
        }
        raw_score = momentum.score();
        if (*action == Action::Buy) {
            strength_model_version = "momentum_breakout:v1";
            strength_components = {
                rise_component(
                    "return_20d", *momentum.return_20d, 0.40,
                    config.minimum_return_20d, config.minimum_return_20d * 2.0
                ),
                rise_component(
                    "price_extension", *momentum.extension, 0.35,
                    config.breakout_buffer_pct, config.breakout_buffer_pct * 2.0
                ),
                rise_component(
                    "volume_ratio", *momentum.volume_ratio, 0.25,
                    config.volume_multiplier, config.volume_multiplier * 2.0
                ),
            };
            strength_score = weighted_strength(strength_components);
        }
    }

    SignalRecord result{
        output_session_index, instrument, dataset.integers.at(row, kTimestampUs), symbol,
        *action, raw_score, strength_score, 0, true, std::move(reason)
    };
    result.dataset_row = row;
    result.date_ordinal = dataset.integers.at(row, kDateOrdinal);
    result.position = quantity;
    result.average_entry_price = average_entry.value_or(
        std::numeric_limits<double>::quiet_NaN()
    );
    result.position_holding_days = position_holding_days;
    result.trend_crossover = trend_crossover;
    result.strength_model_version = std::move(strength_model_version);
    result.strength_components = std::move(strength_components);
    if (result.action == Action::Buy) {
        result.passes_threshold = result.strength_score >= config.minimum_strength;
    }
    return result;
}

void append_json_key(std::string& output, std::string_view key, bool& first) {
    if (!first) output.push_back(',');
    first = false;
    append_json_string(output, key);
    output.push_back(':');
}

void append_json_number_field(
    std::string& output,
    std::string_view key,
    double value,
    bool& first
) {
    append_json_key(output, key, first);
    append_json_number(output, value);
}

std::string strength_level(double score) {
    if (score < 50.0) return "weak";
    if (score < 70.0) return "medium";
    if (score < 85.0) return "strong";
    return "very_strong";
}

std::string build_strength_json(
    const SignalRecord& signal,
    const StrategyConfig& config
) {
    if (signal.action != Action::Buy || signal.strength_model_version.empty()) return {};
    std::string output = "{";
    output.reserve(160 + 112 * signal.strength_components.size());
    bool first = true;
    append_json_number_field(output, "score", signal.strength_score, first);
    append_json_key(output, "level", first);
    append_json_string(output, strength_level(signal.strength_score));
    append_json_number_field(output, "threshold", config.minimum_strength, first);
    append_json_key(output, "passes_threshold", first);
    output += signal.passes_threshold ? "true" : "false";
    append_json_key(output, "rank", first);
    output += std::to_string(signal.strength_rank);
    append_json_key(output, "model_version", first);
    append_json_string(output, signal.strength_model_version);
    append_json_key(output, "components", first);
    output.push_back('[');
    bool first_component = true;
    for (const StrengthComponentAudit& component : signal.strength_components) {
        if (!first_component) output.push_back(',');
        first_component = false;
        output += "{";
        bool first_field = true;
        append_json_key(output, "key", first_field);
        append_json_string(output, component.key);
        append_json_number_field(output, "raw_value", component.raw_value, first_field);
        append_json_number_field(
            output, "normalized_score", component.normalized_score, first_field
        );
        append_json_number_field(output, "weight", component.weight, first_field);
        output.push_back('}');
    }
    output += "]}";
    return output;
}

void append_strength_json(
    std::string& metadata_json,
    const std::string& strength_json
) {
    if (strength_json.empty()) return;
    if (metadata_json.empty() || metadata_json.back() != '}') {
        throw std::runtime_error("signal metadata JSON is invalid");
    }
    metadata_json.pop_back();
    metadata_json += ",\"strength\":";
    metadata_json += strength_json;
    metadata_json.push_back('}');
}

support_resistance::Bar support_bar(
    const DatasetView& dataset,
    py::ssize_t row
) {
    const double high = dataset.floats.at(row, kHigh);
    const double low = dataset.floats.at(row, kLow);
    const double close = dataset.floats.at(row, kClose);
    double atr = dataset.floats.at(row, kAtr14);
    if (!std::isfinite(atr) || atr <= 0.0) {
        atr = std::isfinite(high) && std::isfinite(low) && std::isfinite(close)
            ? std::max(high - low, close * 0.005)
            : std::numeric_limits<double>::quiet_NaN();
    }
    const double volume = dataset.floats.at(row, kVolume);
    const double volume_average = dataset.floats.at(row, kVolumeSma20);
    return {
        static_cast<std::int32_t>(dataset.integers.at(row, kDateOrdinal)),
        dataset.integers.at(row, kTimestampUs),
        dataset.floats.at(row, kOpen),
        high,
        low,
        close,
        std::isfinite(volume) ? volume : 0.0,
        std::isfinite(volume_average) ? volume_average : 0.0,
        atr,
    };
}

const support_resistance::JsonValue* json_field(
    const support_resistance::JsonObject& value,
    const char* key
) {
    return support_resistance::find(value, key);
}

std::string json_string_field(
    const support_resistance::JsonObject& value,
    const char* key
) {
    const auto* item = json_field(value, key);
    if (item == nullptr) return {};
    const auto* text = std::get_if<std::string>(&item->value);
    return text == nullptr ? std::string{} : *text;
}

double json_number_field(
    const support_resistance::JsonObject& value,
    const char* key
) {
    const auto* item = json_field(value, key);
    if (item == nullptr) return std::numeric_limits<double>::quiet_NaN();
    if (const auto* number = std::get_if<double>(&item->value)) return *number;
    if (const auto* integer = std::get_if<std::int64_t>(&item->value)) {
        return static_cast<double>(*integer);
    }
    return std::numeric_limits<double>::quiet_NaN();
}

std::int64_t json_integer_field(
    const support_resistance::JsonObject& value,
    const char* key
) {
    const auto* item = json_field(value, key);
    if (item == nullptr) return -1;
    const auto* integer = std::get_if<std::int64_t>(&item->value);
    return integer == nullptr ? -1 : *integer;
}

const support_resistance::JsonObject* json_object_field(
    const support_resistance::JsonObject& value,
    const char* key
) {
    const auto* item = json_field(value, key);
    return item == nullptr
        ? nullptr : std::get_if<support_resistance::JsonObject>(&item->value);
}

SupportAuditRecord support_audit_record(
    const support_resistance::JsonObject& event
) {
    SupportAuditRecord result;
    const std::string event_date = json_string_field(event, "event_date");
    if (event_date.empty()) throw std::runtime_error("support audit event is missing event_date");
    result.date_ordinal = support_resistance::date_ordinal(event_date);
    result.event_type = json_string_field(event, "event_type");
    if (result.event_type.empty()) throw std::runtime_error("support audit event is missing event_type");
    result.zone_key = json_string_field(event, "zone_key");
    result.setup = json_string_field(event, "setup");
    result.score = json_number_field(event, "score");
    result.posterior_sample_count = json_integer_field(event, "resolved_samples");
    if (const auto* evidence = json_object_field(event, "score_evidence")) {
        const std::int64_t resolved = json_integer_field(*evidence, "resolved_samples");
        if (resolved >= 0) result.posterior_sample_count = resolved;
    }
    result.lower_price = json_number_field(event, "lower");
    result.upper_price = json_number_field(event, "upper");
    if (const auto* zone = json_object_field(event, "zone")) {
        if (!std::isfinite(result.lower_price)) {
            result.lower_price = json_number_field(*zone, "lower");
        }
        if (!std::isfinite(result.upper_price)) {
            result.upper_price = json_number_field(*zone, "upper");
        }
    }
    result.payload_json = support_resistance::json(event);
    return result;
}

bool is_materialization_event(const std::string& event_type) {
    return event_type == "touch"
        || event_type == "invalidation"
        || event_type == "phase_ended"
        || event_type == "regime_transition"
        || event_type == "entry_channel_started"
        || event_type == "entry_channel_ended";
}

std::optional<SignalRecord> evaluate_support_resistance_signal(
    const DatasetView& dataset,
    py::ssize_t row,
    const StrategyConfig& strategy,
    const Position* position,
    std::int64_t formal_day_index,
    std::int64_t output_session_index,
    support_resistance::SymbolState& state,
    bool emit_signals,
    std::vector<SupportAuditRecord>& audit_events,
    SignalInputs* inputs = nullptr
) {
    support_resistance::Bar bar = support_bar(dataset, row);
    const auto market = dataset.support_risk_context.market.find(bar.date_ordinal);
    if (market != dataset.support_risk_context.market.end()) {
        bar.market_close = market->second.first;
        bar.market_sma_200 = market->second.second;
    }
    support_resistance::PositionView position_view;
    position_view.inputs = inputs;
    if (position != nullptr) {
        position_view.quantity = position->quantity;
        position_view.average_entry_price = position->average_entry_price;
        position_view.holding_days = static_cast<int>(std::max(
            formal_day_index - position->entry_session,
            static_cast<std::int64_t>(0)
        ));
        position_view.entry_signal_features = position->support_entry_signal_features;
    }
    const std::optional<support_resistance::Decision> decision = support_resistance::advance_symbol(
        state, bar, position_view, strategy.support_resistance, emit_signals
    );
    // Events are output-only. Keep compact JSON, not the whole run's object trees.
    for (const auto& event : state.events) audit_events.push_back(support_audit_record(event));
    state.events.clear();
    if (!emit_signals || !decision) return std::nullopt;
    const Action action = decision->action == support_resistance::Action::Buy
        ? Action::Buy : Action::Sell;
    const double score = decision->score.value_or(std::numeric_limits<double>::quiet_NaN());
    SignalRecord result{
        output_session_index,
        dataset.integers.at(row, kInstrumentId),
        dataset.integers.at(row, kTimestampUs),
        static_cast<std::int32_t>(dataset.integers.at(row, kSymbolId)),
        action,
        score,
        std::numeric_limits<double>::quiet_NaN(),
        0,
        true,
        decision->reason,
    };
    result.dataset_row = row;
    result.date_ordinal = dataset.integers.at(row, kDateOrdinal);
    result.position = position == nullptr ? 0.0 : position->quantity;
    result.average_entry_price = position == nullptr
        ? std::numeric_limits<double>::quiet_NaN()
        : position->average_entry_price;
    result.position_holding_days = position == nullptr
        ? -1
        : std::max(
            formal_day_index - position->entry_session,
            static_cast<std::int64_t>(0)
        );

    result.support_metadata = decision->support_resistance;
    result.metadata_json = support_resistance::json(support_resistance::object({
        {"close", bar.close},
        {"open", bar.open},
        {"high", bar.high},
        {"low", bar.low},
        {"atr_14", bar.atr_14},
        {"position", result.position},
        {"avg_entry_price", position == nullptr
            ? support_resistance::JsonValue(nullptr)
            : support_resistance::JsonValue(result.average_entry_price)},
        {"support_resistance", result.support_metadata},
    }));

    if (action == Action::Buy && decision->strength) {
        const support_resistance::Strength& strength = *decision->strength;
        result.strength_score = strength.score;
        result.passes_threshold = strength.passes_threshold;
        result.strength_model_version = strength.model_version;
        for (const support_resistance::StrengthComponent& component : strength.components) {
            result.strength_components.push_back({
                component.key,
                component.raw_value,
                component.normalized_score,
                component.weight,
            });
        }
        if (decision->entry_channel) {
            const support_resistance::EntryChannel& channel = *decision->entry_channel;
            result.support_entry_channel = channel;
            result.support_entry_channel_json = support_resistance::json(
                support_resistance::entry_channel_json(channel)
            );
            if (decision->setup) {
                result.support_setup_kind = decision->setup;
                result.support_setup = std::string(support_resistance::name(*decision->setup));
            }
            if (channel.valid) {
                result.has_entry_channel = true;
                result.entry_channel_lower = channel.lower;
                result.entry_channel_upper = channel.upper;
                result.entry_channel_lower_slope = channel.lower_slope_per_session;
                result.entry_channel_upper_slope = channel.upper_slope_per_session;
            }
        }
    }
    return result;
}

std::string build_signal_config_json(const StrategyConfig& config) {
    if (config.pattern) return pattern_config_json(*config.pattern);
    std::string output = "{";
    bool first = true;
    if (config.kind == StrategyKind::Trend) {
        append_json_number_field(
            output, "volume_multiplier", config.volume_multiplier, first
        );
        append_json_number_field(output, "stop_loss_pct", config.stop_loss_pct, first);
        append_json_number_field(output, "stop_loss_atr", config.stop_loss_atr, first);
        append_json_number_field(output, "take_profit_atr", config.take_profit_atr, first);
    } else if (config.kind == StrategyKind::MeanReversion) {
        append_json_key(output, "lookback_window", first);
        output += std::to_string(config.zscore_lookback);
        append_json_number_field(output, "zscore_entry", config.zscore_entry, first);
        append_json_number_field(output, "zscore_exit", config.zscore_exit, first);
        append_json_number_field(output, "stop_loss_pct", config.stop_loss_pct, first);
        append_json_number_field(output, "take_profit_pct", config.take_profit_pct, first);
        append_json_key(output, "max_holding_days", first);
        output += std::to_string(config.max_holding_days);
    } else if (config.kind == StrategyKind::MomentumBreakout) {
        append_json_number_field(
            output, "minimum_return_20d", config.minimum_return_20d, first
        );
        append_json_number_field(
            output, "breakout_buffer_pct", config.breakout_buffer_pct, first
        );
        append_json_number_field(
            output, "volume_multiplier", config.volume_multiplier, first
        );
        append_json_number_field(
            output, "exit_return_20d", config.exit_return_20d, first
        );
        append_json_number_field(output, "stop_loss_pct", config.stop_loss_pct, first);
        append_json_number_field(output, "take_profit_pct", config.take_profit_pct, first);
    }
    output.push_back('}');
    return output;
}

std::string build_signal_metadata_json(
    const DatasetView& dataset,
    const SignalRecord& signal,
    const StrategyConfig& config,
    const std::string& config_json
) {
    const py::ssize_t row = signal.dataset_row;
    std::string output = "{";
    const auto& strength_json = signal.strength_json;
    output.reserve(config_json.size() + strength_json.size() + 320);
    bool first = true;
    append_json_number_field(output, "close", dataset.floats.at(row, kClose), first);
    if (config.kind != StrategyKind::MomentumBreakout) {
        append_json_number_field(output, "atr_14", dataset.floats.at(row, kAtr14), first);
    }
    if (config.kind == StrategyKind::Trend) {
        append_json_number_field(output, "position", signal.position, first);
        append_json_number_field(
            output, "avg_entry_price", signal.average_entry_price, first
        );
        append_json_key(output, "config", first);
        output += config_json;
        if (signal.trend_crossover) {
            const double fast = dataset.floats.at(row, config.fast_column);
            const double slow = dataset.floats.at(row, config.slow_column);
            const double previous_fast = dataset.floats.at(row, config.previous_fast_column);
            const double previous_slow = dataset.floats.at(row, config.previous_slow_column);
            const double atr = dataset.floats.at(row, kAtr14);
            const double volume = dataset.floats.at(row, kVolume);
            const double average_volume = dataset.floats.at(row, kVolumeSma20);
            append_json_key(output, "strength_inputs", first);
            output += "{";
            bool inputs_first = true;
            append_json_number_field(
                output, "separation_atr", atr > 0.0 ? (fast - slow) / atr
                    : std::numeric_limits<double>::quiet_NaN(), inputs_first
            );
            append_json_number_field(
                output, "crossover_impulse_atr",
                atr > 0.0 ? ((fast - slow) - (previous_fast - previous_slow)) / atr
                    : std::numeric_limits<double>::quiet_NaN(),
                inputs_first
            );
            append_json_number_field(
                output, "volume_ratio", volume / average_volume, inputs_first
            );
            output.push_back('}');
        }
    } else if (config.kind == StrategyKind::MeanReversion) {
        append_json_number_field(output, "rsi_14", dataset.floats.at(row, kRsi14), first);
        append_json_number_field(
            output,
            "zscore_" + std::to_string(config.zscore_lookback),
            dataset.floats.at(row, config.zscore_column),
            first
        );
        append_json_number_field(output, "position", signal.position, first);
        append_json_number_field(
            output, "avg_entry_price", signal.average_entry_price, first
        );
        append_json_key(output, "position_holding_days", first);
        output += signal.position_holding_days < 0
            ? "null" : std::to_string(signal.position_holding_days);
        append_json_key(output, "config", first);
        output += config_json;
        append_json_key(output, "strength_inputs", first);
        output += "{";
        bool inputs_first = true;
        const double zscore = dataset.floats.at(row, config.zscore_column);
        append_json_number_field(
            output, "absolute_zscore", std::isfinite(zscore) ? std::abs(zscore) : zscore,
            inputs_first
        );
        output.push_back('}');
    } else {
        const double sma = dataset.floats.at(row, kSma20);
        const double return_20d = dataset.floats.at(row, kReturn20d);
        const double volume = dataset.floats.at(row, kVolume);
        const double average_volume = dataset.floats.at(row, kVolumeSma20);
        const auto momentum = momentum_inputs(dataset, row, config.breakout_buffer_pct);
        constexpr double missing = std::numeric_limits<double>::quiet_NaN();
        const double volume_ratio = momentum.volume_ratio.value_or(missing);
        const double price_extension = momentum.extension.value_or(missing);
        append_json_number_field(output, "sma_20", sma, first);
        append_json_number_field(output, "ret_20d", return_20d, first);
        append_json_number_field(output, "volume", volume, first);
        append_json_number_field(output, "volume_sma_20", average_volume, first);
        append_json_number_field(output, "volume_ratio", volume_ratio, first);
        append_json_number_field(
            output, "breakout_threshold", momentum.threshold.value_or(missing), first
        );
        append_json_number_field(output, "position", signal.position, first);
        append_json_number_field(
            output, "avg_entry_price", signal.average_entry_price, first
        );
        append_json_key(output, "price_semantics", first);
        append_json_string(output, "forward_adjusted_fallback_unadjusted");
        append_json_key(output, "config", first);
        output += config_json;
        append_json_key(output, "strength_inputs", first);
        output += "{";
        bool inputs_first = true;
        append_json_number_field(output, "return_20d", return_20d, inputs_first);
        append_json_number_field(output, "price_extension", price_extension, inputs_first);
        append_json_number_field(output, "volume_ratio", volume_ratio, inputs_first);
        output.push_back('}');
    }
    if (!strength_json.empty()) {
        append_json_key(output, "strength", first);
        output += strength_json;
    }
    output.push_back('}');
    return output;
}

std::string build_merged_entry_signal_features_json(
    std::string_view metadata_json,
    const std::vector<std::string>& history
) {
    if (metadata_json.empty() || metadata_json.back() != '}') {
        throw std::runtime_error("signal metadata JSON is invalid");
    }
    std::string output;
    std::size_t size = metadata_json.size() + 20;
    for (const auto& item : history) size += item.size() + 1;
    output.reserve(size);
    output.append(metadata_json, 0, metadata_json.size() - 1);
    output += ",\"entry_history\":[";
    for (std::size_t index = 0; index < history.size(); ++index) {
        if (index > 0U) output.push_back(',');
        output += history[index];
    }
    output += "]}";
    return output;
}

std::string entry_history_item(const SignalRecord& signal) {
    std::string output;
    output.reserve(28 + signal.pattern_setup_json.size() + signal.strength_json.size());
    output += "{\"setup\":";
    if (signal.pattern_setup_json.empty()) output += "{}";
    else output += signal.pattern_setup_json;
    output += ",\"strength\":";
    if (signal.strength_json.empty()) output += "{}";
    else output += signal.strength_json;
    output.push_back('}');
    return output;
}

std::string positions_json(
    const DatasetView& dataset,
    const std::map<std::int64_t, Position>& positions,
    const std::map<std::int64_t, double>& marks
) {
    std::string output = "{";
    std::size_t size = 2;
    for (const auto& [instrument, position] : positions) {
        size += 224 + position.entry_signal_features_json.size();
    }
    output.reserve(size);
    bool first_position = true;
    for (const auto& [instrument, position] : positions) {
        const auto mark = marks.find(instrument);
        if (mark == marks.end()) continue;
        if (!first_position) output.push_back(',');
        first_position = false;
        append_json_string(
            output,
            dataset.symbols.at(static_cast<std::size_t>(position.symbol_id))
        );
        output += ":{";
        bool first = true;
        append_json_number_field(output, "qty", position.quantity, first);
        append_json_key(output, "instrument_id", first);
        output += std::to_string(instrument);
        append_json_number_field(
            output, "avg_entry_price", position.average_entry_price, first
        );
        append_json_key(output, "entry_trade_date", first);
        append_json_string(output, iso_date(position.entry_date_ordinal));
        append_json_key(output, "entry_signal_features", first);
        if (position.entry_signal_features_json.empty()) output += "null";
        else output += position.entry_signal_features_json;
        append_json_number_field(output, "close", mark->second, first);
        append_json_number_field(
            output, "market_value", position.quantity * mark->second, first
        );
        append_json_key(output, "latest_signal", first);
        output += "null}";
    }
    output.push_back('}');
    return output;
}

std::string snapshot_metrics_json(const KernelResult& result) {
    std::string output = "{";
    bool first = true;
    append_json_key(output, "holdings_count", first);
    output += std::to_string(result.equity_holdings_count.back());
    append_json_key(output, "signal_count_cumulative", first);
    output += std::to_string(result.signal_session_index.size());
    append_json_key(output, "trade_count_cumulative", first);
    output += std::to_string(result.trade_session_index.size());
    append_json_number_field(output, "fees_cumulative", result.total_fees, first);
    append_json_number_field(output, "slippage_cumulative", result.total_slippage, first);
    append_json_number_field(
        output, "delisting_zero_write_off", result.delisting_zero_write_off, first
    );
    if (result.has_universe_membership && !result.universe_session_index.empty()) {
        append_json_key(output, "universe", first);
        output += "{";
        bool first_universe = true;
        const auto append_count = [&](const char* key, std::int32_t value) {
            append_json_key(output, key, first_universe);
            output += std::to_string(value);
        };
        append_count("eligible", result.universe_eligible_count.back());
        append_count("excluded_asset_type", result.universe_excluded_asset_type.back());
        append_count("excluded_exchange", result.universe_excluded_exchange.back());
        append_count("excluded_before_listing", result.universe_excluded_before_listing.back());
        append_count("excluded_after_delisting", result.universe_excluded_after_delisting.back());
        append_count("excluded_price", result.universe_excluded_price.back());
        append_count("excluded_liquidity", result.universe_excluded_liquidity.back());
        append_count("excluded_history", result.universe_excluded_history.back());
        output.push_back('}');
    }
    output.push_back('}');
    return output;
}

double commission(double notional, const CostConfig& costs) {
    if (notional <= 0.0) return 0.0;
    return std::max(notional * costs.commission_bps / 10'000.0, costs.commission_min);
}

struct BuyEstimate {
    double quantity;
    double price;
    double fee;
    double notional;
};

double cash_after_debit(double cash, double debit) {
    const double remaining = cash - debit;
    // Division, notional and fee rounding can leave either sign of cash dust.
    // Scale to this debit, so genuine small balances and fractional lots survive.
    const double tolerance = 4.0 * std::numeric_limits<double>::epsilon()
        * std::max(std::abs(cash), std::abs(debit));
    return std::abs(remaining) <= tolerance ? 0.0 : remaining;
}

BuyEstimate estimate_buy(double cash, double mark, const CostConfig& costs) {
    const double price = mark * (1.0 + costs.slippage_bps / 10'000.0);
    if (cash <= 0.0 || price <= 0.0) return {0.0, price, 0.0, 0.0};
    if (costs.commission_bps <= 0.0) {
        double quantity = std::max((cash - costs.commission_min) / price, 0.0);
        if (quantity <= 0.0) return {0.0, price, 0.0, 0.0};
        double notional = quantity * price;
        double fee = commission(notional, costs);
        if (notional + fee > cash) {
            quantity = std::max((cash - fee) / price, 0.0);
            notional = quantity * price;
            fee = commission(notional, costs);
        }
        return {quantity, price, fee, notional};
    }
    const double quantity = cash / (price * (1.0 + costs.commission_bps / 10'000.0));
    const double notional = quantity * price;
    const double fee = commission(notional, costs);
    if (notional > 0.0 && notional * costs.commission_bps / 10'000.0 >= costs.commission_min) {
        return {quantity, price, fee, notional};
    }
    if (cash <= costs.commission_min) return {0.0, price, 0.0, 0.0};
    double minimum_quantity = (cash - costs.commission_min) / price;
    double minimum_notional = std::max(minimum_quantity, 0.0) * price;
    double minimum_fee = commission(minimum_notional, costs);
    if (minimum_notional + minimum_fee > cash) {
        minimum_quantity = std::max((cash - minimum_fee) / price, 0.0);
        minimum_notional = minimum_quantity * price;
        minimum_fee = commission(minimum_notional, costs);
    }
    return {minimum_quantity, price, minimum_fee, minimum_notional};
}

void append_signal(KernelResult& result, SignalRecord& signal) {
    result.signal_session_index.push_back(signal.session_index);
    result.signal_instrument_id.push_back(signal.instrument_id);
    result.signal_timestamp_us.push_back(signal.timestamp_us);
    result.signal_symbol_id.push_back(signal.symbol_id);
    result.signal_action.push_back(static_cast<std::int8_t>(signal.action));
    result.signal_score.push_back(signal.score);
    result.signal_strength_score.push_back(signal.strength_score);
    result.signal_strength_rank.push_back(signal.strength_rank);
    result.signal_passes_threshold.push_back(signal.passes_threshold ? 1U : 0U);
    result.signal_reason.push_back(signal.reason);
    // The ledger owns the bytes. A pending order only needs a stable index
    // until the next session, possibly in the next dataset chunk.
    signal.metadata_index = result.signal_metadata_json.size();
    result.signal_metadata_json.push_back(result.store(signal.metadata_json));
}

void append_trade(
    KernelResult& result,
    const SessionRange& session,
    const SignalRecord& signal,
    std::int32_t symbol_id,
    double quantity,
    double price,
    double fee,
    double reference,
    double slippage,
    std::int64_t execution_timestamp_us,
    double position_quantity_before,
    double position_quantity_after,
    double position_average_entry_price_after,
    double stage_target_pct,
    double slippage_bps,
    double gross_notional,
    double net_cash_flow,
    std::string_view entry_signal_features_json,
    const std::string& setup_id,
    std::int8_t stage_index,
    const std::string& stage_key
) {
    result.trade_session_index.push_back(session.session_index);
    result.trade_signal_session_index.push_back(signal.session_index);
    result.trade_instrument_id.push_back(signal.instrument_id);
    result.trade_symbol_id.push_back(symbol_id);
    result.trade_side.push_back(static_cast<std::int8_t>(signal.action));
    result.trade_quantity.push_back(quantity);
    result.trade_price.push_back(price);
    result.trade_fee.push_back(fee);
    result.trade_reference_price.push_back(reference);
    result.trade_slippage_cost.push_back(slippage);
    result.trade_execution_timestamp_us.push_back(execution_timestamp_us);
    result.trade_signal_timestamp_us.push_back(signal.timestamp_us);
    result.trade_execution_date_ordinal.push_back(session.date_ordinal);
    result.trade_reason.push_back(signal.reason);
    result.trade_entry_signal_features_json.push_back(entry_signal_features_json);
    result.trade_setup_id.push_back(setup_id);
    result.trade_stage_index.push_back(stage_index);
    result.trade_stage_key.push_back(stage_key);
    result.trade_position_quantity_before.push_back(position_quantity_before);
    result.trade_position_quantity_after.push_back(position_quantity_after);
    result.trade_position_average_entry_price_after.push_back(
        position_average_entry_price_after
    );
    result.trade_stage_target_pct.push_back(stage_target_pct);
    result.trade_slippage_bps.push_back(slippage_bps);
    result.trade_gross_notional.push_back(gross_notional);
    result.trade_net_cash_flow.push_back(net_cash_flow);
}

double gross_exposure(
    const std::map<std::int64_t, Position>& positions,
    const std::map<std::int64_t, double>& marks
) {
    double result = 0.0;
    for (const auto& [instrument, position] : positions) {
        const auto mark = marks.find(instrument);
        if (mark != marks.end()) result += position.quantity * mark->second;
    }
    return result;
}

struct BacktestState {
    std::map<std::pair<std::int64_t, std::int64_t>, EventRiskGate> event_risk;
    std::set<std::int64_t> event_risk_sessions;
    StrategyConfig strategy;
    std::optional<UniversePolicy> universe_policy;
    double initial_cash;
    CostConfig costs;
    std::int64_t start_ordinal;
    std::int64_t end_ordinal;
    std::int64_t expected_sessions;
    py::object control_callback;
    py::object finalizing_callback;
    std::shared_ptr<KernelResult> result = std::make_shared<KernelResult>();
    double cash;
    double peak_equity;
    std::map<std::int64_t, Position> positions;
    std::map<std::int64_t, double> last_marks;
    std::map<std::int64_t, std::int64_t> delisted_ordinals;
    std::map<std::int64_t, MergerSettlement> mergers;
    std::map<std::int64_t, std::map<std::int64_t, double>> pending_splits;
    std::map<std::int64_t, PatternState> pattern_states;
    std::map<std::int64_t, support_resistance::SymbolState> support_states;
    std::map<std::int64_t, std::vector<SupportAuditRecord>> support_events;
    std::map<std::int64_t, std::int32_t> latest_symbol_ids;
    std::unordered_map<std::int64_t, std::int32_t> history_by_instrument;
    std::vector<SignalRecord> pending;
    int requested_thread_count;
    std::unique_ptr<DayParallelExecutor> executor;
    std::int64_t all_session_count = 0;
    std::int64_t formal_session_count = 0;
    std::int64_t last_date_ordinal = std::numeric_limits<std::int64_t>::min();
    std::vector<std::string> asset_types;
    std::vector<std::string> exchanges;
    bool consumed = false;
    bool finished = false;

    BacktestState(
        StrategyConfig strategy_value,
        std::optional<UniversePolicy> universe_policy_value,
        double initial_cash_value,
        CostConfig costs_value,
        std::int64_t start_ordinal_value,
        std::int64_t end_ordinal_value,
        int requested_thread_count,
        std::int64_t expected_sessions_value,
        py::object control_callback_value,
        py::object finalizing_callback_value
    ) : strategy(std::move(strategy_value)),
        universe_policy(std::move(universe_policy_value)),
        initial_cash(initial_cash_value), costs(costs_value),
        start_ordinal(start_ordinal_value), end_ordinal(end_ordinal_value),
        expected_sessions(expected_sessions_value),
        control_callback(std::move(control_callback_value)),
        finalizing_callback(std::move(finalizing_callback_value)),
        cash(initial_cash_value), peak_equity(initial_cash_value),
        requested_thread_count(requested_thread_count) {
        result->initial_cash = initial_cash;
        result->has_universe_membership = universe_policy.has_value();
    }
};

double close_position(
    BacktestState& state, const SessionRange& session, const SignalRecord& signal,
    std::int32_t symbol_id, double mark, std::int64_t timestamp_us, const CostConfig& costs,
    double cash_component = 0.0
) {
    const double quantity = state.positions.at(signal.instrument_id).quantity;
    // Only the successor stock is traded. The fixed cash leg settles at close.
    const double traded_price = (mark - cash_component) * (1.0 - costs.slippage_bps / 10'000.0);
    const double price = traded_price + cash_component;
    const double notional = quantity * traded_price;
    // The actual charge must reconcile with the proceeds, including tiny residual lots.
    const double fee = std::min(notional, commission(notional, costs));
    const double proceeds = (notional - fee) + quantity * cash_component;
    const double slippage = quantity * std::max(mark - price, 0.0);
    state.result->total_fees += fee;
    state.result->total_slippage += slippage;
    append_trade(
        *state.result, session, signal, symbol_id, quantity, price, fee, mark, slippage, timestamp_us,
        quantity, 0.0, std::numeric_limits<double>::quiet_NaN(),
        std::numeric_limits<double>::quiet_NaN(), costs.slippage_bps, notional, proceeds, "", "", 0, ""
    );
    state.positions.erase(signal.instrument_id);
    state.last_marks.erase(signal.instrument_id);
    return proceeds;
}

void rescale_support_order(SignalRecord& signal, double factor) {
    signal.entry_channel_lower /= factor;
    signal.entry_channel_upper /= factor;
    signal.entry_channel_lower_slope /= factor;
    signal.entry_channel_upper_slope /= factor;
    if (signal.support_entry_channel)
        support_resistance::rescale_channel(*signal.support_entry_channel, factor);
    support_resistance::rescale_entry(signal.support_metadata, factor);
}

void apply_execution_profile(const StrategyConfig& config, const DatasetView& dataset, std::size_t row,
                             std::int64_t day, SignalRecord& signal) {
    if (signal.action != Action::Buy || !config.profile.active(day)) return;
    const execution_profile::Bar bar{dataset.floats.at(row, kClose), dataset.floats.at(row, kHigh),
        dataset.floats.at(row, kLow), dataset.floats.at(row, kVolume), dataset.floats.at(row, kVolumeSma20),
        dataset.floats.at(row, kAtr14)};
    const int stage = signal.pattern_setup ? signal.pattern_setup->stage_index : 0;
    signal.profile_rank = execution_profile::rank(*config.profile.rule, bar, stage, signal.strength_score);
    signal.budget_scale = execution_profile::budget_scale(*config.profile.rule, bar, stage);
    if (config.kind == StrategyKind::DoubleBottom && config.profile.rule->size && bar.atr > 0. && bar.close > 0.) {
        signal.profile_close = bar.close;
        signal.profile_atr = bar.atr;
    }
}

#include "batch_execution.hpp"

AccountRun advance_account(BacktestState& state, DatasetView& dataset, AccountBlock* block,
                           BatchInput* input = nullptr, std::size_t block_sessions = 1) {
    if (state.finished) throw std::runtime_error("backtest session is already finished");
    for (const auto& [instrument, merger] : dataset.mergers) {
        if (merger.date < state.start_ordinal || merger.date > state.end_ordinal) continue;
        const auto [it, inserted] = state.mergers.emplace(instrument, merger);
        if (!inserted && it->second != merger) {
            throw std::invalid_argument("merger settlement differs across backtest chunks");
        }
    }
    for (const auto& [date, factors] : dataset.split_adjustments) {
        if (date <= state.last_date_ordinal || date > state.end_ordinal) continue;
        for (const auto& [instrument, factor] : factors) {
            const auto [it, inserted] = state.pending_splits[date].emplace(instrument, factor);
            if (!inserted && it->second != factor) {
                throw std::invalid_argument("split adjustment differs across backtest chunks");
            }
        }
    }
    std::vector<SessionRange> single;
    auto& all_sessions = input ? input->sessions : single;
    const bool shared = input && input->first;
    if (!shared) {
        all_sessions = session_ranges(dataset, std::numeric_limits<std::int64_t>::min(), state.end_ordinal);
    }
    if (all_sessions.empty()) co_return;
    if (all_sessions.front().date_ordinal <= state.last_date_ordinal) {
        throw std::invalid_argument(
            "backtest chunks must be strictly chronological and non-overlapping"
        );
    }
    if (shared) {
        state.all_session_count = input->first->all_session_count;
        state.history_by_instrument = input->first->history_by_instrument;
    } else {
        for (SessionRange& session : all_sessions) {
            session.session_index = state.all_session_count++;
        }
        attach_history_sessions(dataset, all_sessions, state.history_by_instrument);
        if (input) input->first = &state;
    }
    state.last_date_ordinal = all_sessions.back().date_ordinal;
    std::vector<SessionRange> warmup_sessions;
    std::vector<SessionRange> sessions;
    for (const SessionRange& session : all_sessions) {
        if (session.date_ordinal < state.start_ordinal) warmup_sessions.push_back(session);
        else sessions.push_back(session);
    }
    py::ssize_t maximum_session_rows = 0;
    for (const SessionRange& session : all_sessions) {
        maximum_session_rows = std::max(
            maximum_session_rows, session.end - session.begin
        );
    }
    const std::size_t actual_thread_count = maximum_session_rows
            >= static_cast<py::ssize_t>(
                state.requested_thread_count * kRowsPerThreadThreshold
            )
        ? static_cast<std::size_t>(state.requested_thread_count)
        : 1;
    if (!state.executor
        || (state.executor->thread_count() == 1 && actual_thread_count > 1)) {
        state.executor = std::make_unique<DayParallelExecutor>(actual_thread_count);
        state.result->intra_run_threads = static_cast<std::int32_t>(
            state.executor->thread_count()
        );
    }
    auto& result = state.result;
    auto& strategy = state.strategy;
    const auto signal_config_json = build_signal_config_json(strategy);
    auto& universe_policy = state.universe_policy;
    auto& cash = state.cash;
    auto& peak_equity = state.peak_equity;
    auto& positions = state.positions;
    auto& last_marks = state.last_marks;
    auto& delisted_ordinals = state.delisted_ordinals;
    auto& pattern_states = state.pattern_states;
    auto& support_states = state.support_states;
    auto& support_events = state.support_events;
    auto& latest_symbol_ids = state.latest_symbol_ids;
    auto& pending = state.pending;
    auto& executor = *state.executor;
    const CostConfig& costs = state.costs;
    const bool has_control_callback = !state.control_callback.is_none();
    const py::object& control_callback = state.control_callback;
    if (!state.consumed) {
        result->symbols = dataset.symbols;
        state.asset_types = dataset.asset_types;
        state.exchanges = dataset.exchanges;
        state.consumed = true;
    } else if (result->symbols != dataset.symbols
        || state.asset_types != dataset.asset_types
        || state.exchanges != dataset.exchanges) {
        throw std::invalid_argument("backtest chunk dictionaries differ");
    }
    if (input && !shared) {
        // Build the immutable instrument lookup once for the whole block.
        input->rows.resize(sessions.size());
        for (std::size_t day = 0; day < sessions.size(); ++day) {
            const auto& session = sessions[day];
            auto& index = input->rows[day];
            index.reserve(session.end - session.begin);
            for (auto row = session.begin; row < session.end; ++row) {
                if (!dataset.before_listing(row)) index.emplace(dataset.integers.at(row, kInstrumentId), row);
            }
        }
    }
    if (shared) {
        for (const auto& [id, symbol] : input->latest) latest_symbol_ids[id] = symbol;
        for (const auto& [id, date] : input->delisted) delisted_ordinals[id] = date;
    }
    if (!shared || is_pattern_strategy(strategy) || strategy.kind == StrategyKind::SupportResistance) {
        for (py::ssize_t row = 0; row < dataset.integers.rows; ++row) {
            const std::int64_t instrument = dataset.integers.at(row, kInstrumentId);
            if (dataset.before_listing(row)) continue;
            if (!shared) {
                const auto symbol = static_cast<std::int32_t>(dataset.integers.at(row, kSymbolId));
                latest_symbol_ids[instrument] = symbol;
                if (input) input->latest[instrument] = symbol;
                const auto delisted = dataset.integers.at(row, kDelistedOrdinal);
                if (delisted != kDateSentinel) {
                    delisted_ordinals[instrument] = delisted;
                    if (input) input->delisted[instrument] = delisted;
                }
            }
            if (is_pattern_strategy(strategy)) pattern_states.try_emplace(instrument);
            if (strategy.kind == StrategyKind::SupportResistance
                && !support_states.contains(instrument)) {
                support_resistance::SymbolState state;
                const std::string instrument_key = std::to_string(instrument);
                const std::int64_t symbol_id = dataset.integers.at(row, kSymbolId);
                const std::string symbol = dataset.symbols.at(static_cast<std::size_t>(symbol_id));
                if (!dataset.frozen_geometry.is_none()) {
                    hydrate_support_resistance_symbol_state(state,
                        dataset.frozen_geometry(instrument).cast<py::dict>());
                } else if (dataset.support_resistance_hydration.contains(py::str(instrument_key))) {
                    hydrate_support_resistance_symbol_state(
                        state,
                        py::cast<py::dict>(
                            dataset.support_resistance_hydration[py::str(instrument_key)]
                        )
                    );
                } else if (dataset.support_resistance_hydration.contains(py::str(symbol))) {
                    hydrate_support_resistance_symbol_state(
                        state,
                        py::cast<py::dict>(dataset.support_resistance_hydration[py::str(symbol)])
                    );
                }
                support_states.emplace(instrument, std::move(state));
                support_events.try_emplace(instrument);
            }
        }
    }

    {
        std::optional<py::gil_scoped_release> release;
        // All Python-bound hydration happens on the caller thread. Batch
        // workers resume only the native section under a shared GIL release.
        if (input) co_yield 0;
        else release.emplace();
        const SteadyClock::time_point warmup_started = SteadyClock::now();
        OpenBatch* batch = nullptr;
        const auto apply_splits = [&](std::int64_t date) {
            auto& actions = state.pending_splits;
            while (!actions.empty() && actions.begin()->first <= date) {
                for (const auto& [instrument, factor] : actions.begin()->second) {
                    if (std::abs(factor - 1.0) <= 1e-12) continue;
                    if (strategy.kind == StrategyKind::SupportResistance) {
                        if (auto it = support_states.find(instrument); it != support_states.end())
                            support_resistance::rescale_history(it->second, factor, actions.begin()->first);
                        for (auto& signal : pending) {
                            if (signal.instrument_id == instrument) rescale_support_order(signal, factor);
                        }
                    }
                    if (strategy.pattern) {
                        if (const auto history = pattern_states.find(instrument); history != pattern_states.end()) {
                            rescale_pattern_history(history->second, strategy.pattern->kind, factor);
                        }
                        // Only rebase the executable setup. Keep the signal and history JSON as emitted.
                        for (auto& signal : pending) {
                            if (signal.instrument_id == instrument && signal.pattern_setup) {
                                rescale_pattern_setup(*signal.pattern_setup, factor);
                                signal.profile_close /= factor;
                                signal.profile_atr /= factor;
                            }
                        }
                    }
                    const auto found = positions.find(instrument);
                    if (found == positions.end()) continue;
                    auto& position = found->second;
                    if (batch) batch->events.push_back({device_id(instrument), 1., factor});
                    position.quantity *= factor;
                    position.average_entry_price /= factor;
                    if (position.pattern_setup) rescale_pattern_setup(*position.pattern_setup, factor);
                    if (position.support_entry_signal_features)
                        support_resistance::rescale_entry(*position.support_entry_signal_features, factor);
                    // A halt can leave the previous mark in use at both open and close.
                    last_marks.at(instrument) /= factor;
                }
                actions.erase(actions.begin());
            }
        };
        if (is_pattern_strategy(strategy)) {
            for (const SessionRange& session : warmup_sessions) {
                apply_splits(session.date_ordinal);
                std::vector<PatternState*> states(
                    static_cast<std::size_t>(session.end - session.begin)
                );
                for (py::ssize_t row = session.begin; row < session.end; ++row) {
                    if (dataset.before_listing(row)) continue;
                    states[static_cast<std::size_t>(row - session.begin)] = &pattern_states.at(
                        dataset.integers.at(row, kInstrumentId)
                    );
                }
                executor.for_each(session.begin, session.end, [&](const py::ssize_t row) {
                    if (dataset.before_listing(row)) return;
                    append_pattern_bar(
                        *states[static_cast<std::size_t>(row - session.begin)],
                        *strategy.pattern,
                        dataset_pattern_bar(dataset, row)
                    );
                });
            }
        } else if (strategy.kind == StrategyKind::SupportResistance) {
            for (const SessionRange& session : warmup_sessions) {
                apply_splits(session.date_ordinal);
                std::vector<support_resistance::SymbolState*> states(
                    static_cast<std::size_t>(session.end - session.begin)
                );
                for (py::ssize_t row = session.begin; row < session.end; ++row) {
                    if (dataset.before_listing(row)) continue;
                    const std::int64_t instrument = dataset.integers.at(row, kInstrumentId);
                    states[static_cast<std::size_t>(row - session.begin)] = &support_states.at(
                        instrument
                    );
                }
                executor.for_each(session.begin, session.end, [&](const py::ssize_t row) {
                    if (dataset.before_listing(row)) return;
                    static_cast<void>(evaluate_support_resistance_signal(
                        dataset,
                        row,
                        strategy,
                        nullptr,
                        -1,
                        session.session_index,
                        *states[static_cast<std::size_t>(row - session.begin)],
                        false,
                        support_events.at(dataset.integers.at(row, kInstrumentId))
                    ));
                });
            }
        }
        result->warmup_ms += elapsed_milliseconds(warmup_started);
        // Session rows are only looked up by ID. All iteration that determines
        // signal order, fill order or portfolio sums still uses ordered data.
        std::unordered_map<std::int64_t, py::ssize_t> single_rows;
        if (!input) single_rows.reserve(static_cast<std::size_t>(maximum_session_rows));
        std::vector<std::optional<SignalRecord>> decisions;
        decisions.reserve(static_cast<std::size_t>(maximum_session_rows));
        for (std::size_t day = 0; day < sessions.size(); ++day) {
            const SessionRange& session = sessions[day];
            if (block) {
                batch = &block->emplace_back();
                batch->session = session.session_index;
                if (input->signals) {
                    batch->strategy = &strategy;
                    batch->begin = session.begin;
                    batch->date = session.date_ordinal;
                    batch->signals.resize(session.end - session.begin);
                }
            }
            if (result->event_risk_enabled && !state.event_risk_sessions.contains(session.date_ordinal)) {
                throw std::invalid_argument("event risk calendar does not cover a backtest session");
            }
            if (!input) {
                single_rows.clear();
                for (py::ssize_t row = session.begin; row < session.end; ++row) {
                    if (!dataset.before_listing(row)) single_rows.emplace(dataset.integers.at(row, kInstrumentId), row);
                }
            }
            const auto& rows = input ? input->rows[day] : single_rows;
            std::vector<UniverseExclusion> universe_exclusions;
            if (universe_policy) {
                universe_exclusions.reserve(static_cast<std::size_t>(session.end - session.begin));
                for (py::ssize_t row = session.begin; row < session.end; ++row) {
                    universe_exclusions.push_back(universe_exclusion(dataset, row, *universe_policy));
                }
                append_universe_membership(*result, session, universe_exclusions);
            }

            apply_splits(session.date_ordinal);

            // Corporate actions retire the original security, independently of T+1 signals.
            // Cash consideration is a receivable at the open and spendable only after close.
            double cash_due_at_close = 0.0;
            for (const auto& [instrument, merger] : state.mergers) {
                if (session.date_ordinal < merger.date) continue;
                if (rows.contains(instrument)) {
                    throw std::invalid_argument("old security has a bar on or after merger settlement");
                }
                const auto position = positions.find(instrument);
                if (position == positions.end()) continue;
                if (session.date_ordinal != merger.date) {
                    throw std::invalid_argument("missing merger settlement session for " + merger.symbol);
                }
                const auto symbol_id = position->second.symbol_id;
                if (dataset.symbols.at(symbol_id) != merger.symbol) {
                    throw std::invalid_argument("merger settlement symbol differs from held security");
                }
                const bool sale = merger.kind != "cash";
                const char* reason = merger.kind == "otc" ? "otc_stock_liquidation"
                    : sale ? "merger_stock_liquidation" : "merger_cash_settlement";
                const SignalRecord settlement{
                    -1, instrument, session.timestamp_us, symbol_id, Action::Sell,
                    std::numeric_limits<double>::quiet_NaN(), std::numeric_limits<double>::quiet_NaN(),
                    0, true, reason
                };
                if (batch) batch->events.push_back({device_id(instrument), sale ? 3. : 4.,
                    merger.price, merger.cash_component});
                const double deferred = position->second.quantity * merger.cash_component;
                const double proceeds = close_position(
                    state, session, settlement, symbol_id, merger.price, session.timestamp_us,
                    sale ? costs : CostConfig{0.0, 0.0, 0.0}, merger.cash_component
                );
                if (sale) {
                    cash += proceeds - deferred;
                    cash_due_at_close += deferred;
                }
                else cash_due_at_close += proceeds;
            }

            for (auto iterator = positions.begin(); iterator != positions.end();) {
                const auto delisted = delisted_ordinals.find(iterator->first);
                if (rows.contains(iterator->first) || delisted == delisted_ordinals.end()
                    || session.date_ordinal <= delisted->second || state.mergers.contains(iterator->first)) {
                    ++iterator;
                    continue;
                }
                if (batch) batch->events.push_back({device_id(iterator->first), 2.});
                const double stale = iterator->second.quantity * last_marks[iterator->first];
                result->delisting_zero_write_off += stale;
                last_marks.erase(iterator->first);
                iterator = positions.erase(iterator);
            }

            std::map<std::int64_t, double> execution_marks;
            {
                for (const auto& [instrument, position] : positions) {
                    const auto row = rows.find(instrument);
                    const std::optional<double> open = row == rows.end()
                        ? std::nullopt : finite(dataset.floats.at(row->second, kOpen));
                    execution_marks[instrument] = open ? *open : last_marks[instrument];
                }
            }

            std::size_t cursor = 0, limit = 0;
            if (batch) {
                pack_open(*batch, state, dataset, session, rows);
                limit = batch->orders.size();
                batch->fills.resize(limit);
            }
            for (const SignalRecord& signal : pending) {
                if (signal.action != Action::Sell) continue;
                const auto position = positions.find(signal.instrument_id);
                const auto row = rows.find(signal.instrument_id);
                if (position == positions.end() || row == rows.end()) continue;
                const std::optional<double> mark = finite(dataset.floats.at(row->second, kOpen));
                if (!mark) continue;
                const double proceeds = close_position(
                    state, session, signal,
                    static_cast<std::int32_t>(dataset.integers.at(row->second, kSymbolId)),
                    *mark, dataset.integers.at(row->second, kTimestampUs), costs
                );
                cash += proceeds;
                if (batch) {
                    batch->fills.at(cursor++) = {result->trade_quantity.back(), result->trade_price.back(),
                        result->trade_fee.back(), result->trade_gross_notional.back(),
                        result->trade_slippage_cost.back(), proceeds, cash, 1.};
                }
                execution_marks.erase(signal.instrument_id);
            }

            const double equity_before = cash + cash_due_at_close + gross_exposure(positions, execution_marks);
            // One decision per instrument. BUY ranks are unique and contiguous on signal day.
            std::vector<const SignalRecord*> buys(pending.size(), nullptr);
            for (const SignalRecord& signal : pending) {
                if (signal.action == Action::Buy && signal.passes_threshold) {
                    buys[signal.strength_rank - 1] = &signal;
                }
            }
            for (const SignalRecord* signal : buys) {
                if (!signal) continue;
                const auto event_gate = state.event_risk.find({signal->date_ordinal, signal->instrument_id});
                if (event_gate != state.event_risk.end() && std::any_of(
                        event_gate->second.ranges.begin(), event_gate->second.ranges.end(),
                        [&](const auto& window) { return window.first <= session.date_ordinal
                            && session.date_ordinal < window.second; })) {
                    ++result->event_risk_blocked_entries;
                    continue;
                }
                auto position = positions.find(signal->instrument_id);
                if (position != positions.end()) {
                    if (!signal->pattern_setup || !position->second.pattern_setup
                        || signal->pattern_setup->setup_id != position->second.pattern_setup->setup_id
                        || signal->pattern_setup->stage_index < position->second.pattern_setup->stage_index) continue;
                }
                const auto row = rows.find(signal->instrument_id);
                if (row == rows.end()) continue;
                const std::optional<double> mark = finite(dataset.floats.at(row->second, kOpen));
                if (!mark || *mark <= 0.0) continue;
                const double current_quantity = position == positions.end() ? 0.0 : position->second.quantity;
                const double target_fraction = signal->pattern_setup
                    ? signal->pattern_setup->stage_target_pct : 1.0;
                auto* fill = batch ? &batch->fills.at(cursor++) : nullptr;
                if (position == positions.end() && positions.size() >= static_cast<std::size_t>(strategy.max_positions))
                    continue;
                const double desired = equity_before * strategy.position_size_pct * target_fraction * signal->budget_scale
                    * execution_profile::opening_scale(signal->profile_close, signal->profile_atr, *mark);
                const double incremental = std::max(desired - current_quantity * *mark, 0.0);
                BuyEstimate order = estimate_buy(std::min(cash, incremental), *mark, costs);
                double cash_out = order.notional + order.fee;
                if (order.quantity <= 0.0 || cash_out <= 0.0 || cash_after_debit(cash, cash_out) < 0.0) continue;
                if (strategy.kind == StrategyKind::SupportResistance) {
                    const double projected_lower = signal->entry_channel_lower
                        + signal->entry_channel_lower_slope;
                    const double projected_upper = signal->entry_channel_upper
                        + signal->entry_channel_upper_slope;
                    std::string rejection_reason;
                    if (!signal->has_entry_channel) {
                        rejection_reason = "missing_valid_entry_channel";
                    } else if (!std::isfinite(projected_lower)
                        || !std::isfinite(projected_upper)
                        || projected_lower <= 0.0 || projected_upper <= 0.0) {
                        rejection_reason = "invalid_channel_projection_values";
                    } else if (projected_lower >= projected_upper) {
                        rejection_reason = "projected_inner_edges_crossed";
                    } else if (order.price < projected_lower || order.price > projected_upper) {
                        rejection_reason = "entry_price_outside_valid_channel";
                    }
                    if (rejection_reason.empty()) {
                        const auto sizing = support_resistance::size_entry(signal->support_metadata,
                            order.price, equity_before, cash, strategy.position_size_pct,
                            strategy.support_resistance, costs.commission_bps, costs.commission_min,
                            costs.slippage_bps);
                        if (sizing.quantity <= 0.0) rejection_reason = sizing.reason_code;
                        else {
                            order.quantity = sizing.quantity;
                            order.notional = order.quantity * order.price;
                            order.fee = commission(order.notional, costs);
                            cash_out = order.notional + order.fee;
                        }
                    }
                    if (!rejection_reason.empty()) {
                        if (fill) (*fill)[7] = 2.;
                        if (!signal->support_entry_channel || !signal->support_setup_kind) {
                            throw std::runtime_error(
                                "support/resistance BUY signal is missing typed execution state"
                            );
                        }
                        support_resistance::record_execution_rejection(
                            support_states.at(signal->instrument_id),
                            *signal->support_entry_channel,
                            *signal->support_setup_kind,
                            static_cast<std::int32_t>(signal->date_ordinal),
                            static_cast<std::int32_t>(session.date_ordinal),
                            *mark,
                            order.price,
                            rejection_reason
                        );
                        continue;
                    }
                }
                const double remaining_cash = cash_after_debit(cash, cash_out);
                if (remaining_cash < 0.0) continue;
                cash = remaining_cash;
                const double slippage = order.quantity * std::max(order.price - *mark, 0.0);
                const double new_quantity = current_quantity + order.quantity;
                const double current_average = position == positions.end()
                    ? 0.0 : position->second.average_entry_price;
                const double new_average = (
                    current_quantity * current_average + order.quantity * order.price
                ) / new_quantity;
                if (fill) *fill = {order.quantity, order.price, order.fee, order.notional, slippage, new_average, cash, 1.};
                if (position == positions.end()) {
                    Position created{
                        new_quantity, new_average,
                        state.formal_session_count + static_cast<std::int64_t>(day),
                        static_cast<std::int32_t>(dataset.integers.at(row->second, kSymbolId)),
                        session.date_ordinal, signal->pattern_setup, {}, "", std::nullopt,
                    };
                    position = positions.emplace(signal->instrument_id, std::move(created)).first;
                } else {
                    position->second.quantity = new_quantity;
                    position->second.average_entry_price = new_average;
                    position->second.symbol_id = static_cast<std::int32_t>(
                        dataset.integers.at(row->second, kSymbolId)
                    );
                    position->second.pattern_setup = signal->pattern_setup;
                }
                position->second.entry_history_json.push_back(entry_history_item(*signal));
                position->second.entry_signal_features_json = result->store(build_merged_entry_signal_features_json(
                    result->signal_metadata_json.at(signal->metadata_index), position->second.entry_history_json
                ));
                if (strategy.kind == StrategyKind::SupportResistance) {
                    position->second.support_entry_signal_features = support_resistance::object({
                        {"support_resistance", signal->support_metadata},
                    });
                }
                result->total_fees += order.fee;
                result->total_slippage += slippage;
                append_trade(
                    *result, session, *signal,
                    static_cast<std::int32_t>(dataset.integers.at(row->second, kSymbolId)),
                    order.quantity, order.price, order.fee, *mark, slippage,
                    dataset.integers.at(row->second, kTimestampUs),
                    current_quantity, new_quantity, new_average,
                    signal->pattern_setup
                        ? target_fraction : std::numeric_limits<double>::quiet_NaN(),
                    costs.slippage_bps, order.notional, -cash_out,
                    position->second.entry_signal_features_json,
                    signal->pattern_setup ? signal->pattern_setup->setup_id : "",
                    static_cast<std::int8_t>(signal->pattern_setup ? signal->pattern_setup->stage_index : 0),
                    signal->pattern_setup ? signal->pattern_setup->stage_key : ""
                );
            }

            if (cursor != limit) throw std::runtime_error("Device fill count mismatch");
            // All orders from the previous session have been processed.
            pending.clear();
            const std::size_t session_rows = static_cast<std::size_t>(
                session.end - session.begin
            );
            pending.reserve(session_rows);
            std::vector<const Position*> position_views(session_rows, nullptr);
            std::vector<PatternState*> day_pattern_states(is_pattern_strategy(strategy) ? session_rows : 0, nullptr);
            std::vector<support_resistance::SymbolState*> day_support_states(
                strategy.kind == StrategyKind::SupportResistance ? session_rows : 0,
                nullptr
            );
            for (py::ssize_t row = session.begin; row < session.end; ++row) {
                if (dataset.before_listing(row)) continue;
                const std::int64_t instrument = dataset.integers.at(row, kInstrumentId);
                const auto position = positions.find(instrument);
                const std::size_t offset = static_cast<std::size_t>(row - session.begin);
                position_views[offset] = position == positions.end() ? nullptr : &position->second;
                if (is_pattern_strategy(strategy)) {
                    day_pattern_states[offset] = &pattern_states.at(instrument);
                } else if (strategy.kind == StrategyKind::SupportResistance) {
                    day_support_states[offset] = &support_states.at(instrument);
                }
            }
            decisions.clear();
            decisions.resize(session_rows);
            const SteadyClock::time_point signal_started = SteadyClock::now();
            const bool parallel = executor.for_each(
                session.begin,
                session.end,
                [&](const py::ssize_t row) {
                    const std::size_t offset = static_cast<std::size_t>(
                        row - session.begin
                    );
                    if (dataset.before_listing(row)) return;
                    auto* probe = batch && input->signals ? &batch->signals[offset] : nullptr;
                    SignalInputs evidence;
                    if (probe) {
                        if (const auto* held = position_views[offset]) {
                            probe->average = held->average_entry_price;
                            probe->age = double(std::max<std::int64_t>(0, state.formal_session_count
                                + static_cast<std::int64_t>(day) - held->entry_session));
                        }
                        if (universe_policy && universe_exclusions[offset] != UniverseExclusion::None)
                            probe->flags |= 1;
                    }
                    std::optional<SignalRecord> decision;
                    if (is_pattern_strategy(strategy)) {
                        PatternState& state = *day_pattern_states[offset];
                        append_pattern_bar(
                            state,
                            *strategy.pattern,
                            dataset_pattern_bar(dataset, row)
                        );
                        decision = evaluate_pattern_signal(
                            dataset, row, strategy, signal_config_json, state,
                            position_views[offset], session.session_index, probe ? &evidence : nullptr
                        );
                        if (probe && decision && !decision->strength_components.empty()) {
                            evidence.add(decision->strength_components);
                            evidence.selected = 1;
                            if (decision->pattern_setup->stage_index == 1) probe->flags |= 8;
                        }
                    } else if (strategy.kind == StrategyKind::SupportResistance) {
                        decision = evaluate_support_resistance_signal(
                            dataset,
                            row,
                            strategy,
                            position_views[offset],
                            state.formal_session_count + static_cast<std::int64_t>(day),
                            session.session_index,
                            *day_support_states[offset],
                            true,
                            support_events.at(dataset.integers.at(row, kInstrumentId)), probe ? &evidence : nullptr
                        );
                    } else {
                        decision = evaluate_signal(
                            dataset, row, strategy,
                            position_views[offset],
                            state.formal_session_count + static_cast<std::int64_t>(day),
                            session.session_index
                        );
                    }
                    if (probe && (!evidence.setups.empty() || (probe->age >= 0.
                            && (strategy.pattern || strategy.kind == StrategyKind::SupportResistance))))
                        probe->inputs = std::make_unique<SignalInputs>(std::move(evidence));
                    const auto event_gate = state.event_risk.find({session.date_ordinal,
                        dataset.integers.at(row, kInstrumentId)});
                    if (event_gate != state.event_risk.end()) {
                        const auto& gate = event_gate->second;
                        if (probe) probe->flags |= (gate.exit_position ? 2 : 0) | (gate.block_entry ? 4 : 0);
                        if (position_views[offset] && gate.exit_position
                                && (!decision || decision->action != Action::Sell)) {
                            decision = SignalRecord{session.session_index,
                                dataset.integers.at(row, kInstrumentId), dataset.integers.at(row, kTimestampUs),
                                static_cast<std::int32_t>(dataset.integers.at(row, kSymbolId)), Action::Sell,
                                std::numeric_limits<double>::quiet_NaN(),
                                std::numeric_limits<double>::quiet_NaN(), 0, true, "event_risk_exit"};
                            decision->dataset_row = row;
                            decision->date_ordinal = session.date_ordinal;
                            decision->position = position_views[offset]->quantity;
                            decision->average_entry_price = position_views[offset]->average_entry_price;
                            decision->metadata_json = "{}";
                            decision->event_risk_exit = true;
                        }
                        if (decision) {
                            decision->event_risk_json = gate.metadata_json;
                            if (decision->action == Action::Buy && gate.block_entry) {
                                decision->event_risk_blocked = decision->passes_threshold;
                                decision->passes_threshold = false;
                                decision->reason = "event_risk_entry_blocked: " + decision->reason;
                            }
                        }
                    }
                    if (!decision) return;
                    if (decision->action == Action::Buy && universe_policy
                        && universe_exclusions[offset] != UniverseExclusion::None) {
                        return;
                    }
                    apply_execution_profile(strategy, dataset, row, session.date_ordinal, *decision);
                    decisions[offset] = std::move(decision);
                }
            );
            result->signal_generation_ms += elapsed_milliseconds(signal_started);
            if (parallel) ++result->parallel_sessions;
            else ++result->serial_sessions;
            std::vector<SignalRecord*> entries;
            for (std::optional<SignalRecord>& decision : decisions) {
                if (!decision) continue;
                SignalRecord& signal = pending.emplace_back(std::move(*decision));
                result->event_risk_blocked_entries += signal.event_risk_blocked;
                result->event_risk_exit_signals += signal.event_risk_exit;
                if (signal.action == Action::Buy) entries.push_back(&signal);
            }
            std::sort(entries.begin(), entries.end(), [&dataset](const SignalRecord* left, const SignalRecord* right) {
                return std::tuple(
                    -left->profile_rank.value_or(left->strength_score),
                    left->instrument_id,
                    std::string_view(dataset.symbols[static_cast<std::size_t>(left->symbol_id)])
                ) < std::tuple(
                    -right->profile_rank.value_or(right->strength_score),
                    right->instrument_id,
                    std::string_view(dataset.symbols[static_cast<std::size_t>(right->symbol_id)])
                );
            });
            for (std::size_t index = 0; index < entries.size(); ++index) {
                entries[index]->strength_rank = static_cast<std::int32_t>(index + 1);
            }
            for (SignalRecord& signal : pending) {
                if (batch && input->signals) {
                    auto& s = batch->signals.at(signal.dataset_row - session.begin);
                    const bool buy = signal.action == Action::Buy;
                    s.expected = {double(signal.action), buy ? signal.strength_score : 0.,
                        double(signal.passes_threshold), double(signal.strength_rank),
                        buy && s.inputs ? double(s.inputs->selected) : 0.,
                        buy ? signal.profile_rank.value_or(signal.strength_score) : 0.};
                }
                signal.strength_json = build_strength_json(signal, strategy);
                if (is_pattern_strategy(strategy)
                    || strategy.kind == StrategyKind::SupportResistance) {
                    append_strength_json(signal.metadata_json, signal.strength_json);
                } else {
                    signal.metadata_json = build_signal_metadata_json(
                        dataset, signal, strategy, signal_config_json
                    );
                }
                if (!signal.event_risk_json.empty()) {
                    signal.metadata_json.pop_back();
                    if (signal.metadata_json != "{") signal.metadata_json += ",";
                    signal.metadata_json += "\"event_risk\":";
                    signal.metadata_json += signal.event_risk_json;
                    signal.metadata_json.push_back('}');
                }
                append_signal(*result, signal);
            }

            for (auto& [instrument, position] : positions) {
                const auto row = rows.find(instrument);
                if (row != rows.end()) {
                    position.symbol_id = static_cast<std::int32_t>(dataset.integers.at(row->second, kSymbolId));
                    const std::optional<double> close = finite(dataset.floats.at(row->second, kClose));
                    if (close) last_marks[instrument] = *close;
                    else if (!last_marks.contains(instrument)) {
                        const std::optional<double> open = finite(dataset.floats.at(row->second, kOpen));
                        if (open) last_marks[instrument] = *open;
                    }
                }
            }
            cash += cash_due_at_close;
            const double exposure = gross_exposure(positions, last_marks);
            const double equity = cash + exposure;
            peak_equity = std::max(peak_equity, equity);
            const double drawdown = peak_equity <= 0.0 ? 0.0 : (peak_equity - equity) / peak_equity;
            result->max_drawdown = std::max(result->max_drawdown, drawdown);
            if (batch) batch->close = {cash, exposure, equity, peak_equity, drawdown,
                static_cast<double>(positions.size()), result->max_drawdown, 0.};
            result->equity_session_index.push_back(session.session_index);
            result->equity_timestamp_us.push_back(session.timestamp_us);
            result->equity_cash.push_back(cash);
            result->equity_value.push_back(equity);
            result->equity_drawdown.push_back(drawdown);
            result->equity_gross_exposure.push_back(exposure);
            result->equity_holdings_count.push_back(static_cast<std::int32_t>(positions.size()));
            for (const auto& [instrument, position] : positions) {
                const double close = last_marks[instrument];
                result->position_session_index.push_back(session.session_index);
                result->position_instrument_id.push_back(instrument);
                result->position_symbol_id.push_back(position.symbol_id);
                result->position_quantity.push_back(position.quantity);
                result->position_average_entry_price.push_back(position.average_entry_price);
                result->position_close.push_back(close);
                result->position_market_value.push_back(position.quantity * close);
                result->position_entry_date_ordinal.push_back(position.entry_date_ordinal);
                result->position_entry_signal_features_json.push_back(
                    position.entry_signal_features_json
                );
            }
            result->equity_positions_json.push_back(
                result->store(positions_json(dataset, positions, last_marks))
            );
            result->equity_metrics_json.push_back(result->store(snapshot_metrics_json(*result)));

            if (has_control_callback) {
                py::gil_scoped_acquire acquire;
                const std::int64_t completed = state.formal_session_count
                    + static_cast<std::int64_t>(day) + 1;
                const std::int64_t total = state.expected_sessions > 0
                    ? state.expected_sessions : completed;
                if (py::cast<bool>(control_callback(completed, total))) {
                    throw BacktestCancelled("native backtest cancellation requested");
                }
            }
            if (block && (block->size() == block_sessions || day + 1 == sessions.size())) co_yield 0;
        }
    }
    state.formal_session_count += static_cast<std::int64_t>(sessions.size());
    result->trading_days = state.formal_session_count;
}

void consume_native_backtest(BacktestState& state, DatasetView& dataset) {
    advance_account(state, dataset, nullptr).done();
}

std::shared_ptr<KernelResult> finish_native_backtest(BacktestState& state) {
    if (state.finished) throw std::runtime_error("backtest session is already finished");
    if (!state.consumed || state.formal_session_count == 0) {
        throw std::invalid_argument("prepared dataset has no rows inside the backtest window");
    }
    for (const auto& [instrument, merger] : state.mergers) {
        if (state.positions.contains(instrument)) {
            throw std::invalid_argument("missing merger settlement session for " + merger.symbol);
        }
    }
    state.finished = true;
    auto& result = state.result;
    auto& strategy = state.strategy;
    auto& support_states = state.support_states;
    auto& support_events = state.support_events;
    auto& latest_symbol_ids = state.latest_symbol_ids;
    const py::object& finalizing_callback = state.finalizing_callback;
    if (strategy.kind == StrategyKind::SupportResistance) {
        const std::size_t total = support_states.size();
        const bool has_finalizing_callback = !finalizing_callback.is_none();
        py::gil_scoped_release release;
        auto checkpoint = [&](std::size_t completed) {
            if (!has_finalizing_callback) return;
            py::gil_scoped_acquire acquire;
            if (py::cast<bool>(finalizing_callback(completed, total))) {
                throw BacktestCancelled("native backtest cancellation requested during finalization");
            }
        };
        checkpoint(0);
        while (!support_states.empty()) {
            auto node = support_states.extract(support_states.begin());
            const auto instrument = node.key();
            const auto& state = node.mapped();
            const std::int32_t symbol_id = latest_symbol_ids.at(instrument);
            for (auto& event : support_events.at(instrument)) {
                result->support_event_instrument_id.push_back(instrument);
                result->support_event_symbol_id.push_back(symbol_id);
                result->support_event_materialization.push_back(
                    is_materialization_event(event.event_type) ? 1 : 0
                );
                result->support_event_date_ordinal.push_back(event.date_ordinal);
                result->support_event_type.push_back(std::move(event.event_type));
                result->support_event_zone_key.push_back(std::move(event.zone_key));
                result->support_event_setup.push_back(std::move(event.setup));
                result->support_event_score.push_back(event.score);
                result->support_event_posterior_sample_count.push_back(
                    event.posterior_sample_count
                );
                result->support_event_lower_price.push_back(event.lower_price);
                result->support_event_upper_price.push_back(event.upper_price);
                result->support_event_json.push_back(result->store(event.payload_json));
            }
            for (const auto& event : state.events) {
                SupportAuditRecord record = support_audit_record(event);
                result->support_event_instrument_id.push_back(instrument);
                result->support_event_symbol_id.push_back(symbol_id);
                result->support_event_materialization.push_back(
                    is_materialization_event(record.event_type) ? 1 : 0
                );
                result->support_event_date_ordinal.push_back(record.date_ordinal);
                result->support_event_type.push_back(std::move(record.event_type));
                result->support_event_zone_key.push_back(std::move(record.zone_key));
                result->support_event_setup.push_back(std::move(record.setup));
                result->support_event_score.push_back(record.score);
                result->support_event_posterior_sample_count.push_back(
                    record.posterior_sample_count
                );
                result->support_event_lower_price.push_back(record.lower_price);
                result->support_event_upper_price.push_back(record.upper_price);
                result->support_event_json.push_back(result->store(record.payload_json));
            }
            support_events.erase(instrument);
            for (const support_resistance::JsonObject& version : state.zone_versions) {
                result->support_zone_instrument_id.push_back(instrument);
                result->support_zone_symbol_id.push_back(symbol_id);
                result->support_zone_version_json.push_back(result->store(support_resistance::json(version)));
            }
            for (const support_resistance::JsonObject& version : state.regime_versions) {
                result->support_regime_instrument_id.push_back(instrument);
                result->support_regime_symbol_id.push_back(symbol_id);
                result->support_regime_version_json.push_back(result->store(support_resistance::json(version)));
            }
            checkpoint(total - support_states.size());
        }
    }
    result->final_equity = result->equity_value.empty()
        ? state.initial_cash : result->equity_value.back();
    result->total_return = state.initial_cash == 0.0
        ? 0.0 : result->final_equity / state.initial_cash - 1.0;
    return result;
}

std::shared_ptr<BacktestState> create_backtest_state(
    const py::dict& strategy,
    const py::dict& options,
    const py::object& control_callback,
    const py::object& finalizing_callback,
    std::int64_t expected_sessions_override = 0
) {
    StrategyConfig config = parse_strategy(strategy);
    std::optional<UniversePolicy> universe_policy = parse_universe_policy(strategy);
    const double initial_cash = number_or(options, "initial_cash", 100'000.0);
    CostConfig costs{
        number_or(options, "commission_bps", 1.0),
        number_or(options, "commission_min", 1.0),
        number_or(options, "slippage_bps", 5.0),
    };
    if (!std::isfinite(initial_cash) || initial_cash <= 0.0) {
        throw std::invalid_argument("initial_cash must be positive and finite");
    }
    if (!std::isfinite(costs.commission_bps) || !std::isfinite(costs.commission_min)
        || !std::isfinite(costs.slippage_bps) || costs.commission_bps < 0.0
        || costs.commission_min < 0.0 || costs.slippage_bps < 0.0) {
        throw std::invalid_argument("native backtest costs must be non-negative");
    }
    const std::int64_t start = option_ordinal(
        options, "start_ordinal", "start_date", std::numeric_limits<std::int64_t>::min()
    );
    const std::int64_t end = option_ordinal(
        options, "end_ordinal", "end_date", std::numeric_limits<std::int64_t>::max()
    );
    if (end < start) throw std::invalid_argument("end_date must be on or after start_date");
    const int thread_count = integer_or(options, "thread_count", 1);
    if (thread_count < 1 || thread_count > kMaximumThreadCount) {
        throw std::invalid_argument("thread_count must be between 1 and 16");
    }
    const std::int64_t expected_sessions = expected_sessions_override > 0
        ? expected_sessions_override
        : static_cast<std::int64_t>(integer_or(options, "expected_sessions", 0));
    auto state = std::make_shared<BacktestState>(
        std::move(config), std::move(universe_policy), initial_cash, costs,
        start, end, thread_count, expected_sessions,
        control_callback, finalizing_callback
    );
    if (options.contains("event_risk")) {
        const py::dict context = options["event_risk"].cast<py::dict>();
        const py::dict policy = context["policy"].cast<py::dict>();
        if (policy["version"].cast<std::string>() != "event-risk-v1") {
            throw std::invalid_argument("unsupported event risk policy");
        }
        const auto dumps = py::module_::import("json").attr("dumps");
        state->result->event_risk_enabled = true;
        for (const auto item : context["sessions"].cast<py::list>()) {
            const py::dict calendar = item.cast<py::dict>();
            const auto value = py::module_::import("datetime").attr("date").attr("fromisoformat")(calendar["date"]);
            state->event_risk_sessions.insert(value.attr("toordinal")().cast<std::int64_t>());
        }
        for (const auto item : context["gates"].cast<py::list>()) {
            const py::dict row = item.cast<py::dict>();
            EventRiskGate gate{row["block_entry"].cast<bool>(), row["exit_position"].cast<bool>(), {},
                dumps(row["events"]).cast<std::string>()};
            for (const auto range : row["ranges"].cast<py::list>()) {
                const auto values = range.cast<std::vector<std::int64_t>>();
                if (values.size() != 2 || values[0] >= values[1]) {
                    throw std::invalid_argument("invalid event risk interval");
                }
                gate.ranges.emplace_back(values[0], values[1]);
            }
            const auto key = std::pair(row["date_ordinal"].cast<std::int64_t>(), row["instrument_id"].cast<std::int64_t>());
            if (!state->event_risk.emplace(key, std::move(gate)).second) {
                throw std::invalid_argument("duplicate event risk gate");
            }
        }
    }
    return state;
}

void consume_backtest_binding(
    BacktestState& state,
    const py::object& dataset
) {
    DatasetView view = parse_dataset(dataset);
    if (state.universe_policy && (view.asset_types.empty() || view.exchanges.empty())) {
        throw std::invalid_argument(
            "dynamic universe requires prepared dataset asset/exchange mappings"
        );
    }
    consume_native_backtest(state, view);
}

std::shared_ptr<KernelResult> run_backtest_binding(
    const py::object& dataset,
    const py::dict& strategy,
    const py::dict& options,
    const py::object& control_callback,
    const py::object& finalizing_callback
) {
    DatasetView view = parse_dataset(dataset);
    const std::vector<SessionRange> all_sessions = session_ranges(
        view,
        std::numeric_limits<std::int64_t>::min(),
        option_ordinal(
            options, "end_ordinal", "end_date", std::numeric_limits<std::int64_t>::max()
        )
    );
    const std::int64_t start = option_ordinal(
        options, "start_ordinal", "start_date", std::numeric_limits<std::int64_t>::min()
    );
    const std::int64_t expected_sessions = static_cast<std::int64_t>(std::count_if(
        all_sessions.begin(), all_sessions.end(),
        [start](const SessionRange& session) { return session.date_ordinal >= start; }
    ));
    auto state = create_backtest_state(
        strategy, options, control_callback, finalizing_callback, expected_sessions
    );
    if (state->universe_policy && (view.asset_types.empty() || view.exchanges.empty())) {
        throw std::invalid_argument(
            "dynamic universe requires prepared dataset asset/exchange mappings"
        );
    }
    consume_native_backtest(*state, view);
    return finish_native_backtest(*state);
}

template <typename T>
py::array_t<T> vector_view(const py::object& owner, std::vector<T>& values) {
    py::array_t<T> result(
        {static_cast<py::ssize_t>(values.size())},
        {static_cast<py::ssize_t>(sizeof(T))},
        values.data(),
        owner
    );
    result.attr("setflags")(py::arg("write") = false);
    return result;
}

#include "portfolio_signals.hpp"

struct JsonColumn {
    std::shared_ptr<KernelResult> owner;
    const std::vector<std::string_view>* values;
};

}  // namespace

void bind_backtest(py::module_& module) {
    module.def("consume_exact_batch", [](const std::vector<std::shared_ptr<BacktestState>>& accounts,
                                         const py::object& dataset, const py::object& execute, int workers, int block_sessions,
                                         const py::object& signals) {
        if (accounts.empty()) throw std::invalid_argument("Empty batch");
        auto view = parse_dataset(dataset);
        if (workers < 1 || workers > 16) throw std::invalid_argument("Invalid account workers");
        if (block_sessions < 1 || block_sessions > 64) throw std::invalid_argument("Invalid settlement block");
        const bool device = !execute.is_none();
        if (device && !PyCallable_Check(execute.ptr())) throw std::invalid_argument("Invalid device callback");
        BatchInput input;
        input.signals = !signals.is_none();
        if (input.signals && (!device || !PyCallable_Check(signals.ptr())))
            throw std::invalid_argument("Invalid signal callback");
        std::vector<AccountBlock> slots(device ? accounts.size() : 0);
        std::vector<AccountRun> runs;
        std::set<BacktestState*> unique;
        for (const auto& state : accounts) {
            if (!state || !unique.insert(state.get()).second) throw std::invalid_argument("Invalid batch account");
            if (state->universe_policy && (view.asset_types.empty() || view.exchanges.empty()))
                throw std::invalid_argument("Missing dynamic universe dictionaries");
            if (state->start_ordinal != accounts.front()->start_ordinal || state->end_ordinal != accounts.front()->end_ordinal
                || state->last_date_ordinal != accounts.front()->last_date_ordinal
                || state->all_session_count != accounts.front()->all_session_count
                || state->history_by_instrument != accounts.front()->history_by_instrument)
                throw std::invalid_argument("Batch windows differ");
        }
        for (std::size_t i = 0; i < accounts.size(); ++i) {
            runs.push_back(advance_account(*accounts[i], view, device ? &slots[i] : nullptr, &input, block_sessions));
            runs.back().done();
        }
        if (runs.front().done()) return;
        bool reset = accounts.front()->formal_session_count == 0;
        const auto concurrency = accounts.front()->requested_thread_count > 1 ? 1 : workers;
        const auto lanes = std::min<std::size_t>(concurrency, accounts.size());
        // Only advance speculative accounts. Observable control callbacks must
        // still run in lockstep with the device, including on cancellation.
        const bool pipeline = input.signals && std::all_of(accounts.begin(), accounts.end(),
            [](const auto& state) { return state->control_callback.is_none(); });
        DayParallelExecutor executor(lanes + pipeline);
        std::vector<AccountBlock> previous(pipeline ? accounts.size() : 0);
        auto verify = [&](auto& blocks) {
            if (input.signals) check_signals(blocks, signals);
            settle_block(blocks, py::reinterpret_borrow<py::function>(execute), reset);
            reset = false;
        };
        for (;;) {
            {
                py::gil_scoped_release release;
                // One task per lane. Lane zero stays on the calling thread
                // (CUDA context owner). The join also drains the final block.
                executor.for_each(0, executor.thread_count(), [&](std::size_t lane) {
                    if (pipeline && lane == 0) {
                        if (!previous.front().empty()) {
                            py::gil_scoped_acquire acquire;
                            verify(previous);
                        }
                        return;
                    }
                    const auto first = lane - pipeline;
                    for (auto i = first * runs.size() / lanes; i < (first + 1) * runs.size() / lanes; ++i)
                        runs[i].handle.resume();
                }, 1);
            }
            const bool done = runs.front().done();
            for (const auto& run : runs)
                if (run.done() != done) throw std::logic_error("Account calendars differ");
            if (done) break;
            if (!device) throw std::logic_error("Unexpected CPU suspension");
            if (pipeline) {
                // Coroutines hold pointers to slots[i], so swap the owned
                // records, never the outer vectors or the coroutine targets.
                for (std::size_t i = 0; i < slots.size(); ++i) previous[i].swap(slots[i]);
            } else {
                verify(slots);
            }
        }
    }, py::arg("accounts"), py::arg("dataset"), py::arg("execute"), py::arg("workers") = 1, py::arg("block_sessions") = 16, py::arg("signals") = py::none());
    module.def("opening_budget_scale", &execution_profile::opening_scale);
    py::class_<PortfolioSignals>(module, "PortfolioSignals")
        .def(py::init<>())
        .def("add_period", &PortfolioSignals::add_period)
        .def("reset", &PortfolioSignals::reset)
        .def("open", &PortfolioSignals::open)
        .def("fill", &PortfolioSignals::fill)
        .def("opening_scale", &PortfolioSignals::opening_scale)
        .def("support_limit", &PortfolioSignals::support_limit)
        .def("close", &PortfolioSignals::close);
    module.attr("EVENT_RISK_POLICY_VERSION") = "event-risk-v1";
    py::register_exception<BacktestCancelled>(module, "BacktestCancelledError");
    py::class_<JsonColumn>(module, "JsonColumn")
        .def("__len__", [](const JsonColumn& column) { return column.values->size(); })
        .def("__getitem__", [](const JsonColumn& column, py::ssize_t index) {
            const auto size = static_cast<py::ssize_t>(column.values->size());
            if (index < 0) index += size;
            if (index < 0 || index >= size) throw py::index_error();
            return column.values->at(static_cast<std::size_t>(index));
        })
        .def("__iter__", [](const JsonColumn& column) {
            return py::make_iterator(column.values->begin(), column.values->end());
        }, py::keep_alive<0, 1>())
        .def("tolist", [](const JsonColumn& column) { return py::cast(*column.values); });
    py::class_<KernelResult, std::shared_ptr<KernelResult>>(module, "KernelResult")
        .def("same_ledger", &same_ledger, py::call_guard<py::gil_scoped_release>())
        .def_property_readonly("summary", [](py::object owner) {
            const KernelResult& value = owner.cast<const KernelResult&>();
            py::dict result;
            result["initial_cash"] = value.initial_cash;
            result["final_equity"] = value.final_equity;
            result["total_return"] = value.total_return;
            result["max_drawdown"] = value.max_drawdown;
            result["signal_count"] = value.signal_session_index.size();
            result["trade_count"] = value.trade_session_index.size();
            result["total_fees"] = value.total_fees;
            result["total_slippage"] = value.total_slippage;
            result["trading_days"] = value.trading_days;
            result["delisting_zero_write_off"] = value.delisting_zero_write_off;
            if (value.event_risk_enabled) {
                result["event_risk_blocked_entries"] = value.event_risk_blocked_entries;
                result["event_risk_exit_signals"] = value.event_risk_exit_signals;
            }
            return result;
        })
        .def_property_readonly("performance", [](const KernelResult& value) {
            py::dict result;
            result["thread_count"] = value.intra_run_threads;
            result["ledger_text_bytes"] = value.text_bytes;
            result["parallel_sessions"] = value.parallel_sessions;
            result["serial_sessions"] = value.serial_sessions;
            result["warmup_ms"] = value.warmup_ms;
            result["signal_generation_ms"] = value.signal_generation_ms;
            return result;
        })
        .def_property_readonly("symbols", [](const KernelResult& value) { return value.symbols; })
        .def_property_readonly("signals", [](py::object owner) {
            KernelResult& value = owner.cast<KernelResult&>();
            py::dict result;
            result["session_index"] = vector_view(owner, value.signal_session_index);
            result["instrument_id"] = vector_view(owner, value.signal_instrument_id);
            result["timestamp_us"] = vector_view(owner, value.signal_timestamp_us);
            result["symbol_id"] = vector_view(owner, value.signal_symbol_id);
            result["action"] = vector_view(owner, value.signal_action);
            result["score"] = vector_view(owner, value.signal_score);
            result["strength_score"] = vector_view(owner, value.signal_strength_score);
            result["strength_rank"] = vector_view(owner, value.signal_strength_rank);
            result["passes_threshold"] = vector_view(owner, value.signal_passes_threshold);
            result["reason"] = value.signal_reason;
            result["metadata_json"] = value.signal_metadata_json;
            return result;
        })
        .def_property_readonly("trades", [](py::object owner) {
            KernelResult& value = owner.cast<KernelResult&>();
            py::dict result;
            result["session_index"] = vector_view(owner, value.trade_session_index);
            result["signal_session_index"] = vector_view(owner, value.trade_signal_session_index);
            result["instrument_id"] = vector_view(owner, value.trade_instrument_id);
            result["symbol_id"] = vector_view(owner, value.trade_symbol_id);
            result["side"] = vector_view(owner, value.trade_side);
            result["quantity"] = vector_view(owner, value.trade_quantity);
            result["price"] = vector_view(owner, value.trade_price);
            result["fee"] = vector_view(owner, value.trade_fee);
            result["reference_price"] = vector_view(owner, value.trade_reference_price);
            result["slippage_cost"] = vector_view(owner, value.trade_slippage_cost);
            result["execution_timestamp_us"] = vector_view(
                owner, value.trade_execution_timestamp_us
            );
            result["signal_timestamp_us"] = vector_view(owner, value.trade_signal_timestamp_us);
            result["execution_date_ordinal"] = vector_view(
                owner, value.trade_execution_date_ordinal
            );
            result["reason"] = value.trade_reason;
            result["entry_signal_features_json"] = value.trade_entry_signal_features_json;
            result["setup_id"] = value.trade_setup_id;
            result["stage_index"] = vector_view(owner, value.trade_stage_index);
            result["stage_key"] = value.trade_stage_key;
            result["position_quantity_before"] = vector_view(
                owner, value.trade_position_quantity_before
            );
            result["position_quantity_after"] = vector_view(
                owner, value.trade_position_quantity_after
            );
            result["position_average_entry_price_after"] = vector_view(
                owner, value.trade_position_average_entry_price_after
            );
            result["stage_target_pct"] = vector_view(owner, value.trade_stage_target_pct);
            result["slippage_bps"] = vector_view(owner, value.trade_slippage_bps);
            result["gross_notional"] = vector_view(owner, value.trade_gross_notional);
            result["net_cash_flow"] = vector_view(owner, value.trade_net_cash_flow);
            return result;
        })
        .def_property_readonly("equity", [](py::object owner) {
            KernelResult& value = owner.cast<KernelResult&>();
            py::dict result;
            result["session_index"] = vector_view(owner, value.equity_session_index);
            result["timestamp_us"] = vector_view(owner, value.equity_timestamp_us);
            result["cash"] = vector_view(owner, value.equity_cash);
            result["equity"] = vector_view(owner, value.equity_value);
            result["drawdown"] = vector_view(owner, value.equity_drawdown);
            result["gross_exposure"] = vector_view(owner, value.equity_gross_exposure);
            result["holdings_count"] = vector_view(owner, value.equity_holdings_count);
            result["positions_json"] = value.equity_positions_json;
            result["metrics_json"] = value.equity_metrics_json;
            return result;
        })
        .def_property_readonly("positions", [](py::object owner) {
            KernelResult& value = owner.cast<KernelResult&>();
            py::dict result;
            result["session_index"] = vector_view(owner, value.position_session_index);
            result["instrument_id"] = vector_view(owner, value.position_instrument_id);
            result["symbol_id"] = vector_view(owner, value.position_symbol_id);
            result["quantity"] = vector_view(owner, value.position_quantity);
            result["average_entry_price"] = vector_view(owner, value.position_average_entry_price);
            result["close"] = vector_view(owner, value.position_close);
            result["market_value"] = vector_view(owner, value.position_market_value);
            result["entry_date_ordinal"] = vector_view(owner, value.position_entry_date_ordinal);
            result["entry_signal_features_json"] = value.position_entry_signal_features_json;
            return result;
        })
        .def_property_readonly("universe_membership", [](py::object owner) -> py::object {
            KernelResult& value = owner.cast<KernelResult&>();
            if (!value.has_universe_membership) return py::none();
            py::dict result;
            result["session_index"] = vector_view(owner, value.universe_session_index);
            result["date_ordinal"] = vector_view(owner, value.universe_date_ordinal);
            result["eligible_count"] = vector_view(owner, value.universe_eligible_count);
            result["excluded_asset_type"] = vector_view(owner, value.universe_excluded_asset_type);
            result["excluded_exchange"] = vector_view(owner, value.universe_excluded_exchange);
            result["excluded_before_listing"] = vector_view(
                owner, value.universe_excluded_before_listing
            );
            result["excluded_after_delisting"] = vector_view(
                owner, value.universe_excluded_after_delisting
            );
            result["excluded_price"] = vector_view(owner, value.universe_excluded_price);
            result["excluded_liquidity"] = vector_view(owner, value.universe_excluded_liquidity);
            result["excluded_history"] = vector_view(owner, value.universe_excluded_history);
            return result;
        })
        .def_property_readonly("support_resistance", [](py::object owner) -> py::object {
            KernelResult& value = owner.cast<KernelResult&>();
            if (value.support_event_json.empty()
                && value.support_zone_version_json.empty()
                && value.support_regime_version_json.empty()) {
                return py::none();
            }
            py::dict events;
            events["instrument_id"] = vector_view(owner, value.support_event_instrument_id);
            events["symbol_id"] = vector_view(owner, value.support_event_symbol_id);
            events["materialization_event"] = vector_view(
                owner, value.support_event_materialization
            );
            events["event_date_ordinal"] = vector_view(
                owner, value.support_event_date_ordinal
            );
            events["event_type"] = value.support_event_type;
            events["zone_key"] = value.support_event_zone_key;
            events["setup"] = value.support_event_setup;
            events["score"] = vector_view(owner, value.support_event_score);
            events["posterior_sample_count"] = vector_view(
                owner, value.support_event_posterior_sample_count
            );
            events["lower_price"] = vector_view(owner, value.support_event_lower_price);
            events["upper_price"] = vector_view(owner, value.support_event_upper_price);
            events["payload_json"] = py::cast(JsonColumn{owner.cast<std::shared_ptr<KernelResult>>(), &value.support_event_json});
            py::dict zones;
            zones["instrument_id"] = vector_view(owner, value.support_zone_instrument_id);
            zones["symbol_id"] = vector_view(owner, value.support_zone_symbol_id);
            zones["payload_json"] = py::cast(JsonColumn{owner.cast<std::shared_ptr<KernelResult>>(), &value.support_zone_version_json});
            py::dict regimes;
            regimes["instrument_id"] = vector_view(owner, value.support_regime_instrument_id);
            regimes["symbol_id"] = vector_view(owner, value.support_regime_symbol_id);
            regimes["payload_json"] = py::cast(JsonColumn{owner.cast<std::shared_ptr<KernelResult>>(), &value.support_regime_version_json});
            py::dict result;
            result["events"] = std::move(events);
            result["zone_versions"] = std::move(zones);
            result["regime_versions"] = std::move(regimes);
            return std::move(result);
        });
    py::class_<BacktestState, std::shared_ptr<BacktestState>>(module, "BacktestSession")
        .def("consume", &consume_backtest_binding, py::arg("dataset"))
        .def("finish", &finish_native_backtest);
    module.def(
        "create_backtest_session",
        &create_backtest_state,
        py::arg("strategy"),
        py::arg("options") = py::dict(),
        py::arg("control_callback") = py::none(),
        py::arg("finalizing_callback") = py::none(),
        py::arg("expected_sessions_override") = 0
    );
    module.def(
        "run_backtest",
        &run_backtest_binding,
        py::arg("dataset"),
        py::arg("strategy"),
        py::arg("options") = py::dict(),
        py::arg("control_callback") = py::none(),
        py::arg("finalizing_callback") = py::none()
    );
}

}  // namespace quant_kernel
