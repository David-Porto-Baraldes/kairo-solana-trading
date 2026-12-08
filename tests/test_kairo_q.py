"""Comprehensive Unit & Integration Tests for Kairo Q Exact-Rational (Q) Trading & Risk Engine."""

from __future__ import annotations

import base64
import pathlib
import struct
from fractions import Fraction
from typing import Any

from fastapi.testclient import TestClient

from kairo_q.app import SOLANA_MAINNET_CAIP2, app, service
from kairo_q.quant_math import (
    compute_amm_slippage_and_cap,
    compute_basis_and_rwa_spread,
    compute_fractional_kelly,
    rfc6962_merkle_root,
    run_exact_paper_backtest,
    to_fraction,
)
from kairo_q.solana_codec import (
    SPL_MEMO_PROGRAM_ID,
    SPL_TOKEN_PROGRAM_ID,
    b58decode_32,
    b58encode,
    build_unsigned_trade_journal_transaction,
    decode_spl_mint_risk,
)


def _synthetic_ohlcv() -> list[list[Any]]:
    """Deterministic 24-bar mean-reverting + breakout OHLCV series."""
    prices = [
        "100.00", "100.20", "100.10", "100.30", "100.00", "99.90",
        "98.40", "98.10", "99.50", "100.60", "101.20", "100.80",
        "99.00", "98.20", "99.80", "100.90", "101.80", "102.40",
        "101.10", "99.40", "98.50", "100.20", "101.10", "101.50",
    ]
    bars: list[list[Any]] = []
    base_ts = 1796700000
    for i, p in enumerate(prices):
        pf = to_fraction(p)
        bars.append([
            base_ts + i * 3600,
            str(pf),
            str(pf + Fraction(4, 10)),
            str(pf - Fraction(4, 10)),
            str(pf),
            "125000.50",
        ])
    return bars


def _build_raw_spl_mint(*, mint_active: bool = False, freeze_active: bool = False, decimals: int = 6) -> str:
    auth = bytes([7] * 32)
    raw = (
        struct.pack("<I", 1 if mint_active else 0)
        + auth
        + struct.pack("<Q", 1_000_000_000_000)
        + bytes([decimals, 1])
        + struct.pack("<I", 1 if freeze_active else 0)
        + auth
    )
    assert len(raw) == 82
    return base64.b64encode(raw).decode("ascii")


def test_exact_rational_eliminates_float_drift_and_balances_pacioli_residual() -> None:
    assert to_fraction("0.1") + to_fraction("0.2") == Fraction(3, 10)
    bt = run_exact_paper_backtest(
        raw_bars=_synthetic_ohlcv(),
        strategy="vwap_reversion",
        initial_capital_usd=Fraction(10000, 1),
        allocation_pct=Fraction(25, 100),
        pool_reserve_usd=Fraction(1_000_000, 1),
        dex_fee_bps=Fraction(30, 1),
        max_slippage_bps=Fraction(100, 1),
    )
    assert bt["pacioli_accounting_residual_q"] == "0/1"
    assert bt["total_trades"] >= 2
    assert len(bt["merkle_root_rfc6962"]) == 64


def test_constant_product_slippage_and_auto_resize_guard() -> None:
    # Total pool reserve $20,000 -> quote reserve $10,000.
    # Order of $1,000 -> impact = 1000 / 11000 = 909.09 bps (> 100 bps cap)
    slip = compute_amm_slippage_and_cap(
        order_usd=Fraction(1000, 1),
        pool_reserve_usd=Fraction(20000, 1),
        dex_fee_bps=Fraction(30, 1),
        max_slippage_bps=Fraction(100, 1),
    )
    assert slip["exceeds_slippage_cap"] is True
    # Max safe order for s = 1% (0.01) on R_q = $10,000 is 10000 * 0.01 / 0.99 = $101.01
    assert slip["max_order_for_slippage_cap_usd"] == "101.01"

    bt_thin = run_exact_paper_backtest(
        raw_bars=_synthetic_ohlcv(),
        strategy="vwap_reversion",
        initial_capital_usd=Fraction(10000, 1),
        allocation_pct=Fraction(50, 100),  # Requests $5,000 into a $20,000 pool -> must auto-resize!
        pool_reserve_usd=Fraction(20000, 1),
        max_slippage_bps=Fraction(100, 1),
    )
    assert bt_thin["slippage_guard_auto_resizes"] >= 1


