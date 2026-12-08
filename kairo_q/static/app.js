/* Kairo Q Interactive Quant Risk, Paper-Trading & Solana Blink Client */

(function () {
  let connectedPubkey = null;
  let currentPoolQuery = "SOL_USDC_ORCA";
  let currentStrategy = "ema_momentum";
  let rwaLoaded = false;
  let megaLoaded = false;

  const $ = (id) => document.getElementById(id);

  function fmtMoney(s) {
    const n = Number(s);
    if (!Number.isFinite(n)) return "$" + s;
    return "$" + n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function fmtUtc(ts) {
    if (!ts) return "—";
    const d = new Date(Number(ts) * 1000);
    return d.toISOString().slice(5, 16).replace("T", " ");
  }

  function base64ToUint8Array(b64) {
    const bin = atob(b64);
    const arr = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
    return arr;
  }

  function renderEquitySvg(curve) {
    const box = $("chart-box");
    if (!curve || curve.length < 2) {
      box.innerHTML = '<span style="color:#94a3b8;font-size:13px;">Insufficient candles</span>';
      return;
    }
    const w = 620;
    const h = 225;
    const padX = 18;
    const padY = 22;
    const eqs = curve.map((c) => Number(c.equity_usd));
    const minE = Math.min(...eqs);
    const maxE = Math.max(...eqs);
    const span = Math.max(1e-6, maxE - minE);

    const pts = curve
      .map((c, idx) => {
        const x = padX + (idx / (curve.length - 1)) * (w - 2 * padX);
        const y = h - padY - ((Number(c.equity_usd) - minE) / span) * (h - 2 * padY);
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");

    const areaPts = `${padX},${h - padY} ${pts} ${w - padX},${h - padY}`;
    const startE = eqs[0];
    const endE = eqs[eqs.length - 1];
    const strokeColor = endE >= startE ? "#10b981" : "#fb7185";

    box.innerHTML = `
      <svg viewBox="0 0 ${w} ${h}" width="100%" height="100%" preserveAspectRatio="none">
        <defs>
          <linearGradient id="eqGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="${strokeColor}" stop-opacity="0.32"/>
            <stop offset="100%" stop-color="${strokeColor}" stop-opacity="0.02"/>
          </linearGradient>
        </defs>
        <line x1="${padX}" y1="${h / 2}" x2="${w - padX}" y2="${h / 2}" stroke="#1e293b" stroke-dasharray="4 4"/>
        <polygon points="${areaPts}" fill="url(#eqGrad)" />
        <polyline points="${pts}" fill="none" stroke="${strokeColor}" stroke-width="2.6" stroke-linejoin="round" />
        <text x="${padX + 4}" y="16" fill="#94a3b8" font-family="monospace" font-size="11">Peak: ${fmtMoney(maxE)} · Floor: ${fmtMoney(minE)}</text>
        <text x="${w - 175}" y="16" fill="${strokeColor}" font-family="monospace" font-size="11" font-weight="bold">End: ${fmtMoney(endE)}</text>
      </svg>
    `;
  }

  async function runSimulation(queryOverride) {
    if (queryOverride) {
      $("inp-query").value = queryOverride;
    }
    const query = $("inp-query").value.trim() || "SOL_USDC_ORCA";
    const strategy = $("inp-strategy").value;
    currentPoolQuery = query;
    currentStrategy = strategy;

    const status = $("sim-status");
    status.textContent = `Simulating exact-Q OHLCV paper execution & Solana binary mint check for ${query} (${strategy})...`;
    $("run-sim-btn").disabled = true;

    try {
      const resp = await fetch("/api/v1/simulate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          query,
          strategy,
          timeframe: "hour",
          initial_capital_usd: String($("inp-capital").value || "10000"),
          allocation_pct: String($("inp-alloc").value || "25"),
          dex_fee_bps: "30",
          max_slippage_bps: String($("inp-maxslip").value || "100"),
          stop_loss_bps: String($("inp-sl").value || "350"),
          take_profit_bps: "600",
        }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        throw new Error(data.detail || "Simulation request failed");
      }

      $("cg-tier-label").textContent = data.attribution.coingecko_tier;
      const bt = data.backtest;
      const pool = data.pool;
      const onchain = data.solana_onchain;
      const slip = bt.live_execution_ticket.slippage_audit;

      $("kpi-equity").textContent = fmtMoney(bt.final_equity_usd);
      const retNum = Number(bt.total_return_pct);
      $("kpi-return").textContent = `Net PnL: ${retNum >= 0 ? "+" : ""}${fmtMoney(bt.net_pnl_usd)} (${bt.total_return_pct}%)`;
      $("kpi-return").className = "kpi-sub " + (retNum >= 0 ? "ok" : "bad");

      $("kpi-dd").textContent = `-${bt.max_drawdown_pct}%`;
      $("kpi-sharpe").textContent = `Sharpe (Q): ${bt.annualized_sharpe_q} · Trades: ${bt.total_trades}`;

      $("kpi-kelly").textContent = `${bt.kelly_sizing.recommended_half_kelly_pct}%`;
      $("kpi-kelly-regime").textContent = `Win Rate: ${bt.kelly_sizing.win_rate_q} (${bt.kelly_sizing.sizing_regime})`;

      $("kpi-maxclip").textContent = fmtMoney(slip.max_order_for_slippage_cap_usd);
      $("kpi-friction").textContent = `Deducted AMM + LP Fees: ${fmtMoney(bt.total_amm_fees_and_slippage_usd)}`;

      $("pool-badge").textContent = `${pool.name} · ${pool.dex.toUpperCase()} · $${pool.base_price_usd}`;
      $("slot-badge").textContent = `Solana Slot #${Number(onchain.slot).toLocaleString("en-US")}`;
      $("proof-residual").textContent = `${bt.pacioli_accounting_residual_q} (Exact Zero)`;
      $("proof-drift").textContent = `$${bt.ieee754_shadow_drift_usd}`;

      renderEquitySvg(bt.equity_curve);

      const flagsUl = $("risk-flags-list");
      flagsUl.innerHTML = "";
      (onchain.risk_flags || []).forEach((f) => {
        const li = document.createElement("li");
        if (f.includes("CRITICAL") || f.includes("THIN")) li.className = "danger";
        li.textContent = f;
        flagsUl.appendChild(li);
      });

      $("tk-reserve").textContent = `${pool.dex.toUpperCase()} · ${fmtMoney(pool.reserve_usd)}`;
      $("tk-probe").textContent = `${fmtMoney(bt.live_execution_ticket.probed_order_usd)} (Rec: ${fmtMoney(bt.live_execution_ticket.recommended_order_usd)})`;
      $("tk-impact").textContent = `${slip.price_impact_bps} bps (${slip.effective_fill_haircut_ratio_q})`;
      $("tk-totcost").textContent = `${slip.total_execution_cost_bps} bps ($${slip.total_execution_cost_usd})`;
      $("tk-freeze").textContent = onchain.mint_risk.freeze_authority_active ? "ACTIVE (BLOCKED)" : "DISABLED (SAFE)";
      $("tk-freeze").className = onchain.mint_risk.freeze_authority_active ? "bad" : "ok";
      $("tk-merkle").textContent = bt.merkle_root_rfc6962;

      const shareUrl = `${window.location.origin}/ticket/${encodeURIComponent(pool.pool_address)}`;
      $("blink-url").value = shareUrl;
      $("memo-preview").textContent = `SPL Memo v2 Payload: ${data.attestation.memo_string}`;

      const tbody = $("trades-tbody");
      if (!bt.trades || bt.trades.length === 0) {
        tbody.innerHTML = `<tr><td colspan="10" class="empty">0 triggers fired in the last ${bt.candles_evaluated} candles under ${bt.strategy} — capital safely preserved in cash ($0 slippage spent). Try Donchian Breakout or EMA Momentum!</td></tr>`;
      } else {
        tbody.innerHTML = bt.trades
          .map((t) => {
            const pos = Number(t.net_pnl_usd) >= 0;
            return `<tr>
              <td>${t.trade_id}</td>
              <td>${fmtUtc(t.entry_timestamp)}</td>
              <td>${fmtUtc(t.exit_timestamp)}</td>
              <td>$${t.entry_price_usd}</td>
              <td>$${t.exit_price_usd}</td>
              <td>${fmtMoney(t.notional_usd)}</td>
              <td>${t.exit_slippage_and_fee_bps} bps</td>
              <td class="${pos ? "ok" : "bad"}">${pos ? "+" : ""}${fmtMoney(t.net_pnl_usd)}</td>
              <td>${t.net_return_pct}% (<code>${t.net_return_q}</code>)</td>
              <td><span class="pill-sig ${pos ? "pill-green" : "pill-amber"}">${t.exit_reason}</span></td>
            </tr>`;
          })
          .join("");
      }

      status.textContent = `Verified ${bt.candles_evaluated} real Solana DEX candles on ${pool.name} (${pool.dex}) at Slot #${onchain.slot} · Auto-Resized Orders by Slippage Guard: ${bt.slippage_guard_auto_resizes}`;
    } catch (err) {
      status.textContent = `Simulation Error: ${err.message}`;
    } finally {
      $("run-sim-btn").disabled = false;
    }
  }

  async function loadRwaAndPerps() {
    $("rwa-tbody").innerHTML = '<tr><td colspan="10" class="empty">Querying live CoinGecko RWA tickers + Solana DEX pools...</td></tr>';
    $("perp-tbody").innerHTML = '<tr><td colspan="8" class="empty">Querying live CoinGecko derivatives funding rates...</td></tr>';
    try {
      const resp = await fetch("/api/v1/rwa-basis");
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || "Failed to load RWA & Perp matrix");

      $("sol-spot-badge").textContent = `SOL Spot: $${data.sol_spot_usd}`;
      rwaLoaded = true;

      const rRows = data.solana_rwa_parity_matrix || [];
      $("rwa-tbody").innerHTML = rRows.length
        ? rRows
            .map((r) => {
              const actionable = r.signal.startsWith("ACTIONABLE");
              const cls = actionable ? "pill-green" : r.signal.includes("ILLIQUID") ? "pill-amber" : "pill-blue";
              return `<tr>
                <td><strong>${r.symbol}</strong> <span style="color:#94a3b8">${r.name}</span></td>
                <td>${r.dex.toUpperCase()}</td>
                <td>${fmtMoney(r.pool_reserve_usd)}</td>
                <td>$${r.solana_dex_price_usd}</td>
                <td>$${r.reference_price_usd} <span style="color:#94a3b8">(${r.reference_venue})</span></td>
                <td>${r.raw_premium_bps} bps</td>
                <td>${r.roundtrip_friction_bps_at_2500_usd} bps</td>
                <td class="${Number(r.net_capturable_edge_bps) > 0 ? "ok" : ""}">${r.net_capturable_edge_bps} bps</td>
                <td>${fmtMoney(r.max_100bps_clip_usd)}</td>
                <td><span class="pill-sig ${cls}">${r.signal}</span></td>
              </tr>`;
            })
            .join("")
        : '<tr><td colspan="10" class="empty">No RWA parity rows returned.</td></tr>';

      const pRows = data.sol_perp_funding_matrix || [];
      $("perp-tbody").innerHTML = pRows.length
        ? pRows
            .map((p) => {
              const posApr = Number(p.implied_annual_carry_pct) >= 0;
              return `<tr>
                <td><strong>${p.venue}</strong></td>
                <td>${p.symbol}</td>
                <td>$${p.perp_price_usd}</td>
                <td>$${p.sol_spot_usd}</td>
                <td>${p.basis_spread_bps} bps</td>
                <td>${p.funding_8h_pct}%</td>
                <td class="${posApr ? "ok" : "gold"}">${posApr ? "+" : ""}${p.implied_annual_carry_pct}% APR</td>
                <td>${fmtMoney(p.open_interest_usd)}</td>
              </tr>`;
            })
            .join("")
        : '<tr><td colspan="8" class="empty">No SOL perpetual contracts found.</td></tr>';
    } catch (err) {
      $("rwa-tbody").innerHTML = `<tr><td colspan="10" class="empty">Error: ${err.message}</td></tr>`;
    }
  }

  async function loadMegafilter() {
    $("mega-tbody").innerHTML = '<tr><td colspan="9" class="empty">Scanning live Solana pools via CoinGecko Pro megafilter...</td></tr>';
    try {
      const resp = await fetch("/api/v1/megafilter");
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || "Megafilter scan failed");
      megaLoaded = true;
      const pools = data.pools || [];
      $("mega-tbody").innerHTML = pools.length
        ? pools
            .map(
              (p) => `<tr>
              <td><strong>${p.name}</strong></td>
              <td>${p.dex.toUpperCase()}</td>
              <td>$${p.base_price_usd}</td>
              <td>${fmtMoney(p.reserve_usd)}</td>
              <td>${fmtMoney(p.volume_24h_usd)}</td>
              <td>${p.capital_efficiency_24h_x}x</td>
              <td>${p.impact_bps_at_5k_usd} bps</td>
              <td>${fmtMoney(p.max_order_100bps_usd)}</td>
              <td><button class="btn-outline mega-sim-btn" data-pool="${p.pool_address}" type="button">Backtest Pool</button></td>
            </tr>`
            )
            .join("")
        : '<tr><td colspan="9" class="empty">No pools returned.</td></tr>';

      document.querySelectorAll(".mega-sim-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          const addr = btn.getAttribute("data-pool");
          switchTab("tab-sim");
          runSimulation(addr);
        });
      });
    } catch (err) {
      $("mega-tbody").innerHTML = `<tr><td colspan="9" class="empty">Error: ${err.message}</td></tr>`;
    }
  }

  function switchTab(tabId) {
    document.querySelectorAll(".tab").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-tab") === tabId);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === tabId);
    });
    if (tabId === "tab-rwa" && !rwaLoaded) loadRwaAndPerps();
    if (tabId === "tab-mega" && !megaLoaded) loadMegafilter();
  }

  async function connectWallet() {
    const provider = window.solana || window.solflare;
    if (!provider) {
      alert("No Solana browser wallet (Phantom / Solflare) detected. You can still run all Exact-Q simulations or copy the Solana Blink URL!");
      return null;
    }
    const res = await provider.connect();
    connectedPubkey = (res && res.publicKey ? res.publicKey : provider.publicKey).toString();
    $("wallet-btn").textContent = `${connectedPubkey.slice(0, 4)}...${connectedPubkey.slice(-4)} Connected`;
    return connectedPubkey;
  }

  async function stampTicketOnChain() {
    try {
      const pubkey = connectedPubkey || (await connectWallet());
      if (!pubkey) return;
      const resp = await fetch(
        `/api/actions/ticket?pool=${encodeURIComponent(currentPoolQuery)}&strategy=${encodeURIComponent(currentStrategy)}`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ account: pubkey }),
        }
      );
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.message || "Failed to build SPL Memo transaction");

      const provider = window.solana || window.solflare;
      if (provider && window.solanaWeb3 && window.solanaWeb3.Transaction) {
        const tx = window.solanaWeb3.Transaction.from(base64ToUint8Array(data.transaction));
        const sent = await provider.signAndSendTransaction(tx);
        $("sim-status").textContent = `On-Chain Risk Ticket Stamped! Solana Signature: ${sent.signature}`;
      } else {
        $("sim-status").textContent = `Built unsigned Solana SPL Memo v2 transaction (${data.transaction.length} base64 chars): ${data.message}`;
      }
    } catch (err) {
      $("sim-status").textContent = `Wallet / Memo Notice: ${err.message}`;
    }
  }

  // Wire UI Events
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.getAttribute("data-tab")));
  });

  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      document.querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");
      runSimulation(chip.getAttribute("data-preset"));
    });
  });

  $("sim-form").addEventListener("submit", (e) => {
    e.preventDefault();
    runSimulation();
  });

  $("refresh-rwa-btn").addEventListener("click", loadRwaAndPerps);
  $("refresh-mega-btn").addEventListener("click", loadMegafilter);
  $("wallet-btn").addEventListener("click", connectWallet);
  $("stamp-memo-btn").addEventListener("click", stampTicketOnChain);
  $("copy-blink-btn").addEventListener("click", () => {
    navigator.clipboard.writeText($("blink-url").value);
    $("copy-blink-btn").textContent = "Copied!";
    setTimeout(() => ($("copy-blink-btn").textContent = "Copy Blink"), 1500);
  });

  // Check if URL is `/ticket/<pool>`
  const pathParts = window.location.pathname.split("/").filter(Boolean);
  if (pathParts[0] === "ticket" && pathParts[1]) {
    runSimulation(decodeURIComponent(pathParts[1]));
  } else {
    runSimulation("SOL_USDC_ORCA");
  }
})();
