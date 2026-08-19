/* ==========================================================================
   RIDGEWATCH commander console client
   Direct unauthenticated access to Commander Console & Live Operations.
   ========================================================================== */

(() => {
  "use strict";

  // ------------------------------------------------------------------ //
  // Config
  // ------------------------------------------------------------------ //

  const POLL_MS = 4000;
  const NEAREST_SUGGESTION_COUNT = 3;

  const apiBase = RidgeWatchConfig.getApiBase();

  const TRIAGE_COLORS = {
    HIGH: "#ff4438",
    MEDIUM: "#ff9f0a",
    LOW: "#ffd60a",
    NO_VITAL_SIGNS: "#6e7a7d",
    SAFE: "#34d399",
  };

  // Seeded with the Himalaya default so the map has *something* to project
  // against before the first /commander/overview response arrives; poll()
  // keeps this in sync with whatever scenario is actually running afterward.
  let SITE_ORIGIN = { latitude: 32.3739, longitude: 77.2491, altitude_m: 3950 };
  const METERS_PER_DEG_LAT = 111320;
  const MAP_SIZE = 600;          // svg viewBox units, matches commander.html's viewBox="0 0 600 600"
  const MAP_METERS_SPAN = 180;   // meters shown edge-to-edge

  // ------------------------------------------------------------------ //
  // API helpers
  // ------------------------------------------------------------------ //

  class ApiError extends Error {
    constructor(status, detail) {
      super(detail || `HTTP ${status}`);
      this.status = status;
    }
  }

  async function apiPost(path, payload) {
    const res = await fetch(apiBase + path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new ApiError(res.status, body.detail || res.statusText);
    }
    return res.json();
  }

  // ------------------------------------------------------------------ //
  // Map projection helpers
  // ------------------------------------------------------------------ //

  function metersPerDegLon(latDeg) {
    return METERS_PER_DEG_LAT * Math.cos((latDeg * Math.PI) / 180);
  }

  function toLocalMeters(loc) {
    const dLat = loc.latitude - SITE_ORIGIN.latitude;
    const dLon = loc.longitude - SITE_ORIGIN.longitude;
    return {
      east: dLon * metersPerDegLon(SITE_ORIGIN.latitude),
      north: dLat * METERS_PER_DEG_LAT,
    };
  }

  function metersToSvg(m) {
    const scale = MAP_SIZE / MAP_METERS_SPAN;
    return {
      x: MAP_SIZE / 2 + m.east * scale,
      y: MAP_SIZE / 2 - m.north * scale,
    };
  }

  function locToSvg(loc) {
    return metersToSvg(toLocalMeters(loc));
  }

  function svgEl(tag, attrs) {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, v);
    return node;
  }

  // ------------------------------------------------------------------ //
  // State & Elements
  // ------------------------------------------------------------------ //

  let scenarioName = null;
  let lastMembers = [];

  const el = {
    mainView: document.getElementById("cmdMainView"),
    map: document.getElementById("cmdMap"),
    memberList: document.getElementById("cmdMemberList"),
    suggestPanel: document.getElementById("cmdSuggestPanel"),
    suggestMember: document.getElementById("cmdSuggestMember"),
    suggestList: document.getElementById("cmdSuggestList"),
    assignFormPanel: document.getElementById("cmdAssignFormPanel"),
    formScenario: document.getElementById("cmdFormScenario"),
    formTeam: document.getElementById("cmdFormTeam"),
    formMember: document.getElementById("cmdFormMember"),
    formVictim: document.getElementById("cmdFormVictim"),
    confirmBanner: document.getElementById("cmdConfirmBanner"),
    confirmIcon: document.getElementById("cmdConfirmIcon"),
    confirmText: document.getElementById("cmdConfirmText"),
    formAssignBtn: document.getElementById("cmdFormAssignBtn"),
    formResult: document.getElementById("cmdFormResult"),
    pressureVal: document.getElementById("cmdPressureVal"),
    pressureTrend: document.getElementById("cmdPressureTrend"),
    pressureStatus: document.getElementById("cmdPressureStatus"),
    pressureRate: document.getElementById("cmdPressureRate"),
    pressureModeBadge: document.getElementById("cmdPressureModeBadge"),
    pressureSvg: document.getElementById("cmdPressureSvg"),
    confidenceScore: document.getElementById("cmdConfidenceScore"),
    evidenceList: document.getElementById("cmdEvidenceList"),
  };

  // ------------------------------------------------------------------ //
  // Polling: GET /commander/overview & Barometric Pressure
  // ------------------------------------------------------------------ //

  async function poll() {
    try {
      const res = await fetch(`${apiBase}/commander/overview`);
      if (res.ok) {
        const data = await res.json();
        if (data.scenario && data.scenario.site_origin) SITE_ORIGIN = data.scenario.site_origin;
        scenarioName = (data.scenario && data.scenario.scenario_name) || null;
        renderMap(data.victims || [], data.team_members || []);
        renderMemberList(data.team_members || []);
        populateTeamDropdown(data.team_members || []);

        for (const arrived of (data.newly_arrived || [])) {
          showArrivalToast(`✅ ${arrived.callsign} reached ${arrived.assigned_victim_id}!`);
        }
      }

      await pollPressureTelemetry();
      await pollLandslideTelemetry();
      await pollCameraThermalTelemetry();
      await pollRainfallTelemetry();
    } catch (e) {
      /* transient poll failure (network hiccup, scenario not started yet) — try again next cycle */
    }
    setTimeout(poll, POLL_MS);
  }

  async function pollRainfallTelemetry() {
    try {
      const rainRes = await fetch(`${apiBase}/sensors/rainfall/current`);
      if (rainRes.ok) {
        const data = await rainRes.json();
        const r = data.rainfall || {};
        const rate = r.rainfall_rate_mm_h != null ? r.rainfall_rate_mm_h : 0.0;
        const cumul = r.cumulative_rainfall_mm != null ? r.cumulative_rainfall_mm : 0.0;
        const cls = r.classification || "NO_RAIN";
        const sev = r.severity || "LOW";
        const trend = r.trend || "STABLE";

        const clsColor = cls === "EXTREME" ? "#ef4444" :
                         cls === "VERY_HEAVY" ? "#f43f5e" :
                         cls === "HEAVY" ? "#f97316" :
                         cls === "MODERATE" ? "#eab308" :
                         cls === "LIGHT" ? "#38bdf8" : "#94a3b8";

        const elRate = document.getElementById("cmdRainfallRate");
        const elRiskBadge = document.getElementById("cmdRainfallRiskBadge");
        const elClassBadge = document.getElementById("cmdRainfallClassBadge");
        const elTrendBadge = document.getElementById("cmdRainfallTrendBadge");
        const elSummary = document.getElementById("cmdRainfallSummary");
        const elCumul = document.getElementById("cmdRainfallCumul");
        const elRoc = document.getElementById("cmdRainfallRoc");
        const elStatus = document.getElementById("cmdRainfallStatusBadge");
        const elConf = document.getElementById("cmdRainfallConfBadge");
        const elFlood = document.getElementById("cmdRainfallCompoundFlood");
        const elLandslide = document.getElementById("cmdRainfallCompoundLandslide");
        const elBadges = document.getElementById("cmdRainfallEvidenceBadges");

        if (elRate) {
          elRate.textContent = rate.toFixed(1);
          elRate.style.color = clsColor;
        }
        if (elRiskBadge) {
          elRiskBadge.textContent = `${cls} (${rate.toFixed(1)} mm/h)`;
          elRiskBadge.style.background = `${clsColor}22`;
          elRiskBadge.style.color = clsColor;
          elRiskBadge.style.borderColor = `${clsColor}66`;
        }
        if (elClassBadge) {
          elClassBadge.textContent = cls;
          elClassBadge.style.background = `${clsColor}22`;
          elClassBadge.style.color = clsColor;
          elClassBadge.style.borderColor = `${clsColor}66`;
        }
        if (elTrendBadge) {
          elTrendBadge.textContent = trend;
        }
        if (elSummary) {
          elSummary.textContent = `Precipitation intensity is ${cls} (${rate.toFixed(1)} mm/h). Cumulative: ${cumul.toFixed(1)} mm.`;
        }
        if (elCumul) {
          elCumul.textContent = `${cumul.toFixed(1)} mm`;
          elCumul.style.color = cumul >= 100.0 ? "#ef4444" : "#38bdf8";
        }
        if (elRoc) {
          elRoc.textContent = `(Δ ${(r.rate_of_change || 0.0).toFixed(1)} mm/h/cyc)`;
        }
        if (elStatus) {
          elStatus.textContent = r.status || "ONLINE";
          elStatus.style.color = r.status === "ONLINE" ? "#22c55e" : "#ef4444";
        }
        if (elConf) {
          elConf.textContent = `${Math.round((r.confidence || 0.98) * 100)}% Conf`;
        }

        if (elFlood) {
          if (rate >= 30.0) {
            elFlood.innerHTML = '🌊 Flash Flood Driver: <span style="color:#ef4444; font-weight:800;">ACTIVE CRITICAL</span>';
          } else {
            elFlood.innerHTML = '🌊 Flash Flood Driver: <span style="color:#94a3b8;">INACTIVE</span>';
          }
        }

        if (elLandslide) {
          if (rate >= 25.0) {
            elLandslide.innerHTML = '⛰️ Landslide Driver: <span style="color:#f97316; font-weight:800;">ACTIVE ELEVATED</span>';
          } else {
            elLandslide.innerHTML = '⛰️ Landslide Driver: <span style="color:#94a3b8;">INACTIVE</span>';
          }
        }

        if (elBadges) {
          const badges = [];
          if (rate >= 100.0) badges.push('<span class="badge" style="font-size:10px; background:rgba(239,68,68,0.2); color:#ef4444; font-weight:700;">🚨 CLOUDBURST</span>');
          if (rate >= 50.0) badges.push('<span class="badge" style="font-size:10px; background:rgba(244,63,94,0.2); color:#f43f5e; font-weight:700;">⚠️ DOWNPOUR</span>');
          if (cumul >= 100.0) badges.push('<span class="badge" style="font-size:10px; background:rgba(239,68,68,0.2); color:#ef4444; font-weight:700;">⚠️ CRITICAL ACCUMULATION</span>');
          elBadges.innerHTML = badges.join(" ");
        }
      }
    } catch (err) {
      /* ignore transient errors */
    }
  }

  async function pollCameraThermalTelemetry() {
    try {
      const camRes = await fetch(`${apiBase}/sensors/camera/current`);
      const thmRes = await fetch(`${apiBase}/sensors/thermal/current`);
      const corrRes = await fetch(`${apiBase}/sensors/camera-thermal/correlation?victim_id=V1`);

      if (camRes.ok) {
        const camData = await camRes.json();
        const cam = camData.camera || {};
        const elCamState = document.getElementById("cmdCameraState");
        const elCamConf = document.getElementById("cmdCameraConfBadge");
        const elCamPers = document.getElementById("cmdCameraPersonsBadge");
        const elCamSub = document.getElementById("cmdCameraSub");

        if (elCamState) elCamState.textContent = cam.detection_state || "NO_DETECTION";
        if (elCamConf) elCamConf.textContent = `Conf: ${Math.round((cam.confidence || 0) * 100)}%`;
        if (elCamPers) elCamPers.textContent = `${cam.person_count || 0} Pers`;
        if (elCamSub) elCamSub.textContent = `Visibility: ${Math.round((cam.visibility || 1) * 100)}% · Occlusion: ${Math.round((cam.occlusion || 0) * 100)}%`;
      }

      if (thmRes.ok) {
        const thmData = await thmRes.json();
        const thm = thmData.thermal || {};
        const elThmTemp = document.getElementById("cmdThermalTemp");
        const elThmDelta = document.getElementById("cmdThermalDelta");
        const elThmType = document.getElementById("cmdThermalTypeBadge");
        const elThmConf = document.getElementById("cmdThermalConfBadge");
        const elThmSub = document.getElementById("cmdThermalSub");

        if (elThmTemp) elThmTemp.textContent = `${thm.estimated_temperature ? thm.estimated_temperature.toFixed(1) : '20.0'} °C`;
        if (elThmDelta) elThmDelta.textContent = `(Δ ${thm.temperature_delta ? thm.temperature_delta.toFixed(1) : '0.0'}°C)`;
        if (elThmType) {
          elThmType.textContent = thm.detection_type || "NO_HEAT";
          elThmType.style.background = thm.human_signature ? "rgba(34,197,94,0.15)" : (thm.fire_hotspot ? "rgba(239,68,68,0.15)" : "rgba(244,63,94,0.15)");
          elThmType.style.color = thm.human_signature ? "#22c55e" : (thm.fire_hotspot ? "#ef4444" : "#f43f5e");
        }
        if (elThmConf) elThmConf.textContent = `Conf: ${Math.round((thm.thermal_confidence || 0) * 100)}%`;
        if (elThmSub) elThmSub.textContent = `Smoke Penetration: High · Contrast: ${thm.thermal_contrast ? thm.thermal_contrast.toFixed(1) : '1.0'}x`;
      }

      if (corrRes.ok) {
        const corrData = await corrRes.json();
        const corr = corrData.correlation || {};
        const elCase = document.getElementById("cmdCorrelationCase");
        const elNarrative = document.getElementById("cmdCorrelationNarrative");
        const elTokens = document.getElementById("cmdCorrelationTokens");

        const caseColor = corr.correlation_case === "CASE_4_QUAD_SENSOR_CORROBORATED" ? "#22c55e" :
                          corr.correlation_case === "CASE_1_STRONG_SURVIVOR" ? "#38bdf8" :
                          corr.correlation_case === "CASE_2_POSSIBLE_FALSE_POSITIVE" ? "#f97316" :
                          corr.correlation_case === "CASE_3_HIDDEN_OBSCURED_SURVIVOR" ? "#a855f7" : "#64748b";

        if (elCase) {
          elCase.textContent = `${corr.correlation_case || "CORRELATION_ANALYZING"} (${Math.round((corr.combined_confidence || 0) * 100)}%)`;
          elCase.style.color = caseColor;
        }
        if (elNarrative) elNarrative.textContent = corr.explainable_summary || "Cross-modal sensor synergy nominal.";
        if (elTokens) {
          elTokens.innerHTML = (corr.evidence_tokens || []).map(t => `<span class="badge" style="font-size: 10px; background: rgba(56,189,248,0.15); color: #38bdf8; padding: 2px 6px; border-radius: 4px;">${escapeHtml(t)}</span>`).join("");
        }
      }
    } catch (err) {
      /* ignore transient errors */
    }
  }

  async function pollPressureTelemetry() {
    try {
      // 1. Fetch current pressure reading
      const curRes = await fetch(`${apiBase}/sensors/pressure/current`);
      if (curRes.ok) {
        const curData = await curRes.json();
        const p = curData.pressure || {};
        if (el.pressureVal) el.pressureVal.textContent = p.pressure_hpa != null ? p.pressure_hpa.toFixed(1) : "--";
        if (el.pressureRate) el.pressureRate.textContent = `Rate: ${p.rate_of_change != null ? (p.rate_of_change > 0 ? "+" : "") + p.rate_of_change.toFixed(2) : "0.0"} hPa/cycle`;

        if (el.pressureTrend) {
          const tr = p.trend || "STABLE";
          el.pressureTrend.textContent = tr.replace(/_/g, " ");
          el.pressureTrend.className = "badge-pressure-trend " + (
            tr === "RAPIDLY_FALLING" ? "trend-rapidly-falling" :
            tr === "FALLING" ? "trend-falling" :
            tr === "RAPIDLY_RISING" ? "trend-rapidly-rising" :
            tr === "RISING" ? "trend-rising" : "trend-stable"
          );
        }

        if (el.pressureStatus) {
          el.pressureStatus.textContent = p.status || "ONLINE";
          el.pressureStatus.className = `badge status-pill-${(p.status || "online").toLowerCase()}`;
        }
      }

      // 2. Fetch history for SVG chart
      const histRes = await fetch(`${apiBase}/sensors/pressure/history?limit=30`);
      if (histRes.ok) {
        const histData = await histRes.json();
        renderPressureChart(histData.history || []);
      }

      // 3. Fetch scenario assessment for explainable evidence
      const assessRes = await fetch(`${apiBase}/scenario/assessment`);
      if (assessRes.ok) {
        const assessData = await assessRes.json();
        if (el.confidenceScore) {
          el.confidenceScore.textContent = `Confidence Score: ${assessData.confidence_pct != null ? assessData.confidence_pct.toFixed(1) : "--"}% (${assessData.overall_risk || "LOW"} RISK)`;
        }
        if (el.evidenceList) {
          el.evidenceList.innerHTML = "";
          const evList = assessData.active_evidence || [];
          if (evList.length === 0) {
            el.evidenceList.innerHTML = `<li class="pressure-evidence-item">Atmospheric conditions nominal; no active warnings.</li>`;
          } else {
            for (const ev of evList) {
              const li = document.createElement("li");
              li.className = "pressure-evidence-item";
              li.textContent = `🔍 ${ev.evidence_label}: ${ev.description} (Conf: ${(ev.confidence * 100).toFixed(0)}%)`;
              el.evidenceList.appendChild(li);
            }
          }
        }
      }
    } catch (err) {
      /* ignore transient telemetry errors */
    }
  }

  async function pollLandslideTelemetry() {
    try {
      const nodesRes = await fetch(`${apiBase}/hazards/landslide/nodes`);
      if (nodesRes.ok) {
        const data = await nodesRes.json();
        const score = data.highest_risk_score || 0.0;
        const level = data.overall_risk_level || "LOW";
        const riskColor = level === "CRITICAL" ? "#ef4444" : (level === "HIGH" ? "#f97316" : (level === "MODERATE" ? "#eab308" : "#22c55e"));

        const elScore = document.getElementById("cmdLandslideRiskScore");
        const elBadge = document.getElementById("cmdLandslideRiskBadge");
        const elState = document.getElementById("cmdLandslideStateBadge");
        const elPersist = document.getElementById("cmdLandslidePersistBadge");
        const elAction = document.getElementById("cmdLandslideAction");
        const elNodesList = document.getElementById("cmdSlopeNodesList");
        const elFactorsList = document.getElementById("cmdLandslideFactorsList");

        if (elScore) {
          elScore.textContent = score.toFixed(1);
          elScore.style.color = riskColor;
        }
        if (elBadge) {
          elBadge.textContent = `${level} (${score.toFixed(1)})`;
          elBadge.style.background = `${riskColor}22`;
          elBadge.style.color = riskColor;
          elBadge.style.borderColor = `${riskColor}66`;
        }
        if (elAction) {
          elAction.textContent = data.recommended_action || "Routine slope stability monitoring active.";
        }

        const nodes = data.nodes ? Object.values(data.nodes) : [];
        if (nodes.length > 0) {
          const firstNode = nodes[0];
          if (elState) {
            elState.textContent = firstNode.event_state || "NORMAL";
            elState.style.color = riskColor;
          }
          if (elPersist) {
            elPersist.textContent = `Persist: ${firstNode.persistence_cycles || 0} cyc`;
          }
        }

        if (elNodesList && nodes.length > 0) {
          elNodesList.innerHTML = nodes.map(n => `
            <div style="display: flex; justify-content: space-between; align-items: center; background: rgba(0,0,0,0.25); padding: 6px 10px; border-radius: 6px; font-size: 11px;">
              <span style="font-weight: 700; color: var(--ink);">${escapeHtml(n.node_id)}</span>
              <span>💧 ${n.soil_moisture_pct.toFixed(1)}% <span style="color:var(--ink-dim);">(${escapeHtml(n.moisture_trend)})</span></span>
              <span>📐 ${n.tilt_angle_deg.toFixed(2)}° <span style="color:var(--ink-dim);">(${escapeHtml(n.tilt_trend)})</span></span>
              <span class="badge" style="background: ${n.risk_level === 'CRITICAL' ? '#ef444422' : '#22c55e22'}; color: ${n.risk_level === 'CRITICAL' ? '#ef4444' : '#22c55e'}; font-size: 10px; padding: 1px 6px;">${n.landslide_risk_score}</span>
            </div>
          `).join("");
        }

        if (elFactorsList) {
          const factors = [];
          for (const n of nodes) {
            if (n.contributing_factors) {
              for (const f of n.contributing_factors) {
                if (!factors.includes(f)) factors.push(f);
              }
            }
          }
          if (factors.length === 0) {
            elFactorsList.innerHTML = `<li class="empty-note">Stable slope equilibrium within nominal thresholds.</li>`;
          } else {
            elFactorsList.innerHTML = factors.map(f => `
              <li style="display: flex; align-items: center; gap: 6px; color: var(--ink);">
                <span style="color: ${riskColor};">⚠️</span> ${escapeHtml(f)}
              </li>
            `).join("");
          }
        }
      }
    } catch (err) {
      /* ignore transient polling errors */
    }
  }

  function renderPressureChart(history) {
    if (!el.pressureSvg) return;
    const svg = el.pressureSvg;
    svg.innerHTML = "";

    if (!history || history.length === 0) {
      const txt = svgEl("text", { x: "250", y: "80", "text-anchor": "middle", fill: "#8a96a3", "font-size": "12" });
      txt.textContent = "Awaiting pressure history data...";
      svg.appendChild(txt);
      return;
    }

    const W = 500, H = 160;
    const padL = 45, padR = 25, padT = 20, padB = 25;
    const chartW = W - padL - padR;
    const chartH = H - padT - padB;

    const values = history.map(h => parseFloat(h.pressure_hpa)).filter(v => !isNaN(v));
    if (values.length === 0) return;

    let minP = Math.min(...values);
    let maxP = Math.max(...values);
    if (maxP - minP < 4) {
      minP -= 2;
      maxP += 2;
    }

    // Grid lines
    for (let i = 0; i <= 3; i++) {
      const yVal = minP + (i / 3) * (maxP - minP);
      const y = padT + chartH - (i / 3) * chartH;
      const line = svgEl("line", { x1: padL, y1: y, x2: padL + chartW, y2: y, stroke: "#e2e8f0", "stroke-dasharray": "3 3" });
      const lbl = svgEl("text", { x: padL - 6, y: y + 4, "text-anchor": "end", fill: "#64748b", "font-size": "10", "font-family": "monospace" });
      lbl.textContent = yVal.toFixed(0);
      svg.appendChild(line);
      svg.appendChild(lbl);
    }

    // Points & Path
    const points = values.map((val, idx) => {
      const x = padL + (idx / Math.max(values.length - 1, 1)) * chartW;
      const y = padT + chartH - ((val - minP) / (maxP - minP)) * chartH;
      return { x, y, val };
    });

    const d = points.map((pt, i) => (i === 0 ? `M ${pt.x} ${pt.y}` : `L ${pt.x} ${pt.y}`)).join(" ");
    const path = svgEl("path", { d, fill: "none", stroke: "#0284c7", "stroke-width": "2.5", "stroke-linejoin": "round", "stroke-linecap": "round" });
    svg.appendChild(path);

    // Area fill under path
    if (points.length > 1) {
      const areaD = `${d} L ${points[points.length - 1].x} ${padT + chartH} L ${points[0].x} ${padT + chartH} Z`;
      const area = svgEl("path", { d: areaD, fill: "#0284c7", "fill-opacity": "0.1" });
      svg.insertBefore(area, path);
    }

    // Data points circles
    for (const pt of points) {
      const circ = svgEl("circle", { cx: pt.x, cy: pt.y, r: "3.5", fill: "#ffffff", stroke: "#0284c7", "stroke-width": "2" });
      svg.appendChild(circ);
    }
  }

  // ------------------------------------------------------------------ //
  // Dual-layer map render
  // ------------------------------------------------------------------ //

  function renderMap(victims, members) {
    const svg = el.map;
    svg.innerHTML = "";
    const layer = svgEl("g", {});

    // Layer 1: needy people — circle pins, triage color scheme
    for (const v of victims) {
      if (!v.location) continue;
      const pt = locToSvg(v.location);
      const color = TRIAGE_COLORS[v.triage_class] || TRIAGE_COLORS.NO_VITAL_SIGNS;
      const pin = svgEl("g", { transform: `translate(${pt.x}, ${pt.y})`, class: "cmd-victim-pin" });
      pin.appendChild(svgEl("circle", { r: 8, fill: color }));
      const label = svgEl("text", { x: 12, y: 4, class: "pin-label" });
      label.textContent = `${v.victim_id} · ${v.triage_class}`;
      pin.appendChild(label);
      layer.appendChild(pin);
    }

    // Layer 2: team members — square markers, distinct shape
    for (const m of members) {
      if (!m.location) continue;
      const pt = locToSvg(m.location);
      const statusColor = m.status === "hold" ? "#8a96a3" : m.status === "en_route" ? "#38bdf8" : "#34d399";
      const marker = svgEl("g", { transform: `translate(${pt.x}, ${pt.y})`, class: "cmd-member-pin" });
      marker.appendChild(svgEl("rect", { x: -6, y: -6, width: 12, height: 12, fill: statusColor }));
      const label = svgEl("text", { x: 12, y: 4, class: "pin-label" });
      label.textContent = m.callsign;
      marker.appendChild(label);
      layer.appendChild(marker);
    }

    svg.appendChild(layer);
  }

  function renderMemberList(members) {
    el.memberList.innerHTML = members.map(m => `
      <div class="cmd-member-row" data-member-id="${m.member_id}">
        <span>${m.callsign}</span>
        <span class="cmd-member-status status-${m.status} status-pill status-pill-${m.status}">${m.status.toUpperCase()}</span>
        ${m.team_id === "UNASSIGNED" ? `<span class="status-pill status-pill-unassigned" style="font-size:10.5px; padding:1px 7px; font-weight:700;">Unassigned - Pool</span>` : ""}
        ${m.assigned_victim_id ? `<span>→ ${m.assigned_victim_id}</span>` : ""}
      </div>
    `).join("") || "<div class='dim'>No tracked members yet — increase roster count in Testing Console.</div>";

    el.memberList.querySelectorAll(".cmd-member-row").forEach(row => {
      row.addEventListener("click", () => loadNearestSuggestions(row.dataset.memberId));
    });
  }

  // ------------------------------------------------------------------ //
  // Cascading dropdown assignment form (Team -> Member -> Nearest Victim -> HOLD check -> Confirm & Assign)
  // ------------------------------------------------------------------ //

  function populateTeamDropdown(members) {
    lastMembers = members;
    const teamIds = [...new Set(members.map(m => m.team_id))];
    const prev = el.formTeam.value;
    el.formTeam.innerHTML = `<option value="">Select team…</option>` +
      teamIds.map(t => `<option value="${t}">${t === "UNASSIGNED" ? "Unassigned - Pool" : t}</option>`).join("");
    if (teamIds.includes(prev)) el.formTeam.value = prev;
    el.formScenario.value = scenarioName || "—";
  }

  function resetVictimAndBanner() {
    el.formVictim.innerHTML = `<option value="">Select member first…</option>`;
    el.formVictim.disabled = true;
    el.confirmBanner.hidden = true;
    el.formAssignBtn.disabled = true;
    el.formResult.textContent = "";
  }

  el.formTeam.addEventListener("change", () => {
    const teamId = el.formTeam.value;
    const membersInTeam = lastMembers.filter(m => m.team_id === teamId);
    el.formMember.innerHTML = `<option value="">Select member…</option>` +
      membersInTeam.map(m => `<option value="${m.member_id}" data-status="${m.status}">${m.callsign} (${m.status.toUpperCase()})</option>`).join("");
    el.formMember.disabled = !teamId;
    resetVictimAndBanner();
  });

  el.formMember.addEventListener("change", async () => {
    const memberId = el.formMember.value;
    resetVictimAndBanner();
    if (!memberId) return;

    const selectedOption = el.formMember.selectedOptions[0];
    const memberStatus = selectedOption.dataset.status;

    // Confirmation banner - make sure status is HOLD
    if (memberStatus !== "hold") {
      el.confirmBanner.hidden = false;
      el.confirmIcon.textContent = "🚫";
      el.confirmText.textContent = `This member is already ${memberStatus.toUpperCase()} — cannot reassign. Pick a HOLD member.`;
      el.formVictim.disabled = true;
      el.formAssignBtn.disabled = true;
      return;
    }

    el.confirmBanner.hidden = false;
    el.confirmIcon.textContent = "✅";
    el.confirmText.textContent = "Member status is HOLD — safe to assign.";

    try {
      const res = await fetch(`${apiBase}/commander/nearest/${memberId}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      el.formVictim.innerHTML = `<option value="">Select victim…</option>` +
        (data.suggestions || []).map(s =>
          `<option value="${s.victim_id}">${s.victim_id} — ${s.triage_class} — ${s.distance_label}</option>`
        ).join("");
      el.formVictim.disabled = false;
    } catch (e) {
      el.formResult.textContent = `❌ Could not load nearest victims: ${e.message}`;
    }
  });

  el.formVictim.addEventListener("change", () => {
    el.formAssignBtn.disabled = !el.formVictim.value;
  });

  el.formAssignBtn.addEventListener("click", async () => {
    const member_id = el.formMember.value;
    const victim_id = el.formVictim.value;
    el.formAssignBtn.disabled = true;
    try {
      const res = await fetch(`${apiBase}/commander/assign`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ member_id, victim_id }),
      });
      if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || "Assign failed");
      el.formResult.textContent = `✅ ${member_id} assigned to ${victim_id} — GO signal sent.`;
      el.formMember.value = "";
      resetVictimAndBanner();
      el.formTeam.dispatchEvent(new Event("change"));
    } catch (err) {
      el.formResult.textContent = `❌ ${err.message}`;
      el.formAssignBtn.disabled = false;
    }
  });

  // ------------------------------------------------------------------ //
  // Nearest-needy-people suggestions for a selected member
  // ------------------------------------------------------------------ //

  async function loadNearestSuggestions(memberId) {
    try {
      const res = await fetch(`${apiBase}/commander/nearest/${memberId}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();

      el.suggestPanel.hidden = false;
      el.suggestMember.textContent = data.member.callsign;
      el.suggestList.innerHTML = data.suggestions.map(s => `
        <div class="cmd-suggest-row" data-victim-id="${s.victim_id}">
          <span class="cmd-suggest-triage" style="color:${TRIAGE_COLORS[s.triage_class] || TRIAGE_COLORS.NO_VITAL_SIGNS}">${s.triage_class}</span>
          <span>${s.victim_id}</span>
          <span class="cmd-suggest-dist">${s.distance_label}</span>
          <button class="btn btn-primary btn-small cmd-assign-btn" data-member-id="${memberId}" data-victim-id="${s.victim_id}">Send to Watch</button>
        </div>
      `).join("") || "<div class='dim'>No needy people currently detected.</div>";

      el.suggestList.querySelectorAll(".cmd-assign-btn").forEach(btn => {
        btn.addEventListener("click", () => assignMemberToVictim(btn));
      });
    } catch (err) {
      el.suggestList.innerHTML = `<div class="dim">Failed to load: ${err.message}</div>`;
    }
  }

  // ------------------------------------------------------------------ //
  // Manual assignment — the "GO" signal (POST /commander/assign)
  // ------------------------------------------------------------------ //

  async function assignMemberToVictim(btn) {
    btn.disabled = true;
    btn.textContent = "Sending...";
    try {
      const res = await fetch(`${apiBase}/commander/assign`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ member_id: btn.dataset.memberId, victim_id: btn.dataset.victimId }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      el.suggestPanel.hidden = true;
    } catch (err) {
      btn.disabled = false;
      btn.textContent = "❌ Failed — retry";
    }
  }

  function showArrivalToast(text) {
    const toast = document.createElement("div");
    toast.className = "cmd-arrival-toast";
    toast.textContent = text;
    document.body.appendChild(toast);
    setTimeout(() => toast.remove(), 5000);
  }

  // Start polling immediately on page load
  poll();
})();
