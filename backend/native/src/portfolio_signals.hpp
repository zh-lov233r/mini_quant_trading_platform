// Included alongside the native evaluators. Flat observations are shareable across
// trials. Held signals always use the member's actual fills and original rule.
class PortfolioSignals {
    using Id = std::int64_t;
    struct Candidate {
        SignalRecord signal;
        PatternState history;
    };
    struct Day {
        std::size_t chunk, rule;
        SessionRange session;
        std::vector<Candidate> candidates;
        std::map<Id, double> splits;
    };
    struct Rule {
        StrategyConfig config;
        std::string json;
    };
    struct Holding {
        Position position{};
        PatternState history;
        std::size_t rule;
    };
    struct Proposed {
        SignalRecord signal;
        std::size_t rule;
        const PatternState* history;
    };
    std::vector<DatasetView> chunks;
    std::vector<Rule> rules;
    std::vector<Day> days;
    std::map<Id, Holding> held;
    std::map<Id, Proposed> pending;
    std::map<Id, support_resistance::SymbolState> support;
    std::map<std::size_t, std::vector<Day>> warm;
    std::size_t next = 0;

    void rebase_support(const Day& day) {
        for (const auto& [id, ratio] : day.splits) {
            if (auto it = support.find(id); it != support.end())
                support_resistance::rescale_history(it->second, ratio, day.session.date_ordinal);
        }
    }

    void advance_support(std::size_t chunk, SessionRange session, bool emit, std::size_t rule) {
        const auto& ds = chunks.at(chunk);
        std::vector<SupportAuditRecord> events;
        for (auto row = session.begin; row < session.end; ++row) {
            if (ds.before_listing(row)) continue;
            const Id id = ds.integers.at(row, kInstrumentId);
            const auto pos = held.find(id);
            const auto vintage = pos == held.end() ? rule : pos->second.rule;
            auto decision = evaluate_support_resistance_signal(ds, row, rules[vintage].config,
                pos == held.end() ? nullptr : &pos->second.position, next, next, support[id], emit, events);
            if (decision) pending.emplace(id, Proposed{std::move(*decision), vintage, nullptr});
            events.clear();
        }
    }
public:
    void add_period(const py::dict& runtime, const py::list& data, Id first, Id last) {
        const auto config = parse_strategy(runtime);
        if (first > last || (!days.empty() && (first <= days.back().session.date_ordinal
            || config.kind != rules.front().config.kind))) throw std::invalid_argument("invalid member period");
        const std::size_t rule = rules.size(), begin = days.size();
        rules.push_back({config, build_signal_config_json(config)});
        std::unordered_map<Id, PatternState> history;
        std::map<Id, std::map<Id, double>> splits;
        for (const auto item : data) {
            chunks.push_back(parse_dataset(py::reinterpret_borrow<py::object>(item)));
            const auto& ds = chunks.back();
            for (const auto& [date, actions] : ds.split_adjustments) {
                for (const auto& [id, ratio] : actions) {
                    auto [it, inserted] = splits[date].emplace(id, ratio);
                    if (!inserted && it->second != ratio) throw std::invalid_argument("conflicting split factors");
                }
            }
        }
        Id prior = kDateSentinel;
        for (auto chunk = chunks.size() - py::len(data); chunk < chunks.size(); ++chunk) {
            const auto& ds = chunks.at(chunk);
            if (!ds.integers.rows) continue;
            py::gil_scoped_release unlock;
            for (const auto& session : session_ranges(ds, kDateSentinel, last)) {
                const auto date = session.date_ordinal;
                if (date <= prior) throw std::invalid_argument("member dates must strictly increase");
                prior = date;
                const bool formal = date >= first;
                if (formal) days.push_back({chunk, rule, session, {}, {}});
                const bool sr = config.kind == StrategyKind::SupportResistance;
                if (!formal && sr) warm[begin].push_back({chunk, rule, session, {}, {}});
                while (!splits.empty() && splits.begin()->first <= date) {
                    for (const auto& [id, ratio] : splits.begin()->second) {
                        if (config.pattern && history.contains(id))
                            rescale_pattern_history(history.at(id), config.pattern->kind, ratio);
                        if ((formal && splits.begin()->first >= first) || (!formal && sr)) {
                            auto& item = formal ? days.back() : warm[begin].back();
                            auto [it, _] = item.splits.emplace(id, 1.0);
                            it->second *= ratio;
                        }
                    }
                    splits.erase(splits.begin());
                }
                if (sr) continue;
                for (auto row = session.begin; row < session.end; ++row) {
                    if (ds.before_listing(row)) continue;
                    const Id id = ds.integers.at(row, kInstrumentId);
                    if (config.pattern) append_pattern_bar(history[id], *config.pattern, dataset_pattern_bar(ds, row));
                    if (!formal) continue;
                    const auto index = days.size() - 1;
                    auto signal = config.pattern ? evaluate_pattern_signal(ds, row, config, rules.back().json,
                        history.at(id), nullptr, index) : evaluate_signal(ds, row, config, nullptr, index, index);
                    if (!signal || signal->action != Action::Buy) continue;
                    apply_execution_profile(config, ds, row, date, *signal);
                    PatternState snapshot;
                    if (config.pattern && signal->passes_threshold) snapshot = history.at(id);
                    days.back().candidates.push_back({std::move(*signal), std::move(snapshot)});
                }
            }
        }
        if (days.size() == begin) throw std::invalid_argument("no trading sessions in member period");
    }

