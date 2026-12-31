// One thread per account. Ordered signals and corporate events arrive from the native session. No fast math.
struct Account {
    double begin, buys, end, cash, first, limit, slots, weight;
    double bps, minimum, slip, risk;
};
struct Order {
    double mark, id, close, stage, scale, gap;
    double lower, upper, stop, target, channel, minimum_rr;
};
struct Fill {
    double quantity, price, fee, notional, slippage, proceeds_or_average, balance, status;
};
static_assert(sizeof(Account) == 96 && sizeof(Order) == 96 && sizeof(Fill) == 64, "Invalid order layout");

__device__ double fee(double notional, const Account& a) {
    return notional <= 0. ? 0. : fmax(notional * a.bps / 10000., a.minimum);
}

__device__ double debit(double cash, double amount) {
    double left = cash - amount;
    return fabs(left) <= 0x1p-50 * fmax(fabs(cash), fabs(amount)) ? 0. : left;
}

__device__ double buy_quantity(double budget, double price, const Account& a) {
    if (budget <= 0. || price <= 0.) return 0.;
    if (a.bps > 0.) {
        double qty = budget / (price * (1. + a.bps / 10000.));
        double value = qty * price;
        if (value > 0. && value * a.bps / 10000. >= a.minimum) return qty;
    }
    double qty = fmax((budget - a.minimum) / price, 0.);
    double value = qty * price;
    double charge = fee(value, a);
    if (value + charge > budget) qty = fmax((budget - charge) / price, 0.);
    return qty;
}

// The native state machine records the exact rejection reason on status 2.
__device__ double support_quantity(const Account& a, const Order& o, double price, double equity) {
    if (o.channel < 0. || !isfinite(o.lower) || !isfinite(o.upper) ||
        o.lower <= 0. || o.upper <= o.lower || price < o.lower || price > o.upper ||
        price <= o.stop || equity <= 0. || a.cash <= 0.) return 0.;
    double b = a.bps / 10000., m = a.minimum;
    double stop = o.stop * (1. - a.slip / 10000.);
    double target = o.target * (1. - a.slip / 10000.);
    double loss = price - stop, budget = equity * a.risk;
    double q = fmin(equity * a.weight / price, a.cash / (price * (1. + b)));
    q = fmin(q, (a.cash - m) / price);
    // Match the contracted multiply-adds in native size_entry. A single ULP
    // changes the recorded quantity and all subsequent mark-to-market values.
    q = fmin(q, budget / fma(b, price + stop, loss));
    q = fmin(q, (budget - m) / fma(b, price, loss));
    q = fmin(q, (budget - m) / fma(b, stop, loss));
    q = fmin(q, (budget - 2. * m) / loss);
    if (q <= 0.) return 0.;
    double entry_fee = fmax(q * price * b, m);
    double planned = fma(q, loss, entry_fee) + fmax(q * stop * b, m);
    double rr = planned > 0. ? (fma(q, target - price, -entry_fee) - fmax(q * target * b, m)) / planned : 0.;
    return rr >= o.minimum_rr ? q : 0.;
}

// The book is sorted by instrument ID, the same order used by native std::map.
struct Holding {
    double id, qty, average, last, opening, closing;
};
struct Event {
    double id, type, x, y, reserved;
};

__device__ int locate(Holding* book, int n, double id) {
    int i = 0;
    while (i < n && book[i].id < id) ++i;
    return i;
}

__device__ void remove_at(Holding* book, int& n, int i) {
    for (--n; i < n; ++i) book[i] = book[i + 1];
}

