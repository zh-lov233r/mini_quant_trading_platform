// One input block shared by the accounts. Only the preparation phase writes it.
struct BatchInput {
    bool signals = false;
    const BacktestState* first = nullptr;
    std::vector<SessionRange> sessions;
    std::vector<std::unordered_map<std::int64_t, py::ssize_t>> rows;
    std::map<std::int64_t, std::int32_t> latest;
    std::map<std::int64_t, std::int64_t> delisted;
};

// Each account owns its staging area, including during concurrent resumes.
struct SignalRow {
    double average = 0., age = -1.;
    int flags = 0;
    std::unique_ptr<SignalInputs> inputs;
    std::array<double, 6> expected{};
};

struct OpenBatch {
    const StrategyConfig* strategy = nullptr;
    py::ssize_t begin = 0;
    std::int64_t date = 0;
    std::vector<SignalRow> signals;
    using Row = std::array<double, 12>;
    using Fill = std::array<double, 8>;
    using Event = std::array<double, 5>;
    std::int64_t session;
    Row account{};
    std::vector<Row> orders;
    std::vector<Event> events;
    std::vector<Fill> fills;
    Fill close{};
};

double device_id(std::int64_t id) {
    if (id < 0 || id > (1LL << 53)) throw std::invalid_argument("Invalid device instrument id");
    return static_cast<double>(id);
}

// The host advances the strategy on provisional native fills. No result
// leaves the batch until the independent CUDA recurrence agrees on every
// order (including rejections), cash movement and daily valuation.
using AccountBlock = std::vector<OpenBatch>;
#include "batch_signals.hpp"

void settle_block(std::vector<AccountBlock>& book, const py::function& execute, bool reset) {
    using Size = py::ssize_t;
    const Size days = static_cast<Size>(book.front().size());
    const Size n = static_cast<Size>(book.size()) * days;
    Size count = 0, changes = 0;
    for (const auto& block : book) {
        if (static_cast<Size>(block.size()) != days) throw std::logic_error("Account calendars differ");
        for (const auto& slot : block) {
            count += slot.orders.size();
            changes += slot.events.size();
        }
    }
    py::array_t<double> accounts({n, Size{12}}), orders({count, Size{12}}), events({changes, Size{5}});
    Size cursor = 0, offset = 0, i = 0;
    for (const auto& block : book) for (const auto& slot : block) {
        auto row = slot.account;
        for (int k = 0; k < 3; ++k) row[k] += cursor;
        row[4] = static_cast<double>(offset);
        row[5] = static_cast<double>(offset + slot.events.size());
        std::memcpy(accounts.mutable_data(i++, 0), row.data(), sizeof(row));
        if (!slot.orders.empty())
            std::memcpy(orders.mutable_data(cursor, 0), slot.orders.data(), slot.orders.size() * sizeof(OpenBatch::Row));
        if (!slot.events.empty())
            std::memcpy(events.mutable_data(offset, 0), slot.events.data(), slot.events.size() * sizeof(OpenBatch::Event));
        cursor += slot.orders.size();
        offset += slot.events.size();
    }
    const auto output = execute(accounts, orders, events, reset, days);
    using Array = py::array_t<double, py::array::c_style>;
    if (!Array::check_(output)) throw std::runtime_error("Invalid batch fill buffer");
    const auto data = py::reinterpret_borrow<Array>(output);
    if (data.ndim() != 2 || data.shape(0) != n + count || data.shape(1) != 8)
        throw std::runtime_error("Invalid batch fill dimensions");
    cursor = n;
    i = 0;
    for (auto& block : book) {
        for (const auto& slot : block) {
            auto check = [&](const OpenBatch::Fill& expected, Size row) {
                const auto* values = data.data(row, 0);
                for (int k = 0; k < 8; ++k) {
                    if (!std::isfinite(values[k])) throw std::runtime_error("Non-finite device fill");
                    if (values[k] != expected[k])
                        throw std::runtime_error(std::string(row < n ? "Device daily" : "Device fill")
                            + " mismatch at account " + std::to_string(i / days)
                            + ", session " + std::to_string(slot.session)
                            + ", row " + std::to_string(row) + ", field " + std::to_string(k));
                }
            };
            check(slot.close, i);
            for (const auto& fill : slot.fills) check(fill, cursor++);
            ++i;
        }
        block.clear();
    }
}


