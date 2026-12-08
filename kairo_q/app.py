"""FastAPI Application + Solana Actions & Blinks (`sRFC 31`) Server for Kairo Q Trading & Risk Terminal."""

from __future__ import annotations

import html
import pathlib
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from kairo_q import __version__
from kairo_q.market_service import CURATED_SOLANA_POOLS, KairoMarketService
from kairo_q.solana_codec import build_unsigned_trade_journal_transaction, is_valid_solana_pubkey

SOLANA_MAINNET_CAIP2 = "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp"
ACTIONS_CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET,POST,PUT,OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization, Content-Encoding, Accept-Encoding, X-Accept-Action-Version, X-Accept-Blockchain-Ids",
    "Access-Control-Expose-Headers": "X-Action-Version, X-Blockchain-Ids",
    "X-Action-Version": "2.2",
    "X-Blockchain-Ids": SOLANA_MAINNET_CAIP2,
}

STATIC_DIR = pathlib.Path(__file__).resolve().parent / "static"
service = KairoMarketService()

app = FastAPI(
    title="Kairo Q — Solana DEX & Tokenized RWA Quant Risk Terminal",
    version=__version__,
    description="Zero-Float Exact-Rational (Q) OHLCV Paper-Trading Backtester, Kelly Sizer, RWA Basis Monitor & Solana Blinks Trade Journal",
)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class SimulationRequest(BaseModel):
    query: str = Field(default="SOL_USDC_ORCA", description="Preset ID, Solana pool address, token symbol, or mint")
    strategy: str = Field(default="ema_momentum", description="ema_momentum | vwap_reversion | donchian_breakout")
    timeframe: str = Field(default="hour", description="hour | minute")
    initial_capital_usd: str = Field(default="10000")
    allocation_pct: str = Field(default="25")
    dex_fee_bps: str = Field(default="30")
    max_slippage_bps: str = Field(default="100")
    stop_loss_bps: str = Field(default="350")
    take_profit_bps: str = Field(default="600")


class ActionPostBody(BaseModel):
    account: str


@app.get("/", response_class=HTMLResponse)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/ticket/{pool_or_preset}", response_class=HTMLResponse)
async def shareable_ticket_page(pool_or_preset: str) -> FileResponse:
    """Shareable Solana Blink URL (`/ticket/<pool_or_preset>`) mapped by `/actions.json`."""
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "kairo-q-solana-trading",
        "version": __version__,
        "coingecko_tier": service.cg_tier,
        "presets": list(CURATED_SOLANA_POOLS.keys()),
        "attribution": "Data Powered by CoinGecko API (https://www.coingecko.com/en/api)",
    }


@app.post("/api/v1/simulate")
async def api_simulate(req: SimulationRequest) -> dict[str, Any]:
    try:
        return await service.execute_full_quant_simulation(
            query=req.query,
            strategy=req.strategy,
            timeframe=req.timeframe,
            initial_capital_usd=req.initial_capital_usd,
            allocation_pct=req.allocation_pct,
            dex_fee_bps=req.dex_fee_bps,
            max_slippage_bps=req.max_slippage_bps,
            stop_loss_bps=req.stop_loss_bps,
            take_profit_bps=req.take_profit_bps,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Upstream market/RPC error: {exc}") from exc


@app.get("/api/v1/megafilter")
async def api_megafilter() -> dict[str, Any]:
    try:
        pools = await service.scan_solana_megafilter()
        return {
            "coingecko_tier": service.cg_tier,
            "attribution": "Data Powered by CoinGecko API",
            "count": len(pools),
            "pools": pools,
        }
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Megafilter scan error: {exc}") from exc


@app.get("/api/v1/rwa-basis")
async def api_rwa_basis() -> dict[str, Any]:
    try:
        return await service.scan_rwa_and_perp_basis()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"RWA & Perp basis scan error: {exc}") from exc


# --- Solana Actions & Blinks (`sRFC 31`) Endpoints ---


@app.options("/actions.json")
@app.options("/api/actions/ticket")
async def actions_options() -> Response:
    return Response(status_code=204, headers=ACTIONS_CORS_HEADERS)


