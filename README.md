# ⚖️ Kairo Q — Exact-Rational ($\mathbb{Q}$) Solana DEX Paper-Trading, Kelly Risk & Tokenized RWA Arbitrage Terminal (`v1.0.0`)

**Zero-Float Solana DEX OHLCV Strategy Backtester, Fractional Kelly Position Sizer, Tokenized Stocks (`xStocks` RWA) Parity Monitor & Solana Blinks (`sRFC 31`) Pre-Trade Risk Journal**

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-10b981.svg)](./LICENSE)
[![Data: Powered by CoinGecko API](https://img.shields.io/badge/Data-Powered_by_CoinGecko_API-8dc63f)](https://www.coingecko.com/en/api)
[![Network: Solana Mainnet-Beta + Blinks](https://img.shields.io/badge/Solana-Mainnet_%2B_SPL_Memo_v2_Blinks-9945ff)](https://solana.com)
[![Tests: 7/7 Passing](https://img.shields.io/badge/pytest-7%2F7_PASSED-0284c7)](./tests/test_kairo_q.py)

> **Superteam Earn × CoinGecko `Long Tail` Hackathon (`Trading & Financial Markets` Track):**
> `100%` of this standalone repository (`kairo-solana-trading`) was designed and built **from scratch starting December 8, 2026** (within the Dec 1 – Dec 15, 2026 build window) under the **Apache-2.0** license specifically for the **Trading & Financial Markets** lens: *"are the numbers right, and is the risk handled?"* Market, OHLCV, RWA & derivatives data are **[Powered by CoinGecko API](https://www.coingecko.com/en/api)**.
>
> - **🌐 Live Production Trading & Risk Terminal (`pro_analyst` active):** https://kairo-solana-trading-952479300704.europe-west1.run.app
> - **🎬 43-Second Live Mainnet Demo Video (1080p HD):** https://youtu.be/7w4d_OU-yCo
> - **⚡ Live Solana Actions Manifest (`sRFC 31`):** https://kairo-solana-trading-952479300704.europe-west1.run.app/actions.json
> - **🔗 Example Shareable Solana Risk Ticket Blink:** https://kairo-solana-trading-952479300704.europe-west1.run.app/ticket/SOL_USDC_ORCA

---

## 📸 Live Production Screenshots (Solana Mainnet + CoinGecko Analyst Pro)

### 1. Exact-$\mathbb{Q}$ 72-Candle Backtester, Fractional Kelly Position Sizer (`8.87%`) & Audited Execution Ledger
![Kairo Q Backtester & Kelly Risk Desk](./docs/kairo-backtest-kelly.png)

### 2. Solana Tokenized Stocks (`NVDAx`, `TSLAx`, `SPYx`, `AAPLx`) Parity vs. Global Reference & SOL Perpetual Funding Matrix
![Kairo Q Tokenized RWA Parity & SOL Perp Funding](./docs/kairo-rwa-perp-basis.png)

### 3. CoinGecko Pro Solana Liquidity Megafilter (`checks=good_gt_score`) & Exact Constant-Product Slippage Walls
![Kairo Q Megafilter & Slippage Walls](./docs/kairo-megafilter-slippage.png)

---

## 🎯 Why Kairo Q? ("Are the Numbers Right, and Is the Risk Handled?")

Most retail backtesters and crypto trading tools fail on Solana's long tail for three mathematical reasons:
1. **Zero-Slippage Fantasy Backtests:** Simulating candle closes without deducting real pool reserve depth (`Constant-Product AMM` $x \cdot y = k$ price impact), LP fees, and Solana L1 transaction fees turns illiquid mirages into fake paper profits.
2. **Oversized Ruin & SPL Freeze Honeypots:** Standard position sizers ignore empirical payoff odds (`Fractional Kelly`) and fail to inspect Solana's binary 82-byte `SPL Mint` header — risking capital on pools where `freezeAuthority` is active on-chain.
3. **Tokenized RWA Spread Mirages:** Tokenized equities on Solana (`NVDAx`, `TSLAx`, `SPYx`, `AAPLx`) often appear to trade at a `30–60 bps` spread against global CEX/off-chain venues, yet round-trip DEX slippage makes the net capturable edge negative.
4. **Silent IEEE-754 Float64 Drift:** Binary floating-point (`0.1 + 0.2 != 0.3`) accumulates rounding errors across multi-bar PnL and double-entry ledgers. **Kairo Q** executes every candle, AMM curve, Sharpe ratio (`math.isqrt` Newton-Raphson), and Kelly fraction in exact rationals $p/q \in \mathbb{Q}$ (`fractions.Fraction`) with an exact **`0/1` Pacioli accounting residual** while running a shadow `float64` ledger to expose intercepted binary drift!

---

## How Coingecko API is used

CoinGecko API is the live market, DEX candle, tokenized RWA, and derivatives backbone of **Kairo Q** ([`kairo_q/market_service.py`](./kairo_q/market_service.py)) — strictly proxied server-side (`x-cg-pro-api-key`) with `json.loads(..., parse_float=str)` so zero IEEE-754 floats ever touch our risk engine, and automatic fallback to public v3:

1. **Real Solana DEX Pool History & Execution Depth:**
   - **`GET /onchain/networks/solana/pools/{pool_address}/ohlcv/{timeframe}`**: Pulls real 72-candle Solana pool OHLCV history (`hour` or `15m`) to run deterministic paper-trading rules (`5/13 EMA + VWAP Trend`, `Rolling VWAP Mean Reversion`, `6-Bar Donchian Breakout`).
   - **`GET /onchain/networks/solana/pools/{pool_address}`**, **`GET /onchain/networks/solana/tokens/{mint}/pools`**, and **`GET /onchain/search/pools?network=solana`**: Resolves any ticker, mint, or pool address to its live USD reserve (`reserve_in_usd`) and 24h volume so every simulated trade deducts real Constant-Product slippage ($\Delta x / (R_{\text{quote}} + \Delta x)$) and auto-resizes orders that breach the trader's `Max Slippage Cap (bps)`.
2. **Tokenized Stocks & ETFs (`RWA`) Arbitrage Parity:**
   - **`GET /rwas/{id}/tickers`**: Compares live Solana tokenized equities (`NVDAx`, `TSLAx`, `SPYx`, `AAPLx` on Raydium/Orca) against the deepest global reference venues (`Binance`, `Kraken`, `Aero Slipstream`) and subtracts exact `$2,500` round-trip AMM friction to distinguish `ACTIONABLE_ARB` from `ILLIQUID_SPREAD_BLOCKED_BY_SLIPPAGE`.
3. **SOL Perpetual Funding & Cash-and-Carry Basis:**
   - **`GET /derivatives`** + **`GET /simple/price?ids=solana&precision=full`**: Tracks live SOL perpetual futures prices, 8-hour funding rates, Open Interest, Spot-Perp basis (`bps`), and implied annualized carry (`APR %`) across major derivatives venues.
4. **Solana Liquidity Screener:**
   - **`GET /onchain/pools/megafilter?networks=solana&checks=good_gt_score`**: Filters high-turnover Solana pools passing GeckoTerminal trust checks and computes exact `$5,000` price impact and `100-bps` maximum safe clip sizes.

---

## How Solana is used

Solana Mainnet-Beta powers both real-time counterparty risk gating and immutable on-chain pre-trade journaling ([`kairo_q/solana_codec.py`](./kairo_q/solana_codec.py) & [`kairo_q/app.py`](./kairo_q/app.py)):

1. **Live 82-Byte Binary `SPL Mint` & `Token-2022` Counterparty Gate (`getSlot` + `getAccountInfo`):**
   Before issuing any position-sizing ticket, Kairo Q reads the live Solana Mainnet `slot` and decodes the raw 82-byte binary `SPL Mint` C-struct (`Tokenkeg...` & `TokenzQd...`). If **`freezeAuthorityOption == 1`**, Kairo Q triggers a hard risk override (`BLOCKED_BY_SPL_FREEZE_AUTHORITY`) and forces recommended Kelly allocation to **`$0.00`** regardless of historical chart returns!
2. **Solana Actions & Blinks (`sRFC 31`) Pre-Trade Risk Tickets (`/actions.json` + `/api/actions/ticket`):**
   - Exposes full `sRFC 31` CORS headers (`X-Action-Version: 2.2`, `X-Blockchain-Ids: solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp`) and dynamic `600×600` SVG Quant Risk Cards (`/api/actions/card/{pool}.svg`).
   - Traders can share `/ticket/<pool_address>` on X/Dialect or connect **Phantom / Solflare** in the browser to sign an unsigned Legacy Transaction invoking **`SPL Memo v2` (`MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr`)** (`getLatestBlockhash`), stamping the Half-Kelly size, `100-bps` liquidity ceiling, Solana slot, and **RFC 6962 Merkle Root** of all backtest trades on-chain with zero token-transfer risk!

---

## 🚀 Quickstart (Run Locally in 60 Seconds)

```bash
git clone https://github.com/David-Porto-Baraldes/kairo-solana-trading.git
cd kairo-solana-trading

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Copy .env.example and optionally add your CoinGecko API key (falls back to public v3 if omitted)
cp .env.example .env

# Run deterministic unit & integration test suite (7/7 tests)
PYTHONPATH=. pytest -v

# Launch local Kairo Q terminal at http://127.0.0.1:8080
uvicorn kairo_q.app:app --host 127.0.0.1 --port 8080
```

---

## 📜 Attribution & Disclosure

- **Market, OHLCV, RWA & Derivatives Data Powered by [CoinGecko API](https://www.coingecko.com/en/api)**.
- All paper-trading returns, Constant-Product AMM slippage models, Fractional Kelly allocations, RFC 6962 Merkle audit roots, and RWA parity signals are independent deterministic calculations in $\mathbb{Q}$ by **Kairo Q** (not CoinGecko fields and not financial advice).
- Licensed under **Apache License 2.0** ([`LICENSE`](./LICENSE)).