    void reset(std::size_t index) {
        next = index;
        held.clear();
        pending.clear();
        support.clear();
    }

    void fill(Id id, double quantity, double average, bool buy) {
        if (quantity <= 0) { held.erase(id); return; }
        auto [it, created] = held.try_emplace(id);
        auto& h = it->second;
        auto& p = h.position;
        if (buy) {
            const auto& instruction = pending.at(id);
            if (created) {
                h.rule = instruction.rule;
                p.entry_session = next;
                if (instruction.history && instruction.signal.pattern_setup) {
                    h.history = *instruction.history;
                    // The cached flat-state history ends at the previous close.
                    // Rebase the private copy for a split on the execution date.
                    const auto& splits = days.at(next).splits;
                    if (auto ratio = splits.find(id); ratio != splits.end())
                        rescale_pattern_history(h.history, rules[h.rule].config.pattern->kind, ratio->second);
                }
            }
            p.pattern_setup = instruction.signal.pattern_setup;
            if (rules[h.rule].config.kind == StrategyKind::SupportResistance)
                p.support_entry_signal_features = support_resistance::object({
                    {"support_resistance", instruction.signal.support_metadata}});
        } else if (created) throw std::logic_error("reduction without position");
        p.quantity = quantity;
        p.average_entry_price = average;
    }

    void open(Id date) {
        const auto& day = days.at(next);
        if (date != day.session.date_ordinal) throw std::invalid_argument("member calendars differ");
        const bool sr = rules[day.rule].config.kind == StrategyKind::SupportResistance;
        if (sr) rebase_support(day);
        for (const auto& [id, ratio] : day.splits) {
            if (held.contains(id)) {
                auto& h = held.at(id);
                h.position.quantity *= ratio;
                h.position.average_entry_price /= ratio;
                if (h.position.support_entry_signal_features)
                    support_resistance::rescale_entry(*h.position.support_entry_signal_features, ratio);
                if (h.position.pattern_setup) {
                    rescale_pattern_setup(*h.position.pattern_setup, ratio);
                    rescale_pattern_history(h.history, rules[h.rule].config.pattern->kind, ratio);
                }
            }
            if (pending.contains(id) && pending.at(id).signal.pattern_setup)
                rescale_pattern_setup(*pending.at(id).signal.pattern_setup, ratio);
            if (pending.contains(id)) {
                pending.at(id).signal.profile_close /= ratio;
                pending.at(id).signal.profile_atr /= ratio;
            }
            if (sr && pending.contains(id)) rescale_support_order(pending.at(id).signal, ratio);
        }
    }

    double opening_scale(Id id, double open) const {
        const auto& signal = pending.at(id).signal;
        return execution_profile::opening_scale(signal.profile_close, signal.profile_atr, open);
    }