__device__ void settle_day(Account a, const Order* orders, const Event* events, double* state,
                           Fill* fills, double* out, int stride, bool reset) {
    out[7] = 1.; // changed to zero only after a complete day
    Holding* book = reinterpret_cast<Holding*>(state + 4);
    int held = reset ? 0 : (int)state[3];
    double peak = reset ? a.cash : state[1];
    double worst = reset ? 0. : state[2];
    if (!reset) a.cash = state[0];
    if (held < 0 || held > a.slots || a.slots > (stride - 4) / 6) return;
    for (int j = 0; j < held; ++j) book[j].opening = book[j].closing = book[j].last;
    double deferred = 0.;
    for (int i = (int)a.first; i < (int)a.limit; ++i) {
        Event e = events[i];
        int j = locate(book, held, e.id);
        if (j == held || book[j].id != e.id) return;
        Holding& p = book[j];
        if (e.type == 0.) {
            if (isfinite(e.x)) p.opening = e.x;
            if (isfinite(e.y)) p.closing = e.y;
        } else if (e.type == 1.) {
            p.qty *= e.x;
            p.average /= e.x;
            p.last /= e.x;
            p.opening = p.closing = p.last;
        } else {
            if (e.type == 3. || e.type == 4.) {
                bool sale = e.type == 3.;
                double traded = (e.x - e.y) * (sale ? 1. - a.slip / 10000. : 1.);
                double value = p.qty * traded;
                double charge = sale ? fmin(value, fee(value, a)) : 0.;
                double cash_part = p.qty * e.y;
                double proceeds = (value - charge) + cash_part;
                if (sale) a.cash += proceeds - cash_part;
                deferred += sale ? cash_part : proceeds;
            } else if (e.type != 2.) return;
            remove_at(book, held, j);
        }
    }
    for (int i = (int)a.begin; i < (int)a.buys; ++i) {
        Order o = orders[i];
        int j = locate(book, held, o.id);
        if (j == held || book[j].id != o.id) return;
        double quantity = book[j].qty;
        double price = o.mark * (1. - a.slip / 10000.);
        double value = quantity * price;
        double charge = fmin(value, fee(value, a));
        double proceeds = value - charge;
        a.cash += proceeds;
        fills[i] = {quantity, price, charge, value, quantity * fmax(o.mark - price, 0.), proceeds, a.cash, 1.};
        remove_at(book, held, j);
    }
    double exposure = 0.;
    for (int j = 0; j < held; ++j) exposure = fma(book[j].qty, book[j].opening, exposure);
    double equity = a.cash + deferred + exposure;
    for (int i = (int)a.buys; i < (int)a.end; ++i) {
        Order o = orders[i];
        fills[i] = {};
        int j = locate(book, held, o.id);
        bool existing = j < held && book[j].id == o.id;
        if (!existing && held >= a.slots) continue;
        double previous = existing ? book[j].qty : 0.;
        double desired = equity * a.weight * o.stage * o.scale * o.gap;
        double budget = fmin(a.cash, fmax(fma(-previous, o.mark, desired), 0.));
        double price = o.mark * (1. + a.slip / 10000.);
        double qty = buy_quantity(budget, price, a);
        double value = qty * price;
        double charge = fee(value, a);
        if (qty <= 0. || value + charge <= 0. || debit(a.cash, value + charge) < 0.) continue;
        if (o.channel != 0.) {
            qty = support_quantity(a, o, price, equity);
            if (qty <= 0.) {
                fills[i].status = 2.;
                continue;
            }
            value = qty * price;
            charge = fee(value, a);
        }
        double remaining = debit(a.cash, value + charge);
        if (remaining < 0.) continue;
        a.cash = remaining;
        if (!existing) {
            for (int k = held; k > j; --k) book[k] = book[k - 1];
            ++held;
            book[j] = {o.id, 0., 0., o.mark, o.mark, isfinite(o.close) ? o.close : o.mark};
        }
        Holding& p = book[j];
        p.qty += qty;
        p.average = fma(previous, p.average, value) / p.qty;
        fills[i] = {qty, price, charge, value, qty * fmax(price - o.mark, 0.), p.average, a.cash, 1.};
    }
    // No closing quote is used to decide an opening order.
    a.cash += deferred;
    exposure = 0.;
    for (int j = 0; j < held; ++j) {
        book[j].last = book[j].closing;
        exposure = fma(book[j].qty, book[j].last, exposure);
    }
    equity = a.cash + exposure;
    peak = fmax(peak, equity);
    double drawdown = peak <= 0. ? 0. : (peak - equity) / peak;
    out[0] = state[0] = a.cash;
    out[1] = exposure;
    out[2] = equity;
    out[3] = state[1] = peak;
    out[4] = drawdown;
    out[5] = state[3] = held;
    out[6] = state[2] = fmax(worst, drawdown);
    out[7] = 0.;
}

extern "C" __global__ void settle(const Account* accounts, const Order* orders, const Event* events,
                                   double* states, Fill* fills, double* daily, int stride, int n,
                                   int reset, int days) {
    int index = blockIdx.x * blockDim.x + threadIdx.x;
    if (index >= n) return;
    double* state = states + (long long)index * stride;
    for (int day = 0; day < days; ++day) {
        int row = index * days + day;
        double* out = daily + row * 8;
        settle_day(accounts[row], orders, events, state, fills, out, stride, reset && day == 0);
        if (out[7] != 0.) return;
    }
}

// See batch_signals.hpp. The market matrices are column-major. Only the
// current row (including its already lagged indicators) may be read.
struct SignalDay {
    double offset, count, begin, kind, minimum, fast, slow, prev_fast, prev_slow;
    double volume, loss, atr_stop, atr_profit, zcol, entry, exit, profit, max_age;
    double min_return, buffer, exit_return, profile;
};
struct Context { double average, age, flags, geometry; };
struct Geometry { double invalidation, atr, anchor, target, right, failure, downtrend, start, count; };
struct Signal { double action, strength, passed, rank, setup, key; };
static_assert(sizeof(SignalDay)==176 && sizeof(Context)==32 && sizeof(Geometry)==72 && sizeof(Signal)==48,
              "Invalid signal layout");
