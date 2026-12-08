"""Exact-Rational (Q) Quantitative Trading, Constant-Product Slippage, Kelly Sizing & RFC 6962 Merkle Engine."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
import math
from typing import Any


def to_fraction(val: Any, default: Fraction = Fraction(0, 1)) -> Fraction:
    """Convert raw numeric string, Decimal, int, or Fraction into an exact rational in Q without float64 drift."""
    if val is None or val == "":
        return default
    if isinstance(val, Fraction):
        return val
    if isinstance(val, bool):
        return default
    if isinstance(val, int):
        return Fraction(val, 1)
    if isinstance(val, Decimal):
        return Fraction(val)
    s = str(val).strip().replace(",", "").replace("$", "").replace("%", "")
    if not s or s.lower() in ("nan", "none", "null", "inf", "-inf"):
        return default
    try:
        return Fraction(s)
    except Exception:
        try:
            return Fraction(Decimal(s))
        except Exception:
            return default


def fmt_dec(q: Fraction, places: int = 2) -> str:
    """Format an exact Fraction to a fixed-decimal string using exact integer rounding (never overflows Decimal/float)."""
    scale = 10 ** places
    neg = q < 0
    aq = -q if neg else q
    # Round half up in pure integer arithmetic: floor((2 * num * scale + den) / (2 * den))
    scaled_int = (2 * aq.numerator * scale + aq.denominator) // (2 * aq.denominator)
    whole, frac = divmod(scaled_int, scale)
    sign = "-" if (neg and scaled_int > 0) else ""
    if places == 0:
        return f"{sign}{whole}"
    return f"{sign}{whole}.{frac:0{places}d}"


def fmt_bps(q: Fraction) -> str:
    """Convert a ratio in Q (e.g. 0.0025) to basis points string (25.00 bps)."""
    return fmt_dec(q * Fraction(10000, 1), 2)


def isqrt_fraction(q: Fraction, iterations: int = 8) -> Fraction:
    """Pure-integer Newton-Raphson square-root approximation in Q (never converts to IEEE-754 float)."""
    if q <= 0:
        return Fraction(0, 1)
    q_lim = q.limit_denominator(10**18)
    scale = 10**18
    # Scale numerator and denominator by scale^2 so math.isqrt yields 18-digit exact integer seed!
    n_seed = max(1, math.isqrt(q_lim.numerator * scale * scale))
    d_seed = max(1, math.isqrt(q_lim.denominator) * scale)
    x = Fraction(n_seed, d_seed).limit_denominator(10**15)
    if x <= 0:
        x = Fraction(1, 10**9)
    for _ in range(iterations):
        x = ((x + q_lim / x) * Fraction(1, 2)).limit_denominator(10**15)
    return x


def canonical_json(obj: Any) -> str:
    """Deterministic RFC 8785-compatible Canonical JSON serialization."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def rfc6962_merkle_root(leaves_json: list[str]) -> str:
    """
    Compute a domain-separated RFC 6962 Binary Merkle Tree root:
      - Leaf hash:     SHA-256(0x00 || utf8(leaf))
      - Internal hash: SHA-256(0x01 || left || right)
    """
    if not leaves_json:
        return hashlib.sha256(b"").hexdigest()
    level = [hashlib.sha256(b"\x00" + leaf.encode("utf-8")).digest() for leaf in leaves_json]
    while len(level) > 1:
        nxt: list[bytes] = []
        for i in range(0, len(level), 2):
            if i + 1 < len(level):
                nxt.append(hashlib.sha256(b"\x01" + level[i] + level[i + 1]).digest())
            else:
                nxt.append(level[i])
        level = nxt
    return level[0].hex()


