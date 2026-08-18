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
  };

  // ------------------------------------------------------------------ //
  // Polling: GET /commander/overview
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
    } catch (e) {
      /* transient poll failure (network hiccup, scenario not started yet) — try again next cycle */
    }
    setTimeout(poll, POLL_MS);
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
