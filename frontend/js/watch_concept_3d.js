/* ==========================================================================
   RIDGEWATCH 3D / 4D Smartwatch Rescue Concept Visualization
   Modular Presentation Engine for Wave Call Plus Spatial Rescue Flow
   ========================================================================== */

(() => {
  "use strict";

  const apiBase = (typeof RidgeWatchConfig !== "undefined") ? RidgeWatchConfig.getApiBase() : "http://localhost:8000";

  // Simulation Stages Definition (4D Timeline)
  const STAGES = [
    {
      id: "STANDBY",
      timeLabel: "T+00",
      pillClass: "state-standby",
      pillText: "STANDBY",
      watchHeader: "AWAITING ASSIGNMENT",
      watchBigText: "STANDBY",
      watchBigClass: "",
      watchSub: "Listening on rescue channel",
      watchDist: "-- m",
      bearing: "STANDBY",
      activeNodes: ["nodeCommander"],
      signalPulse: false,
      mapProgress: 0,
      distanceMeters: 250,
      etaSeconds: 45,
      timelineIndex: 0,
    },
    {
      id: "GO",
      timeLabel: "T+02",
      pillClass: "state-go",
      pillText: "GO ALERT",
      watchHeader: "RESCUE ASSIGNMENT",
      watchBigText: "GO",
      watchBigClass: "text-go",
      watchSub: "Target: Survivor in Sector 7",
      watchDist: "250 m NE",
      bearing: "042° NE",
      activeNodes: ["nodeCommander", "nodeCore", "nodeBridge", "nodeWatch"],
      signalPulse: true,
      mapProgress: 0.05,
      distanceMeters: 250,
      etaSeconds: 45,
      timelineIndex: 1,
    },
    {
      id: "ACCEPTED",
      timeLabel: "T+05",
      pillClass: "state-accepted",
      pillText: "TEAM ACCEPTED",
      watchHeader: "MISSION CONFIRMED",
      watchBigText: "ACCEPTED",
      watchBigClass: "text-accepted",
      watchSub: "Deployment acknowledged",
      watchDist: "230 m NE",
      bearing: "042° NE",
      activeNodes: ["nodeWatch", "nodeBridge"],
      signalPulse: false,
      mapProgress: 0.15,
      distanceMeters: 230,
      etaSeconds: 40,
      timelineIndex: 2,
    },
    {
      id: "EN_ROUTE",
      timeLabel: "T+15",
      pillClass: "state-enroute",
      pillText: "EN ROUTE",
      watchHeader: "ACTIVE NAVIGATION",
      watchBigText: "EN ROUTE",
      watchBigClass: "text-enroute",
      watchSub: "Approaching Target Zone",
      watchDist: "95 m NE",
      bearing: "038° NE",
      activeNodes: ["nodeWatch"],
      signalPulse: false,
      mapProgress: 0.65,
      distanceMeters: 95,
      etaSeconds: 15,
      timelineIndex: 3,
    },
    {
      id: "ARRIVED",
      timeLabel: "T+45",
      pillClass: "state-arrived",
      pillText: "ARRIVED",
      watchHeader: "TARGET REACHED",
      watchBigText: "ARRIVED",
      watchBigClass: "text-arrived",
      watchSub: "Survivor in Proximity",
      watchDist: "0 m (ON SITE)",
      bearing: "ON SITE",
      activeNodes: ["nodeWatch"],
      signalPulse: false,
      mapProgress: 1.0,
      distanceMeters: 0,
      etaSeconds: 0,
      timelineIndex: 4,
    },
    {
      id: "RESCUED",
      timeLabel: "T+60",
      pillClass: "state-rescued",
      pillText: "RESCUE COMPLETE",
      watchHeader: "OPERATION COMPLETE",
      watchBigText: "RESCUED",
      watchBigClass: "text-rescued",
      watchSub: "Survivor Secured · RTB",
      watchDist: "0 m (SECURED)",
      bearing: "BASE RTB",
      activeNodes: ["nodeCommander", "nodeCore", "nodeWatch"],
      signalPulse: false,
      mapProgress: 1.0,
      distanceMeters: 0,
      etaSeconds: 0,
      timelineIndex: 5,
    }
  ];

  let currentStageIndex = 0;
  let isPlaying = false;
  let playTimer = null;
  let selectedScenarioName = "Landslide";
  let selectedMemberName = "Alpha Member 1";
  let selectedTeamName = "Rescue Team Alpha";

  // DOM Elements
  const selScenario = document.getElementById("conceptScenarioSelect");
  const selMember = document.getElementById("conceptMemberSelect");
  const btnPlay = document.getElementById("btnConceptPlay");
  const btnPause = document.getElementById("btnConceptPause");
  const btnStep = document.getElementById("btnConceptStep");
  const btnReset = document.getElementById("btnConceptReset");
  const btnSendGo = document.getElementById("btnConceptSendGo");
  const statePill = document.getElementById("conceptStatePill");

  // Commander Card Elements
  const dispScenario = document.getElementById("dispConceptScenario");
  const dispMember = document.getElementById("dispConceptMember");
  const dispPriority = document.getElementById("dispConceptPriority");
  const dispTarget = document.getElementById("dispConceptTarget");

  // Signal Pipeline Nodes
  const nodeCommander = document.getElementById("pipeCommander");
  const nodeCore = document.getElementById("pipeCore");
  const nodeBridge = document.getElementById("pipeBridge");
  const nodeWatch = document.getElementById("pipeWatch");
  const conn1 = document.getElementById("pipeConn1");
  const conn2 = document.getElementById("pipeConn2");
  const conn3 = document.getElementById("pipeConn3");

  // 3D Watch Screen Elements
  const watch3dWrapper = document.getElementById("watch3dWrapper");
  const watchHapticRipple = document.getElementById("watchHapticRipple");
  const screenTime = document.getElementById("conceptScreenTime");
  const screenStateHeader = document.getElementById("conceptScreenStateHeader");
  const screenBigText = document.getElementById("conceptScreenBigText");
  const screenSubDetail = document.getElementById("conceptScreenSubDetail");
  const screenDistBadge = document.getElementById("conceptScreenDistBadge");
  const screenFooterTeam = document.getElementById("conceptScreenFooterTeam");

  // Map & Telemetry Elements
  const mapTeamMarker = document.getElementById("conceptMapTeamMarker");
  const mapTeamPulse = document.getElementById("conceptMapTeamPulse");
  const mapRouteLine = document.getElementById("conceptMapRouteLine");
  const mapActivePath = document.getElementById("conceptMapActivePath");
  const telemDist = document.getElementById("conceptTelemDist");
  const telemEta = document.getElementById("conceptTelemEta");
  const telemBearing = document.getElementById("conceptTelemBearing");
  const telemTarget = document.getElementById("conceptTelemTarget");

  // Timeline Elements
  const trackProgress = document.getElementById("conceptTrackProgress");
  const timelineNodes = [
    document.getElementById("conceptTl0"),
    document.getElementById("conceptTl1"),
    document.getElementById("conceptTl2"),
    document.getElementById("conceptTl3"),
    document.getElementById("conceptTl4"),
    document.getElementById("conceptTl5"),
  ];

  // Route Coordinates (Start: 40, 190 | End: 220, 50)
  const ROUTE_START_X = 50;
  const ROUTE_START_Y = 200;
  const ROUTE_END_X = 230;
  const ROUTE_END_Y = 55;

  function updateClock() {
    const now = new Date();
    const hrs = String(now.getHours()).padStart(2, "0");
    const mins = String(now.getMinutes()).padStart(2, "0");
    if (screenTime) {
      screenTime.textContent = `${hrs}:${mins}`;
    }
  }

  function applyStage(index) {
    currentStageIndex = Math.max(0, Math.min(index, STAGES.length - 1));
    const st = STAGES[currentStageIndex];

    // 1. Status Pill
    if (statePill) {
      statePill.className = `sim-state-pill ${st.pillClass}`;
      statePill.textContent = `${st.timeLabel} · ${st.pillText}`;
    }

    // 2. 3D Watch Screen
    if (screenStateHeader) screenStateHeader.textContent = st.watchHeader;
    if (screenBigText) {
      screenBigText.textContent = st.watchBigText;
      screenBigText.className = `screen-big-text ${st.watchBigClass}`;
    }
    if (screenSubDetail) {
      if (st.id === "STANDBY") {
        screenSubDetail.textContent = "Awaiting Assignment";
      } else if (st.id === "GO") {
        screenSubDetail.textContent = `${selectedMemberName} · Sector 7`;
      } else {
        screenSubDetail.textContent = st.watchSub;
      }
    }
    if (screenDistBadge) {
      screenDistBadge.textContent = st.watchDist;
      screenDistBadge.style.display = (st.id === "STANDBY") ? "none" : "inline-block";
    }
    if (screenFooterTeam) {
      screenFooterTeam.textContent = selectedTeamName;
    }

    // Vibration / Haptic Ripple
    if (watchHapticRipple) {
      if (st.id === "GO") {
        watchHapticRipple.classList.add("pulsing");
      } else {
        watchHapticRipple.classList.remove("pulsing");
      }
    }

    // 3. Signal Pipeline
    const nodeMap = {
      nodeCommander: nodeCommander,
      nodeCore: nodeCore,
      nodeBridge: nodeBridge,
      nodeWatch: nodeWatch,
    };
    Object.values(nodeMap).forEach((n) => {
      if (n) n.classList.remove("active", "pulsing");
    });
    if (conn1) conn1.classList.remove("pulse-active");
    if (conn2) conn2.classList.remove("pulse-active");
    if (conn3) conn3.classList.remove("pulse-active");

    st.activeNodes.forEach((nodeKey) => {
      if (nodeMap[nodeKey]) {
        nodeMap[nodeKey].classList.add("active");
      }
    });

    if (st.signalPulse) {
      if (conn1) conn1.classList.add("pulse-active");
      if (conn2) conn2.classList.add("pulse-active");
      if (conn3) conn3.classList.add("pulse-active");
      if (nodeWatch) nodeWatch.classList.add("pulsing");
    }

    // 4. Tactical Rescue Map Position
    const curX = ROUTE_START_X + (ROUTE_END_X - ROUTE_START_X) * st.mapProgress;
    const curY = ROUTE_START_Y + (ROUTE_END_Y - ROUTE_START_Y) * st.mapProgress;

    if (mapTeamMarker) {
      mapTeamMarker.setAttribute("cx", curX);
      mapTeamMarker.setAttribute("cy", curY);
    }
    if (mapTeamPulse) {
      mapTeamPulse.setAttribute("cx", curX);
      mapTeamPulse.setAttribute("cy", curY);
    }
    if (mapActivePath) {
      mapActivePath.setAttribute("x1", ROUTE_START_X);
      mapActivePath.setAttribute("y1", ROUTE_START_Y);
      mapActivePath.setAttribute("x2", curX);
      mapActivePath.setAttribute("y2", curY);
    }

    // Map Telemetry
    if (telemDist) telemDist.textContent = `${st.distanceMeters} m`;
    if (telemEta) telemEta.textContent = `${st.etaSeconds}s`;
    if (telemBearing) telemBearing.textContent = st.bearing;
    if (telemTarget) telemTarget.textContent = `VIC-001 (${selectedScenarioName})`;

    // 5. Timeline Nodes & Progress Track
    timelineNodes.forEach((nd, i) => {
      if (!nd) return;
      nd.classList.remove("active", "completed");
      if (i < st.timelineIndex) {
        nd.classList.add("completed");
      } else if (i === st.timelineIndex) {
        nd.classList.add("active");
      }
    });

    if (trackProgress) {
      const pct = (st.timelineIndex / (STAGES.length - 1)) * 100;
      trackProgress.style.width = `${pct}%`;
    }
  }

  function playSimulation() {
    if (isPlaying) return;
    isPlaying = true;
    if (btnPlay) btnPlay.style.opacity = "0.6";
    if (btnPause) btnPause.style.opacity = "1";

    if (currentStageIndex >= STAGES.length - 1) {
      currentStageIndex = 0;
      applyStage(0);
    }

    clearInterval(playTimer);
    playTimer = setInterval(() => {
      if (currentStageIndex < STAGES.length - 1) {
        applyStage(currentStageIndex + 1);
      } else {
        pauseSimulation();
      }
    }, 2800);
  }

  function pauseSimulation() {
    isPlaying = false;
    clearInterval(playTimer);
    if (btnPlay) btnPlay.style.opacity = "1";
    if (btnPause) btnPause.style.opacity = "0.6";
  }

  function stepSimulation() {
    pauseSimulation();
    const nextIdx = (currentStageIndex + 1) % STAGES.length;
    applyStage(nextIdx);
  }

  function resetSimulation() {
    pauseSimulation();
    applyStage(0);
  }

  // Interactive 3D Parallax on Watch Stage
  const stageEl = document.querySelector(".concept-watch-stage");
  if (stageEl && watch3dWrapper) {
    stageEl.addEventListener("mousemove", (e) => {
      const rect = stageEl.getBoundingClientRect();
      const x = e.clientX - rect.left - rect.width / 2;
      const y = e.clientY - rect.top - rect.height / 2;
      const rotY = (x / (rect.width / 2)) * 14;
      const rotX = -(y / (rect.height / 2)) * 14;
      watch3dWrapper.style.transform = `rotateX(${rotX.toFixed(1)}deg) rotateY(${rotY.toFixed(1)}deg) scale(1.02)`;
    });

    stageEl.addEventListener("mouseleave", () => {
      watch3dWrapper.style.transform = "rotateX(8deg) rotateY(-6deg) scale(1)";
    });
  }

  // Bind Buttons
  if (btnPlay) btnPlay.addEventListener("click", playSimulation);
  if (btnPause) btnPause.addEventListener("click", pauseSimulation);
  if (btnStep) btnStep.addEventListener("click", stepSimulation);
  if (btnReset) btnReset.addEventListener("click", resetSimulation);
  if (btnSendGo) {
    btnSendGo.addEventListener("click", () => {
      applyStage(1); // Trigger GO immediately
    });
  }

  // Bind Clickable Timeline Nodes
  timelineNodes.forEach((nodeEl, idx) => {
    if (nodeEl) {
      nodeEl.addEventListener("click", () => {
        pauseSimulation();
        applyStage(idx);
      });
    }
  });

  // Load Real Scenarios & Teams to populate dropdowns
  async function loadScenariosAndTeams() {
    try {
      const scRes = await fetch(`${apiBase}/scenarios`);
      if (scRes.ok) {
        const scData = await scRes.json();
        const scList = scData.scenarios || [];
        if (selScenario && scList.length > 0) {
          selScenario.innerHTML = "";
          scList.forEach((sc, i) => {
            const opt = document.createElement("option");
            opt.value = sc.id || sc.name;
            opt.textContent = sc.name || sc.id;
            if (i === 0) opt.selected = true;
            selScenario.appendChild(opt);
          });
          selectedScenarioName = scList[0].name || scList[0].id;
          if (dispScenario) dispScenario.textContent = selectedScenarioName;
        }
      }
    } catch (e) {}

    try {
      const coRes = await fetch(`${apiBase}/commander/overview`);
      if (coRes.ok) {
        const coData = await coRes.json();
        const members = coData.team_members || [];
        if (selMember && members.length > 0) {
          selMember.innerHTML = "";
          members.forEach((m, idx) => {
            const opt = document.createElement("option");
            opt.value = m.member_id || m.id;
            const teamLabel = (m.team_id === "ALPHA") ? "Rescue Team Alpha" : (m.team_id === "BRAVO") ? "Rescue Team Bravo" : `Rescue Team ${m.team_id}`;
            opt.textContent = `${teamLabel} — ${m.callsign || m.name} (${m.member_id})`;
            opt.dataset.team = teamLabel;
            opt.dataset.member = m.callsign || m.name;
            if (idx === 0) opt.selected = true;
            selMember.appendChild(opt);
          });
          selectedTeamName = selMember.options[0].dataset.team || "Rescue Team Alpha";
          selectedMemberName = selMember.options[0].dataset.member || "Alpha Member 1";
          if (dispMember) dispMember.textContent = `${selectedMemberName} (${selMember.options[0].value})`;
        }
      }
    } catch (e) {}
  }

  // Dropdown Listeners
  if (selScenario) {
    selScenario.addEventListener("change", (e) => {
      selectedScenarioName = e.target.options[e.target.selectedIndex].text;
      if (dispScenario) dispScenario.textContent = selectedScenarioName;
      if (telemTarget) telemTarget.textContent = `VIC-001 (${selectedScenarioName})`;
    });
  }

  if (selMember) {
    selMember.addEventListener("change", (e) => {
      const opt = e.target.options[e.target.selectedIndex];
      selectedTeamName = opt.dataset.team || "Rescue Team Alpha";
      selectedMemberName = opt.dataset.member || opt.text;
      if (dispMember) dispMember.textContent = `${selectedMemberName} (${opt.value})`;
      if (screenFooterTeam) screenFooterTeam.textContent = selectedTeamName;
      if (currentStageIndex > 0) {
        applyStage(currentStageIndex);
      }
    });
  }

  // Initialize
  setInterval(updateClock, 1000);
  updateClock();
  loadScenariosAndTeams();
  applyStage(0);
})();