@app.get("/actions.json")
async def actions_manifest() -> JSONResponse:
    manifest = {
        "rules": [
            {"pathPattern": "/ticket/*", "apiPath": "/api/actions/ticket?pool=*"},
            {"pathPattern": "/api/actions/**", "apiPath": "/api/actions/**"},
        ]
    }
    return JSONResponse(content=manifest, headers=ACTIONS_CORS_HEADERS)


@app.get("/api/actions/card/{pool_query}.svg")
async def action_svg_card(
    pool_query: str,
    strategy: str = Query(default="ema_momentum"),
) -> Response:
    """Dynamic 600x600 SVG Quant Risk & Kelly Sizing Card for Solana Blink clients."""
    try:
        sim = await service.execute_full_quant_simulation(query=pool_query, strategy=strategy)
        pair = html.escape(sim["pool"]["name"])
        dex = html.escape(sim["pool"]["dex"].upper())
        price = html.escape(sim["pool"]["base_price_usd"])
        reserve = html.escape(sim["pool"]["reserve_usd"])
        ret = html.escape(sim["backtest"]["total_return_pct"])
        dd = html.escape(sim["backtest"]["max_drawdown_pct"])
        kelly = html.escape(sim["backtest"]["kelly_sizing"]["recommended_half_kelly_pct"])
        max_clip = html.escape(sim["backtest"]["live_execution_ticket"]["slippage_audit"]["max_order_for_slippage_cap_usd"])
        merkle = html.escape(sim["backtest"]["merkle_root_rfc6962"][:20])
        slot = sim["solana_onchain"]["slot"]
    except Exception:
        pair, dex, price, reserve = html.escape(pool_query[:22]), "SOLANA DEX", "N/A", "N/A"
        ret, dd, kelly, max_clip, merkle, slot = "0.00", "0.00", "0.00", "0.00", "unavailable", 0

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="600" height="600" viewBox="0 0 600 600">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#070b14"/>
      <stop offset="100%" stop-color="#101b33"/>
    </linearGradient>
  </defs>
  <rect width="600" height="600" rx="28" fill="url(#bg)" stroke="#1e293b" stroke-width="3"/>
  <text x="38" y="54" fill="#38bdf8" font-family="monospace" font-size="16" font-weight="bold">KAIRO Q · EXACT-RATIONAL (Q) RISK TICKET</text>
  <text x="38" y="96" fill="#f8fafc" font-family="sans-serif" font-size="30" font-weight="bold">{pair}</text>
  <text x="38" y="126" fill="#94a3b8" font-family="monospace" font-size="15">Venue: {dex} · Spot: ${price} · Reserve: ${reserve}</text>

  <rect x="38" y="154" width="250" height="110" rx="14" fill="#0f172a" stroke="#334155"/>
  <text x="56" y="184" fill="#94a3b8" font-family="sans-serif" font-size="14">Half-Kelly Optimal Size</text>
  <text x="56" y="232" fill="#10b981" font-family="monospace" font-size="34" font-weight="bold">{kelly}%</text>

  <rect x="312" y="154" width="250" height="110" rx="14" fill="#0f172a" stroke="#334155"/>
  <text x="330" y="184" fill="#94a3b8" font-family="sans-serif" font-size="14">Max 100-bps Slippage Clip</text>
  <text x="330" y="232" fill="#f59e0b" font-family="monospace" font-size="28" font-weight="bold">${max_clip}</text>

  <rect x="38" y="284" width="524" height="130" rx="14" fill="#0f172a" stroke="#334155"/>
  <text x="56" y="316" fill="#cbd5e1" font-family="monospace" font-size="15">72-Bar Net Return (after AMM slippage + fees): {ret}%</text>
  <text x="56" y="348" fill="#cbd5e1" font-family="monospace" font-size="15">Max Drawdown in Q: {dd}% · Accounting Residual: 0/1</text>
  <text x="56" y="380" fill="#38bdf8" font-family="monospace" font-size="14">Solana Slot #{slot} · RFC 6962 Merkle: {merkle}...</text>

  <rect x="38" y="438" width="524" height="74" rx="12" fill="#052e16" stroke="#10b981"/>
  <text x="56" y="470" fill="#ecfdf5" font-family="sans-serif" font-size="16" font-weight="bold">Stamp Pre-Trade Risk Ticket On-Chain via SPL Memo v2</text>
  <text x="56" y="495" fill="#a7f3d0" font-family="monospace" font-size="13">Zero token transfer risk · Immutable pre-trade audit journal</text>

  <text x="38" y="558" fill="#8dc63f" font-family="sans-serif" font-size="14" font-weight="bold">Data Powered by CoinGecko API · Built on Solana Mainnet</text>