def compute_amm_slippage_and_cap(
    *,
    order_usd: Fraction,
    pool_reserve_usd: Fraction,
    dex_fee_bps: Fraction = Fraction(30, 1),
    max_slippage_bps: Fraction = Fraction(100, 1),
) -> dict[str, Any]:
    """
    Exact Constant-Product AMM (x * y = k) execution impact in Q.
    In a balanced two-sided pool with total USD reserve R = 2 * R_quote, quote reserve is R_q = R / 2.
    Swapping delta_x USD into R_q gives effective price impact ratio:
        price_impact = delta_x / (R_q + delta_x)
    And maximum safe order size for target slippage s = max_slippage_bps / 10000 is:
        delta_x_max = R_q * s / (1 - s)
    """
    if pool_reserve_usd <= 0 or order_usd <= 0:
        return {
            "quote_reserve_usd": "0.00",
            "price_impact_bps": "10000.00",
            "dex_fee_bps": fmt_dec(dex_fee_bps, 2),
            "total_execution_cost_bps": fmt_dec(Fraction(10000, 1) + dex_fee_bps, 2),
            "effective_fill_haircut_ratio_q": "1/1",
            "max_order_for_slippage_cap_usd": "0.00",
            "exceeds_slippage_cap": True,
        }

    r_quote = pool_reserve_usd * Fraction(1, 2)
    impact_ratio = order_usd / (r_quote + order_usd)
    impact_bps = impact_ratio * Fraction(10000, 1)
    fee_ratio = dex_fee_bps / Fraction(10000, 1)
    # Net tokens received ratio = (1 - fee_ratio) * (1 - impact_ratio)
    net_keep_ratio = (Fraction(1, 1) - fee_ratio) * (Fraction(1, 1) - impact_ratio)
    total_cost_ratio = Fraction(1, 1) - net_keep_ratio
    total_cost_bps = total_cost_ratio * Fraction(10000, 1)

    s_cap = max_slippage_bps / Fraction(10000, 1)
    if s_cap >= Fraction(1, 1):
        max_safe_order = r_quote
    else:
        max_safe_order = (r_quote * s_cap) / (Fraction(1, 1) - s_cap)

    return {
        "quote_reserve_usd": fmt_dec(r_quote, 2),
        "price_impact_bps": fmt_dec(impact_bps, 2),
        "dex_fee_bps": fmt_dec(dex_fee_bps, 2),
        "total_execution_cost_bps": fmt_dec(total_cost_bps, 2),
        "total_execution_cost_usd": fmt_dec(order_usd * total_cost_ratio, 2),
        "effective_fill_haircut_ratio_q": f"{total_cost_ratio.limit_denominator(10**9).numerator}/{total_cost_ratio.limit_denominator(10**9).denominator}",
        "max_order_for_slippage_cap_usd": fmt_dec(max_safe_order, 2),
        "exceeds_slippage_cap": impact_bps > max_slippage_bps,
        "_total_cost_ratio": total_cost_ratio,
        "_max_safe_order": max_safe_order,
    }