struct AccountRun {
    struct promise_type {
        std::exception_ptr error;
        AccountRun get_return_object() {
            return AccountRun{std::coroutine_handle<promise_type>::from_promise(*this)};
        }
        std::suspend_never initial_suspend() noexcept { return {}; }
        std::suspend_always final_suspend() noexcept { return {}; }
        std::suspend_always yield_value(int) noexcept { return {}; }
        void return_void() {}
        void unhandled_exception() { error = std::current_exception(); }
    };
    std::coroutine_handle<promise_type> handle;
    explicit AccountRun(std::coroutine_handle<promise_type> h) : handle(h) {}
    AccountRun(AccountRun&& other) noexcept : handle(std::exchange(other.handle, {})) {}
    AccountRun(const AccountRun&) = delete;
    ~AccountRun() { if (handle) handle.destroy(); }
    bool done() const {
        if (handle.promise().error) std::rethrow_exception(handle.promise().error);
        return handle.done();
    }
};

// Closing prices are used only in the valuation phase, after all fills.
void pack_open(OpenBatch& batch, const BacktestState& state, const DatasetView& dataset,
               const SessionRange& session, const std::unordered_map<std::int64_t, py::ssize_t>& rows) {
    for (const auto& [id, position] : state.positions) {
        const auto row = rows.find(id);
        if (row != rows.end()) batch.events.push_back({device_id(id), 0.,
            dataset.floats.at(row->second, kOpen), dataset.floats.at(row->second, kClose)});
    }
    const auto& strategy = state.strategy;
    std::vector<const SignalRecord*> buys(state.pending.size());
    for (const auto& s : state.pending) {
        if (s.action == Action::Buy) {
            if (s.passes_threshold) buys.at(s.strength_rank - 1) = &s;
            continue;
        }
        const auto id = s.instrument_id;
        if (!state.positions.contains(id) || !rows.contains(id)) continue;
        const double mark = dataset.floats.at(rows.at(id), kOpen);
        if (!std::isfinite(mark)) continue;
        batch.orders.push_back({mark, device_id(id)});
    }
    const auto split = batch.orders.size();
    for (const auto* s : buys) {
        if (!s) continue;
        const auto id = s->instrument_id;
        const auto gate = state.event_risk.find({s->date_ordinal, id});
        if (gate != state.event_risk.end() && std::any_of(gate->second.ranges.begin(), gate->second.ranges.end(),
                [&](const auto& r) { return r.first <= session.date_ordinal && session.date_ordinal < r.second; })) continue;
        auto found = state.positions.find(id);
        const Position* p = found == state.positions.end() ? nullptr : &found->second;
        if (p && (!s->pattern_setup || !p->pattern_setup || s->pattern_setup->setup_id != p->pattern_setup->setup_id
            || s->pattern_setup->stage_index < p->pattern_setup->stage_index)) continue;
        if (!rows.contains(id)) continue;
        const double mark = dataset.floats.at(rows.at(id), kOpen);
        if (!std::isfinite(mark) || mark <= 0.) continue;
        OpenBatch::Row order{mark, device_id(id), dataset.floats.at(rows.at(id), kClose),
            s->pattern_setup ? s->pattern_setup->stage_target_pct : 1., s->budget_scale,
            execution_profile::opening_scale(s->profile_close, s->profile_atr, mark)};
        if (strategy.kind == StrategyKind::SupportResistance) {
            order[6] = s->entry_channel_lower + s->entry_channel_lower_slope;
            order[7] = s->entry_channel_upper + s->entry_channel_upper_slope;
            const auto levels = support_resistance::execution_levels(s->support_metadata);
            order[8] = levels.stop;
            order[9] = levels.target;
            order[10] = s->has_entry_channel && levels.valid ? 1. : -1.;
            order[11] = strategy.support_resistance.min_reward_risk;
        }
        batch.orders.push_back(order);
    }
    batch.account = {0., static_cast<double>(split), static_cast<double>(batch.orders.size()),
        state.initial_cash, 0., 0., static_cast<double>(strategy.max_positions), strategy.position_size_pct,
        state.costs.commission_bps, state.costs.commission_min, state.costs.slippage_bps,
        strategy.support_resistance.risk_per_trade_pct};
}
