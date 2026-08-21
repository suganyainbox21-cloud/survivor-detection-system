/* ==========================================================================
   RIDGEWATCH Real Smartwatch Client (Isolated Wearable Console)
   Supports T800 Ultra & Wave Call Plus (CALLPLUS_7F1B)
   NEVER polls /commander/overview — Zero 409 errors when no scenario runs.
   ========================================================================== */

(() => {
  "use strict";

  const apiBase = RidgeWatchConfig.getApiBase();
  let selectedDeviceId = "DEV-WEARABLE-T800";
  let currentActiveCommand = null;

  const deviceSelect = document.getElementById("watchDeviceSelect");
  const watchScreen = document.getElementById("watchScreen");
  const watchIcon = document.getElementById("watchIcon");
  const watchStatusLabel = document.getElementById("watchStatusLabel");
  const watchDetail = document.getElementById("watchDetail");
  const missionBadgeWrap = document.getElementById("watchMissionBadgeWrap");
  const missionBadge = document.getElementById("watchMissionBadge");
  const actionBar = document.getElementById("watchActionBar");
  const btnEnRoute = document.getElementById("btnEnRoute");
  const btnArrive = document.getElementById("btnArrive");
  const btnRescue = document.getElementById("btnRescue");
  const cardT800 = document.getElementById("cardT800");
  const cardCallPlus = document.getElementById("cardCallPlus");
  const badgeT800 = document.getElementById("badgeT800");
  const badgeCallPlus = document.getElementById("badgeCallPlus");

  if (deviceSelect) {
    deviceSelect.addEventListener("change", (e) => {
      selectedDeviceId = e.target.value;
      updateActiveCardHighlight();
      pollWearableState();
    });
  }

  function updateActiveCardHighlight() {
    if (cardT800 && cardCallPlus) {
      cardT800.classList.toggle("active-device", selectedDeviceId === "DEV-WEARABLE-T800");
      cardCallPlus.classList.toggle("active-device", selectedDeviceId === "DEV-WEARABLE-CALLPLUS");
    }
  }

  async function fetchDeviceStatuses() {
    try {
      const res = await fetch(`${apiBase}/api/wearable/devices`);
      if (!res.ok) return;
      const data = await res.json();
      if (data.devices) {
        data.devices.forEach((dev) => {
          if (dev.device_id === "DEV-WEARABLE-T800" && badgeT800) {
            const isConn = dev.connection_status === "CONNECTED";
            badgeT800.className = `dev-badge ${isConn ? "badge-connected" : "badge-disconnected"}`;
            badgeT800.textContent = dev.connection_status || "STANDBY";
          } else if (dev.device_id === "DEV-WEARABLE-CALLPLUS" && badgeCallPlus) {
            const isConn = dev.connection_status === "CONNECTED";
            badgeCallPlus.className = `dev-badge ${isConn ? "badge-connected" : "badge-disconnected"}`;
            badgeCallPlus.textContent = dev.connection_status || "STANDBY";
          }
        });
      }
    } catch (e) {
      // Graceful offline fallback
    }
  }

  async function pollWearableState() {
    try {
      const res = await fetch(`${apiBase}/api/wearable/commands/active?device_id=${encodeURIComponent(selectedDeviceId)}`);
      if (!res.ok) {
        renderStandbyScreen();
        return;
      }
      const data = await res.json();
      if (data.has_active_command && data.command) {
        currentActiveCommand = data.command;
        renderActiveCommand(data.command);
      } else {
        currentActiveCommand = null;
        renderStandbyScreen();
      }
    } catch (e) {
      renderStandbyScreen();
    }
  }

  function renderStandbyScreen() {
    watchScreen.className = "watch-screen watch-hold";
    watchIcon.textContent = "⏸";
    watchStatusLabel.textContent = "STANDBY";
    watchDetail.textContent = "Waiting for Commander assignment.";
    if (missionBadgeWrap) missionBadgeWrap.hidden = true;
    if (actionBar) actionBar.hidden = true;
    const wrap = document.getElementById("watchMinimapWrap");
    if (wrap) wrap.hidden = true;
  }

  function renderActiveCommand(cmd) {
    const status = (cmd.status || "ASSIGNED").toLowerCase();
    watchScreen.className = "watch-screen";

    if (missionBadgeWrap && missionBadge) {
      missionBadgeWrap.hidden = false;
      missionBadge.textContent = `${cmd.priority || "HIGH"} PRIORITY · ${cmd.team_id || "RESCUE"}`;
    }
    if (actionBar) actionBar.hidden = false;

    if (status === "assigned" || status === "go") {
      watchScreen.classList.add("watch-go");
      watchIcon.textContent = "🟢";
      watchStatusLabel.textContent = "GO";
      watchDetail.textContent = `${cmd.victim_id || "Victim"} — ${cmd.command_text || "Proceed to rescue location."}`;
      triggerHapticPulse(watchIcon);
    } else if (status === "en_route") {
      watchScreen.classList.add("watch-go");
      watchIcon.textContent = "🏃";
      watchStatusLabel.textContent = "EN ROUTE";
      watchDetail.textContent = `Heading to ${cmd.victim_id || "Target"} (${cmd.destination_latitude.toFixed(4)}N, ${cmd.destination_longitude.toFixed(4)}E)`;
    } else if (status === "arrived") {
      watchScreen.classList.add("watch-arrived");
      watchIcon.textContent = "📍";
      watchStatusLabel.textContent = "ARRIVED";
      watchDetail.textContent = `On-scene at ${cmd.victim_id || "Target"}. Extraction in progress.`;
    } else if (status === "rescued" || status === "completed") {
      watchScreen.classList.add("watch-arrived");
      watchIcon.textContent = "✅";
      watchStatusLabel.textContent = "RESCUED";
      watchDetail.textContent = `Rescue completed for ${cmd.victim_id || "Target"}.`;
    }

    renderMinimap(cmd);
  }

  async function updateCommandStatus(newStatus) {
    if (!currentActiveCommand || !currentActiveCommand.command_id) return;
    try {
      const res = await fetch(`${apiBase}/api/wearable/commands/${encodeURIComponent(currentActiveCommand.command_id)}/status`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: newStatus }),
      });
      if (res.ok) {
        currentActiveCommand.status = newStatus;
        renderActiveCommand(currentActiveCommand);
      }
    } catch (e) {
      console.warn("Failed to update status:", e);
    }
  }

  if (btnEnRoute) btnEnRoute.addEventListener("click", () => updateCommandStatus("EN_ROUTE"));
  if (btnArrive) btnArrive.addEventListener("click", () => updateCommandStatus("ARRIVED"));
  if (btnRescue) btnRescue.addEventListener("click", () => updateCommandStatus("RESCUED"));

  function triggerHapticPulse(icon) {
    if (!icon) return;
    icon.classList.remove("haptic-pulse");
    void icon.offsetWidth;
    icon.classList.add("haptic-pulse");
  }

  function renderMinimap(cmd) {
    const wrap = document.getElementById("watchMinimapWrap");
    const svg = document.getElementById("watchMinimap");
    if (!wrap || !svg) return;

    const status = (cmd.status || "").toLowerCase();
    if (status !== "en_route" && status !== "go" && status !== "assigned" && status !== "arrived") {
      wrap.hidden = true;
      return;
    }
    wrap.hidden = false;

    if (status === "arrived" || status === "rescued") {
      svg.innerHTML = `
        <circle cx="100" cy="100" r="8" fill="#10b981" />
        <text x="100" y="130" text-anchor="middle" font-size="11" fill="var(--ink, #fff)">Arrived at Target</text>
      `;
      return;
    }

    // Default target bearing angle visualization
    const tx = 145;
    const ty = 55;

    svg.innerHTML = `
      <circle cx="100" cy="100" r="80" fill="none" stroke="var(--border, #334155)" stroke-dasharray="2,3" />
      <text x="100" y="14" text-anchor="middle" font-size="10" fill="var(--ink-dim, #94a3b8)">N</text>
      <text x="186" y="104" text-anchor="middle" font-size="10" fill="var(--ink-dim, #94a3b8)">E</text>
      <text x="100" y="196" text-anchor="middle" font-size="10" fill="var(--ink-dim, #94a3b8)">S</text>
      <text x="14" y="104" text-anchor="middle" font-size="10" fill="var(--ink-dim, #94a3b8)">W</text>

      <line x1="100" y1="100" x2="${tx}" y2="${ty}" stroke="#34d399" stroke-width="2" stroke-dasharray="4,3" />

      <circle cx="100" cy="100" r="7" fill="#38bdf8" />
      <text x="100" y="118" text-anchor="middle" font-size="9" fill="var(--ink-dim, #94a3b8)">You</text>

      <circle cx="${tx}" cy="${ty}" r="6" fill="#ef4444" />
      <text x="${tx}" y="${ty - 12}" text-anchor="middle" font-size="9" fill="var(--ink, #fff)">${cmd.victim_id || "Target"}</text>
    `;
  }

  updateActiveCardHighlight();
  fetchDeviceStatuses();
  pollWearableState();
  setInterval(fetchDeviceStatuses, 5000);
  setInterval(pollWearableState, 3000);
})();