    std::pair<double, std::string> support_limit(Id id, double mark, double equity, double available,
        double bps, double minimum, double slip) {
        const auto& proposal = pending.at(id);
        const auto& s = proposal.signal;
        const auto& config = rules[proposal.rule].config;
        const double lower = s.entry_channel_lower + s.entry_channel_lower_slope;
        const double upper = s.entry_channel_upper + s.entry_channel_upper_slope;
        const double price = mark * (1 + slip / 10000);
        std::string why;
        if (!s.has_entry_channel) why = "missing_valid_entry_channel";
        else if (!(std::isfinite(lower) && std::isfinite(upper) && lower > 0 && upper > lower))
            why = "invalid_channel_projection_values";
        else if (price < lower || price > upper) why = "entry_price_outside_valid_channel";
        else {
            auto size = support_resistance::size_entry(s.support_metadata, price, equity, available,
                config.position_size_pct, config.support_resistance, bps, minimum, slip);
            if (size.quantity > 0) return {size.quantity, ""};
            why = size.reason_code;
        }
        if (s.support_entry_channel && s.support_setup_kind)
            support_resistance::record_execution_rejection(support.at(id), *s.support_entry_channel,
                *s.support_setup_kind, s.date_ordinal, days.at(next).session.date_ordinal, mark, price, why);
        return {0., why};
    }

    py::list close(bool detail) {
        const auto& day = days.at(next);
        const auto& ds = chunks.at(day.chunk);
        const auto& range = day.session;
        const auto& config = rules.at(day.rule).config;
        pending.clear();
        if (config.kind == StrategyKind::SupportResistance) {
            if (warm.contains(next)) {
                auto previous = std::move(support);
                support.clear();
                for (const auto& past : warm.at(next)) {
                    rebase_support(past);
                    advance_support(past.chunk, past.session, false, day.rule);
                }
                rebase_support(day);
                for (auto& [id, state] : previous)
                    if (held.contains(id)) support[id] = std::move(state);
            }
            advance_support(day.chunk, range, true, day.rule);
        } else {
            for (const auto& candidate : day.candidates) {
                Id id = candidate.signal.instrument_id;
                if (!held.contains(id)) pending.emplace(id, Proposed{candidate.signal, day.rule, &candidate.history});
            }
            for (auto& [id, h] : held) {
                auto row = range.begin, end = range.end;
                while (row < end) {
                    const auto mid = row + (end - row) / 2;
                    if (ds.integers.at(mid, kInstrumentId) < id) row = mid + 1;
                    else end = mid;
                }
                if (row == range.end || ds.integers.at(row, kInstrumentId) != id || ds.before_listing(row)) continue;
                const auto& vintage = rules[h.rule];
                const auto& strategy = vintage.config;
                if (strategy.pattern) append_pattern_bar(h.history, *strategy.pattern, dataset_pattern_bar(ds, row));
                auto decision = strategy.pattern
                    ? evaluate_pattern_signal(ds, row, strategy, vintage.json, h.history, &h.position, next)
                    : evaluate_signal(ds, row, strategy, &h.position, next, next);
                if (decision) {
                    apply_execution_profile(strategy, ds, row, range.date_ordinal, *decision);
                    pending.emplace(id, Proposed{std::move(*decision), h.rule, nullptr});
                }
            }
        }
        py::list results;
        for (const auto& [id, proposal] : pending) {
            const auto& signal = proposal.signal;
            const bool buy = signal.action == Action::Buy;
            bool valid = signal.passes_threshold;
            if (buy && held.contains(id)) {
                const auto& prior = held.at(id).position.pattern_setup;
                valid = valid && prior && signal.pattern_setup
                    && signal.pattern_setup->setup_id == prior->setup_id
                    && signal.pattern_setup->stage_index >= prior->stage_index;
            }
            if (!valid && !detail) continue;
            const auto& vintage = rules[proposal.rule];
            const auto& setup = signal.pattern_setup;
            std::string metadata;
            if (detail) metadata = signal.metadata_json.empty()
                ? build_signal_metadata_json(ds, signal, vintage.config, vintage.json) : signal.metadata_json;
            results.append(py::make_tuple(id, buy, valid, std::isfinite(signal.strength_score) ?
                signal.profile_rank.value_or(signal.strength_score) : 0.,
                vintage.config.position_size_pct * (setup ? setup->stage_target_pct : 1.) * signal.budget_scale,
                setup ? setup->stage_index : 0, signal.reason, metadata, proposal.rule));
        }
        ++next;
        return results;
    }
};