enum Strategy { Trend, Reversion, Momentum, Island, DoubleBottom, HeadShoulders, Rounded, VReversal, Support };

// Match rounded_two for FP64 in [0,100]. Multiplying in floating point first
// would create false ties. Support/resistance deliberately uses nearbyint.
__device__ double cents(double x, bool support=false) {
    if (support) return nearbyint(x * 100.) / 100.;
    if (!(x >= 0. && x <= 100.00000001)) return -1.;
    const unsigned long long bits = __double_as_longlong(x);
    const int shift = 1075 - int(bits >> 52);
    if (shift >= 64) return 0.;
    const auto scaled = ((bits & ((1ULL << 52) - 1)) | (1ULL << 52)) * 100ULL;
    const auto whole = scaled >> shift;
    const auto remainder = scaled & ((1ULL << shift) - 1);
    const auto half = 1ULL << (shift - 1);
    return double(whole + (remainder > half || (remainder == half && (whole & 1)))) / 100.;
}

struct Strength {
    double score=0., total=0.;
    __device__ void add(double raw, double weight, double gate, double ideal, bool support=false) {
        double x = (raw - gate) / (ideal - gate);
        score = fma(cents(100. * fmin(fmax(x, 0.), 1.), support), weight, score);
        total += weight;
    }
    __device__ double value(bool support=false) const { return cents(score / total, support); }
};

__device__ Signal decide(const SignalDay& d, const Context& s, const Geometry* geometry,
                         const double* factors, const double* bar, long long stride) {
    const int kind = int(d.kind), flags = int(s.flags);
    const bool held = s.age >= 0.;
    const double close = bar[3*stride], low = bar[2*stride], atr = bar[6*stride];
    const double volume = bar[5*stride], avg = bar[7*stride];
    const bool liquid = isfinite(volume) && isfinite(avg) && avg > 0.;
    const double price = s.average;
    const bool stop = held && isfinite(close) && price > 0. && close <= price * (1.-d.loss);
    const bool take = held && isfinite(close) && price > 0. && close >= price * (1.+d.profit);
    int action = 0, setup = 0;
    double strength = 0.;
    if (held && (flags & 2)) action = -1;
    else if (kind == Trend) {
        if (stop || (held && isfinite(close) && price > 0. && isfinite(atr) && atr > 0.
                && (close <= fma(-d.atr_stop, atr, price) || close >= fma(d.atr_profit, atr, price)))) action = -1;
        else if (liquid && volume >= d.volume*avg) {
            const double a=bar[int(d.fast)*stride], b=bar[int(d.slow)*stride];
            const double pa=bar[int(d.prev_fast)*stride], pb=bar[int(d.prev_slow)*stride];
            if (isfinite(a) && isfinite(b) && isfinite(pa) && isfinite(pb)) {
                if (pa <= pb && a > b) {
                    action = 1;
                    Strength score;
                    score.add((a-b)/atr, .6, 0., .5);
                    score.add(((a-b)-(pa-pb))/atr, .2, 0., .5);
                    score.add(volume/avg, .2, d.volume, d.volume*2.);
                    strength = score.value();
                } else if (pa >= pb && a < b) action = -1;
            }
        }
    } else if (kind == Reversion) {
        const double z = bar[int(d.zcol)*stride];
        if (stop || take || (held && ((d.max_age > 0. && s.age >= d.max_age)
                || (isfinite(z) && z >= -d.exit)))) action = -1;
        else if (isfinite(z) && z <= -d.entry) {
            action = 1;
            Strength score;
            score.add(fabs(z), 1., d.entry, d.entry*2.);
            strength = score.value();
        } else if (isfinite(z) && z >= d.entry) action = -1;
    } else if (kind == Momentum) {
        const double sma = bar[12*stride], ret = bar[9*stride];
        const bool average = isfinite(sma) && sma > 0.;
        if (!isfinite(close)) return {};
        if (stop || take || (held && ((average && close < sma)
                || (isfinite(ret) && ret <= d.exit_return)))) action = -1;
        else if (!held && average && close >= sma*(1.+d.buffer) && isfinite(ret)
                && ret >= d.min_return && liquid && volume/avg >= d.volume) {
            action = 1;
            Strength score;
            score.add(ret, .4, d.min_return, d.min_return*2.);
            score.add(close/sma-1., .35, d.buffer, d.buffer*2.);
            score.add(volume/avg, .25, d.volume, d.volume*2.);
            strength = score.value();
        }
    } else if (s.geometry >= 0.) {
        const auto& g = geometry[int(s.geometry)];
        const bool support = kind == Support;
        if (held) {
            const bool breached = isfinite(low) && low < g.invalidation;
            if (support) {
                if (isfinite(g.invalidation) && (close < g.invalidation || close >= g.target
                        || g.downtrend || s.age >= d.max_age)) action = -1;
            } else if (kind == DoubleBottom) {
                if (isfinite(g.anchor) && (breached || stop || (isfinite(close)
                        && (close < g.right || close >= g.target || close < fma(-d.atr_stop, g.atr, g.anchor)))))
                    action = -1;
            } else {
                const double range = kind == Island ? g.atr : atr;
                if ((kind != Island || isfinite(g.anchor)) && (breached || stop || (isfinite(close) &&
                        ((isfinite(range) && (close <= fma(-d.atr_stop, range, price) || close >= fma(d.atr_profit, range, price)))
                        || (kind == Rounded && close <= g.failure) || (kind == VReversal && close < g.failure)))))
                    action = -1;
            }
        }
        if (!action && !(support && held)) {
            for (int i=0; i<int(g.count); ++i) {
                const double* values = factors + 25LL*(int(g.start)+i);
                Strength score;
                for (int j=0; j<int(values[0]); ++j) {
                    const double* f = values + 1 + j*4;
                    score.add(f[0], f[1], f[2], f[3], support);
                }
                const double value = score.value(support);
                if (!setup || value > strength) {
                    action = 1;
                    setup = i+1;
                    strength = value;
                }
            }
        }
    }
    if (!action || (action == 1 && (flags & 1))) return {};
    if (action == -1) return {-1.,0.,1.,0.,0.,0.};
    double key = strength;
    if (d.profile && isfinite(volume) && bar[stride] > low && atr > 0. && close > 0. && avg > 0.) {
        const double relative = fmin(1., fmax(0., volume/avg/2.));
        key = fma(.75, strength, 25.*(kind == DoubleBottom && (flags & 8) ? 1.-relative : relative));
    }
    return {1., strength, double(!(flags & 4) && strength >= d.minimum), 0., double(setup), key};
}

