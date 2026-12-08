"""Server-side CoinGecko Analyst Pro + Solana Mainnet-Beta Market, OHLCV, RWA & Perp Basis Service."""

from __future__ import annotations

import json
import os
import time
from fractions import Fraction
from typing import Any

import httpx

from kairo_q.quant_math import (
    canonical_json,
    compute_amm_slippage_and_cap,
    compute_basis_and_rwa_spread,
    fmt_dec,
    run_exact_paper_backtest,
    to_fraction,
)
from kairo_q.solana_codec import (
    WRAPPED_SOL_MINT,
    decode_spl_mint_risk,
    is_valid_solana_pubkey,
    sha256_hex,
)

# Canonical liquid Solana DEX pools & Tokenized xStock RWA pools for instant 1-click presets
CURATED_SOLANA_POOLS: dict[str, dict[str, str]] = {
    "SOL_USDC_ORCA": {
        "pool_address": "Czfq3xZZDmsdGdUyrNLtRhGc47cXcZtLG4crryfu44zE",
        "label": "SOL / USDC (Orca Whirlpool)",
        "base_mint": WRAPPED_SOL_MINT,
        "category": "crypto_major",
    },
    "SOL_USDC_METEORA": {
        "pool_address": "5rCf1DM8LjKTw4YqhnoLcngyZYeNnQqztScTogYHAS6",
        "label": "SOL / USDC (Meteora DLMM)",
        "base_mint": WRAPPED_SOL_MINT,
        "category": "crypto_major",
    },
    "NVDAX_USDC_RAYDIUM": {
        "pool_address": "49iMatQtoyabsYAQc8GafVq6aeBFVDxSRH44oiatyyw6",
        "label": "NVDAx / USDC (Tokenized Nvidia RWA)",
        "base_mint": "Xsc9qvGR1efVDFGLrVsmkzv3qi45LTBjeUKSPmx9qEh",
        "rwa_id": "nvidia",
        "category": "tokenized_rwa",
    },
    "TSLAX_USDC_RAYDIUM": {
        "pool_address": "8aDaBQkTrS6HVMjyc6EZebgdiaXhLYGriDWKWWp1NpFF",
        "label": "TSLAx / USDC (Tokenized Tesla RWA)",
        "base_mint": "XsDoVfqeBukxuZHWhdvWHBhgEHjGNst4MLodqsJHzoB",
        "rwa_id": "tesla",
        "category": "tokenized_rwa",
    },
    "SPYX_USDC_RAYDIUM": {
        "pool_address": "6truu3rZuiB9rKQg4VYC3Dt3QwV7DgwGqXrYUcrvnDDE",
        "label": "SPYx / USDC (Tokenized S&P 500 ETF)",
        "base_mint": "XsoCS1TfEyfFhfvj8EtZ528L3CaKBDBRqRapnBbDF2W",
        "rwa_id": "spdr-s-p-500-etf-trust",
        "category": "tokenized_rwa",
    },
}

RWA_WATCHLIST = [
    {
        "rwa_id": "nvidia",
        "symbol": "NVDAx",
        "name": "Nvidia xStock (Solana)",
        "solana_mint": "Xsc9qvGR1efVDFGLrVsmkzv3qi45LTBjeUKSPmx9qEh",
        "pool_address": "49iMatQtoyabsYAQc8GafVq6aeBFVDxSRH44oiatyyw6",
    },
    {
        "rwa_id": "tesla",
        "symbol": "TSLAx",
        "name": "Tesla xStock (Solana)",
        "solana_mint": "XsDoVfqeBukxuZHWhdvWHBhgEHjGNst4MLodqsJHzoB",
        "pool_address": "8aDaBQkTrS6HVMjyc6EZebgdiaXhLYGriDWKWWp1NpFF",
    },
    {
        "rwa_id": "spdr-s-p-500-etf-trust",
        "symbol": "SPYx",
        "name": "S&P 500 ETF xStock (Solana)",
        "solana_mint": "XsoCS1TfEyfFhfvj8EtZ528L3CaKBDBRqRapnBbDF2W",
        "pool_address": "6truu3rZuiB9rKQg4VYC3Dt3QwV7DgwGqXrYUcrvnDDE",
    },
    {
        "rwa_id": "apple",
        "symbol": "AAPLx",
        "name": "Apple xStock (Solana)",
        "solana_mint": "XsbEhLAtcf6HdfpFZ5xEMdqW8nfAvcsP5bdudRLJzJp",
        "pool_address": "CKwJZwm7oj3nu4653N1EpDrqXbXAYXoPFiPeEnLouF8y",
    },
]


