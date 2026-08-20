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
    pressure_drop: "Barometric pressure drop",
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

      const selected = state.victims.find(v => v.victim_id === state.selectedVictimId);
      const f = selected ? selected.fused_detection : null;

      const landslideRisk = await apiGet("/hazards/landslide/risk").catch(() => null);
      const corrRes = state.selectedVictimId ? await apiGet(`/sensors/camera-thermal/correlation?victim_id=${encodeURIComponent(state.selectedVictimId)}`).catch(() => null) : null;

      if (!state.selectedVictimId || !state.victims.some(v => v.victim_id === state.selectedVictimId)) {
        state.selectedVictimId = state.victims.length ? state.victims[0].victim_id : null;
      }

      el.statusSub.textContent = `${state.victims.length} node${state.victims.length === 1 ? "" : "s"} online`;
      el.statusMessage.textContent = "Connected — live data.";
      renderVictimTabs();
      if (f) {
        renderConfidenceSteps(f);
        renderTriageBar(f);
        renderHazardBars(f);
        renderFinalSps(f);
      }
      if (landslideRisk) {
        renderLandslideLogic(landslideRisk);
      }
      if (corrRes) {
        renderCameraThermalLogic(corrRes);
      }
      const rainRes = await apiGet("/sensors/rainfall/current").catch(() => null);
      if (rainRes) {
        renderRainfallLogic(rainRes, f);
      }
      const baroRes = await apiGet("/sensors/pressure/current").catch(() => null);
      if (baroRes) {
        renderBaroLogic(baroRes, f);
      }
      const gasSmokeRes = await apiGet("/sensors/gas-smoke/current").catch(() => null);
      if (gasSmokeRes) {
        renderGasSmokeLogic(gasSmokeRes, f);
      }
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

  function renderLandslideLogic(data) {
    const elFormula = document.getElementById("logicLandslideFormula");
    if (!elFormula) return;
    const bd = data.score_breakdown || {};
    const riskLevel = data.risk_level || "LOW";
    const riskColor = riskLevel === "CRITICAL" ? "#ef4444" : (riskLevel === "HIGH" ? "#f97316" : (riskLevel === "MODERATE" ? "#eab308" : "#22c55e"));

    elFormula.innerHTML = `
      <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px; margin-bottom: 14px;">
        <div style="background: rgba(0,0,0,0.2); padding: 10px; border-radius: 8px;">
          <div style="font-size: 11px; color: var(--ink-dim);">1. Soil Moisture Subscore (0–25 pts)</div>
          <div style="font-size: 16px; font-weight: 700; color: #38bdf8;">+${(bd.moisture_subscore || 0).toFixed(1)} pts</div>
        </div>
        <div style="background: rgba(0,0,0,0.2); padding: 10px; border-radius: 8px;">
          <div style="font-size: 11px; color: var(--ink-dim);">2. Moisture Trend Bonus (0–15 pts)</div>
          <div style="font-size: 16px; font-weight: 700; color: #38bdf8;">+${(bd.moisture_trend_bonus || 0).toFixed(1)} pts</div>
        </div>
        <div style="background: rgba(0,0,0,0.2); padding: 10px; border-radius: 8px;">
          <div style="font-size: 11px; color: var(--ink-dim);">3. Inclinometer Tilt Subscore (0–25 pts)</div>
          <div style="font-size: 16px; font-weight: 700; color: #fbbf24;">+${(bd.tilt_subscore || 0).toFixed(1)} pts</div>
        </div>
        <div style="background: rgba(0,0,0,0.2); padding: 10px; border-radius: 8px;">
          <div style="font-size: 11px; color: var(--ink-dim);">4. Tilt Trend Bonus (0–25 pts)</div>
          <div style="font-size: 16px; font-weight: 700; color: #fbbf24;">+${(bd.tilt_trend_bonus || 0).toFixed(1)} pts</div>
        </div>
        <div style="background: rgba(0,0,0,0.2); padding: 10px; border-radius: 8px;">
          <div style="font-size: 11px; color: var(--ink-dim);">5. Compound / Persistence (0–10 pts)</div>
          <div style="font-size: 16px; font-weight: 700; color: #a855f7;">+${(bd.persistence_score || 0).toFixed(1)} pts</div>
        </div>
      </div>
      <div class="logic-line logic-total" style="font-size: 15px; border-left: 4px solid ${riskColor}; padding-left: 10px;">
        Final Landslide Risk Score = <b>${(data.risk_score || 0).toFixed(1)} / 100</b> &rarr; <span style="color: ${riskColor}; font-weight: 800;">${escapeHtml(riskLevel)}</span> (${escapeHtml(data.event_state || 'NORMAL')})
      </div>
      <div class="logic-line dim" style="margin-top: 8px;">
        Contributing Factors: <b>${(data.contributing_factors || []).join('; ') || 'Nominal stable equilibrium'}</b>
      </div>
      <div class="logic-line dim">
        Recommended Action: <b>${escapeHtml(data.recommended_action || 'Routine monitoring')}</b>
      </div>
    `;
  }

  // ------------------------------------------------------------------ //
  // Render: Step 6 Optical & Thermal AI Explainability
  // ------------------------------------------------------------------ //

  function renderCameraThermalLogic(data) {
    const elFormula = document.getElementById("logicCameraThermalFormula");
    if (!elFormula) return;
    if (!data || !data.correlation) {
      elFormula.innerHTML = '<p class="empty-note">Awaiting optical &amp; thermal cross-modal telemetry…</p>';
      return;
    }
    const c = data.correlation;
    const caseColor = c.correlation_case === "CASE_4_QUAD_SENSOR_CORROBORATED" ? "#22c55e" :
                      c.correlation_case === "CASE_1_STRONG_SURVIVOR" ? "#38bdf8" :
                      c.correlation_case === "CASE_2_POSSIBLE_FALSE_POSITIVE" ? "#f97316" :
                      c.correlation_case === "CASE_3_HIDDEN_OBSCURED_SURVIVOR" ? "#a855f7" : "#64748b";

    elFormula.innerHTML = `
      <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin-bottom: 14px;">
        <div style="background: rgba(0,0,0,0.25); padding: 10px; border-radius: 8px;">
          <div style="font-size: 11px; color: var(--ink-dim);">Optical Camera State</div>
          <div style="font-size: 14px; font-weight: 700; color: #38bdf8;">${escapeHtml(c.camera_state)}</div>
          <div style="font-size: 11px; color: var(--ink-dim);">Conf: ${Math.round((c.camera_confidence || 0) * 100)}% · Occ: ${Math.round((c.camera_occlusion || 0) * 100)}%</div>
        </div>
        <div style="background: rgba(0,0,0,0.25); padding: 10px; border-radius: 8px;">
          <div style="font-size: 11px; color: var(--ink-dim);">Thermal Infrared State</div>
          <div style="font-size: 14px; font-weight: 700; color: #f43f5e;">${escapeHtml(c.thermal_detection)}</div>
          <div style="font-size: 11px; color: var(--ink-dim);">Temp: ${c.thermal_temperature ? c.thermal_temperature.toFixed(1) : '20'}°C (Δ${c.thermal_delta ? c.thermal_delta.toFixed(1) : '0'}°C)</div>
        </div>
        <div style="background: rgba(0,0,0,0.25); padding: 10px; border-radius: 8px;">
          <div style="font-size: 11px; color: var(--ink-dim);">Cross-Modal Synergy / Penalties</div>
          <div style="font-size: 14px; font-weight: 700; color: ${c.synergy_bonus > 0 ? '#22c55e' : (c.penalties_applied && c.penalties_applied.length ? '#f97316' : '#94a3b8')};">
            ${c.synergy_bonus > 0 ? `+${Math.round(c.synergy_bonus * 100)}% Synergy Bonus` : (c.penalties_applied && c.penalties_applied.length ? 'Discount / Penalties Applied' : 'Baseline Fusion')}
          </div>
          <div style="font-size: 11px; color: var(--ink-dim);">Single-Sensor Clamped: ${c.single_modality_clamped ? 'YES (≤35%)' : 'NO'}</div>
        </div>
      </div>
      <div class="logic-line logic-total" style="font-size: 15px; border-left: 4px solid ${caseColor}; padding-left: 10px;">
        Cross-Modal Correlation Classification: <b style="color: ${caseColor};">${escapeHtml(c.correlation_case)}</b> &rarr; <span style="font-weight: 800; color: #38bdf8;">${Math.round((c.combined_confidence || 0) * 100)}% Combined Modality Score</span>
      </div>
      <div class="logic-line dim" style="margin-top: 8px;">
        Explainable AI Narrative: <b>${escapeHtml(c.explainable_summary)}</b>
      </div>
      <div style="margin-top: 8px; display: flex; gap: 6px; flex-wrap: wrap;">
        ${(c.evidence_tokens || []).map(t => `<span style="font-size: 11px; background: rgba(56,189,248,0.15); color: #38bdf8; padding: 3px 8px; border-radius: 4px; font-weight: 600;">🏷️ ${escapeHtml(t)}</span>`).join("")}
        ${(c.penalties_applied || []).map(p => `<span style="font-size: 11px; background: rgba(239,68,68,0.15); color: #ef4444; padding: 3px 8px; border-radius: 4px; font-weight: 600;">⚠️ ${escapeHtml(p)}</span>`).join("")}
      </div>
    `;
  }

  // ------------------------------------------------------------------ //
  // Render: Rainfall & Meteorological Hazard Logic (Step 7)
  // ------------------------------------------------------------------ //

  function renderRainfallLogic(rainData, fusedDetection) {
    const elFormula = document.getElementById("logicRainfallFormula");
    if (!elFormula) return;

    const r = (rainData && rainData.rainfall) ? rainData.rainfall : null;
    if (!r) {
      elFormula.innerHTML = '<p class="empty-note">Awaiting rainfall &amp; meteorological telemetry…</p>';
      return;
    }

    const rate = r.rainfall_rate_mm_h != null ? r.rainfall_rate_mm_h : 0.0;
    const cumul = r.cumulative_rainfall_mm != null ? r.cumulative_rainfall_mm : 0.0;
    const cls = r.classification || "NO_RAIN";
    const sev = r.severity || "LOW";

    const clsColor = cls === "EXTREME" ? "#ef4444" :
                     cls === "VERY_HEAVY" ? "#f43f5e" :
                     cls === "HEAVY" ? "#f97316" :
                     cls === "MODERATE" ? "#eab308" :
                     cls === "LIGHT" ? "#38bdf8" : "#94a3b8";

    // Rainfall hazard contribution in Hazard Multiplier
    const rainMultiplierContribution = Math.min(0.40, (rate / 100.0) * 0.40);

    elFormula.innerHTML = `
      <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin-bottom: 14px;">
        <div style="background: rgba(0,0,0,0.25); padding: 10px; border-radius: 8px;">
          <div style="font-size: 11px; color: var(--ink-dim);">Precipitation Intensity Rate</div>
          <div style="font-size: 18px; font-weight: 800; color: ${clsColor};">${rate.toFixed(1)} mm/h</div>
          <div style="font-size: 11px; color: var(--ink-dim); margin-top: 2px;">Class: <b>${escapeHtml(cls)}</b> (${escapeHtml(sev)})</div>
        </div>
        <div style="background: rgba(0,0,0,0.25); padding: 10px; border-radius: 8px;">
          <div style="font-size: 11px; color: var(--ink-dim);">Cumulative Precipitation Exposure</div>
          <div style="font-size: 18px; font-weight: 800; color: #38bdf8;">${cumul.toFixed(1)} mm</div>
          <div style="font-size: 11px; color: var(--ink-dim); margin-top: 2px;">Critical Threshold: 100.0 mm</div>
        </div>
        <div style="background: rgba(0,0,0,0.25); padding: 10px; border-radius: 8px;">
          <div style="font-size: 11px; color: var(--ink-dim);">Hazard Multiplier Share</div>
          <div style="font-size: 18px; font-weight: 800; color: #f97316;">+${(rainMultiplierContribution).toFixed(2)}x</div>
          <div style="font-size: 11px; color: var(--ink-dim); margin-top: 2px;">Scaling: min(0.40, rate/100 * 0.40)</div>
        </div>
      </div>
      <div class="logic-line logic-total" style="font-size: 14px; border-left: 4px solid ${clsColor}; padding-left: 10px;">
        Meteorological Hazard State: <b style="color: ${clsColor};">${escapeHtml(cls)}</b> &rarr; <span style="font-weight: 700; color: var(--ink);">Environmental Threat Factor Active in Triage Multiplier</span>
      </div>
      <div style="margin-top: 10px; display: flex; gap: 8px; flex-wrap: wrap;">
        ${rate >= 30.0 ? '<span style="font-size: 11px; background: rgba(239,68,68,0.15); color: #ef4444; padding: 3px 8px; border-radius: 4px; font-weight: 600;">🌊 COMPOUND FLASH FLOOD HAZARD ACTIVE (Rain &gt; 30 mm/h + Water Level)</span>' : ''}
        ${rate >= 25.0 ? '<span style="font-size: 11px; background: rgba(249,115,22,0.15); color: #f97316; padding: 3px 8px; border-radius: 4px; font-weight: 600;">⛰️ COMPOUND LANDSLIDE HAZARD ACTIVE (Rain &gt; 25 mm/h + Saturated Soil)</span>' : ''}
        ${cumul >= 100.0 ? '<span style="font-size: 11px; background: rgba(239,68,68,0.2); color: #ef4444; padding: 3px 8px; border-radius: 4px; font-weight: 700;">🚨 EXTREME PRECIPITATION ACCUMULATION THRESHOLD BREACHED</span>' : ''}
      </div>
    `;
  }

  // ------------------------------------------------------------------ //
  // Render: Step 8 — Barometric Atmospheric Pressure & Weather Risk
  // ------------------------------------------------------------------ //

  function renderBaroLogic(baroData, f) {
    const elFormula = document.getElementById("logicBaroFormula");
    if (!elFormula) return;

    const p = (baroData && baroData.pressure) ? baroData.pressure : null;
    if (!p) {
      elFormula.innerHTML = '<p class="empty-note">Awaiting barometric telemetry…</p>';
      return;
    }

    const pressureHpa = p.pressure_hpa != null ? p.pressure_hpa : 1013.25;
    const trend = p.trend || "STABLE";
    const dropSev = p.drop_severity || "NORMAL";
    const roc = p.rate_of_change != null ? p.rate_of_change : 0.0;
    const pColor = dropSev === "CRITICAL" ? "#ef4444" : (dropSev === "WARNING" ? "#f97316" : "#38bdf8");

    // Barometric pressure hazard multiplier contribution
    const pressureDropContribution = (roc <= -3.0 || pressureHpa < 990.0) ? 0.20 : (roc <= -1.5 ? 0.10 : 0.0);

    elFormula.innerHTML = `
      <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin-bottom: 14px;">
        <div style="background: rgba(0,0,0,0.25); padding: 10px; border-radius: 8px;">
          <div style="font-size: 11px; color: var(--ink-dim);">Current Barometric Pressure</div>
          <div style="font-size: 18px; font-weight: 800; color: ${pColor};">${pressureHpa.toFixed(1)} hPa</div>
          <div style="font-size: 11px; color: var(--ink-dim); margin-top: 2px;">Baseline: ${(p.baseline_hpa || 1013.25).toFixed(1)} hPa</div>
        </div>
        <div style="background: rgba(0,0,0,0.25); padding: 10px; border-radius: 8px;">
          <div style="font-size: 11px; color: var(--ink-dim);">Rate of Pressure Change</div>
          <div style="font-size: 18px; font-weight: 800; color: ${roc < 0 ? '#ef4444' : '#38bdf8'};">${roc > 0 ? '+' : ''}${roc.toFixed(2)} hPa/cyc</div>
          <div style="font-size: 11px; color: var(--ink-dim); margin-top: 2px;">Trend: <b>${escapeHtml(trend)}</b> (${escapeHtml(dropSev)})</div>
        </div>
        <div style="background: rgba(0,0,0,0.25); padding: 10px; border-radius: 8px;">
          <div style="font-size: 11px; color: var(--ink-dim);">Hazard Multiplier Share</div>
          <div style="font-size: 18px; font-weight: 800; color: #f97316;">+${pressureDropContribution.toFixed(2)}x</div>
          <div style="font-size: 11px; color: var(--ink-dim); margin-top: 2px;">Threshold: &Delta; &le; -1.5 hPa/cyc (+0.10x), &le; -3.0 hPa/cyc (+0.20x)</div>
        </div>
      </div>
      <div class="logic-line logic-total" style="font-size: 14px; border-left: 4px solid ${pColor}; padding-left: 10px;">
        Atmospheric Trend Assessment: <b style="color: ${pColor};">${escapeHtml(trend)}</b> &rarr; <span style="font-weight: 700; color: var(--ink);">${dropSev === 'CRITICAL' ? 'Severe Weather / Storm Surge Threat Vector Active' : 'Normal Atmospheric Equilibrium'}</span>
      </div>
      <div style="margin-top: 10px; display: flex; gap: 8px; flex-wrap: wrap;">
        ${pressureHpa < 990.0 ? '<span style="font-size: 11px; background: rgba(239,68,68,0.15); color: #ef4444; padding: 3px 8px; border-radius: 4px; font-weight: 600;">🌪️ SEVERE CYCLONIC DEPRESSION DETECTED (Pressure &lt; 990 hPa)</span>' : ''}
        ${roc <= -3.0 ? '<span style="font-size: 11px; background: rgba(239,68,68,0.2); color: #ef4444; padding: 3px 8px; border-radius: 4px; font-weight: 700;">🚨 RAPID BAROMETRIC PLUNGE (&Delta; &le; -3.0 hPa/cyc)</span>' : ''}
      </div>
    `;
  }

  // ------------------------------------------------------------------ //
  // Render: Step 9 — Hazardous Gas & Toxic Smoke Detection
  // ------------------------------------------------------------------ //

  function renderGasSmokeLogic(gasSmokeData, f) {
    const elFormula = document.getElementById("logicGasSmokeFormula");
    if (!elFormula) return;

    const gs = (gasSmokeData && gasSmokeData.gas_smoke) ? gasSmokeData.gas_smoke : null;
    if (!gs) {
      elFormula.innerHTML = '<p class="empty-note">Awaiting gas and smoke telemetry…</p>';
      return;
    }

    const gasPpm = gs.gas_concentration_ppm != null ? gs.gas_concentration_ppm : 0.0;
    const smokePct = gs.smoke_density_pct != null ? gs.smoke_density_pct : 0.0;
    const gasLevel = gs.gas_level || "NORMAL";
    const smokeLevel = gs.smoke_level || "LOW";

    const gasColor = gasLevel === "CRITICAL" ? "#ef4444" : (gasLevel === "ELEVATED" ? "#f97316" : "#22c55e");
    const smokeColor = smokeLevel === "HIGH" ? "#ef4444" : (smokeLevel === "MEDIUM" ? "#f97316" : "#22c55e");

    elFormula.innerHTML = `
      <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin-bottom: 14px;">
        <div style="background: rgba(0,0,0,0.25); padding: 10px; border-radius: 8px;">
          <div style="font-size: 11px; color: var(--ink-dim);">Toxic Gas Concentration</div>
          <div style="font-size: 18px; font-weight: 800; color: ${gasColor};">${gasPpm.toFixed(1)} PPM</div>
          <div style="font-size: 11px; color: var(--ink-dim); margin-top: 2px;">Threshold: &ge;50 PPM (Elevated), &ge;150 PPM (Critical)</div>
        </div>
        <div style="background: rgba(0,0,0,0.25); padding: 10px; border-radius: 8px;">
          <div style="font-size: 11px; color: var(--ink-dim);">Particulate Smoke Density</div>
          <div style="font-size: 18px; font-weight: 800; color: ${smokeColor};">${smokePct.toFixed(1)}%</div>
          <div style="font-size: 11px; color: var(--ink-dim); margin-top: 2px;">Threshold: &ge;20% (Medium), &ge;40% (High)</div>
        </div>
        <div style="background: rgba(0,0,0,0.25); padding: 10px; border-radius: 8px;">
          <div style="font-size: 11px; color: var(--ink-dim);">Life Safety Protection Protocol</div>
          <div style="font-size: 18px; font-weight: 800; color: ${gasPpm >= 100.0 || smokePct >= 40.0 ? '#ef4444' : '#22c55e'};">${gasPpm >= 100.0 || smokePct >= 40.0 ? 'SCBA MANDATORY' : 'STANDARD PPE'}</div>
          <div style="font-size: 11px; color: var(--ink-dim); margin-top: 2px;">Status: <b>${escapeHtml(gasLevel)} / ${escapeHtml(smokeLevel)}</b></div>
        </div>
      </div>
      <div class="logic-line logic-total" style="font-size: 14px; border-left: 4px solid ${gasColor}; padding-left: 10px;">
        Atmospheric Safety Doctrine: <b style="color: ${gasColor};">${gasPpm >= 100.0 || smokePct >= 40.0 ? 'IMMEDIATELY DANGEROUS TO LIFE OR HEALTH (IDLH)' : 'NOMINAL SAFE BREATHING AIR'}</b>
      </div>
      <div style="margin-top: 10px; display: flex; gap: 8px; flex-wrap: wrap;">
        ${gasPpm >= 150.0 ? '<span style="font-size: 11px; background: rgba(239,68,68,0.15); color: #ef4444; padding: 3px 8px; border-radius: 4px; font-weight: 600;">☣️ TOXIC CHEMICAL / GAS ESCAPE DETECTED</span>' : ''}
        ${smokePct >= 40.0 ? '<span style="font-size: 11px; background: rgba(249,115,22,0.15); color: #f97316; padding: 3px 8px; border-radius: 4px; font-weight: 600;">🔥 STRUCTURAL FIRE SMOKE PLUME ACTIVE</span>' : ''}
      </div>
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