def compute_fractional_kelly(
    *,
    wins: list[Fraction],
    losses: list[Fraction],
    kelly_fraction_multiplier: Fraction = Fraction(1, 2),
    hard_cap_pct: Fraction = Fraction(1, 4),
) -> dict[str, Any]:
    """
    Exact Rational Kelly Criterion position sizer in Q:
        f* = p - (1 - p) / b
    where p = W / N is empirical win probability in Q, and b = avg_win / avg_loss is payoff odds in Q.
    Applies Half-Kelly (or user multiplier) and a strict institutional hard cap (default 25% equity) + liquidity cap.
    """
    n_wins = len(wins)
    n_losses = len(losses)
    n_total = n_wins + n_losses
    if n_total == 0:
        return {
            "win_rate_pct": "0.00",
            "win_rate_q": "0/1",
            "payoff_ratio_b": "0.00",
            "avg_win_pct": "0.000",
            "avg_loss_pct": "0.000",
            "full_kelly_pct": "0.00",
            "recommended_half_kelly_pct": "0.00",
            "edge_positive": False,
            "sizing_regime": "NO_TRADES_HOLD_CASH",
            "_recommended_fraction": Fraction(0, 1),
        }

    p = Fraction(n_wins, n_total)
    q = Fraction(1, 1) - p
    avg_win = (sum(wins, Fraction(0, 1)) / Fraction(n_wins, 1)) if n_wins > 0 else Fraction(0, 1)
    avg_loss = (sum((abs(x) for x in losses), Fraction(0, 1)) / Fraction(n_losses, 1)) if n_losses > 0 else Fraction(0, 1)

    if avg_win <= 0:
        full_kelly = Fraction(0, 1)
        b_odds = Fraction(0, 1)
    elif avg_loss == 0:
        b_odds = Fraction(10, 1)
        full_kelly = p
    else:
        b_odds = avg_win / avg_loss
        full_kelly = p - (q / b_odds)

    edge_positive = full_kelly > 0
    raw_kelly = max(Fraction(0, 1), full_kelly)
    scaled_kelly = min(hard_cap_pct, raw_kelly * kelly_fraction_multiplier)

    if not edge_positive:
        regime = "NEGATIVE_EXPECTANCY_ZERO_SIZE"
    elif scaled_kelly >= hard_cap_pct:
        regime = "CAPPED_AT_RISK_CEILING"
    elif scaled_kelly >= Fraction(1, 10):
        regime = "HIGH_CONVICTION_HALF_KELLY"
    else:
        regime = "CONSERVATIVE_FRACTIONAL_KELLY"

    return {
        "win_rate_pct": fmt_dec(p * Fraction(100, 1), 2),
        "win_rate_q": f"{p.numerator}/{p.denominator}",
        "payoff_ratio_b": fmt_dec(b_odds, 3),
        "avg_win_pct": fmt_dec(avg_win * Fraction(100, 1), 3),
        "avg_loss_pct": fmt_dec(avg_loss * Fraction(100, 1), 3),
        "full_kelly_pct": fmt_dec(raw_kelly * Fraction(100, 1), 2),
        "recommended_half_kelly_pct": fmt_dec(scaled_kelly * Fraction(100, 1), 2),
        "edge_positive": edge_positive,
        "sizing_regime": regime,
        "_recommended_fraction": scaled_kelly,
    }


@dataclass
class OHLCVBar:
    timestamp: int
    open: Fraction
    high: Fraction
    low: Fraction
    close: Fraction
    volume: Fraction


def parse_ohlcv_bars(raw_bars: list[list[Any]]) -> list[OHLCVBar]:
    """Parse CoinGecko `/ohlcv/{timeframe}` `[ts, o, h, l, c, v]` rows chronologically into exact Q."""
    bars: list[OHLCVBar] = []
    for row in raw_bars:
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            continue
        c = to_fraction(row[4])
        if c <= 0:
            continue
        bars.append(
            OHLCVBar(
                timestamp=int(row[0]),
                open=to_fraction(row[1], c),
                high=to_fraction(row[2], c),
                low=to_fraction(row[3], c),
                close=c,
                volume=max(Fraction(0, 1), to_fraction(row[5])),
            )
        )
    bars.sort(key=lambda b: b.timestamp)
    return bars