class KairoMarketService:
    """Zero-float CoinGecko API + Solana Mainnet RPC client with bounded TTL caching and strict key isolation."""

    def __init__(self) -> None:
        self.pro_key = os.getenv("COINGECKO_PRO_API_KEY", "").strip()
        self.demo_key = os.getenv("COINGECKO_DEMO_API_KEY", "").strip()
        self.solana_rpc_url = os.getenv("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com").strip()
        self._cache: dict[str, tuple[float, Any]] = {}
        self.cache_ttl_sec = 45.0

    @property
    def cg_tier(self) -> str:
        if self.pro_key:
            return "pro_analyst"
        if self.demo_key:
            return "demo"
        return "public_v3"

    def _cg_base_and_headers(self, use_pro: bool = True) -> tuple[str, dict[str, str]]:
        headers = {"Accept": "application/json", "User-Agent": "KairoQ-Solana-Trading/1.0"}
        if use_pro and self.pro_key:
            headers["x-cg-pro-api-key"] = self.pro_key
            return "https://pro-api.coingecko.com/api/v3", headers
        if self.demo_key:
            headers["x-cg-demo-api-key"] = self.demo_key
        return "https://api.coingecko.com/api/v3", headers

    async def cg_get(self, path: str, ttl: float | None = None) -> Any:
        """Fetch CoinGecko JSON using `parse_float=str` so zero IEEE-754 float64 enters our math engine."""
        now = time.monotonic()
        eff_ttl = self.cache_ttl_sec if ttl is None else ttl
        cached = self._cache.get(path)
        if cached and (now - cached[0]) < eff_ttl:
            return cached[1]

        base, headers = self._cg_base_and_headers(use_pro=True)
        async with httpx.AsyncClient(timeout=18.0) as client:
            resp = await client.get(f"{base}{path}", headers=headers)
            if resp.status_code in (401, 403, 429) and self.pro_key:
                # Graceful fallback to public CoinGecko v3 if Pro key expires after hackathon window
                pub_base, pub_headers = self._cg_base_and_headers(use_pro=False)
                resp = await client.get(f"{pub_base}{path}", headers=pub_headers)
            if resp.status_code != 200 and cached:
                return cached[1]
            resp.raise_for_status()
            parsed = json.loads(resp.text, parse_float=str)

        if len(self._cache) > 256:
            self._cache.clear()
        self._cache[path] = (now, parsed)
        return parsed

    async def solana_rpc(self, method: str, params: list[Any]) -> Any:
        payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.post(self.solana_rpc_url, json=payload)
            resp.raise_for_status()
            data = resp.json()
            if "error" in data:
                raise RuntimeError(f"Solana RPC error: {data['error']}")
            return data.get("result")

    async def get_solana_slot_and_mint_risk(self, mint_address: str) -> dict[str, Any]:
        slot_res = await self.solana_rpc("getSlot", [{"commitment": "confirmed"}])
        mint_info: dict[str, Any] = {
            "mint": mint_address,
            "mint_authority_active": False,
            "freeze_authority_active": False,
            "is_token_2022": False,
            "has_token2022_transfer_extensions": False,
            "verified_onchain": False,
        }
        if is_valid_solana_pubkey(mint_address):
            acc = await self.solana_rpc(
                "getAccountInfo",
                [mint_address, {"encoding": "base64", "commitment": "confirmed"}],
            )
            val = (acc or {}).get("value")
            if val and isinstance(val.get("data"), list) and val["data"]:
                decoded = decode_spl_mint_risk(val["data"][0], owner_program=val.get("owner", ""))
                mint_info.update(decoded)
                mint_info["verified_onchain"] = True
        return {"solana_slot": int(slot_res or 0), "mint_risk": mint_info}

    async def get_latest_blockhash(self) -> str:
        res = await self.solana_rpc("getLatestBlockhash", [{"commitment": "confirmed"}])
        return res["value"]["blockhash"]

    async def resolve_pool(self, query: str) -> dict[str, Any]:
        """Resolve a preset key, Solana pool address, token symbol, or token mint to a live Solana DEX pool."""
        q = (query or "").strip()
        if not q or q.upper() in CURATED_SOLANA_POOLS:
            preset = CURATED_SOLANA_POOLS.get(q.upper(), CURATED_SOLANA_POOLS["SOL_USDC_ORCA"])
            pool_addr = preset["pool_address"]
        elif is_valid_solana_pubkey(q):
            # Could be either a pool address or a token mint address: probe pool endpoint first
            try:
                p_data = await self.cg_get(f"/onchain/networks/solana/pools/{q}")
                if p_data.get("data", {}).get("attributes", {}).get("address"):
                    return self._normalize_pool_obj(p_data["data"])
            except Exception:
                pass
            # Treat as token mint and pick highest-liquidity top pool
            t_pools = await self.cg_get(f"/onchain/networks/solana/tokens/{q}/pools?page=1")
            pools_list = t_pools.get("data", [])
            if not pools_list:
                raise ValueError(f"No active Solana DEX pools found on CoinGecko for address {q}")
            best = max(
                pools_list,
                key=lambda item: to_fraction(item.get("attributes", {}).get("reserve_in_usd", "0")),
            )
            return self._normalize_pool_obj(best)
        else:
            # Human ticker/name search on Solana pools
            sp = await self.cg_get(f"/onchain/search/pools?query={q}&network=solana")
            candidates = sp.get("data", [])
            if not candidates:
                raise ValueError(f"No Solana DEX pool found matching {q!r}")
            # Rank by combined liquidity + 24h volume so traders land on the deepest canonical venue
            best = max(
                candidates[:10],
                key=lambda item: (
                    to_fraction(item.get("attributes", {}).get("reserve_in_usd", "0"))
                    + to_fraction(item.get("attributes", {}).get("volume_usd", {}).get("h24", "0"))
                ),
            )
            pool_addr = best["attributes"]["address"]

        p_detail = await self.cg_get(f"/onchain/networks/solana/pools/{pool_addr}")
        return self._normalize_pool_obj(p_detail["data"])

    def _normalize_pool_obj(self, data_obj: dict[str, Any]) -> dict[str, Any]:
        attr = data_obj.get("attributes", {})
        rel = data_obj.get("relationships", {})
        base_id = rel.get("base_token", {}).get("data", {}).get("id", "")
        quote_id = rel.get("quote_token", {}).get("data", {}).get("id", "")
        dex_id = rel.get("dex", {}).get("data", {}).get("id", "solana-dex")
        base_mint = base_id.replace("solana_", "", 1) if base_id.startswith("solana_") else base_id
        quote_mint = quote_id.replace("solana_", "", 1) if quote_id.startswith("solana_") else quote_id

        reserve_q = to_fraction(attr.get("reserve_in_usd"), Fraction(0, 1))
        vol24_q = to_fraction((attr.get("volume_usd") or {}).get("h24"), Fraction(0, 1))
        price_q = to_fraction(attr.get("base_token_price_usd"), Fraction(0, 1))
        chg24 = to_fraction((attr.get("price_change_percentage") or {}).get("h24"), Fraction(0, 1))

        return {
            "pool_address": attr.get("address", ""),
            "name": attr.get("name", "Unknown / Pool"),
            "dex": dex_id,
            "base_mint": base_mint,
            "quote_mint": quote_mint,
            "base_price_usd": fmt_dec(price_q, 6),
            "reserve_usd": fmt_dec(reserve_q, 2),
            "volume_24h_usd": fmt_dec(vol24_q, 2),
            "price_change_24h_pct": fmt_dec(chg24, 2),
            "_reserve_q": reserve_q,
            "_price_q": price_q,
        }

    async def scan_solana_megafilter(self) -> list[dict[str, Any]]:
        """Run CoinGecko Pro `/onchain/pools/megafilter` with `checks=good_gt_score` & liquidity floors."""
        data = await self.cg_get(
            "/onchain/pools/megafilter?networks=solana&checks=good_gt_score"
            "&reserve_in_usd_min=50000&h24_volume_usd_min=25000&sort=h24_volume_usd_desc&page=1"
        )
        rows: list[dict[str, Any]] = []
        for item in (data.get("data") or [])[:10]:
            norm = self._normalize_pool_obj(item)
            vol_q = to_fraction(norm["volume_24h_usd"])
            res_q = norm["_reserve_q"]
            turnover_q = (vol_q / res_q) if res_q > 0 else Fraction(0, 1)
            slip_5k = compute_amm_slippage_and_cap(
                order_usd=Fraction(5000, 1),
                pool_reserve_usd=res_q,
                dex_fee_bps=Fraction(30, 1),
                max_slippage_bps=Fraction(100, 1),
            )
            rows.append(
                {
                    "pool_address": norm["pool_address"],
                    "name": norm["name"],
                    "dex": norm["dex"],
                    "base_mint": norm["base_mint"],
                    "base_price_usd": norm["base_price_usd"],
                    "reserve_usd": norm["reserve_usd"],
                    "volume_24h_usd": norm["volume_24h_usd"],
                    "price_change_24h_pct": norm["price_change_24h_pct"],
                    "capital_efficiency_24h_x": fmt_dec(turnover_q, 2),
                    "impact_bps_at_5k_usd": slip_5k["price_impact_bps"],
                    "max_order_100bps_usd": slip_5k["max_order_for_slippage_cap_usd"],
                }
            )
        return rows

    async def scan_rwa_and_perp_basis(self) -> dict[str, Any]:
        """
        Monitor 1) Tokenized Stocks & ETFs on Solana (`/rwas/{id}/tickers` + Solana pool reserves)
        and 2) SOL Perpetual Funding & Spot-Perp Basis (`/derivatives` + `/simple/price`).
        """
        # 1. SOL Perp Funding & Basis
        spot_data = await self.cg_get("/simple/price?ids=solana&vs_currencies=usd&precision=full")
        sol_spot_q = to_fraction((spot_data.get("solana") or {}).get("usd"), Fraction(0, 1))
        derivs = await self.cg_get("/derivatives", ttl=60.0)
        sol_perps: list[dict[str, Any]] = []
        if isinstance(derivs, list):
            for d in derivs:
                sym = str(d.get("symbol", "")).upper()
                if d.get("contract_type") == "perpetual" and (
                    sym in ("SOLUSDT", "SOL_USDT", "SOL-USDT", "SOL-USDT-SWAP", "SOLUSD_PERP")
                ):
                    p_price = to_fraction(d.get("price"))
                    f_rate = to_fraction(d.get("funding_rate"))  # percentage per 8h interval in CG derivatives
                    oi_usd = to_fraction(d.get("open_interest"))
                    if p_price > 0 and sol_spot_q > 0:
                        basis_bps = ((p_price - sol_spot_q) / sol_spot_q) * Fraction(10000, 1)
                        # CoinGecko funding_rate is already in % (e.g., 0.0058 = 0.0058% per 8h -> * 3 * 365 = 6.35% APR)
                        apr_pct = f_rate * Fraction(1095, 1)
                        sol_perps.append(
                            {
                                "venue": d.get("market", "Unknown"),
                                "symbol": sym,
                                "perp_price_usd": fmt_dec(p_price, 4),
                                "sol_spot_usd": fmt_dec(sol_spot_q, 4),
                                "basis_spread_bps": fmt_dec(basis_bps, 2),
                                "funding_8h_pct": fmt_dec(f_rate, 5),
                                "implied_annual_carry_pct": fmt_dec(apr_pct, 2),
                                "open_interest_usd": fmt_dec(oi_usd, 0),
                            }
                        )
                if len(sol_perps) >= 5:
                    break

        # 2. Tokenized RWA Equity / ETF Parity on Solana vs Global Reference Venue
        rwa_rows: list[dict[str, Any]] = []
        for item in RWA_WATCHLIST:
            try:
                t_data = await self.cg_get(f"/rwas/{item['rwa_id']}/tickers", ttl=60.0)
                p_data = await self.cg_get(f"/onchain/networks/solana/pools/{item['pool_address']}", ttl=60.0)
                pool_norm = self._normalize_pool_obj(p_data["data"])
                sol_price_q = pool_norm["_price_q"]
                res_q = pool_norm["_reserve_q"]

                # Compute volume-weighted or deepest CEX/non-Solana reference price from /rwas/{id}/tickers
                tickers = t_data.get("tickers") or []
                ref_candidates: list[tuple[Fraction, Fraction, str]] = []
                for tk in tickers:
                    usd_p = to_fraction((tk.get("converted_last") or {}).get("usd"))
                    usd_v = to_fraction((tk.get("converted_volume") or {}).get("usd"))
                    m_name = (tk.get("market") or {}).get("name", "Global Venue")
                    base_tok = str(tk.get("base", ""))
                    if usd_p > 0 and usd_v > 0 and base_tok.upper() != item["solana_mint"].upper():
                        ref_candidates.append((usd_v, usd_p, m_name))

                if ref_candidates:
                    ref_candidates.sort(key=lambda x: x[0], reverse=True)
                    top_vol, ref_price_q, ref_venue = ref_candidates[0]
                else:
                    ref_price_q = sol_price_q
                    ref_venue = "Solana Median"

                arb = compute_basis_and_rwa_spread(
                    solana_dex_price_usd=sol_price_q,
                    reference_price_usd=ref_price_q,
                    pool_reserve_usd=res_q,
                    dex_fee_bps=Fraction(30, 1),
                )
                rwa_rows.append(
                    {
                        "symbol": item["symbol"],
                        "name": item["name"],
                        "rwa_id": item["rwa_id"],
                        "solana_mint": item["solana_mint"],
                        "pool_address": item["pool_address"],
                        "dex": pool_norm["dex"],
                        "pool_reserve_usd": pool_norm["reserve_usd"],
                        "reference_venue": ref_venue,
                        **arb,
                    }
                )
            except Exception:
                continue

        return {
            "coingecko_tier": self.cg_tier,
            "sol_spot_usd": fmt_dec(sol_spot_q, 4),
            "sol_perp_funding_matrix": sol_perps,
            "solana_rwa_parity_matrix": rwa_rows,
        }

    async def execute_full_quant_simulation(
        self,
        *,
        query: str = "SOL_USDC_ORCA",
        strategy: str = "vwap_reversion",
        timeframe: str = "hour",
        initial_capital_usd: str = "10000",
        allocation_pct: str = "25",
        dex_fee_bps: str = "30",
        max_slippage_bps: str = "100",
        stop_loss_bps: str = "350",
        take_profit_bps: str = "600",
    ) -> dict[str, Any]:
        """Run end-to-end exact-Q OHLCV backtest + live Solana Mint binary risk audit + Kelly trade ticket."""
        pool = await self.resolve_pool(query)
        tf = "minute" if timeframe == "minute" else "hour"
        agg = "15" if tf == "minute" else "1"
        ohlcv_resp = await self.cg_get(
            f"/onchain/networks/solana/pools/{pool['pool_address']}/ohlcv/{tf}"
            f"?aggregate={agg}&limit=72&currency=usd"
        )
        ohlcv_list = ((ohlcv_resp.get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []

        onchain = await self.get_solana_slot_and_mint_risk(pool["base_mint"])
        mint_risk = onchain["mint_risk"]

        bt = run_exact_paper_backtest(
            raw_bars=ohlcv_list,
            strategy=strategy,
            initial_capital_usd=max(Fraction(100, 1), to_fraction(initial_capital_usd, Fraction(10000, 1))),
            allocation_pct=min(Fraction(95, 100), max(Fraction(1, 100), to_fraction(allocation_pct, Fraction(25, 100)) / Fraction(100, 1))),
            pool_reserve_usd=max(Fraction(1000, 1), pool["_reserve_q"]),
            dex_fee_bps=max(Fraction(1, 1), to_fraction(dex_fee_bps, Fraction(30, 1))),
            max_slippage_bps=max(Fraction(5, 1), to_fraction(max_slippage_bps, Fraction(100, 1))),
            stop_loss_bps=max(Fraction(20, 1), to_fraction(stop_loss_bps, Fraction(350, 1))),
            take_profit_bps=max(Fraction(30, 1), to_fraction(take_profit_bps, Fraction(600, 1))),
        )

        # Hard Counterparty Override: if SPL Freeze Authority is active on Solana Mainnet, force sizing to 0!
        risk_flags: list[str] = []
        if mint_risk.get("freeze_authority_active"):
            risk_flags.append("CRITICAL_SPL_FREEZE_AUTHORITY_ACTIVE: Position size overridden to $0.00 (Honeypot Guard)")
            bt["live_execution_ticket"]["recommended_order_usd"] = "0.00"
            bt["kelly_sizing"]["sizing_regime"] = "BLOCKED_BY_SPL_FREEZE_AUTHORITY"
        if mint_risk.get("mint_authority_active") and pool["base_mint"] != WRAPPED_SOL_MINT:
            risk_flags.append("ADVISORY_SPL_MINT_AUTHORITY_ACTIVE: Supply dilution authority is enabled on-chain")
        if pool["_reserve_q"] < Fraction(25000, 1):
            risk_flags.append("THIN_POOL_LIQUIDITY_WARNING: Total DEX reserve is under $25,000 USD")
        if not risk_flags:
            risk_flags.append("CLEAR_ONCHAIN_COUNTERPARTY: SPL Freeze Authority disabled & liquidity verified")

        pool_public = {k: v for k, v in pool.items() if not k.startswith("_")}
        attestation_core = {
            "protocol": "KAIRO-Q-TRADING-TICKET-v1",
            "pool_address": pool_public["pool_address"],
            "pair": pool_public["name"],
            "solana_slot": onchain["solana_slot"],
            "strategy": bt["strategy"],
            "merkle_root_rfc6962": bt["merkle_root_rfc6962"],
            "recommended_half_kelly_pct": bt["kelly_sizing"]["recommended_half_kelly_pct"],
            "recommended_order_usd": bt["live_execution_ticket"]["recommended_order_usd"],
        }
        ticket_digest = sha256_hex(canonical_json(attestation_core))

        return {
            "attribution": {
                "data_provider": "Data Powered by CoinGecko API",
                "provider_url": "https://www.coingecko.com/en/api",
                "coingecko_tier": self.cg_tier,
                "methodology_disclosure": (
                    "All backtest returns, Constant-Product slippage curves, Kelly fractions, and risk verdicts "
                    "are deterministic exact-rational (Q) calculations by Kairo Q, not CoinGecko fields or financial advice."
                ),
            },
            "pool": pool_public,
            "solana_onchain": {
                "slot": onchain["solana_slot"],
                "mint_risk": mint_risk,
                "risk_flags": risk_flags,
            },
            "backtest": bt,
            "attestation": {
                **attestation_core,
                "sha256_digest": ticket_digest,
                "memo_string": (
                    f"KAIRO-Q/v1|{pool_public['name']}|{bt['strategy']}|"
                    f"kelly:{bt['kelly_sizing']['recommended_half_kelly_pct']}%|"
                    f"max100bps:${bt['live_execution_ticket']['slippage_audit']['max_order_for_slippage_cap_usd']}|"
                    f"slot:{onchain['solana_slot']}|merkle:{bt['merkle_root_rfc6962'][:16]}"
                ),
            },
        }