</svg>"""
    return Response(content=svg, media_type="image/svg+xml", headers=ACTIONS_CORS_HEADERS)


@app.get("/api/actions/ticket")
async def get_solana_action_ticket(
    request: Request,
    pool: str = Query(default="SOL_USDC_ORCA"),
    strategy: str = Query(default="ema_momentum"),
) -> JSONResponse:
    sim = await service.execute_full_quant_simulation(query=pool, strategy=strategy)
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    base_url = f"{proto}://{host}".rstrip("/")
    pair_name = sim["pool"]["name"]
    kelly_pct = sim["backtest"]["kelly_sizing"]["recommended_half_kelly_pct"]
    max_clip = sim["backtest"]["live_execution_ticket"]["slippage_audit"]["max_order_for_slippage_cap_usd"]
    ret_pct = sim["backtest"]["total_return_pct"]
    dd_pct = sim["backtest"]["max_drawdown_pct"]

    payload = {
        "type": "action",
        "icon": f"{base_url}/api/actions/card/{pool}.svg?strategy={strategy}",
        "title": f"Kairo Q Risk Ticket · {pair_name}",
        "description": (
            f"Exact-Rational (Q) 72h Backtest ({strategy}): Net Return {ret_pct}%, Max DD {dd_pct}%, "
            f"Half-Kelly Position {kelly_pct}%, Max 100-bps Order ${max_clip}. "
            "Data Powered by CoinGecko API. Stamp immutable pre-trade ticket via SPL Memo v2."
        ),
        "label": f"Stamp {pair_name} Ticket",
        "links": {
            "actions": [
                {
                    "type": "transaction",
                    "label": f"Stamp Risk Ticket ({kelly_pct}% Half-Kelly)",
                    "href": f"{base_url}/api/actions/ticket?pool={pool}&strategy={strategy}",
                },
                {
                    "type": "transaction",
                    "label": "Simulate & Stamp Custom Pool",
                    "href": f"{base_url}/api/actions/ticket?pool={{pool}}&strategy={strategy}",
                    "parameters": [
                        {
                            "name": "pool",
                            "label": "Solana Pool Address, Ticker (SOL, NVDAx, TSLAx) or Mint",
                            "required": True,
                        }
                    ],
                },
            ]
        },
    }
    return JSONResponse(content=payload, headers=ACTIONS_CORS_HEADERS)


@app.post("/api/actions/ticket")
async def post_solana_action_ticket(
    body: ActionPostBody,
    pool: str = Query(default="SOL_USDC_ORCA"),
    strategy: str = Query(default="ema_momentum"),
) -> JSONResponse:
    if not is_valid_solana_pubkey(body.account):
        return JSONResponse(
            status_code=400,
            content={"message": "Invalid Solana fee-payer public key"},
            headers=ACTIONS_CORS_HEADERS,
        )
    try:
        sim = await service.execute_full_quant_simulation(query=pool, strategy=strategy)
        blockhash = await service.get_latest_blockhash()
        memo_str = sim["attestation"]["memo_string"]
        tx_b64 = build_unsigned_trade_journal_transaction(
            fee_payer_pubkey=body.account,
            recent_blockhash=blockhash,
            memo_text=memo_str,
        )
        return JSONResponse(
            content={
                "type": "transaction",
                "transaction": tx_b64,
                "message": f"Kairo Q Pre-Trade Risk Ticket ready to stamp on Solana: {memo_str}",
            },
            headers=ACTIONS_CORS_HEADERS,
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={"message": f"Failed to build Solana Memo transaction: {exc}"},
            headers=ACTIONS_CORS_HEADERS,
        )