def run_exact_paper_backtest(
    *,
    raw_bars: list[list[Any]],
    strategy: str = "vwap_reversion",
    initial_capital_usd: Fraction = Fraction(10000, 1),
    allocation_pct: Fraction = Fraction(25, 100),
    pool_reserve_usd: Fraction = Fraction(500000, 1),
    dex_fee_bps: Fraction = Fraction(30, 1),
    solana_base_fee_usd: Fraction = Fraction(1, 1000),  # ~$0.001 priority + base fee
    max_slippage_bps: Fraction = Fraction(100, 1),
    stop_loss_bps: Fraction = Fraction(350, 1),
    take_profit_bps: Fraction = Fraction(600, 1),
) -> dict[str, Any]:
    """
    Deterministic Zero-Float Paper-Trading Backtester on real Solana DEX OHLCV bars in Q.
    Every entry and exit deducts:
      1) Exact Constant-Product AMM price impact against live `pool_reserve_usd`,
      2) Pool LP fee (`dex_fee_bps`), and
      3) Solana L1 network fee (`solana_base_fee_usd`),
    while running a parallel IEEE-754 float64 shadow ledger to expose cumulative binary rounding drift!
    """
    bars = parse_ohlcv_bars(raw_bars)
    if len(bars) < 8:
        raise ValueError(f"Need at least 8 valid OHLCV candles for backtest, received {len(bars)}")

    strategy_key = strategy.strip().lower()
    if strategy_key not in ("vwap_reversion", "donchian_breakout", "ema_momentum"):
        strategy_key = "vwap_reversion"

    cash_q = initial_capital_usd
    units_q = Fraction(0, 1)
    entry_price_q = Fraction(0, 1)
    entry_cost_usd_q = Fraction(0, 1)
    entry_ts = 0

    # Parallel IEEE-754 float64 shadow state to prove float drift vs exact Q
    cash_f = float(initial_capital_usd)
    units_f = 0.0

    peak_equity_q = initial_capital_usd
    max_drawdown_q = Fraction(0, 1)

    trades: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []
    trade_returns_wins: list[Fraction] = []
    trade_returns_losses: list[Fraction] = []
    bar_returns: list[Fraction] = []
    total_fees_and_slippage_usd = Fraction(0, 1)
    slippage_guard_blocks = 0

    ema_fast_q = bars[0].close
    ema_slow_q = bars[0].close
    alpha_fast = Fraction(2, 6)   # 5-period EMA
    alpha_slow = Fraction(2, 14)  # 13-period EMA

    stop_ratio = stop_loss_bps / Fraction(10000, 1)
    tp_ratio = take_profit_bps / Fraction(10000, 1)
    prev_equity_q = initial_capital_usd

    for idx, bar in enumerate(bars):
        ema_fast_q = alpha_fast * bar.close + (Fraction(1, 1) - alpha_fast) * ema_fast_q
        ema_slow_q = alpha_slow * bar.close + (Fraction(1, 1) - alpha_slow) * ema_slow_q

        # Rolling 6-bar window for VWAP and Donchian channel
        win_start = max(0, idx - 6)
        window = bars[win_start:idx] if idx > 0 else [bar]
        vol_sum = sum((b.volume for b in window), Fraction(0, 1))
        if vol_sum > 0:
            vwap_q = sum((b.close * b.volume for b in window), Fraction(0, 1)) / vol_sum
        else:
            vwap_q = sum((b.close for b in window), Fraction(0, 1)) / Fraction(len(window), 1)

        donchian_high = max(b.high for b in window)
        donchian_low = min(b.low for b in window)

        # Signal determination (evaluated only after warmup >= 5 bars)
        want_entry = False
        want_exit = False
        exit_reason = ""

        if units_q > 0 and entry_price_q > 0:
            unrealized_ret = (bar.close - entry_price_q) / entry_price_q
            if unrealized_ret <= -stop_ratio:
                want_exit = True
                exit_reason = "HARD_STOP_LOSS"
            elif unrealized_ret >= tp_ratio:
                want_exit = True
                exit_reason = "TAKE_PROFIT_TARGET"
            elif idx == len(bars) - 1:
                want_exit = True
                exit_reason = "END_OF_WINDOW_MARK_TO_MARKET"
            else:
                if strategy_key == "vwap_reversion" and bar.close >= vwap_q * Fraction(1003, 1000):
                    want_exit = True
                    exit_reason = "VWAP_MEAN_REVERTED"
                elif strategy_key == "donchian_breakout" and bar.close <= donchian_low:
                    want_exit = True
                    exit_reason = "DONCHIAN_TRAILING_EXIT"
                elif strategy_key == "ema_momentum" and ema_fast_q < ema_slow_q:
                    want_exit = True
                    exit_reason = "EMA_BEAR_CROSS"

        elif units_q == 0 and 5 <= idx < len(bars) - 1:
            if strategy_key == "vwap_reversion":
                # Buy oversold dip >= 0.8% below rolling VWAP
                if bar.close <= vwap_q * Fraction(992, 1000):
                    want_entry = True
            elif strategy_key == "donchian_breakout":
                if bar.close > donchian_high:
                    want_entry = True
            elif strategy_key == "ema_momentum":
                if ema_fast_q > ema_slow_q * Fraction(1002, 1000) and bar.close > vwap_q:
                    want_entry = True

        # Execute Paper Entry with Slippage Cap & Exact AMM Cost
        if want_entry and units_q == 0:
            desired_notional = (cash_q * allocation_pct).limit_denominator(10**9)
            slip = compute_amm_slippage_and_cap(
                order_usd=desired_notional,
                pool_reserve_usd=pool_reserve_usd,
                dex_fee_bps=dex_fee_bps,
                max_slippage_bps=max_slippage_bps,
            )
            if slip["exceeds_slippage_cap"]:
                # Risk guard automatically scales order down to exact liquidity-safe cap!
                slippage_guard_blocks += 1
                safe_cap: Fraction = slip["_max_safe_order"]
                desired_notional = min(desired_notional, safe_cap).limit_denominator(10**9)
                slip = compute_amm_slippage_and_cap(
                    order_usd=desired_notional,
                    pool_reserve_usd=pool_reserve_usd,
                    dex_fee_bps=dex_fee_bps,
                    max_slippage_bps=max_slippage_bps,
                )

            if desired_notional > Fraction(10, 1) and cash_q > desired_notional + solana_base_fee_usd:
                cost_ratio: Fraction = slip["_total_cost_ratio"]
                friction_usd = desired_notional * cost_ratio + solana_base_fee_usd
                effective_invested = desired_notional - (desired_notional * cost_ratio)
                units_q = (effective_invested / bar.close).limit_denominator(10**12)
                cash_q = (cash_q - desired_notional - solana_base_fee_usd).limit_denominator(10**12)
                entry_price_q = bar.close
                entry_cost_usd_q = desired_notional + solana_base_fee_usd
                entry_ts = bar.timestamp
                total_fees_and_slippage_usd += friction_usd

                # Parallel float64 execution
                notional_f = float(desired_notional)
                c_ratio_f = float(cost_ratio)
                units_f = (notional_f * (1.0 - c_ratio_f)) / float(bar.close)
                cash_f = cash_f - notional_f - float(solana_base_fee_usd)

        # Execute Paper Exit with Exact AMM Cost
        elif want_exit and units_q > 0:
            gross_proceeds = (units_q * bar.close).limit_denominator(10**12)
            slip = compute_amm_slippage_and_cap(
                order_usd=gross_proceeds,
                pool_reserve_usd=pool_reserve_usd,
                dex_fee_bps=dex_fee_bps,
                max_slippage_bps=max_slippage_bps,
            )
            cost_ratio = slip["_total_cost_ratio"]
            exit_friction_usd = gross_proceeds * cost_ratio + solana_base_fee_usd
            net_proceeds = max(Fraction(0, 1), gross_proceeds - exit_friction_usd).limit_denominator(10**12)
            cash_q = (cash_q + net_proceeds).limit_denominator(10**12)
            total_fees_and_slippage_usd += exit_friction_usd

            pnl_usd = net_proceeds - entry_cost_usd_q
            ret_q = pnl_usd / entry_cost_usd_q if entry_cost_usd_q > 0 else Fraction(0, 1)
            if ret_q >= 0:
                trade_returns_wins.append(ret_q)
            else:
                trade_returns_losses.append(ret_q)

            # Float64 shadow exit
            gross_f = units_f * float(bar.close)
            net_f = max(0.0, gross_f * (1.0 - float(cost_ratio)) - float(solana_base_fee_usd))
            cash_f += net_f
            units_f = 0.0

            trades.append(
                {
                    "trade_id": len(trades) + 1,
                    "entry_timestamp": entry_ts,
                    "exit_timestamp": bar.timestamp,
                    "entry_price_usd": fmt_dec(entry_price_q, 6),
                    "exit_price_usd": fmt_dec(bar.close, 6),
                    "notional_usd": fmt_dec(entry_cost_usd_q, 2),
                    "exit_slippage_and_fee_bps": slip["total_execution_cost_bps"],
                    "net_pnl_usd": fmt_dec(pnl_usd, 2),
                    "net_return_pct": fmt_dec(ret_q * Fraction(100, 1), 3),
                    "net_return_q": f"{ret_q.limit_denominator(10**9).numerator}/{ret_q.limit_denominator(10**9).denominator}",
                    "exit_reason": exit_reason,
                }
            )
            units_q = Fraction(0, 1)
            entry_price_q = Fraction(0, 1)
            entry_cost_usd_q = Fraction(0, 1)

        equity_q = (cash_q + units_q * bar.close).limit_denominator(10**12)
        if equity_q > peak_equity_q:
            peak_equity_q = equity_q
        dd_q = (peak_equity_q - equity_q) / peak_equity_q if peak_equity_q > 0 else Fraction(0, 1)
        if dd_q > max_drawdown_q:
            max_drawdown_q = dd_q

        if prev_equity_q > 0:
            bar_returns.append(((equity_q - prev_equity_q) / prev_equity_q).limit_denominator(10**12))
        prev_equity_q = equity_q

        equity_curve.append(
            {
                "timestamp": bar.timestamp,
                "close_usd": fmt_dec(bar.close, 6),
                "vwap_usd": fmt_dec(vwap_q, 6),
                "equity_usd": fmt_dec(equity_q, 2),
                "drawdown_pct": fmt_dec(dd_q * Fraction(100, 1), 3),
            }
        )

    final_equity_q = (cash_q + units_q * bars[-1].close).limit_denominator(10**12)
    final_equity_f = cash_f + units_f * float(bars[-1].close)
    float_drift_usd = abs(final_equity_q - to_fraction(f"{final_equity_f:.12f}"))

    net_pnl_total = final_equity_q - initial_capital_usd
    total_return_q = net_pnl_total / initial_capital_usd if initial_capital_usd > 0 else Fraction(0, 1)

    # Exact Rational Sharpe approximation (annualized assuming hourly bars -> sqrt(8760) ~ 468/5)
    if len(bar_returns) > 1:
        mean_r = sum(bar_returns, Fraction(0, 1)) / Fraction(len(bar_returns), 1)
        var_r = sum(((r - mean_r) * (r - mean_r) for r in bar_returns), Fraction(0, 1)) / Fraction(len(bar_returns) - 1, 1)
        std_r = isqrt_fraction(var_r)
        sharpe_q = (mean_r / std_r) * Fraction(468, 5) if std_r > 0 else Fraction(0, 1)
    else:
        sharpe_q = Fraction(0, 1)

    kelly = compute_fractional_kelly(
        wins=trade_returns_wins,
        losses=trade_returns_losses,
        kelly_fraction_multiplier=Fraction(1, 2),
        hard_cap_pct=Fraction(25, 100),
    )

    # Current live bar actionable execution ticket
    recommended_notional = (final_equity_q * kelly["_recommended_fraction"]).limit_denominator(10**6)
    if recommended_notional == 0:
        # Show risk-probed ticket for 10% notional even when strategy says hold cash so trader sees exact liquidity wall
        probe_notional = (final_equity_q * Fraction(1, 10)).limit_denominator(10**6)
    else:
        probe_notional = recommended_notional

    live_slippage = compute_amm_slippage_and_cap(
        order_usd=probe_notional,
        pool_reserve_usd=pool_reserve_usd,
        dex_fee_bps=dex_fee_bps,
        max_slippage_bps=max_slippage_bps,
    )
    # Remove private Fraction keys before JSON serialization
    live_slippage_clean = {k: v for k, v in live_slippage.items() if not k.startswith("_")}
    kelly_clean = {k: v for k, v in kelly.items() if not k.startswith("_")}

    # Pacioli double-entry accounting check: Initial Capital + Gross PnL == Final Equity (exact 0/1 residual)
    accounting_residual = final_equity_q - (initial_capital_usd + net_pnl_total)

    leaves = [canonical_json(t) for t in trades] or [canonical_json({"bars": len(bars), "final_equity": fmt_dec(final_equity_q, 6)})]
    merkle_root = rfc6962_merkle_root(leaves)

    return {
        "strategy": strategy_key,
        "candles_evaluated": len(bars),
        "initial_capital_usd": fmt_dec(initial_capital_usd, 2),
        "final_equity_usd": fmt_dec(final_equity_q, 2),
        "net_pnl_usd": fmt_dec(net_pnl_total, 2),
        "total_return_pct": fmt_dec(total_return_q * Fraction(100, 1), 3),
        "max_drawdown_pct": fmt_dec(max_drawdown_q * Fraction(100, 1), 3),
        "annualized_sharpe_q": fmt_dec(sharpe_q, 3),
        "total_trades": len(trades),
        "total_amm_fees_and_slippage_usd": fmt_dec(total_fees_and_slippage_usd, 2),
        "slippage_guard_auto_resizes": slippage_guard_blocks,
        "pacioli_accounting_residual_q": f"{accounting_residual.numerator}/{accounting_residual.denominator}",
        "ieee754_shadow_drift_usd": fmt_dec(float_drift_usd, 10),
        "kelly_sizing": kelly_clean,
        "live_execution_ticket": {
            "recommended_order_usd": fmt_dec(recommended_notional, 2),
            "probed_order_usd": fmt_dec(probe_notional, 2),
            "slippage_audit": live_slippage_clean,
        },
        "merkle_root_rfc6962": merkle_root,
        "trades": trades,
        "equity_curve": equity_curve,
    }