def test_fractional_kelly_positive_and_negative_expectancy() -> None:
    pos = compute_fractional_kelly(
        wins=[Fraction(4, 100), Fraction(5, 100), Fraction(3, 100)],
        losses=[Fraction(-2, 100)],
        kelly_fraction_multiplier=Fraction(1, 2),
        hard_cap_pct=Fraction(25, 100),
    )
    assert pos["edge_positive"] is True
    assert pos["win_rate_q"] == "3/4"
    assert float(pos["recommended_half_kelly_pct"]) > 0.0

    neg = compute_fractional_kelly(
        wins=[Fraction(1, 100)],
        losses=[Fraction(-5, 100), Fraction(-4, 100), Fraction(-6, 100)],
    )
    assert neg["edge_positive"] is False
    assert neg["recommended_half_kelly_pct"] == "0.00"
    assert neg["sizing_regime"] == "NEGATIVE_EXPECTANCY_ZERO_SIZE"

    # Zero-trade flat series must also run cleanly without KeyError
    flat_bars = [[1796700000 + i * 3600, "100", "100", "100", "100", "50000"] for i in range(12)]
    bt_flat = run_exact_paper_backtest(raw_bars=flat_bars, strategy="ema_momentum")
    assert bt_flat["total_trades"] == 0
    assert bt_flat["kelly_sizing"]["sizing_regime"] == "NO_TRADES_HOLD_CASH"


def test_rwa_basis_distinguishes_actionable_arb_from_illiquid_mirage() -> None:
    # Deep pool ($2,000,000 reserve) with 1.2% spread (120 bps) -> actionable after ~52.5 bps friction
    deep = compute_basis_and_rwa_spread(
        solana_dex_price_usd=Fraction("132.00"),
        reference_price_usd=Fraction("130.40"),
        pool_reserve_usd=Fraction(2_000_000, 1),
        dex_fee_bps=Fraction(30, 1),
    )
    assert deep["signal"].startswith("ACTIONABLE_ARB:")

    # Thin pool ($8,000 reserve -> $4,000 quote) with 2% spread (200 bps): $2,500 clip causes >3800 bps impact!
    mirage = compute_basis_and_rwa_spread(
        solana_dex_price_usd=Fraction("133.00"),
        reference_price_usd=Fraction("130.40"),
        pool_reserve_usd=Fraction(8_000, 1),
        dex_fee_bps=Fraction(30, 1),
    )
    assert mirage["signal"] == "ILLIQUID_SPREAD_BLOCKED_BY_SLIPPAGE"


def test_solana_spl_mint_decoder_and_memo_blink_transaction() -> None:
    b64_freeze = _build_raw_spl_mint(mint_active=False, freeze_active=True, decimals=9)
    dec = decode_spl_mint_risk(b64_freeze, SPL_TOKEN_PROGRAM_ID)
    assert dec["freeze_authority_active"] is True
    assert dec["mint_authority_active"] is False
    assert dec["decimals"] == 9

    payer = b58encode(bytes([11] * 32))
    blockhash = b58encode(bytes([22] * 32))
    tx_b64 = build_unsigned_trade_journal_transaction(
        fee_payer_pubkey=payer,
        recent_blockhash=blockhash,
        memo_text="KAIRO-Q/v1|SOL/USDC|kelly:18.50%|merkle:abcd1234",
    )
    wire = base64.b64decode(tx_b64)
    # 1 signature slot + 64 zero signature bytes + 3-byte header
    assert wire[0] == 1
    assert wire[1:65] == b"\x00" * 64
    assert b58decode_32(SPL_MEMO_PROGRAM_ID) in wire


