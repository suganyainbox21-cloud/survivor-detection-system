/* ==========================================================================
   RIDGEWATCH Testing Console Controller
   Direct access controller for creation hub & live simulation controls.
   ========================================================================== */

(() => {
  "use strict";

  const apiBase = TestingCommon.apiBase();

  // Metrics DOM
  const statPersonnelCount = document.getElementById("statPersonnelCount");
  const statScenariosCount = document.getElementById("statScenariosCount");
  const statTeamsCount = document.getElementById("statTeamsCount");

  // Live rescue simulation DOM
  const rcCurrentTarget = document.getElementById("rcCurrentTarget");
  const rcDistance = document.getElementById("rcDistance");
  const rcEta = document.getElementById("rcEta");
  const rcMode = document.getElementById("rcMode");
  const rcTargetSelect = document.getElementById("rcTargetSelect");
  const setTargetForm = document.getElementById("setTargetForm");
  const setTargetMsg = document.getElementById("setTargetMsg");
  const rcClearOverrideBtn = document.getElementById("rcClearOverrideBtn");
  const manualMoveForm = document.getElementById("manualMoveForm");
  const manualMoveMsg = document.getElementById("manualMoveMsg");

  // Live injection & roster DOM
  const addVictimForm = document.getElementById("addVictimForm");
  const addVictimMsg = document.getElementById("addVictimMsg");
  const rosterForm = document.getElementById("rosterForm");
  const rosterTeamSelect = document.getElementById("rosterTeamSelect");
  const rosterResult = document.getElementById("rosterResult");

  function showMessage(el, text, isError = false) {
    if (!el) return;
    el.className = isError ? "admin-msg-box is-error" : "admin-msg-box is-success";
    el.innerHTML = isError ? `<span>⚠️</span> <span>${text}</span>` : `<span>✅</span> <span>${text}</span>`;
    el.style.display = "flex";
  }

  function hideMessage(el) {
    if (!el) return;
    el.style.display = "none";
    el.innerHTML = "";
  }

  // ------------------------------------------------------------------ //
  // Load Stats
  // ------------------------------------------------------------------ //

  async function fetchTestingStats() {
    try {
      const [personnelRes, scenariosRes, teamsRes] = await Promise.allSettled([
        TestingCommon.testingFetch("/admin/personnel"),
        TestingCommon.testingFetch("/admin/scenarios"),
        TestingCommon.testingFetch("/admin/teams"),
      ]);

      if (personnelRes.status === "fulfilled" && statPersonnelCount) {
        statPersonnelCount.textContent = (personnelRes.value.personnel || []).length;
      }
      if (scenariosRes.status === "fulfilled" && statScenariosCount) {
        statScenariosCount.textContent = (scenariosRes.value.scenarios || []).length;
      }
      if (teamsRes.status === "fulfilled" && statTeamsCount) {
        statTeamsCount.textContent = (teamsRes.value.teams || []).length;
      }
    } catch (_) {}
  }

  // ------------------------------------------------------------------ //
  // Rescue Team Status Polling (Every 3.5s)
  // ------------------------------------------------------------------ //

  async function pollRescueStatus() {
    try {
      const res = await fetch(`${apiBase}/rescue-team/status`);
      if (!res.ok) return;
      const status = await res.json();
      const sim = status.dispatch_sim || {};

      if (rcCurrentTarget) rcCurrentTarget.textContent = sim.current_target || "—";
      if (rcDistance) {
        rcDistance.textContent = sim.distance_remaining_m != null
          ? (sim.distance_remaining_m >= 1000 ? `${(sim.distance_remaining_m / 1000).toFixed(2)} km` : `${Math.round(sim.distance_remaining_m)} m`)
          : "—";
      }
      if (rcEta) {
        rcEta.textContent = sim.eta_minutes_to_target != null ? `${sim.eta_minutes_to_target.toFixed(1)} min` : "—";
      }
      if (rcMode) {
        rcMode.textContent = sim.manual_override_active ? "🎯 Manual" : "Auto";
      }

      // Populate target dropdown
      if (rcTargetSelect) {
        const remaining = sim.remaining || [];
        const prevValue = rcTargetSelect.value;
        rcTargetSelect.innerHTML = remaining.map(vid => `<option value="${vid}">${vid}</option>`).join("");
        if (remaining.includes(prevValue)) rcTargetSelect.value = prevValue;
      }

      // Populate live team roster select
      if (rosterTeamSelect && status.teams) {
        const teams = status.teams || [];
        const prevRosterVal = rosterTeamSelect.value;
        rosterTeamSelect.innerHTML = teams.map(t => `<option value="${t.team_id}">${t.team_name} (${t.members} members)</option>`).join("");
        if (teams.some(t => t.team_id === prevRosterVal)) rosterTeamSelect.value = prevRosterVal;
      }

    } catch (_) {}
  }

  // ------------------------------------------------------------------ //
  // Rescue Simulation Actions
  // ------------------------------------------------------------------ //

  if (setTargetForm) {
    setTargetForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const victim_id = rcTargetSelect.value;
      if (!victim_id) return;
      try {
        await TestingCommon.testingFetch("/rescue-team/set-target", {
          method: "POST",
          body: JSON.stringify({ victim_id }),
        });
        showMessage(setTargetMsg, `Rescue team redirected to ${victim_id}`);
        pollRescueStatus();
      } catch (err) {
        showMessage(setTargetMsg, err.message, true);
      }
    });
  }

  if (rcClearOverrideBtn) {
    rcClearOverrideBtn.addEventListener("click", async () => {
      try {
        await TestingCommon.testingFetch("/rescue-team/clear-target", {
          method: "POST",
          body: JSON.stringify({}),
        });
        showMessage(setTargetMsg, "Resumed automated prioritization route");
        pollRescueStatus();
      } catch (err) {
        showMessage(setTargetMsg, err.message, true);
      }
    });
  }

  if (manualMoveForm) {
    manualMoveForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const bearing_deg = parseFloat(document.getElementById("rcBearing").value);
      const distance_m = parseFloat(document.getElementById("rcDistanceInput").value);
      try {
        await TestingCommon.testingFetch("/rescue-team/move", {
          method: "POST",
          body: JSON.stringify({ bearing_deg, distance_m }),
        });
        showMessage(manualMoveMsg, `Team moved ${distance_m}m @ ${bearing_deg}° bearing`);
        pollRescueStatus();
      } catch (err) {
        showMessage(manualMoveMsg, err.message, true);
      }
    });
  }

  // ------------------------------------------------------------------ //
  // Live Injection & Roster Handlers
  // ------------------------------------------------------------------ //

  if (addVictimForm) {
    addVictimForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const victim_id = document.getElementById("avVictimId").value.trim();
      const label = document.getElementById("avLabel").value.trim();
      const status = document.getElementById("avStatus").value;
      const latitude = parseFloat(document.getElementById("avLat").value);
      const longitude = parseFloat(document.getElementById("avLng").value);
      const altRaw = document.getElementById("avAlt").value;
      const altitude_m = altRaw === "" ? null : parseFloat(altRaw);

      try {
        await TestingCommon.testingFetch("/admin/victims/add", {
          method: "POST",
          body: JSON.stringify({ victim_id, label, status, latitude, longitude, altitude_m }),
        });
        showMessage(addVictimMsg, `Injected ${victim_id} (${label}) into active scenario!`);
        addVictimForm.reset();
        pollRescueStatus();
      } catch (err) {
        showMessage(addVictimMsg, err.message, true);
      }
    });
  }

  if (rosterForm) {
    rosterForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const teamId = rosterTeamSelect.value;
      const memberCount = parseInt(document.getElementById("rosterMemberCount").value, 10);
      if (!teamId || isNaN(memberCount)) return;

      try {
        const res = await TestingCommon.testingFetch(`/admin/teams/${teamId}/roster`, {
          method: "POST",
          body: JSON.stringify({ member_count: memberCount }),
        });
        showMessage(rosterResult, `${res.team.team_name} updated to ${res.team.members} members (${res.tracked_members.length} tracked live).`);
        pollRescueStatus();
      } catch (err) {
        showMessage(rosterResult, err.message, true);
      }
    });
  }

  // ------------------------------------------------------------------ //
  // Barometric Pressure Testing Handlers
  // ------------------------------------------------------------------ //

  const pressureProfileForm = document.getElementById("pressureProfileForm");
  const pressureProfileSelect = document.getElementById("pressureProfileSelect");
  const pressureProfileMsg = document.getElementById("pressureProfileMsg");
  const manualPressureForm = document.getElementById("manualPressureForm");
  const manualPressureMsg = document.getElementById("manualPressureMsg");

  if (pressureProfileForm) {
    pressureProfileForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const profile = pressureProfileSelect.value;
      try {
        await TestingCommon.testingFetch("/sensors/pressure/profile", {
          method: "POST",
          body: JSON.stringify({ profile }),
        });
        showMessage(pressureProfileMsg, `Applied meteorological profile: ${profile}`);
      } catch (err) {
        showMessage(pressureProfileMsg, err.message, true);
      }
    });
  }

  if (manualPressureForm) {
    manualPressureForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const pressure_hpa = parseFloat(document.getElementById("manPressureVal").value);
      const status = document.getElementById("manPressureStatus").value;
      try {
        const res = await TestingCommon.testingFetch("/sensors/pressure/readings", {
          method: "POST",
          body: JSON.stringify({ pressure_hpa, status }),
        });
        showMessage(manualPressureMsg, `Ingested ${pressure_hpa} hPa (Status: ${status}, Trend: ${res.reading.trend})`);
      } catch (err) {
        showMessage(manualPressureMsg, err.message, true);
      }
    });
  }

  // Initialize
  fetchTestingStats();
  pollRescueStatus();
  setInterval(pollRescueStatus, 3500);
})();
