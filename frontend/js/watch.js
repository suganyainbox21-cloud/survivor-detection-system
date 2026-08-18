/* ==========================================================================
   RIDGEWATCH wearable watch client (Step 24)
   Vanilla JS, talks to the FastAPI backend (api.py) over fetch(). The
   member-select dropdown is a demo convenience only (it reuses
   /commander/overview, which needs a CMD session, just to list member
   ids) - the actual watch-screen polling below only ever calls the
   UNAUTHENTICATED GET /watch/{member_id} endpoint, exactly like a real
   wearable receiving its own slice of the site-wide broadcast would.
   ========================================================================== */

(() => {
  "use strict";

  const apiBase = RidgeWatchConfig.getApiBase();

  let selectedMemberId = null;

  async function populateMemberSelect() {
    try {
      const res = await fetch(`${apiBase}/commander/overview`);
      if (!res.ok) return;
      const data = await res.json();
      const select = document.getElementById("watchMemberSelect");
      if (select && data.team_members) {
        select.innerHTML = data.team_members.map(m => `<option value="${m.member_id}">${m.callsign}</option>`).join("");
        if (!selectedMemberId && data.team_members.length) selectedMemberId = data.team_members[0].member_id;
      }
    } catch (e) { /* ignore — dropdown just stays empty if scenario not running */ }
  }

  document.getElementById("watchMemberSelect").addEventListener("change", (e) => {
    selectedMemberId = e.target.value;
  });

  async function pollWatch() {
    if (selectedMemberId) {
      try {
        const res = await fetch(`${apiBase}/watch/${selectedMemberId}`);
        if (res.ok) renderWatchScreen(await res.json());
      } catch (e) { /* transient — retry next cycle */ }
    }
    setTimeout(pollWatch, 3000);
  }

  const MINIMAP_MAX_RADIUS_PX = 82;      // svg center is (100,100), leave margin for compass labels
  const MINIMAP_FULL_SCALE_M = 800;      // distance at which target dot sits at the outer ring

  function renderMinimap(data) {
    const wrap = document.getElementById("watchMinimapWrap");
    const svg = document.getElementById("watchMinimap");

    if (data.status !== "en_route" && data.status !== "arrived") {
      wrap.hidden = true;
      return;
    }
    wrap.hidden = false;

    if (data.status === "arrived") {
      svg.innerHTML = `
        <circle cx="100" cy="100" r="6" fill="var(--accent-ice)" />
        <text x="100" y="130" text-anchor="middle" font-size="11" fill="var(--ink-dim)">Arrived at target</text>
      `;
      return;
    }

    const bearingRad = (data.bearing_deg * Math.PI) / 180;
    const clamped = Math.min(data.distance_m, MINIMAP_FULL_SCALE_M);
    const r = (clamped / MINIMAP_FULL_SCALE_M) * MINIMAP_MAX_RADIUS_PX;
    const tx = 100 + r * Math.sin(bearingRad);
    const ty = 100 - r * Math.cos(bearingRad);
    const isBeyondScale = data.distance_m > MINIMAP_FULL_SCALE_M;

    svg.innerHTML = `
      <circle cx="100" cy="100" r="${MINIMAP_MAX_RADIUS_PX}" fill="none" stroke="var(--border)" stroke-dasharray="2,3" />
      <text x="100" y="14" text-anchor="middle" font-size="10" fill="var(--ink-faint)">N</text>
      <text x="186" y="104" text-anchor="middle" font-size="10" fill="var(--ink-faint)">E</text>
      <text x="100" y="196" text-anchor="middle" font-size="10" fill="var(--ink-faint)">S</text>
      <text x="14" y="104" text-anchor="middle" font-size="10" fill="var(--ink-faint)">W</text>

      <line x1="100" y1="100" x2="${tx}" y2="${ty}" stroke="#34d399" stroke-width="2" stroke-dasharray="4,3" />

      <circle cx="100" cy="100" r="7" fill="var(--accent-ice)" />
      <text x="100" y="118" text-anchor="middle" font-size="9" fill="var(--ink-dim)">You</text>

      <circle cx="${tx}" cy="${ty}" r="6" fill="#ef4444" />
      <text x="${tx}" y="${ty - 12}" text-anchor="middle" font-size="9" fill="var(--ink)">${data.assigned_victim_id}${isBeyondScale ? " ↗" : ""}</text>
    `;
  }

  function renderWatchScreen(data) {
    const screen = document.getElementById("watchScreen");
    const icon = document.getElementById("watchIcon");
    const label = document.getElementById("watchStatusLabel");
    const detail = document.getElementById("watchDetail");

    screen.classList.remove("watch-hold", "watch-go", "watch-arrived");

    if (data.status === "hold") {
      screen.classList.add("watch-hold");
      icon.textContent = "⏸"; label.textContent = "HOLD";
      detail.textContent = data.message || "Awaiting CMD leader assignment.";
    } else if (data.status === "en_route") {
      screen.classList.add("watch-go");
      icon.textContent = "🟢"; label.textContent = "GO";
      detail.textContent = `${data.assigned_victim_id} — ${data.distance_label} ${data.compass_label}`;
      triggerHapticPulse(icon);
    } else if (data.status === "arrived") {
      screen.classList.add("watch-arrived");
      icon.textContent = "✅"; label.textContent = "ARRIVED";
      detail.textContent = `Reached ${data.assigned_victim_id}.`;
    }

    renderMinimap(data);
  }

  function triggerHapticPulse(icon) {
    icon.classList.remove("haptic-pulse");
    void icon.offsetWidth;   // force reflow so the animation restarts every render
    icon.classList.add("haptic-pulse");
  }

  populateMemberSelect();
  setInterval(populateMemberSelect, 6000);   // keep dropdown fresh as roster/assignments change
  pollWatch();
})();