def test_fastapi_endpoints_solana_actions_cors_and_freeze_override(monkeypatch) -> None:
    async def fake_resolve_pool(query: str) -> dict[str, Any]:
        return {
            "pool_address": "Czfq3xZZDmsdGdUyrNLtRhGc47cXcZtLG4crryfu44zE",
            "name": "TEST / USDC",
            "dex": "orca",
            "base_mint": b58encode(bytes([9] * 32)),
            "quote_mint": b58encode(bytes([8] * 32)),
            "base_price_usd": "101.500000",
            "reserve_usd": "1500000.00",
            "volume_24h_usd": "4200000.00",
            "price_change_24h_pct": "2.15",
            "_reserve_q": Fraction(1_500_000, 1),
            "_price_q": Fraction("101.50"),
        }

    async def fake_cg_get(path: str, ttl: float | None = None) -> Any:
        return {"data": {"attributes": {"ohlcv_list": _synthetic_ohlcv()}}}

    async def fake_slot_and_risk(mint: str) -> dict[str, Any]:
        return {
            "solana_slot": 402123456,
            "mint_risk": {
                "mint": mint,
                "freeze_authority_active": True,  # Should trigger hard $0.00 Kelly override!
                "mint_authority_active": False,
                "verified_onchain": True,
            },
        }

    async def fake_blockhash() -> str:
        return b58encode(bytes([33] * 32))

    monkeypatch.setattr(service, "resolve_pool", fake_resolve_pool)
    monkeypatch.setattr(service, "cg_get", fake_cg_get)
    monkeypatch.setattr(service, "get_solana_slot_and_mint_risk", fake_slot_and_risk)
    monkeypatch.setattr(service, "get_latest_blockhash", fake_blockhash)

    client = TestClient(app)
    h = client.get("/api/health")
    assert h.status_code == 200
    assert "CoinGecko" in h.json()["attribution"]

    # Verify Solana Actions manifest & sRFC 31 headers
    act = client.get("/actions.json")
    assert act.status_code == 200
    assert act.headers["access-control-allow-origin"] == "*"
    assert act.headers["x-blockchain-ids"] == SOLANA_MAINNET_CAIP2

    # Verify freeze authority hard override to $0.00 recommended order
    sim = client.post("/api/v1/simulate", json={"query": "TEST", "strategy": "vwap_reversion"})
    assert sim.status_code == 200
    s_json = sim.json()
    assert s_json["backtest"]["live_execution_ticket"]["recommended_order_usd"] == "0.00"
    assert s_json["backtest"]["kelly_sizing"]["sizing_regime"] == "BLOCKED_BY_SPL_FREEZE_AUTHORITY"

    # Verify Solana Action GET + POST transaction builder
    get_tk = client.get("/api/actions/ticket?pool=TEST")
    assert get_tk.status_code == 200
    assert get_tk.json()["type"] == "action"

    payer = b58encode(bytes([44] * 32))
    post_tk = client.post("/api/actions/ticket?pool=TEST", json={"account": payer})
    assert post_tk.status_code == 200
    assert len(post_tk.json()["transaction"]) > 80


def test_zero_secret_leak_in_repository() -> None:
    repo_root = pathlib.Path(__file__).resolve().parents[1]
    forbidden = ("CG-" + "jtXYqJ14", "ATATT3x" + "FfGF0", "PRIVATE " + "KEY-----")
    for p in repo_root.rglob("*"):
        if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts:
            text = p.read_text(encoding="utf-8", errors="ignore")
            for tok in forbidden:
                assert tok not in text, f"Secret pattern leaked in {p.name}"