extern "C" __global__ void signals(const long long* ids, const double* market, long long stride,
                                  const SignalDay* days, const Context* state, const Geometry* geometry,
                                  const double* factors, Signal* result) {
    const auto& day = days[blockIdx.x];
    for (int i=threadIdx.x; i<int(day.count); i+=blockDim.x) {
        const auto row = (long long)day.begin + i;
        const int k = int(day.offset)+i;
        result[k] = ids[row+3*stride] < ids[row+7*stride] ? Signal{} :
            decide(day, state[k], geometry, factors, market+row, stride);
    }
}

// Compact buys first. Bitonic sorting avoids a full market scan per BUY.
// Padding sorts last. The largest power-of-two padding uses < 2*count ints.
__device__ bool precedes(int a, int b, const long long* ids, const Signal* result) {
    if (a < 0 || b < 0) return a > b;
    const double left = result[a].key, right = result[b].key;
    return left == right ? ids[a] < ids[b] : left > right;
}

extern "C" __global__ void rank_signals(const long long* ids, long long stride,
                                       const SignalDay* days, int* scratch, Signal* result) {
    const auto& day = days[blockIdx.x];
    result += int(day.offset);
    ids += (long long)day.begin + stride;
    __shared__ int count;
    __shared__ int local[1024];
    int* ordered = day.count <= 1024 ? local : scratch + 2LL*int(day.offset);
    if (!threadIdx.x) count = 0;
    __syncthreads();
    for (int i=threadIdx.x; i<int(day.count); i+=blockDim.x)
        if (result[i].action == 1.) ordered[atomicAdd(&count, 1)] = i;
    __syncthreads();
    if (!count) return;
    const unsigned padded = 1u << (32 - __clz(unsigned(count-1)));
    for (unsigned i=count+threadIdx.x; i<padded; i+=blockDim.x) ordered[i] = -1;
    __syncthreads();
    for (unsigned width=2; width<=padded; width*=2) {
        for (unsigned gap=width/2; gap; gap/=2) {
            for (unsigned pair=threadIdx.x; pair<padded/2; pair+=blockDim.x) {
                const unsigned i = 2*pair - (pair & (gap-1));
                const int a = ordered[i], b = ordered[i+gap];
                if (precedes(b, a, ids, result) != bool(i & width)) {
                    ordered[i] = b;
                    ordered[i+gap] = a;
                }
            }
            __syncthreads();
        }
    }
    for (int i=threadIdx.x; i<count; i+=blockDim.x) result[ordered[i]].rank = i+1;
}