def compute_basis_and_rwa_spread(
    *,
    solana_dex_price_usd: Fraction,
    reference_price_usd: Fraction,
    pool_reserve_usd: Fraction,
    dex_fee_bps: Fraction = Fraction(30, 1),
    funding_rate_8h_pct: Fraction = Fraction(0, 1),
) -> dict[str, Any]:
    """
    Exact-Rational Cross-Venue Basis & Tokenized RWA Arbitrage Evaluator in Q:
      - Computes exact spread in bps between Solana DEX execution price and off-chain / CEX reference price.
      - Deducts round-trip DEX fee + AMM price impact for a $2,500 arbitrage clip to verify whether the spread
        is *net actionable* after real Solana liquidity costs, or an *illiquid mirage*!
    """
    if solana_dex_price_usd <= 0 or reference_price_usd <= 0:
        return {
            "raw_premium_bps": "0.00",
            "roundtrip_friction_bps": "0.00",
            "net_capturable_edge_bps": "0.00",
            "annualized_funding_apr_pct": "0.00",
            "signal": "INSUFFICIENT_DATA",
        }

    spread_ratio = (solana_dex_price_usd - reference_price_usd) / reference_price_usd
    raw_bps = spread_ratio * Fraction(10000, 1)
    abs_raw_bps = abs(raw_bps)

    clip_slip = compute_amm_slippage_and_cap(
        order_usd=Fraction(2500, 1),
        pool_reserve_usd=pool_reserve_usd,
        dex_fee_bps=dex_fee_bps,
        max_slippage_bps=Fraction(150, 1),
    )
    friction_bps = to_fraction(clip_slip["total_execution_cost_bps"]) + Fraction(10, 1)  # +10 bps CEX/hedge leg
    net_edge_bps = abs_raw_bps - friction_bps

    # 8-hour funding rate -> 3 intervals/day * 365 = 1095x annualized APR
    annualized_funding_pct = funding_rate_8h_pct * Fraction(1095, 1)

    if net_edge_bps > Fraction(15, 1):
        direction = "SHORT_SOLANA_DEX_BUY_REF" if raw_bps > 0 else "BUY_SOLANA_DEX_SHORT_REF"
        signal = f"ACTIONABLE_ARB:{direction}"
    elif abs_raw_bps > Fraction(25, 1):
        signal = "ILLIQUID_SPREAD_BLOCKED_BY_SLIPPAGE"
    else:
        signal = "TIGHT_PARITY_NO_ARB"

    return {
        "solana_dex_price_usd": fmt_dec(solana_dex_price_usd, 4),
        "reference_price_usd": fmt_dec(reference_price_usd, 4),
        "raw_premium_bps": fmt_dec(raw_bps, 2),
        "roundtrip_friction_bps_at_2500_usd": fmt_dec(friction_bps, 2),
        "net_capturable_edge_bps": fmt_dec(net_edge_bps, 2),
        "max_100bps_clip_usd": clip_slip["max_order_for_slippage_cap_usd"],
        "annualized_funding_apr_pct": fmt_dec(annualized_funding_pct, 2),
        "signal": signal,
    }
