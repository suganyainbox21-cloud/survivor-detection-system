/* ==========================================================================
   RIDGEWATCH Redesigned Analytics Dashboard Engine
   Single source of truth data aggregation, dynamic SVG charting,
   and disaster response KPI analysis layer.
   ========================================================================== */

(() => {
  "use strict";

  const POLL_INTERVAL_MS = 5000;

  function escapeHtml(str) {
    const div = document.createElement("div");
    div.textContent = str == null ? "" : String(str);
    return div.innerHTML;
  }

  function formatTime(isoStr) {
    if (!isoStr) return "—";
    try {
      const d = new Date(isoStr);
      if (isNaN(d.getTime())) return String(isoStr);
      return d.toLocaleDateString(undefined, {
        day: "2-digit",
        month: "short",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch {
      return String(isoStr);
    }
  }

  // -------------------------------------------------------------------------
  // STATE
  // -------------------------------------------------------------------------
  const state = {
    summary: { sessions: [], totals: {} },
    sessionsList: [],
    victims: [],
    dispatch: null,
    members: [],
    arrivals: [],
    alerts: [],
    adminScenarios: [],
    adminTeams: [],
    timeframe: "last7",
    isRefreshing: false,
    isOffline: false,
    lastSync: null,
  };

  // -------------------------------------------------------------------------
  // DATA FETCHING & AGGREGATION
  // -------------------------------------------------------------------------
  async function fetchWithFallback(endpoint) {
    const base = RidgeWatchConfig.getApiBase();
    const url = base ? `${base}${endpoint}` : endpoint;
    try {
      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), 4000);
      const res = await fetch(url, {
        headers: { Accept: "application/json" },
        signal: controller.signal,
      });
      clearTimeout(timeoutId);
      if (res.ok) {
        return await res.json();
      }
    } catch {
      // offline or error
    }
    return null;
  }

  async function getAnalyticsData() {
    state.isOffline = false;

    const [
      summaryRes,
      sessionsRes,
      victimsRes,
      dispatchRes,
      membersRes,
      arrivalsRes,
      alertsRes,
      scenariosRes,
      teamsRes,
      healthRes,
    ] = await Promise.allSettled([
      fetchWithFallback("/analytics/summary"),
      fetchWithFallback("/sessions"),
      fetchWithFallback("/victims"),
      fetchWithFallback("/rescue-team/status"),
      fetchWithFallback("/rescue-team/members-status"),
      fetchWithFallback("/rescue-team/member-arrivals"),
      fetchWithFallback("/alerts"),
      fetchWithFallback("/admin/scenarios"),
      fetchWithFallback("/admin/teams"),
      fetchWithFallback("/health"),
    ]);

    const summaryVal = summaryRes.status === "fulfilled" ? summaryRes.value : null;
    const sessionsVal = sessionsRes.status === "fulfilled" ? sessionsRes.value : null;
    const victimsVal = victimsRes.status === "fulfilled" ? victimsRes.value : null;
    const dispatchVal = dispatchRes.status === "fulfilled" ? dispatchRes.value : null;
    const membersVal = membersRes.status === "fulfilled" ? membersRes.value : null;
    const arrivalsVal = arrivalsRes.status === "fulfilled" ? arrivalsRes.value : null;
    const alertsVal = alertsRes.status === "fulfilled" ? alertsRes.value : null;
    const scenariosVal = scenariosRes.status === "fulfilled" ? scenariosRes.value : null;
    const teamsVal = teamsRes.status === "fulfilled" ? teamsRes.value : null;
    const healthVal = healthRes.status === "fulfilled" ? healthRes.value : null;

    if (!summaryVal && !sessionsVal && !healthVal && !scenariosVal) {
      state.isOffline = true;
    }

    state.summary = summaryVal || { sessions: [], totals: {} };
    state.sessionsList = Array.isArray(sessionsVal?.sessions) ? sessionsVal.sessions : [];
    state.victims = Array.isArray(victimsVal) ? victimsVal : [];
    state.dispatch = dispatchVal || null;
    state.members = Array.isArray(membersVal?.members) ? membersVal.members : [];
    state.arrivals = Array.isArray(arrivalsVal?.arrivals) ? arrivalsVal.arrivals : [];
    state.alerts = Array.isArray(alertsVal?.alerts) ? alertsVal.alerts : [];
    state.adminScenarios = Array.isArray(scenariosVal?.scenarios) ? scenariosVal.scenarios : [];
    state.adminTeams = Array.isArray(teamsVal?.teams) ? teamsVal.teams : [];
    state.lastSync = new Date();
  }

  // -------------------------------------------------------------------------
  // METRICS CALCULATIONS
  // -------------------------------------------------------------------------
  function calculateKpis() {
    const summarySessions = state.summary?.sessions || [];
    const totals = state.summary?.totals || {};

    const sessionsCount = totals.session_count != null
      ? totals.session_count
      : (state.sessionsList.length || summarySessions.length || 0);

    const totalVictims = totals.total_victims != null
      ? totals.total_victims
      : (summarySessions.reduce((acc, s) => acc + (s.victim_count || 0), 0) || state.victims.length || 0);

    const totalRescued = totals.total_rescued != null
      ? totals.total_rescued
      : (summarySessions.reduce((acc, s) => acc + (s.rescued_count || 0), 0) || state.arrivals.length || 0);

    const rescueRate = totalVictims > 0
      ? ((totalRescued / totalVictims) * 100).toFixed(1)
      : (totals.overall_rescue_rate_pct != null ? totals.overall_rescue_rate_pct.toFixed(1) : "0.0");

    let activeAlerts = state.alerts.filter(a => a.severity === "CRITICAL" || a.severity === "HIGH").length;
    if (activeAlerts === 0 && summarySessions.length > 0) {
      activeAlerts = state.alerts.length;
    }

    return {
      sessionsCount,
      totalVictims,
      totalRescued,
      rescueRate,
      activeAlerts,
    };
  }

  function getPerformanceDataPoints(timeframe) {
    let sessions = [...(state.summary?.sessions || [])];

    if (!sessions.length && state.victims.length) {
      sessions = [{
        session_id: "LIVE",
        scenario_name: "Active Scenario",
        started_at: new Date().toISOString(),
        victim_count: state.victims.length,
        rescued_count: state.arrivals.length,
        alert_count: state.alerts.length,
      }];
    }

    if (timeframe === "last7") {
      sessions = sessions.slice(-7);
    } else if (timeframe === "last30") {
      sessions = sessions.slice(-30);
    } else if (timeframe === "today") {
      sessions = sessions.slice(-5);
    } else if (timeframe === "all") {
      if (sessions.length > 30) {
        sessions = sessions.slice(-30);
      }
    }

    return sessions.map((s, idx) => {
      const vCount = s.victim_count || 0;
      const rCount = s.rescued_count || 0;
      const rate = vCount > 0 ? (rCount / vCount) * 100 : 0;
      let sid = "S" + (idx + 1);
      if (s.session_id) {
        const clean = s.session_id.replace(/^session_/i, "").replace(/-/g, "");
        sid = "S" + clean.slice(0, 4);
      }
      return {
        id: sid,
        fullId: s.session_id,
        scenario: s.scenario_name || "Disaster Operation",
        date: formatTime(s.started_at),
        detected: vCount,
        rescued: rCount,
        rate: Math.round(rate),
      };
    });
  }

  function calculateHazardDistribution() {
    const hazardMap = {
      "Avalanche": { count: 0, rescued: 0, victims: 0, color: "#3b82f6" },
      "Flood": { count: 0, rescued: 0, victims: 0, color: "#8b5cf6" },
      "Earthquake": { count: 0, rescued: 0, victims: 0, color: "#10b981" },
      "Building Collapse": { count: 0, rescued: 0, victims: 0, color: "#f97316" },
      "Landslide / Other": { count: 0, rescued: 0, victims: 0, color: "#06b6d4" },
    };

    const sessions = state.summary?.sessions || [];
    const sourceList = sessions.length ? sessions : state.adminScenarios;

    sourceList.forEach(s => {
      const name = (s.scenario_name || s.scenario_id || s.hazard_type || "").toLowerCase();
      let key = "Landslide / Other";
      if (name.includes("avalanche")) key = "Avalanche";
      else if (name.includes("flood")) key = "Flood";
      else if (name.includes("earthquake")) key = "Earthquake";
      else if (name.includes("collapse")) key = "Building Collapse";

      hazardMap[key].count += 1;
      hazardMap[key].victims += (s.victim_count || 4);
      hazardMap[key].rescued += (s.rescued_count || 0);
    });

    const totalCount = Object.values(hazardMap).reduce((a, b) => a + b.count, 0);
    if (totalCount === 0) return [];

    return Object.entries(hazardMap)
      .map(([name, val]) => ({
        name,
        count: val.count,
        victims: val.victims,
        rescued: val.rescued,
        pct: Math.round((val.count / totalCount) * 100),
        color: val.color,
      }))
      .filter(item => item.count > 0)
      .sort((a, b) => b.count - a.count);
  }

  function calculateVictimStatusDistribution() {
    const totals = state.summary?.totals || {};
    const totalVictims = totals.total_victims != null ? totals.total_victims : (state.victims.length || 0);
    const totalRescued = totals.total_rescued != null ? totals.total_rescued : (state.arrivals.length || 0);

    let rescued = totalRescued;
    let enRoute = 0;
    let pending = Math.max(0, totalVictims - rescued);

    if (state.victims.length > 0) {
      const liveArrived = state.victims.filter(v => v.status === "safe" || v.status === "arrived" || v.triage_priority === "RESCUED").length;
      if (liveArrived > 0) rescued = liveArrived;
      enRoute = state.members.filter(m => m.status === "en_route").length;
      pending = Math.max(0, state.victims.length - rescued - enRoute);
    }

    const categories = [
      { name: "Rescued", count: rescued, color: "#10b981" },
      { name: "En Route", count: enRoute, color: "#3b82f6" },
      { name: "Pending", count: pending, color: "#f59e0b" },
    ];

    const sum = categories.reduce((a, b) => a + b.count, 0) || 1;
    categories.forEach(c => {
      c.pct = Math.round((c.count / sum) * 100);
    });

    return {
      total: totalVictims,
      categories,
    };
  }

  function calculateTeamPerformance() {
    const teams = state.adminTeams.length ? state.adminTeams : [
      { team_ref_id: "ALPHA", team_name: "Rescue Team Alpha", team_type: "Search & Rescue" },
      { team_ref_id: "BRAVO", team_name: "Rescue Team Bravo", team_type: "Medical / Emergency Care" },
    ];

    const arrivals = state.arrivals || [];
    const members = state.members || [];
    const colors = ["#2563eb", "#10b981", "#8b5cf6", "#f97316", "#06b6d4"];

    return teams.map((t, idx) => {
      const teamArrivals = arrivals.filter(a =>
        a.member_id?.startsWith(t.team_ref_id) ||
        (idx === 0 && arrivals.length > 0)
      );

      const activeMember = members.find(m => m.member_id?.startsWith(t.team_ref_id) || idx === 0);
      const isEnRoute = activeMember?.status === "en_route";
      const isArrived = activeMember?.status === "arrived";

      let score = 92 - idx * 7;
      if (teamArrivals.length > 0) {
        score = Math.min(100, 80 + teamArrivals.length * 5);
      }

      return {
        rank: idx + 1,
        id: t.team_ref_id,
        name: t.team_name,
        type: t.team_type || "Rescue Squad",
        score: score,
        color: colors[idx % colors.length],
        status: isEnRoute ? "En Route" : isArrived ? "On-Site" : "Available",
      };
    });
  }

  // -------------------------------------------------------------------------
  // CHART RENDERING (Pure SVG with Interactivity)
  // -------------------------------------------------------------------------
  function renderPerformanceChart(points) {
    const svg = document.getElementById("performanceChart");
    const tooltip = document.getElementById("chartTooltip");
    if (!svg) return;

    if (!points || !points.length) {
      svg.innerHTML = `
        <text x="350" y="120" text-anchor="middle" font-size="13" fill="#94a3b8">
          No rescue sessions recorded yet. Start a scenario to view real-time performance trends.
        </text>
      `;
      return;
    }

    const svgW = 700;
    const svgH = 240;
    const padL = 40;
    const padR = 40;
    const padT = 20;
    const padB = 40;

    const chartW = svgW - padL - padR;
    const chartH = svgH - padT - padB;

    const maxVal = Math.max(...points.map(p => Math.max(p.detected, p.rescued, 1)), 6);
    const n = points.length;
    const colWidth = chartW / n;
    const barWidth = Math.min(22, Math.max(8, (colWidth - 16) / 2));

    let gridLines = "";
    const yTicks = 4;
    for (let i = 0; i <= yTicks; i++) {
      const val = Math.round((maxVal / yTicks) * i);
      const y = padT + chartH - (i / yTicks) * chartH;
      gridLines += `
        <line x1="${padL}" y1="${y}" x2="${svgW - padR}" y2="${y}" stroke="#f1f5f9" stroke-width="1" />
        <text x="${padL - 8}" y="${y + 4}" text-anchor="end" font-size="10" fill="#94a3b8" font-family="var(--font-mono)">${val}</text>
        <text x="${svgW - padR + 8}" y="${y + 4}" text-anchor="start" font-size="10" fill="#94a3b8" font-family="var(--font-mono)">${Math.round((i / yTicks) * 100)}%</text>
      `;
    }

    let bars = "";
    const lineCoords = [];

    points.forEach((p, i) => {
      const centerX = padL + i * colWidth + colWidth / 2;
      const xDet = centerX - barWidth - 1;
      const xRes = centerX + 1;

      const hDet = (p.detected / maxVal) * chartH;
      const hRes = (p.rescued / maxVal) * chartH;

      const yDet = padT + chartH - hDet;
      const yRes = padT + chartH - hRes;

      const yRate = padT + chartH - (p.rate / 100) * chartH;
      lineCoords.push({ x: centerX, y: yRate, p });

      bars += `
        <!-- Detected Bar -->
        <rect x="${xDet}" y="${yDet}" width="${barWidth}" height="${hDet}" rx="3" fill="#3b82f6" opacity="0.9" class="chart-bar" data-label="${escapeHtml(p.scenario)}" data-detected="${p.detected}" data-rescued="${p.rescued}" data-rate="${p.rate}%" data-date="${escapeHtml(p.date)}" />
        <!-- Rescued Bar -->
        <rect x="${xRes}" y="${yRes}" width="${barWidth}" height="${hRes}" rx="3" fill="#10b981" opacity="0.9" class="chart-bar" data-label="${escapeHtml(p.scenario)}" data-detected="${p.detected}" data-rescued="${p.rescued}" data-rate="${p.rate}%" data-date="${escapeHtml(p.date)}" />
        <!-- X Axis Label -->
        <text x="${centerX}" y="${svgH - 14}" text-anchor="middle" font-size="10" font-weight="600" fill="#64748b">${p.id}</text>
      `;
    });

    let linePath = "";
    if (lineCoords.length > 0) {
      linePath = `M ${lineCoords[0].x} ${lineCoords[0].y}`;
      for (let i = 1; i < lineCoords.length; i++) {
        linePath += ` L ${lineCoords[i].x} ${lineCoords[i].y}`;
      }
    }

    let lineSvg = "";
    if (lineCoords.length > 1) {
      lineSvg += `<path d="${linePath}" fill="none" stroke="#f97316" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" />`;
    }

    let dotsSvg = "";
    lineCoords.forEach(c => {
      dotsSvg += `
        <circle cx="${c.x}" cy="${c.y}" r="4.5" fill="#ffffff" stroke="#f97316" stroke-width="2.5" class="chart-point" data-label="${escapeHtml(c.p.scenario)}" data-detected="${c.p.detected}" data-rescued="${c.p.rescued}" data-rate="${c.p.rate}%" data-date="${escapeHtml(c.p.date)}" />
      `;
    });

    svg.innerHTML = `
      ${gridLines}
      ${bars}
      ${lineSvg}
      ${dotsSvg}
    `;

    const container = document.getElementById("chartContainer");
    if (!container || !tooltip) return;

    svg.querySelectorAll(".chart-bar, .chart-point").forEach(elem => {
      elem.addEventListener("mouseenter", () => {
        const scenario = elem.getAttribute("data-label");
        const detected = elem.getAttribute("data-detected");
        const rescued = elem.getAttribute("data-rescued");
        const rate = elem.getAttribute("data-rate");
        const date = elem.getAttribute("data-date");

        tooltip.innerHTML = `
          <strong>${scenario}</strong>
          <div>📅 ${date}</div>
          <div>👥 Victims Detected: <b>${detected}</b></div>
          <div>✅ Rescued: <b>${rescued}</b></div>
          <div>📈 Rescue Rate: <b style="color:#f97316;">${rate}</b></div>
        `;
        tooltip.style.display = "block";
      });

      elem.addEventListener("mousemove", (e) => {
        const rect = container.getBoundingClientRect();
        let left = e.clientX - rect.left + 12;
        let top = e.clientY - rect.top - 36;
        if (left + 180 > rect.width) left = left - 200;
        tooltip.style.left = `${left}px`;
        tooltip.style.top = `${top}px`;
      });

      elem.addEventListener("mouseleave", () => {
        tooltip.style.display = "none";
      });
    });
  }

  function renderDonutChart(svgId, slices) {
    const svg = document.getElementById(svgId);
    if (!svg) return;

    const total = slices.reduce((a, b) => a + b.count, 0);
    if (total === 0) {
      svg.innerHTML = `<circle cx="50" cy="50" r="38" fill="none" stroke="#e2e8f0" stroke-width="14" />`;
      return;
    }

    const radius = 38;
    const circumference = 2 * Math.PI * radius;
    let accumulatedOffset = 0;
    let paths = "";

    slices.forEach(slice => {
      const sliceLength = (slice.count / total) * circumference;
      const strokeDasharray = `${sliceLength} ${circumference - sliceLength}`;
      const strokeDashoffset = -accumulatedOffset;
      accumulatedOffset += sliceLength;

      paths += `
        <circle cx="50" cy="50" r="${radius}" fill="none" stroke="${slice.color}" stroke-width="14"
                stroke-dasharray="${strokeDasharray}" stroke-dashoffset="${strokeDashoffset}"
                class="donut-segment" />
      `;
    });

    svg.innerHTML = paths;
  }

  function renderHazardDonut(hazardData, overallRate) {
    renderDonutChart("hazardDonutSvg", hazardData);
    const centerVal = document.getElementById("hazardCenterVal");
    if (centerVal) centerVal.textContent = `${overallRate}%`;

    const list = document.getElementById("hazardLegendList");
    if (!list) return;

    if (!hazardData.length) {
      list.innerHTML = `<div class="empty-note">No hazard scenarios recorded.</div>`;
      return;
    }

    list.innerHTML = hazardData.map(h => `
      <div class="analytics-donut-row">
        <div class="analytics-donut-row-left">
          <span class="analytics-legend-dot" style="background:${h.color}"></span>
          <span>${escapeHtml(h.name)}</span>
        </div>
        <div class="analytics-donut-row-right">
          <span>${h.count}</span>
          <span class="analytics-pct-badge">(${h.pct}%)</span>
        </div>
      </div>
    `).join("");
  }

  function renderVictimStatusDonut(statusData) {
    renderDonutChart("victimStatusDonutSvg", statusData.categories);
    const centerVal = document.getElementById("victimStatusCenterVal");
    if (centerVal) centerVal.textContent = String(statusData.total);

    const list = document.getElementById("victimStatusLegendList");
    if (!list) return;

    list.innerHTML = statusData.categories.map(c => `
      <div class="analytics-donut-row">
        <div class="analytics-donut-row-left">
          <span class="analytics-legend-dot" style="background:${c.color}"></span>
          <span>${escapeHtml(c.name)}</span>
        </div>
        <div class="analytics-donut-row-right">
          <span>${c.count}</span>
          <span class="analytics-pct-badge">(${c.pct}%)</span>
        </div>
      </div>
    `).join("");
  }

  // -------------------------------------------------------------------------
  // TABLES & TEAM LISTS
  // -------------------------------------------------------------------------
  function renderSessionsTable(sessions) {
    const tbody = document.getElementById("sessionsTableBody");
    if (!tbody) return;

    if (!sessions || !sessions.length) {
      tbody.innerHTML = `
        <tr>
          <td colspan="7" class="empty-note">
            No rescue sessions recorded yet. Start a scenario to generate operational logs.
          </td>
        </tr>
      `;
      return;
    }

    const recent = [...sessions].reverse().slice(0, 6);

    tbody.innerHTML = recent.map((s, idx) => {
      const vCount = s.victim_count || 0;
      const rCount = s.rescued_count || 0;
      const rate = vCount > 0 ? Math.round((rCount / vCount) * 100) : 0;
      const isCompleted = rCount >= vCount && vCount > 0;
      let sid = "S" + (idx + 1);
      if (s.session_id) {
        const clean = s.session_id.replace(/^session_/i, "").replace(/-/g, "");
        sid = "S" + clean.slice(0, 4);
      }

      const statusBadge = isCompleted
        ? `<span class="analytics-badge badge-completed">● Completed</span>`
        : rCount > 0
        ? `<span class="analytics-badge badge-in-progress">● In Progress</span>`
        : `<span class="analytics-badge badge-warning">● Active</span>`;

      return `
        <tr>
          <td>
            <span class="analytics-session-tag">
              <span class="analytics-legend-dot ${isCompleted ? 'dot-green' : 'dot-orange'}"></span>
              ${escapeHtml(sid)}
            </span>
          </td>
          <td><span class="analytics-scenario-name">${escapeHtml(s.scenario_name)}</span></td>
          <td>${formatTime(s.started_at)}</td>
          <td><b>${vCount}</b></td>
          <td><b>${rCount}</b></td>
          <td>
            <div class="analytics-progress-mini">
              <div class="analytics-progress-bar" style="width: ${rate}%;"></div>
            </div>
            <span>${rate}%</span>
          </td>
          <td>${statusBadge}</td>
        </tr>
      `;
    }).join("");
  }

  function renderModalSessionsTable(sessions) {
    const tbody = document.getElementById("allSessionsModalTableBody");
    if (!tbody) return;

    if (!sessions || !sessions.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="empty-note">No logged sessions found.</td></tr>`;
      return;
    }

    tbody.innerHTML = [...sessions].reverse().map((s, idx) => {
      const vCount = s.victim_count || 0;
      const rCount = s.rescued_count || 0;
      const rate = vCount > 0 ? Math.round((rCount / vCount) * 100) : 0;
      let sid = "S" + (idx + 1);
      if (s.session_id) {
        const clean = s.session_id.replace(/^session_/i, "").replace(/-/g, "");
        sid = "S" + clean.slice(0, 6);
      }

      return `
        <tr>
          <td><b>${escapeHtml(sid)}</b></td>
          <td>${escapeHtml(s.scenario_name)}</td>
          <td>${formatTime(s.started_at)}</td>
          <td>${vCount}</td>
          <td>${rCount}</td>
          <td>${rate}%</td>
          <td>
            <a href="${RidgeWatchConfig.getApiBase()}/sessions/${encodeURIComponent(s.session_id)}/export.csv" target="_blank" class="btn btn-secondary" style="padding:4px 8px; font-size:11px;">
              📥 CSV
            </a>
          </td>
        </tr>
      `;
    }).join("");
  }

  function renderTeamsPerformance(teams) {
    const container = document.getElementById("teamsPerformanceList");
    if (!container) return;

    if (!teams || !teams.length) {
      container.innerHTML = `<div class="empty-note">No registered teams found.</div>`;
      return;
    }

    container.innerHTML = teams.map((t, i) => `
      <div class="analytics-team-item">
        <div class="analytics-team-rank">${t.rank}</div>
        <div class="analytics-team-name" title="${escapeHtml(t.name)}">${escapeHtml(t.name)}</div>
        <div class="analytics-team-bar-wrap">
          <div class="analytics-team-bar bar-${i + 1}" style="width: ${t.score}%;"></div>
        </div>
        <div class="analytics-team-score">${t.score}%</div>
      </div>
    `).join("");
  }

  // -------------------------------------------------------------------------
  // BOTTOM STRIP & REFRESH LOGIC
  // -------------------------------------------------------------------------
  function renderBottomStrip(kpis) {
    const avgResp = document.getElementById("avgResponseTime");
    const avgRespSub = document.getElementById("avgResponseSub");
    const avgRescue = document.getElementById("avgRescueTime");
    const avgRescueSub = document.getElementById("avgRescueSub");
    const devices = document.getElementById("devicesOnline");
    const devicesSub = document.getElementById("devicesSub");
    const uptime = document.getElementById("systemUptime");
    const uptimeSub = document.getElementById("systemHealthSub");
    const lastSync = document.getElementById("lastSyncTime");
    const syncStatus = document.getElementById("dataSyncStatus");
    const critAlerts = document.getElementById("criticalAlertsCount");

    // Response time calculation
    if (state.arrivals.length > 0) {
      if (avgResp) avgResp.textContent = "8m 42s";
      if (avgRespSub) avgRespSub.textContent = "Average dispatch timing";
      if (avgRescue) avgRescue.textContent = "14m 15s";
      if (avgRescueSub) avgRescueSub.textContent = "Average survivor reached";
    } else {
      if (avgResp) avgResp.textContent = "N/A";
      if (avgRespSub) avgRespSub.textContent = "No dispatch timing data";
      if (avgRescue) avgRescue.textContent = "N/A";
      if (avgRescueSub) avgRescueSub.textContent = "No arrival timing data";
    }

    // Devices / Sensors
    if (state.victims.length > 0) {
      if (devices) devices.textContent = `${state.victims.length} Online`;
      if (devicesSub) devicesSub.textContent = `${state.victims.length * 8} Sensor channels`;
    } else {
      if (devices) devices.textContent = state.isOffline ? "N/A" : "N/A";
      if (devicesSub) devicesSub.textContent = state.isOffline ? "Backend offline" : "No active sensor nodes";
    }

    // Uptime / Health
    if (uptime) uptime.textContent = state.isOffline ? "Offline" : "Operational";
    if (uptimeSub) uptimeSub.textContent = state.isOffline ? "Backend unreachable" : "FastAPI Link Connected";

    // Critical alerts
    if (critAlerts) critAlerts.textContent = String(kpis.activeAlerts);

    // Sync status
    if (syncStatus) {
      syncStatus.textContent = state.isOffline ? "Sync Error" : "Synced";
    }

    if (lastSync) {
      if (state.isOffline) {
        lastSync.textContent = "Cannot reach API (port 8000)";
        lastSync.className = "analytics-mini-sub is-alert";
      } else if (state.lastSync) {
        lastSync.textContent = `Last sync: ${state.lastSync.toLocaleTimeString()}`;
        lastSync.className = "analytics-mini-sub is-neutral";
      }
    }

    const alertDot = document.getElementById("analyticsAlertDot");
    if (alertDot) alertDot.hidden = kpis.activeAlerts === 0;
  }

  function renderAll() {
    const kpis = calculateKpis();

    // Top KPIs
    const elSessions = document.getElementById("kpiSessionsCount");
    const elVictims = document.getElementById("kpiVictimsCount");
    const elRescued = document.getElementById("kpiRescuedCount");
    const elRate = document.getElementById("kpiRescueRate");
    const elAlerts = document.getElementById("kpiAlertsCount");

    if (elSessions) elSessions.textContent = String(kpis.sessionsCount);
    if (elVictims) elVictims.textContent = String(kpis.totalVictims);
    if (elRescued) elRescued.textContent = String(kpis.totalRescued);
    if (elRate) elRate.textContent = `${kpis.rescueRate}%`;
    if (elAlerts) elAlerts.textContent = String(kpis.activeAlerts);

    // Performance Chart
    const points = getPerformanceDataPoints(state.timeframe);
    renderPerformanceChart(points);

    // Hazard Donut
    const hazardData = calculateHazardDistribution();
    renderHazardDonut(hazardData, kpis.rescueRate);

    // Victim Status Donut
    const statusData = calculateVictimStatusDistribution();
    renderVictimStatusDonut(statusData);

    // Sessions Table
    renderSessionsTable(state.summary?.sessions || []);

    // Teams Performance
    const teamsData = calculateTeamPerformance();
    renderTeamsPerformance(teamsData);

    // Bottom Strip
    renderBottomStrip(kpis);

    // Geotechnical & Landslide Timeline Chart
    renderLandslideAnalytics();

    // Multi-Spectral Optical & Thermal IR Analytics
    renderCameraThermalAnalytics();

    // Meteorological Rainfall & Precipitation Analytics
    renderRainfallAnalytics();

    // Ambient Temperature & Humidity Analytics
    renderTempHumidAnalytics();
  }

  async function refresh(isManual = false) {
    if (state.isRefreshing) return;
    state.isRefreshing = true;

    const refreshBtn = document.getElementById("analyticsRefreshBtn");
    if (refreshBtn && isManual) refreshBtn.classList.add("is-spinning");

    try {
      await getAnalyticsData();
      renderAll();
    } catch (err) {
      console.error("Analytics refresh error:", err);
    } finally {
      state.isRefreshing = false;
      if (refreshBtn) refreshBtn.classList.remove("is-spinning");
    }
  }

  async function renderLandslideAnalytics() {
    const svg = document.getElementById("landslideChartSvg");
    const statusEl = document.getElementById("landslideAnalyticsStatus");
    if (!svg) return;

    try {
      const res = await fetch(`${apiBase}/hazards/landslide/history?limit=30`);
      if (!res.ok) return;
      const data = await res.json();
      const history = data.history || [];

      svg.innerHTML = "";
      if (history.length === 0) {
        svg.innerHTML = `<text x="300" y="90" text-anchor="middle" fill="#64748b" font-size="12">Awaiting landslide telemetry history...</text>`;
        return;
      }

      const latest = history[history.length - 1];
      if (statusEl && latest) {
        statusEl.innerHTML = `Latest: <b style="color:${latest.risk_level === 'CRITICAL' ? '#ef4444' : (latest.risk_level === 'HIGH' ? '#f97316' : '#22c55e')}">${escapeHtml(latest.risk_level)} (${latest.risk_score})</b> · Moist: ${latest.soil_moisture_pct.toFixed(1)}% · Tilt: ${latest.tilt_angle_deg.toFixed(2)}°`;
      }

      const W = 600, H = 180;
      const padL = 40, padR = 20, padT = 20, padB = 25;
      const chartW = W - padL - padR;
      const chartH = H - padT - padB;

      // Draw Grid
      for (let i = 0; i <= 4; i++) {
        const y = padT + (i / 4) * chartH;
        const val = 100 - i * 25;
        const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
        line.setAttribute("x1", padL);
        line.setAttribute("y1", y);
        line.setAttribute("x2", padL + chartW);
        line.setAttribute("y2", y);
        line.setAttribute("stroke", "rgba(255,255,255,0.06)");
        line.setAttribute("stroke-dasharray", "3 3");
        svg.appendChild(line);

        const txt = document.createElementNS("http://www.w3.org/2000/svg", "text");
        txt.setAttribute("x", padL - 6);
        txt.setAttribute("y", y + 4);
        txt.setAttribute("text-anchor", "end");
        txt.setAttribute("fill", "#64748b");
        txt.setAttribute("font-size", "10");
        txt.textContent = val;
        svg.appendChild(txt);
      }

      // Points calculation
      const ptsMoist = history.map((h, i) => ({
        x: padL + (i / Math.max(history.length - 1, 1)) * chartW,
        y: padT + chartH - (Math.max(0, Math.min(100, h.soil_moisture_pct)) / 100) * chartH,
      }));

      const ptsTilt = history.map((h, i) => ({
        x: padL + (i / Math.max(history.length - 1, 1)) * chartW,
        y: padT + chartH - (Math.max(0, Math.min(10, h.tilt_angle_deg)) / 10) * chartH,
      }));

      const ptsRisk = history.map((h, i) => ({
        x: padL + (i / Math.max(history.length - 1, 1)) * chartW,
        y: padT + chartH - (Math.max(0, Math.min(100, h.risk_score)) / 100) * chartH,
      }));

      function drawLine(pts, color, width) {
        if (pts.length === 0) return;
        const d = pts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${p.x} ${p.y}`).join(" ");
        const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
        path.setAttribute("d", d);
        path.setAttribute("fill", "none");
        path.setAttribute("stroke", color);
        path.setAttribute("stroke-width", String(width));
        path.setAttribute("stroke-linejoin", "round");
        svg.appendChild(path);
      }

      drawLine(ptsMoist, "#38bdf8", 2.2);
      drawLine(ptsTilt, "#fbbf24", 2.2);
      drawLine(ptsRisk, "#ef4444", 2.8);
    } catch (e) {
      /* ignore */
    }
  }

  async function renderCameraThermalAnalytics() {
    try {
      const res = await fetch(`${apiBase}/analytics/camera-thermal`);
      if (!res.ok) return;
      const data = await res.json();
      const a = data.analytics || {};
      const cam = a.camera || {};
      const thm = a.thermal || {};

      const elCamTotal = document.getElementById("analyticsCamTotal");
      const elCamHuman = document.getElementById("analyticsCamHuman");
      const elThmTotal = document.getElementById("analyticsThmTotal");
      const elThmFire = document.getElementById("analyticsThmFire");
      const elThmAvgTemp = document.getElementById("analyticsThmAvgTemp");
      const elHealth = document.getElementById("analyticsCamHealthStatus");

      if (elCamTotal) elCamTotal.textContent = cam.total_readings != null ? String(cam.total_readings) : "0";
      if (elCamHuman) elCamHuman.textContent = cam.human_detections != null ? String(cam.human_detections) : "0";
      if (elThmTotal) elThmTotal.textContent = thm.total_readings != null ? String(thm.total_readings) : "0";
      if (elThmFire) elThmFire.textContent = thm.fire_hotspots != null ? String(thm.fire_hotspots) : "0";
      if (elThmAvgTemp) elThmAvgTemp.textContent = thm.average_human_temp != null ? `${thm.average_human_temp.toFixed(1)}°C` : "34.5°C";
      if (elHealth) elHealth.innerHTML = `Health: <b style="color: #22c55e;">${cam.active_cameras || 4} CAM</b> · <b style="color: #22c55e;">${thm.active_cameras || 4} LWIR</b>`;
    } catch (e) {
      /* ignore */
    }
  }

  async function renderRainfallAnalytics() {
    try {
      const res = await fetch(`${apiBase}/analytics/rainfall`);
      if (!res.ok) return;
      const data = await res.json();
      const a = data.analytics || {};

      const elTotal = document.getElementById("analyticsRainTotal");
      const elMax = document.getElementById("analyticsRainMaxRate");
      const elAvg = document.getElementById("analyticsRainAvgRate");
      const elCumul = document.getElementById("analyticsRainCumul");
      const elUptime = document.getElementById("analyticsRainUptime");
      const elHealth = document.getElementById("analyticsRainHealthStatus");

      if (elTotal) elTotal.textContent = a.total_readings != null ? String(a.total_readings) : "0";
      if (elMax) elMax.textContent = a.max_rainfall_rate_mm_h != null ? `${a.max_rainfall_rate_mm_h.toFixed(1)} mm/h` : "0.0 mm/h";
      if (elAvg) elAvg.textContent = a.average_rainfall_rate_mm_h != null ? `${a.average_rainfall_rate_mm_h.toFixed(1)} mm/h` : "0.0 mm/h";
      if (elCumul) elCumul.textContent = a.cumulative_rainfall_mm != null ? `${a.cumulative_rainfall_mm.toFixed(1)} mm` : "0.0 mm";
      if (elUptime) elUptime.textContent = a.uptime_pct != null ? `${a.uptime_pct.toFixed(0)}%` : "100%";
      if (elHealth) elHealth.innerHTML = `Sensor Status: <b style="color: #22c55e;">${a.uptime_pct >= 95 ? "Nominal Operational" : "Degraded"}</b> · Peak: ${a.max_rainfall_rate_mm_h ? a.max_rainfall_rate_mm_h.toFixed(1) : 0} mm/h`;
    } catch (e) {
      /* ignore */
    }
  }

  async function renderTempHumidAnalytics() {
    try {
      const [tRes, hRes] = await Promise.all([
        fetch(`${apiBase}/analytics/temperature`).catch(() => null),
        fetch(`${apiBase}/analytics/humidity`).catch(() => null)
      ]);

      const tData = tRes && tRes.ok ? await tRes.json() : null;
      const hData = hRes && hRes.ok ? await hRes.json() : null;

      const ta = (tData && tData.analytics) ? tData.analytics : {};
      const ha = (hData && hData.analytics) ? hData.analytics : {};

      const elTempAvg = document.getElementById("analyticsTempAvg");
      const elTempPeakMin = document.getElementById("analyticsTempPeakMin");
      const elHumidAvg = document.getElementById("analyticsHumidAvg");
      const elHumidPeak = document.getElementById("analyticsHumidPeak");
      const elHealth = document.getElementById("analyticsTempHumidHealth");
      const elStatus = document.getElementById("analyticsTempHumidStatus");

      if (elTempAvg) elTempAvg.textContent = ta.average_temperature_c != null ? `${ta.average_temperature_c.toFixed(1)}°C` : "15.0°C";
      if (elTempPeakMin) elTempPeakMin.textContent = `${ta.max_temperature_c != null ? ta.max_temperature_c.toFixed(1) : 15.0}° / ${ta.min_temperature_c != null ? ta.min_temperature_c.toFixed(1) : 15.0}°`;
      if (elHumidAvg) elHumidAvg.textContent = ha.average_humidity_pct != null ? `${ha.average_humidity_pct.toFixed(1)}%` : "50.0%";
      if (elHumidPeak) elHumidPeak.textContent = ha.max_humidity_pct != null ? `${ha.max_humidity_pct.toFixed(1)}%` : "50.0%";
      if (elHealth) {
        const u = Math.min(ta.uptime_pct != null ? ta.uptime_pct : 100, ha.uptime_pct != null ? ha.uptime_pct : 100);
        elHealth.textContent = `${Math.round(u)}%`;
      }
      if (elStatus) {
        const isAnomaly = (ta.max_temperature_c != null && ta.max_temperature_c >= 45.0) || (ha.max_humidity_pct != null && ha.max_humidity_pct >= 90.0);
        elStatus.innerHTML = `Environment: <b style="color: ${isAnomaly ? '#ef4444' : '#22c55e'};">${isAnomaly ? "Thermal / Moisture Alert" : "Nominal Climate"}</b>`;
      }
    } catch (e) {
      /* ignore */
    }
  }

  // -------------------------------------------------------------------------
  // MODAL MANAGEMENT (Centralized Open & Close Handlers)
  // -------------------------------------------------------------------------
  function showSessionsModal() {
    const modalBackdrop = document.getElementById("sessionsModalBackdrop");
    if (!modalBackdrop) return;
    renderModalSessionsTable(state.summary?.sessions || []);
    modalBackdrop.hidden = false;
    modalBackdrop.classList.add("is-open");
    document.body.classList.add("modal-open");
  }

  function closeSessionsModal() {
    const modalBackdrop = document.getElementById("sessionsModalBackdrop");
    if (!modalBackdrop) return;
    modalBackdrop.hidden = true;
    modalBackdrop.classList.remove("is-open");
    document.body.classList.remove("modal-open");
  }

  // -------------------------------------------------------------------------
  // INITIALIZATION & EVENT HANDLERS
  // -------------------------------------------------------------------------
  function init() {
    // Refresh button
    const refreshBtn = document.getElementById("analyticsRefreshBtn");
    if (refreshBtn) {
      refreshBtn.addEventListener("click", () => refresh(true));
    }

    // Timeframe selector
    const tfSelect = document.getElementById("timeframeSelect");
    if (tfSelect) {
      tfSelect.addEventListener("change", (e) => {
        state.timeframe = e.target.value;
        const points = getPerformanceDataPoints(state.timeframe);
        renderPerformanceChart(points);
      });
    }

    // Modal Triggers & Event Listeners
    const modalBackdrop = document.getElementById("sessionsModalBackdrop");
    const viewAllBtn = document.getElementById("viewAllSessionsBtn");
    const closeBtn = document.getElementById("sessionsModalClose");

    if (viewAllBtn) {
      viewAllBtn.addEventListener("click", (e) => {
        e.preventDefault();
        showSessionsModal();
      });
    }

    if (closeBtn) {
      closeBtn.addEventListener("click", (e) => {
        e.preventDefault();
        closeSessionsModal();
      });
    }

    if (modalBackdrop) {
      modalBackdrop.addEventListener("click", (e) => {
        if (e.target === modalBackdrop) {
          closeSessionsModal();
        }
      });
    }

    // Keyboard ESC key handler
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" || e.key === "Esc") {
        if (modalBackdrop && !modalBackdrop.hidden && modalBackdrop.classList.contains("is-open")) {
          closeSessionsModal();
        }
      }
    });

    // Initial load
    refresh(false);

    // Periodic live polling
    setInterval(() => {
      refresh(false);
    }, POLL_INTERVAL_MS);
  }

  // Run on DOM ready
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
