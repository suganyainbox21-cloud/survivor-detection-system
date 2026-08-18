/* ==========================================================================
   RIDGEWATCH simulation logic explainability page client
   Pure frontend, read-only. Polls /fusion-config once (weights/thresholds
   never change mid-run) and /victims on the normal interval, then renders
   a live step-by-step walkthrough of the Confidence % formula, triage
   threshold bar, hazard-multiplier breakdown, and final SPS for whichever
   victim is selected. No backend logic touched beyond the read-only
   /fusion-config endpoint and the hazard_breakdown diagnostic field.
   ========================================================================== */

(() => {
  "use strict";

  // ------------------------------------------------------------------ //
  // Config
  // ------------------------------------------------------------------ //

  const POLL_MS = 4000;

  const TRIAGE_COLORS = {
    HIGH: "#e0311f",
    MEDIUM: "#e8850a",
    LOW: "#d4a90a",
    NO_VITAL_SIGNS: "#8998b8",
    SAFE: "#16a34a",
  };
  const TRIAGE_EMOJI = {
    HIGH: "🔴",
    MEDIUM: "🟠",
    LOW: "🟡",
    NO_VITAL_SIGNS: "⚪",
    SAFE: "🟢",
  };

  // Human-friendly labels for the hazard_breakdown term keys returned by
  // HazardContext.multiplier_breakdown() (fusion_engine.py, Step 15.1).
  const HAZARD_TERM_LABELS = {
    depth: "Burial depth",
    secondary_hazard: "Secondary hazard (active path)",
    exposure: "Exposure duration",
    water_level: "Water level",
    water_rising: "Water rising rate",
    water_flow: "Water flow speed",
    rain: "Rainfall intensity",
    soil: "Soil saturation (landslide)",
    vibration: "Ground vibration (PGV)",
    aftershock_soil_compound: "Aftershock × saturated soil",
    tilt: "Ground/structure tilt",
    cold_exposure: "Cold exposure",
    heat_humidity_compound: "Heat × humidity",
    kit_imu: "Kit disturbed (IMU)",
  };

  // ------------------------------------------------------------------ //
  // State
  // ------------------------------------------------------------------ //

  const state = {
    get apiBase() { return RidgeWatchConfig.getApiBase(); },
    config: null,
    victims: [],
    queue: [],
    selectedVictimId: null,
    scenarioRunning: false,
  };

  const el = {
    victimTabs: document.getElementById("logicVictimTabs"),
    statusSub: document.getElementById("logicStatusSub"),
    confidenceSteps: document.getElementById("logicConfidenceSteps"),
    triageBar: document.getElementById("logicTriageBar"),
    hazardBars: document.getElementById("logicHazardBars"),
    finalSps: document.getElementById("logicFinalSps"),
    statusMessage: document.getElementById("logicStatusMessage"),
    statusPoll: document.getElementById("logicStatusPoll"),
  };

  // ------------------------------------------------------------------ //
  // API helpers (mirrors dashboard.js apiGet/ApiError)
  // ------------------------------------------------------------------ //

  class ApiError extends Error {
    constructor(status, detail) {
      super(detail || `HTTP ${status}`);
      this.status = status;
    }
  }

  async function apiGet(path) {
    const res = await fetch(state.apiBase + path, { method: "GET" });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new ApiError(res.status, body.detail || res.statusText);
    }
    return res.json();
  }

  function escapeHtml(str) {
    const d = document.createElement("div");
    d.textContent = str == null ? "" : String(str);
    return d.innerHTML;
  }

  // ------------------------------------------------------------------ //
  // Poll loop
  // ------------------------------------------------------------------ //

  async function poll() {
    try {
      if (!state.config) {
        state.config = await apiGet("/fusion-config");
      }
      const victimsRes = await apiGet("/victims");
      state.victims = victimsRes.victims || [];

      const queueRes = await apiGet("/queue");
      state.queue = queueRes.queue || [];

      state.scenarioRunning = true;

      if (!state.selectedVictimId || !state.victims.some(v => v.victim_id === state.selectedVictimId)) {
        state.selectedVictimId = state.victims.length ? state.victims[0].victim_id : null;
      }

      el.statusSub.textContent = `${state.victims.length} node${state.victims.length === 1 ? "" : "s"} online`;
      el.statusMessage.textContent = "Connected — live data.";
      renderVictimTabs();
      renderAll();
    } catch (e) {
      state.scenarioRunning = false;
      renderIdleState(e);
    }
    el.statusPoll.textContent = `poll: ${new Date().toLocaleTimeString([], { hour12: false })}`;
    setTimeout(poll, POLL_MS);
  }

  // ------------------------------------------------------------------ //
  // Render: victim tabs
  // ------------------------------------------------------------------ //

  function renderVictimTabs() {
    if (!state.victims.length) {
      el.victimTabs.innerHTML = '<p class="empty-note">No victim nodes online yet.</p>';
      return;
    }
    el.victimTabs.innerHTML = "";
    for (const v of state.victims) {
      const q = state.queue.find(item => item.victim_id === v.victim_id);
      const tab = document.createElement("button");
      tab.type = "button";
      tab.className = "hw-victim-tab" + (v.victim_id === state.selectedVictimId ? " is-selected" : "");
      const emoji = q ? (TRIAGE_EMOJI[q.triage_class] || "") : "";
      tab.innerHTML = `<span class="hw-victim-tab-id">${escapeHtml(v.victim_id)}</span>${emoji ? `<span class="hw-victim-tab-badge">${emoji}</span>` : ""}${v.sensor_node_online ? "" : `<span class="hw-victim-tab-offline">OFFLINE</span>`}`;
      tab.onclick = () => {
        state.selectedVictimId = v.victim_id;
        renderVictimTabs();
        renderAll();
      };
      el.victimTabs.appendChild(tab);
    }
  }

  // ------------------------------------------------------------------ //
  // Render: the four-step walkthrough
  // ------------------------------------------------------------------ //

  function renderAll() {
    const v = state.victims.find(x => x.victim_id === state.selectedVictimId);
    if (!v || !v.fusion || !state.config) {
      const msg = "Select a victim node to see its live scoring walkthrough.";
      el.confidenceSteps.innerHTML = `<p class="empty-note">${msg}</p>`;
      el.triageBar.innerHTML = `<p class="empty-note">${msg}</p>`;
      el.hazardBars.innerHTML = `<p class="empty-note">${msg}</p>`;
      el.finalSps.innerHTML = `<p class="empty-note">${msg}</p>`;
      return;
    }
    const f = v.fusion;
    renderConfidenceSteps(f);
    renderTriageBar(f);
    renderHazardBars(f);
    renderFinalSps(f);
  }

  function renderConfidenceSteps(f) {
    const w = state.config.confidence_weights;
    const sb = f.score_breakdown || {};

    if (!f.contributing_sensors || !f.contributing_sensors.length) {
      el.confidenceSteps.innerHTML = `<p class="empty-note">No sensor data this cycle — Confidence % = 0.0%.</p>`;
      return;
    }

    const rows = [
      ["Radar",    w.radar,    sb.heart_rate_radar],
      ["Thermal",  w.thermal,  sb.thermal_imaging],
      ["Acoustic", w.acoustic, sb.acoustic],
      ["CO2",      w.co2,      sb.co2],
      ["Camera",   w.camera,   sb.rgb_camera],
    ];

    el.confidenceSteps.innerHTML = rows.map(([label, weight, score]) => {
      const s = score ?? 0;
      return `<div class="logic-line"><span class="logic-line-label">${label}:</span> ${weight.toFixed(2)} × ${s.toFixed(2)} = <b>${(weight * s).toFixed(3)}</b></div>`;
    }).join("") + `
      <div class="logic-line logic-total">× Reliability (${(f.reliability ?? 0).toFixed(2)}) → Confidence % = <b>${f.confidence_pct.toFixed(1)}%</b></div>
    `;
  }

  function renderTriageBar(f) {
    const t = state.config.triage_thresholds_pct;
    const pct = Math.max(0, Math.min(f.confidence_pct, 100));
    const color = TRIAGE_COLORS[f.triage_class] || TRIAGE_COLORS.NO_VITAL_SIGNS;
    el.triageBar.innerHTML = `
      <div class="logic-bar-track">
        <div class="logic-bar-marker" style="left:${pct}%" title="Confidence ${f.confidence_pct.toFixed(1)}%"></div>
        <span class="logic-bar-tick" style="left:${t.low}%">LOW ${t.low}</span>
        <span class="logic-bar-tick" style="left:${t.medium}%">MED ${t.medium}</span>
        <span class="logic-bar-tick" style="left:${t.high}%">HIGH ${t.high}</span>
      </div>
      <div class="logic-line">Result: <b style="color:${color}">${TRIAGE_EMOJI[f.triage_class] || ""} ${escapeHtml(f.triage_class)}</b>${f.tapping_detected ? " · 👊 tapping detected (lowers HIGH bar to " + t.tap_high_min + ")" : ""}</div>
      <div class="logic-line dim">${escapeHtml(f.notes || "")}</div>
    `;
  }

  function renderHazardBars(f) {
    const hb = f.hazard_breakdown || {};
    const active = Object.entries(hb).filter(([k, val]) => k !== "base" && val > 0.0001);

    const rowsHtml = active
      .sort((a, b) => b[1] - a[1])
      .map(([k, val]) => {
        const label = HAZARD_TERM_LABELS[k] || k;
        const widthPx = Math.max(2, Math.round(val * 200));
        return `<div class="logic-hazard-row"><span class="logic-hazard-label">${escapeHtml(label)}</span><div class="logic-hazard-fill" style="width:${widthPx}px"></div><span class="logic-hazard-value">+${val.toFixed(3)}</span></div>`;
      }).join("");

    const total = hb.base != null ? Object.values(hb).reduce((a, b) => a + b, 0) : null;

    el.hazardBars.innerHTML = `
      <div class="logic-line">Base: <b>1.000</b></div>
      ${rowsHtml || "<p class='empty-note'>No hazard bonuses active this cycle.</p>"}
      <div class="logic-line logic-total">Sum (capped at ${state.config.hazard_multiplier_cap.toFixed(1)}×) → Hazard Multiplier = <b>${f.hazard_multiplier.toFixed(3)}×</b>${total != null && total > state.config.hazard_multiplier_cap ? ` <span class="dim">(raw sum ${total.toFixed(3)}, capped)</span>` : ""}</div>
    `;
  }

  function renderFinalSps(f) {
    el.finalSps.innerHTML = `
      <div class="logic-line logic-total">SPS = Confidence % × Hazard Multiplier</div>
      <div class="logic-line logic-total">SPS = ${f.confidence_pct.toFixed(1)}% × ${f.hazard_multiplier.toFixed(3)} = <b>${f.sps.toFixed(2)}</b></div>
    `;
  }

  // ------------------------------------------------------------------ //
  // Idle / not-running state
  // ------------------------------------------------------------------ //

  function renderIdleState(e) {
    const notRunning = e instanceof ApiError && e.status === 409;
    const msg = notRunning
      ? "Waiting for a running scenario — start it from the Dashboard tab."
      : `Could not reach ${state.apiBase}. Confirm the backend is running (uvicorn backend.api:app --reload --port 8000).`;

    el.statusSub.textContent = "— NOT RUNNING —";
    el.statusMessage.textContent = msg;
    el.victimTabs.innerHTML = `<p class="empty-note">${escapeHtml(msg)}</p>`;
    el.confidenceSteps.innerHTML = `<p class="empty-note">${escapeHtml(msg)}</p>`;
    el.triageBar.innerHTML = `<p class="empty-note">${escapeHtml(msg)}</p>`;
    el.hazardBars.innerHTML = `<p class="empty-note">${escapeHtml(msg)}</p>`;
    el.finalSps.innerHTML = `<p class="empty-note">${escapeHtml(msg)}</p>`;
  }

  poll();
})();
