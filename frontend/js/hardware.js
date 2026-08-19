/* ==========================================================================
   RIDGEWATCH hardware visualization page client
   Pure frontend, read-only. Polls the same running-scenario endpoints the
   main dashboard uses (/victims, /queue, /rescue-team/members-status) and renders
   a sensor-kit -> ESP32 -> Raspberry Pi/Edge AI -> comms -> rescue-team
   pipeline diagram, plus a live dispatch strip. No backend logic touched,
   no state mutated beyond what those endpoints already advance server-side.
   ========================================================================== */

(() => {
  "use strict";

  // ------------------------------------------------------------------ //
  // Config
  // ------------------------------------------------------------------ //

  const POLL_MS = 4000;

  // Real hardware component labels for each simulated sensor channel.
  const HARDWARE_META = {
    heart_rate_radar: { name: "TI IWR6843AOP mmWave Radar", role: "Breathing / heartbeat micro-movement", icon: "📡" },
    thermal_imaging:  { name: "FLIR Lepton Thermal Module",  role: "Human-heat signature",                icon: "🌡️" },
    acoustic:         { name: "INMP441 MEMS Mic Array",      role: "Voice / tapping / knocking",          icon: "🎙️" },
    co2:              { name: "MH-Z19 CO2 Sensor",           role: "Exhaled-air concentration",           icon: "💨" },
    pir_motion:       { name: "PIR Motion Module",           role: "Movement intensity",                  icon: "👁️" },
    rgb_camera:       { name: "Raspberry Pi Camera Module",  role: "Visual confirmation",                 icon: "📷" },
    imu_tilt:         { name: "MPU6050 3-Axis IMU (Tilt)",   role: "Kit tilt angle from vertical",        icon: "📐" },
    imu_vibration:    { name: "MPU6050 3-Axis IMU (Vib)",    role: "Kit 3-axis vibration / shock",        icon: "📳" },
    water_level:      { name: "Hydrostatic Level Probe",     role: "Flood water depth",                   icon: "💧" },
    water_flow:       { name: "Doppler Flow Velocity Sensor", role: "Flood current speed",                icon: "🌊" },
    gas_concentration:{ name: "MQ-135 / BME680 Gas Sensor",  role: "Toxic / combustible gas",             icon: "☣️" },
    smoke_density:    { name: "Optical Dust / Smoke Sensor", role: "Smoke optical density",               icon: "🌫️" },
    barometric_pressure: { name: "BMP280 Barometer",         role: "Atmospheric pressure / cyclone",      icon: "🧭" },
    rainfall_intensity: { name: "Optical Rain Gauge",        role: "Precipitation rate",                  icon: "🌧️" },
    soil_moisture:    { name: "FDR Soil Saturation Probe",   role: "Volumetric soil moisture",            icon: "🌱" },
  };
  // Channel order + min/max, mirrors dashboard.js SENSOR_META (used only to
  // scale the live value into a readable fixed-point string).
  const SENSOR_RANGE = {
    thermal_imaging:  { unit: "°C",  min: -5,  max: 35 },
    pir_motion:       { unit: "",    min: 0,   max: 1 },
    acoustic:         { unit: "dB",  min: 0,   max: 70 },
    co2:              { unit: "ppm", min: 400, max: 2500 },
    heart_rate_radar: { unit: "bpm", min: 0,   max: 110 },
    rgb_camera:       { unit: "",    min: 0,   max: 1 },
    imu_tilt:         { unit: "°",   min: 0,   max: 20 },
    imu_vibration:    { unit: "g",   min: 0,   max: 1 },
    water_level:      { unit: "cm",  min: 0,   max: 200 },
    water_flow:       { unit: "m/s", min: 0,   max: 3.0 },
    gas_concentration:{ unit: "ppm", min: 0,   max: 500 },
    smoke_density:    { unit: "%",   min: 0,   max: 100 },
    barometric_pressure: { unit: "hPa", min: 900, max: 1050 },
    rainfall_intensity: { unit: "mm/hr", min: 0, max: 100 },
    soil_moisture:    { unit: "%",   min: 0,   max: 100 },
  };
  const SENSOR_ORDER = [
    "heart_rate_radar", "thermal_imaging", "acoustic", "co2", "pir_motion", "rgb_camera",
    "imu_tilt", "imu_vibration", "water_level", "water_flow", "gas_concentration",
    "smoke_density", "barometric_pressure", "rainfall_intensity", "soil_moisture"
  ];

  const EDGE_STAGES = [
    { id: "sensors", title: "Sensor Kit",       sub: "6–8 channels per victim node" },
    { id: "esp32",   title: "ESP32-S3",         sub: "Data validation + packaging" },
    { id: "pi",      title: "Raspberry Pi 5",   sub: "Edge AI fusion" },
    { id: "comm",    title: "LoRa / 4G-5G",     sub: "Alert transmission" },
    { id: "team",    title: "Rescue Team",      sub: "Dispatch" },
  ];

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

  // ------------------------------------------------------------------ //
  // State
  // ------------------------------------------------------------------ //

  const state = {
    get apiBase() { return RidgeWatchConfig.getApiBase(); },
    selectedVictimId: null,
    latestVictims: [],
    latestQueue: [],
    latestTeamMembers: [],   // Step 27: last /rescue-team/members-status `members` array — CMD-leader live team-member data
    scenarioRunning: false,
  };

  const el = {
    victimTabs: document.getElementById("hwVictimTabs"),
    statusSub: document.getElementById("hwStatusSub"),
    pipelineSvg: document.getElementById("hwPipelineSvg"),
    pipelineSub: document.getElementById("hwPipelineSub"),
    dispatchStrip: document.getElementById("hwDispatchStrip"),
    statusMessage: document.getElementById("hwStatusMessage"),
    statusPoll: document.getElementById("hwStatusPoll"),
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

  function formatSensorValue(v, range) {
    if (v == null) return "—";
    if (range.max <= 1) return v.toFixed(2);
    return v.toFixed(1);
  }

  // ------------------------------------------------------------------ //
  // Poll loop
  // ------------------------------------------------------------------ //

  async function poll() {
    try {
      const victimsRes = await apiGet("/victims");
      state.latestVictims = victimsRes.victims || [];

      const queueRes = await apiGet("/queue");
      state.latestQueue = queueRes.queue || [];

      state.latestTeamMembers = (await apiGet("/rescue-team/members-status")).members || [];
      const slopeNodesRes = await apiGet("/hazards/landslide/nodes").catch(() => null);
      const camRes = await apiGet("/sensors/cameras").catch(() => null);
      const thmRes = await apiGet("/sensors/thermal").catch(() => null);
      const rainRes = await apiGet("/sensors/rainfall/current").catch(() => null);
      const corrRes = state.selectedVictimId ? await apiGet(`/sensors/camera-thermal/correlation?victim_id=${encodeURIComponent(state.selectedVictimId)}`).catch(() => null) : null;
      state.scenarioRunning = true;

      if (!state.selectedVictimId || !state.latestVictims.some(v => v.victim_id === state.selectedVictimId)) {
        state.selectedVictimId = state.latestVictims.length ? state.latestVictims[0].victim_id : null;
      }

      el.statusSub.textContent = `${state.latestVictims.length} node${state.latestVictims.length === 1 ? "" : "s"} online`;
      el.pipelineSub.textContent = "live hardware readout";
      el.statusMessage.textContent = "Connected — live data.";
      renderVictimTabs();
      renderPipeline();
      renderDispatchStrip();
      if (slopeNodesRes) {
        renderSlopeNodes(slopeNodesRes);
      }
      renderCameraThermal(camRes, thmRes, corrRes);
      if (rainRes) {
        renderRainfallStation(rainRes);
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
    if (!state.latestVictims.length) {
      el.victimTabs.innerHTML = '<p class="empty-note">No victim nodes online yet.</p>';
      return;
    }
    el.victimTabs.innerHTML = "";
    for (const v of state.latestVictims) {
      const q = state.latestQueue.find(item => item.victim_id === v.victim_id);
      const tab = document.createElement("button");
      tab.type = "button";
      tab.className = "hw-victim-tab" + (v.victim_id === state.selectedVictimId ? " is-selected" : "");
      const emoji = q ? (TRIAGE_EMOJI[q.triage_class] || "") : "";
      tab.innerHTML = `<span class="hw-victim-tab-id">${escapeHtml(v.victim_id)}</span>${emoji ? `<span class="hw-victim-tab-badge">${emoji}</span>` : ""}${v.sensor_node_online ? "" : `<span class="hw-victim-tab-offline">OFFLINE</span>`}`;
      tab.onclick = () => {
        state.selectedVictimId = v.victim_id;
        renderVictimTabs();
        renderPipeline();
      };
      el.victimTabs.appendChild(tab);
    }
  }

  // ------------------------------------------------------------------ //
  // Render: pipeline diagram (SVG)
  // ------------------------------------------------------------------ //

  function renderPipeline() {
    const victim = state.latestVictims.find(v => v.victim_id === state.selectedVictimId);
    const svg = el.pipelineSvg;

    if (!victim) {
      svg.innerHTML = `<text x="20" y="40" fill="var(--ink-faint)" font-family="var(--font-display)" font-size="13">No victim data yet — start a scenario from the Dashboard tab.</text>`;
      return;
    }

    const queueEntry = state.latestQueue.find(q => q.victim_id === victim.victim_id);
    let svgContent = "";

    // -- Left column: one row per hardware sensor channel, live value overlay --
    let y = 10;
    svgContent += `<text x="20" y="${y + 16}" font-size="11" letter-spacing="1.5" fill="var(--ink-faint)" font-family="var(--font-display)">SENSOR KIT · ${escapeHtml(victim.victim_id)}</text>`;
    y += 30;
    for (const sensorKey of SENSOR_ORDER) {
      const meta = HARDWARE_META[sensorKey];
      const range = SENSOR_RANGE[sensorKey];
      const reading = victim.sensors && victim.sensors[sensorKey];
      const unit = (reading && reading.unit) || range.unit || "";
      const valueText = reading ? `${formatSensorValue(reading.value, range)}${unit ? " " + unit : ""}` : "— no reading —";
      const stale = reading && reading.noisy;
      svgContent += `
        <g transform="translate(20, ${y})">
          <rect width="420" height="54" rx="4" fill="var(--bg-panel-raised)" stroke="${stale ? "var(--tri-medium)" : "var(--border)"}"/>
          <text x="12" y="21" font-size="12.5" fill="var(--ink)" font-family="var(--font-display)" font-weight="600">${meta.icon} ${escapeHtml(meta.name)}</text>
          <text x="12" y="39" font-size="10.5" fill="var(--ink-faint)" font-family="var(--font-display)">${escapeHtml(meta.role)}</text>
          <text x="408" y="31" font-size="15" font-weight="700" fill="${reading ? "var(--accent-ice)" : "var(--ink-faint)"}" font-family="var(--font-mono)" text-anchor="end">${escapeHtml(valueText)}</text>
        </g>`;
      y += 64;
    }
    // battery / node status footer under the sensor column
    svgContent += `
      <g transform="translate(20, ${y + 4})">
        <text x="0" y="14" font-size="11" fill="var(--ink-dim)" font-family="var(--font-mono)">🔋 ${victim.battery_pct != null ? victim.battery_pct.toFixed(0) : "—"}% ${victim.charging ? "· ⚡ charging" : ""}</text>
        <text x="0" y="32" font-size="11" fill="${victim.sensor_node_online ? "var(--tri-safe)" : "var(--tri-high)"}" font-family="var(--font-mono)">${victim.sensor_node_online ? "● NODE ONLINE" : "○ NODE OFFLINE"}</text>
      </g>`;

    // -- Right column: ESP32 -> Pi -> Comm -> Team edge pipeline chain --
    const ex = 480, ecw = 500;
    let ey = 10;
    svgContent += `<text x="${ex}" y="${ey + 16}" font-size="11" letter-spacing="1.5" fill="var(--ink-faint)" font-family="var(--font-display)">EDGE / RESCUE PIPELINE</text>`;
    ey += 32;
    for (let i = 0; i < EDGE_STAGES.length; i++) {
      const stage = EDGE_STAGES[i];
      let extra = "";
      if (stage.id === "pi" && queueEntry) {
        const color = TRIAGE_COLORS[queueEntry.triage_class] || TRIAGE_COLORS.NO_VITAL_SIGNS;
        extra = `<text x="16" y="66" font-size="12" fill="${color}" font-weight="700" font-family="var(--font-mono)">${TRIAGE_EMOJI[queueEntry.triage_class] || ""} ${escapeHtml(queueEntry.triage_class)} · SPS ${queueEntry.sps.toFixed(1)}</text>`;
      }
      if (stage.id === "team") {
        const assigned = state.latestTeamMembers.find(m => m.assigned_victim_id === victim.victim_id && m.status !== "hold");
        if (assigned) {
          extra = `<text x="16" y="66" font-size="12" fill="var(--accent-ice)" font-weight="700" font-family="var(--font-mono)">${escapeHtml(assigned.callsign)} · ${escapeHtml((assigned.status || "").toUpperCase())}</text>`;
        }
      }
      svgContent += `
        <g transform="translate(${ex}, ${ey})">
          <rect width="${ecw}" height="82" rx="4" fill="var(--bg-panel)" stroke="var(--accent-ice-dim)" stroke-width="2"/>
          <circle cx="24" cy="24" r="12" fill="var(--accent-ice-dim)"/>
          <text x="24" y="28" font-size="12" font-weight="700" fill="var(--ink)" text-anchor="middle" font-family="var(--font-mono)">${i + 1}</text>
          <text x="48" y="26" font-size="14" font-weight="700" fill="var(--ink)" font-family="var(--font-display)">${escapeHtml(stage.title)}</text>
          <text x="48" y="44" font-size="11" fill="var(--ink-dim)" font-family="var(--font-display)">${escapeHtml(stage.sub)}</text>
          ${extra}
        </g>`;
      if (i < EDGE_STAGES.length - 1) {
        const arrowY = ey + 82 + 6;
        svgContent += `<line x1="${ex + ecw / 2}" y1="${arrowY - 4}" x2="${ex + ecw / 2}" y2="${arrowY + 10}" stroke="var(--accent-ice)" stroke-width="2" marker-end="url(#hwArrow)"/>`;
      }
      ey += 100;
    }

    svg.innerHTML = `
      <defs>
        <marker id="hwArrow" markerWidth="8" markerHeight="8" refX="4" refY="4" orient="auto">
          <path d="M0,0 L8,4 L0,8 Z" fill="var(--accent-ice)"/>
        </marker>
      </defs>
      ${svgContent}`;
  }

  // ------------------------------------------------------------------ //
  // Render: rescue-team dispatch strip
  // ------------------------------------------------------------------ //

  function renderDispatchStrip() {
    // Step 27: CMD-leader live team-member view, replacing the old
    // ALPHA/BRAVO auto-dispatch + single-agent (RESCUE-1) dispatch strip.
    const members = state.latestTeamMembers || [];
    if (!members.length) {
      el.dispatchStrip.innerHTML = '<p class="empty-note">No rescue team roster loaded — resize via Admin.</p>';
      return;
    }

    const visible = members.filter(m => m.status !== "hold");
    if (!visible.length) {
      el.dispatchStrip.innerHTML = '<p class="empty-note">All members on HOLD — awaiting CMD leader assignment.</p>';
      return;
    }

    el.dispatchStrip.innerHTML = visible.map(m => {
      const status = (m.status || "").toUpperCase();
      const statusClass = status === "ARRIVED" ? "is-available" : (status === "EN_ROUTE" ? "is-enroute" : "is-busy");
      return `
        <div class="hw-team-card ${statusClass} team-member-card team-member-${m.status}">
          <div class="hw-team-name">🚑 ${escapeHtml(m.callsign)}</div>
          <div class="hw-team-status">${escapeHtml(status)}${m.assigned_victim_id ? " → " + escapeHtml(m.assigned_victim_id) : ""}</div>
        </div>`;
    }).join("");
  }

  // ------------------------------------------------------------------ //
  // Render: Geotechnical Slope Monitoring Nodes
  // ------------------------------------------------------------------ //

  function renderSlopeNodes(nodesData) {
    const container = document.getElementById("hwSlopeNodesGrid");
    if (!container) return;
    if (!nodesData || !nodesData.nodes) {
      container.innerHTML = '<p class="empty-note">Awaiting slope node telemetry…</p>';
      return;
    }
    const nodes = Object.values(nodesData.nodes);
    container.innerHTML = nodes.map(n => {
      const riskClass = (n.risk_level || "LOW").toLowerCase();
      const riskColor = n.risk_level === "CRITICAL" ? "#ef4444" : (n.risk_level === "HIGH" ? "#f97316" : (n.risk_level === "MODERATE" ? "#eab308" : "#22c55e"));
      return `
        <div class="stat-card" style="background: var(--surface-card, #121826); border: 1px solid rgba(255,255,255,0.08); border-radius: 10px; padding: 14px; position: relative; overflow: hidden;">
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
            <div style="font-weight: 700; font-size: 14px; color: var(--ink);">${escapeHtml(n.node_id)}</div>
            <span class="badge" style="background: ${riskColor}22; color: ${riskColor}; border: 1px solid ${riskColor}55; font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 6px;">${escapeHtml(n.risk_level)} (${n.landslide_risk_score})</span>
          </div>
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-bottom: 10px;">
            <div style="background: rgba(0,0,0,0.25); padding: 8px 10px; border-radius: 6px;">
              <div style="font-size: 10px; color: var(--ink-dim); text-transform: uppercase;">Soil Moisture</div>
              <div style="font-size: 18px; font-weight: 700; color: #38bdf8;">${n.soil_moisture_pct.toFixed(1)}%</div>
              <div style="font-size: 10px; color: ${n.moisture_trend && n.moisture_trend.includes('RISING') ? '#f97316' : 'var(--ink-dim)'};">${escapeHtml(n.moisture_trend)} (${n.moisture_rate > 0 ? '+' : ''}${n.moisture_rate.toFixed(1)}%/cyc)</div>
            </div>
            <div style="background: rgba(0,0,0,0.25); padding: 8px 10px; border-radius: 6px;">
              <div style="font-size: 10px; color: var(--ink-dim); text-transform: uppercase;">Tilt Angle</div>
              <div style="font-size: 18px; font-weight: 700; color: #fbbf24;">${n.tilt_angle_deg.toFixed(2)}°</div>
              <div style="font-size: 10px; color: ${n.tilt_trend && n.tilt_trend.includes('RISING') ? '#ef4444' : 'var(--ink-dim)'};">${escapeHtml(n.tilt_trend)} (${n.tilt_rate > 0 ? '+' : ''}${n.tilt_rate.toFixed(2)}°/cyc)</div>
            </div>
          </div>
          <div style="font-size: 11px; color: var(--ink-dim); display: flex; justify-content: space-between; border-top: 1px solid rgba(255,255,255,0.06); padding-top: 6px;">
            <span>Probe: <b style="color: ${n.status === 'ONLINE' ? '#22c55e' : '#ef4444'};">${escapeHtml(n.status)}</b></span>
            <span>Persistence: <b>${n.persistence_cycles || 0} cyc</b></span>
          </div>
        </div>
      `;
    }).join("");
  }

  // ------------------------------------------------------------------ //
  // Render: Optical & Thermal Camera Telemetry Station
  // ------------------------------------------------------------------ //

  function renderCameraThermal(camData, thmData, corrData) {
    const container = document.getElementById("hwCameraThermalGrid");
    if (!container) return;

    const cameras = (camData && camData.cameras) ? Object.values(camData.cameras) : [];
    const thermal = (thmData && thmData.thermal_cameras) ? Object.values(thmData.thermal_cameras) : [];

    if (!cameras.length && !thermal.length) {
      container.innerHTML = '<div class="empty-note">Awaiting camera and thermal telemetry…</div>';
      return;
    }

    let cardsHtml = "";

    // Render correlation badge if present
    if (corrData && corrData.correlation) {
      const c = corrData.correlation;
      const caseColor = c.correlation_case === "CASE_4_QUAD_SENSOR_CORROBORATED" ? "#22c55e" :
                        c.correlation_case === "CASE_1_STRONG_SURVIVOR" ? "#38bdf8" :
                        c.correlation_case === "CASE_2_POSSIBLE_FALSE_POSITIVE" ? "#f97316" :
                        c.correlation_case === "CASE_3_HIDDEN_OBSCURED_SURVIVOR" ? "#a855f7" : "#64748b";
      cardsHtml += `
        <div class="stat-card" style="grid-column: 1 / -1; background: var(--surface-card, #121826); border: 1px solid ${caseColor}55; border-radius: 10px; padding: 12px 16px; margin-bottom: 4px;">
          <div style="display: flex; justify-content: space-between; align-items: center;">
            <span style="font-weight: 700; color: ${caseColor}; font-size: 13px;">🎯 Cross-Modal AI Correlation (${escapeHtml(c.victim_id || state.selectedVictimId)})</span>
            <span class="badge" style="background: ${caseColor}22; color: ${caseColor}; font-weight: 700; font-size: 11px; padding: 2px 8px; border-radius: 4px;">${escapeHtml(c.correlation_case)} (${Math.round((c.combined_confidence || 0) * 100)}% Conf)</span>
          </div>
          <div style="font-size: 12px; color: var(--ink); margin-top: 6px;">${escapeHtml(c.explainable_summary)}</div>
          <div style="margin-top: 6px; display: flex; gap: 6px; flex-wrap: wrap;">
            ${(c.evidence_tokens || []).map(t => `<span style="font-size: 10px; background: rgba(56,189,248,0.15); color: #38bdf8; padding: 2px 6px; border-radius: 4px;">${escapeHtml(t)}</span>`).join("")}
            ${(c.penalties_applied || []).map(p => `<span style="font-size: 10px; background: rgba(239,68,68,0.15); color: #ef4444; padding: 2px 6px; border-radius: 4px;">⚠️ ${escapeHtml(p)}</span>`).join("")}
          </div>
        </div>
      `;
    }

    // Optical Camera Cards
    cameras.forEach(cam => {
      const isOnline = cam.status === "ONLINE";
      const statusColor = isOnline ? "#22c55e" : "#ef4444";
      const humanDet = cam.detection_state === "PERSON_DETECTED" || cam.detection_state === "MULTIPLE_PERSONS";
      const detColor = humanDet ? "#22c55e" : (cam.detection_state === "DEBRIS" ? "#eab308" : "#94a3b8");
      cardsHtml += `
        <div class="stat-card" style="background: var(--surface-card, #121826); border: 1px solid rgba(255,255,255,0.08); border-radius: 10px; padding: 14px;">
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
            <div style="font-weight: 700; font-size: 14px; color: var(--ink);">📷 ${escapeHtml(cam.camera_id)} <span style="font-size: 11px; color: var(--ink-dim);">(${escapeHtml(cam.victim_id || "WIDE-AREA")})</span></div>
            <span class="badge" style="background: ${detColor}22; color: ${detColor}; border: 1px solid ${detColor}55; font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 6px;">${escapeHtml(cam.detection_state)}</span>
          </div>
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-bottom: 10px;">
            <div style="background: rgba(0,0,0,0.25); padding: 8px; border-radius: 6px;">
              <div style="font-size: 10px; color: var(--ink-dim); text-transform: uppercase;">Confidence / People</div>
              <div style="font-size: 16px; font-weight: 700; color: #38bdf8;">${Math.round((cam.confidence || 0) * 100)}% <span style="font-size: 12px; color: var(--ink); font-weight: 500;">(${cam.person_count} pers)</span></div>
            </div>
            <div style="background: rgba(0,0,0,0.25); padding: 8px; border-radius: 6px;">
              <div style="font-size: 10px; color: var(--ink-dim); text-transform: uppercase;">Visibility / Occl</div>
              <div style="font-size: 16px; font-weight: 700; color: #fbbf24;">${Math.round((cam.visibility || 1) * 100)}% <span style="font-size: 12px; color: #ef4444; font-weight: 500;">(${Math.round((cam.occlusion || 0) * 100)}% occ)</span></div>
            </div>
          </div>
          <div style="font-size: 11px; color: var(--ink-dim); display: flex; justify-content: space-between; border-top: 1px solid rgba(255,255,255,0.06); padding-top: 6px;">
            <span>Channel: <b style="color: ${statusColor};">${escapeHtml(cam.status)}</b></span>
            <span>Class: <b>${escapeHtml(cam.classification)} (${Math.round((cam.classification_confidence || 0) * 100)}%)</b></span>
          </div>
        </div>
      `;
    });

    // Thermal Camera Cards
    thermal.forEach(thm => {
      const isOnline = thm.status === "ONLINE";
      const statusColor = isOnline ? "#22c55e" : "#ef4444";
      const isHeat = thm.human_signature;
      const isFire = thm.fire_hotspot;
      const thmColor = isFire ? "#ef4444" : (isHeat ? "#22c55e" : (thm.hot_debris ? "#f97316" : "#94a3b8"));
      cardsHtml += `
        <div class="stat-card" style="background: var(--surface-card, #121826); border: 1px solid rgba(255,255,255,0.08); border-radius: 10px; padding: 14px;">
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
            <div style="font-weight: 700; font-size: 14px; color: var(--ink);">🌡️ ${escapeHtml(thm.camera_id)} <span style="font-size: 11px; color: var(--ink-dim);">(${escapeHtml(thm.victim_id || "LWIR-WIDE")})</span></div>
            <span class="badge" style="background: ${thmColor}22; color: ${thmColor}; border: 1px solid ${thmColor}55; font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 6px;">${escapeHtml(thm.detection_type)}</span>
          </div>
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-bottom: 10px;">
            <div style="background: rgba(0,0,0,0.25); padding: 8px; border-radius: 6px;">
              <div style="font-size: 10px; color: var(--ink-dim); text-transform: uppercase;">Est Temp / ΔT</div>
              <div style="font-size: 16px; font-weight: 700; color: #f43f5e;">${thm.estimated_temperature ? thm.estimated_temperature.toFixed(1) : 20}°C <span style="font-size: 12px; color: var(--ink); font-weight: 500;">(Δ${thm.temperature_delta ? thm.temperature_delta.toFixed(1) : 0}°C)</span></div>
            </div>
            <div style="background: rgba(0,0,0,0.25); padding: 8px; border-radius: 6px;">
              <div style="font-size: 10px; color: var(--ink-dim); text-transform: uppercase;">Thermal Conf / Sigs</div>
              <div style="font-size: 16px; font-weight: 700; color: #38bdf8;">${Math.round((thm.thermal_confidence || 0) * 100)}% <span style="font-size: 12px; color: var(--ink); font-weight: 500;">(${thm.heat_signature_count || 0} sigs)</span></div>
            </div>
          </div>
          <div style="font-size: 11px; color: var(--ink-dim); display: flex; justify-content: space-between; border-top: 1px solid rgba(255,255,255,0.06); padding-top: 6px;">
            <span>Sensor: <b style="color: ${statusColor};">${escapeHtml(thm.status)}</b></span>
            <span>Contrast: <b>${thm.thermal_contrast ? thm.thermal_contrast.toFixed(1) : '1.0'}x</b></span>
          </div>
        </div>
      `;
    });

    container.innerHTML = cardsHtml;
  }

  // ------------------------------------------------------------------ //
  // Render: Meteorological Rainfall Precipitation Station
  // ------------------------------------------------------------------ //

  function renderRainfallStation(rainData) {
    const container = document.getElementById("hwRainfallGrid");
    if (!container) return;

    const r = (rainData && rainData.rainfall) ? rainData.rainfall : null;
    if (!r) {
      container.innerHTML = '<div class="empty-note">Awaiting rainfall precipitation telemetry…</div>';
      return;
    }

    const isOnline = r.status === "ONLINE";
    const statusColor = isOnline ? "#22c55e" : "#ef4444";
    const rate = r.rainfall_rate_mm_h != null ? r.rainfall_rate_mm_h : 0.0;
    const cumul = r.cumulative_rainfall_mm != null ? r.cumulative_rainfall_mm : 0.0;
    const cls = r.classification || "NO_RAIN";
    const sev = r.severity || "LOW";

    const clsColor = cls === "EXTREME" ? "#ef4444" :
                     cls === "VERY_HEAVY" ? "#f43f5e" :
                     cls === "HEAVY" ? "#f97316" :
                     cls === "MODERATE" ? "#eab308" :
                     cls === "LIGHT" ? "#38bdf8" : "#94a3b8";

    const trendIcon = (r.trend || "").includes("INCREASING") ? "↗️" :
                      (r.trend || "").includes("DECREASING") ? "↘️" : "➡️";

    container.innerHTML = `
      <div class="stat-card" style="background: var(--surface-card, #121826); border: 1px solid rgba(255,255,255,0.08); border-radius: 10px; padding: 16px;">
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px;">
          <div style="font-weight: 700; font-size: 15px; color: var(--ink);">
            🌧️ ${escapeHtml(r.sensor_id || "ENV-RAIN-01")} <span style="font-size: 11px; color: var(--ink-dim);">(${escapeHtml(r.device_id || "DEV-RAIN-01")})</span>
          </div>
          <span class="badge" style="background: ${clsColor}22; color: ${clsColor}; border: 1px solid ${clsColor}55; font-size: 12px; font-weight: 700; padding: 3px 10px; border-radius: 6px;">
            ${escapeHtml(cls)} (${escapeHtml(sev)})
          </span>
        </div>
        <div style="display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 10px; margin-bottom: 12px;">
          <div style="background: rgba(0,0,0,0.25); padding: 10px; border-radius: 6px;">
            <div style="font-size: 10px; color: var(--ink-dim); text-transform: uppercase;">Precipitation Rate</div>
            <div style="font-size: 20px; font-weight: 800; color: ${clsColor};">${rate.toFixed(1)} <span style="font-size: 12px; color: var(--ink-dim);">mm/h</span></div>
            <div style="font-size: 10px; color: var(--ink-dim); margin-top: 2px;">Trend: ${trendIcon} ${escapeHtml(r.trend || "STABLE")}</div>
          </div>
          <div style="background: rgba(0,0,0,0.25); padding: 10px; border-radius: 6px;">
            <div style="font-size: 10px; color: var(--ink-dim); text-transform: uppercase;">Cumulative Volume</div>
            <div style="font-size: 20px; font-weight: 800; color: #38bdf8;">${cumul.toFixed(1)} <span style="font-size: 12px; color: var(--ink-dim);">mm</span></div>
            <div style="font-size: 10px; color: var(--ink-dim); margin-top: 2px;">Δ Rate: ${r.rate_of_change > 0 ? '+' : ''}${(r.rate_of_change || 0).toFixed(1)} mm/h/cyc</div>
          </div>
          <div style="background: rgba(0,0,0,0.25); padding: 10px; border-radius: 6px;">
            <div style="font-size: 10px; color: var(--ink-dim); text-transform: uppercase;">Confidence &amp; Probe</div>
            <div style="font-size: 20px; font-weight: 800; color: #a855f7;">${Math.round((r.confidence || 0.98) * 100)}%</div>
            <div style="font-size: 10px; color: ${statusColor}; font-weight: 600; margin-top: 2px;">Status: ${escapeHtml(r.status || "ONLINE")}</div>
          </div>
        </div>
        <div style="display: flex; gap: 8px; flex-wrap: wrap;">
          ${rate >= 30.0 ? '<span style="font-size: 10px; background: rgba(239,68,68,0.15); color: #ef4444; padding: 3px 8px; border-radius: 4px; font-weight: 600;">⚠️ FLOOD TRIGGER ACTIVE</span>' : ''}
          ${rate >= 25.0 ? '<span style="font-size: 10px; background: rgba(249,115,22,0.15); color: #f97316; padding: 3px 8px; border-radius: 4px; font-weight: 600;">⛰️ LANDSLIDE SATURATION RISK</span>' : ''}
          ${cumul >= 100.0 ? '<span style="font-size: 10px; background: rgba(239,68,68,0.2); color: #ef4444; padding: 3px 8px; border-radius: 4px; font-weight: 700;">🚨 CRITICAL ACCUMULATION THRESHOLD</span>' : ''}
        </div>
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
    el.pipelineSub.textContent = "idle";
    el.statusMessage.textContent = msg;
    el.victimTabs.innerHTML = `<p class="empty-note">${escapeHtml(msg)}</p>`;
    el.pipelineSvg.innerHTML = `<text x="20" y="40" fill="var(--ink-faint)" font-family="var(--font-display)" font-size="13">${escapeHtml(msg)}</text>`;
    el.dispatchStrip.innerHTML = `<p class="empty-note">${escapeHtml(msg)}</p>`;
  }

  poll();
})();
