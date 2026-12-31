// Account-major, then date, then original prepared row. The device receives
// only T-close evidence. The expected result never leaves the host.
void check_signals(const std::vector<AccountBlock>& book, const py::object& generate) {
    using Size = py::ssize_t;
    const Size days = static_cast<Size>(book.front().size());
    Size rows = 0, levels = 0, factors = 0;
    for (const auto& block : book) {
        if (static_cast<Size>(block.size()) != days) throw std::logic_error("Account calendars differ");
        for (const auto& slot : block) {
            rows += slot.signals.size();
            for (const auto& s : slot.signals) if (s.inputs) {
                ++levels;
                factors += s.inputs->setups.size();
            }
        }
    }
    if (!rows) return;
    if (std::max({rows, levels, factors}) > INT32_MAX)
        throw std::invalid_argument("Device signal batch too large");
    const auto n = static_cast<Size>(book.size()) * days;
    py::array_t<double> specs({n, Size{22}}), state({rows, Size{4}}),
        geometry({levels, Size{9}}), setups({factors, Size{25}});
    Size day = 0, cursor = 0, level = 0, setup = 0;
    for (const auto& block : book) for (const auto& slot : block) {
        const auto& c = *slot.strategy;
        const auto* risk = c.pattern ? &c.pattern->risk : nullptr;
        const double spec[] = {
            double(cursor), double(slot.signals.size()), double(slot.begin), double(c.kind), c.minimum_strength,
            double(c.fast_column), double(c.slow_column), double(c.previous_fast_column), double(c.previous_slow_column),
            c.volume_multiplier, risk ? risk->max_loss_pct : c.stop_loss_pct,
            risk ? risk->stop_loss_atr : c.stop_loss_atr, risk ? risk->take_profit_atr : c.take_profit_atr,
            double(c.zscore_column), c.zscore_entry, c.zscore_exit, c.take_profit_pct,
            double(c.kind == StrategyKind::SupportResistance ? c.support_resistance.max_holding_days : c.max_holding_days),
            c.minimum_return_20d, c.breakout_buffer_pct, c.exit_return_20d,
            double(c.profile.active(slot.date) && c.profile.rule->rank)
        };
        static_assert(sizeof(spec) == 22 * sizeof(double));
        std::memcpy(specs.mutable_data(day++, 0), spec, sizeof(spec));
        for (const auto& s : slot.signals) {
            auto* p = state.mutable_data(cursor++, 0);
            p[0] = s.average;
            p[1] = s.age;
            p[2] = s.flags;
            p[3] = s.inputs ? double(level) : -1.;
            if (!s.inputs) continue;
            const auto& g = *s.inputs;
            const double levels_row[] = {g.invalidation, g.atr, g.anchor, g.target, g.right_bottom,
                g.failure, g.downtrend, double(setup), double(g.setups.size())};
            std::memcpy(geometry.mutable_data(level++, 0), levels_row, sizeof(levels_row));
            for (const auto& values : g.setups)
                std::memcpy(setups.mutable_data(setup++, 0), values.data(), sizeof(values));
        }
    }
    const auto output = generate(specs, state, geometry, setups);
    using Array = py::array_t<double, py::array::c_style>;
    if (!Array::check_(output)) throw std::runtime_error("Invalid batch signal buffer");
    const auto data = py::reinterpret_borrow<Array>(output);
    if (data.ndim() != 2 || data.shape(0) != rows || data.shape(1) != 6)
        throw std::runtime_error("Invalid batch signal dimensions");
    const char* fields[] = {"action", "strength", "passed", "rank", "setup", "rank_score"};
    cursor = day = 0;
    for (const auto& block : book) for (const auto& slot : block) {
        Size row = slot.begin;
        for (const auto& s : slot.signals) {
            const auto* actual = data.data(cursor++, 0);
            for (int j = 0; j < 6; ++j)
                if (!std::isfinite(actual[j]) || actual[j] != s.expected[j])
                    throw std::runtime_error("Device signal mismatch at account " + std::to_string(day / days)
                        + ", session " + std::to_string(slot.session) + ", row " + std::to_string(row)
                        + ", field " + fields[j] + ", CPU " + std::to_string(s.expected[j])
                        + ", GPU " + std::to_string(actual[j]));
            ++row;
        }
        ++day;
    }
}
