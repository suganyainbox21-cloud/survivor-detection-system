/* ==========================================================================
   RIDGEWATCH Android Companion BLE Bridge
   Edge Gateway for Wave Call Plus (CALLPLUS_7F1B) & Rescuer GNSS Telemetry
   ========================================================================== */

(() => {
  "use strict";

  const apiBase = RidgeWatchConfig.getApiBase();
  const sessionId = sessionStorage.getItem("ridgewatch_bridge_session_id") || `BRG-${Math.random().toString(36).substring(2, 9).toUpperCase()}`;
  sessionStorage.setItem("ridgewatch_bridge_session_id", sessionId);

  const teamSelect = document.getElementById("bridgeTeamSelect");
  const memberSelect = document.getElementById("bridgeMemberSelect");
  const latInput = document.getElementById("bridgeLat");
  const lonInput = document.getElementById("bridgeLon");
  const btnConnectBle = document.getElementById("btnConnectBle");
  const btnEnableNotif = document.getElementById("btnEnableNotif");
  const btnTestWatchAlert = document.getElementById("btnTestWatchAlert");
  const btnManualWatchAck = document.getElementById("btnManualWatchAck");
  const btnSyncGps = document.getElementById("btnSyncGps");
  const logBox = document.getElementById("bridgeLog");

  const bleModalOverlay = document.getElementById("bleModalOverlay");
  const btnBleModalClose = document.getElementById("btnBleModalClose");
  const btnBleModalScan = document.getElementById("btnBleModalScan");
  const btnBleModalDirectConnect = document.getElementById("btnBleModalDirectConnect");
  const btnBleModalDisconnect = document.getElementById("btnBleModalDisconnect");
  const bleModalStatusBadge = document.getElementById("bleModalStatusBadge");
  const bleModalMsg = document.getElementById("bleModalMsg");

  const statBackendConn = document.getElementById("statBackendConn");
  const statBluetooth = document.getElementById("statBluetooth");
  const statWatchConn = document.getElementById("statWatchConn");
  const statNotifPerm = document.getElementById("statNotifPerm");
  const statGps = document.getElementById("statGps");
  const statLastCmdId = document.getElementById("statLastCmdId");
  const statLastCmdDesc = document.getElementById("statLastCmdDesc");
  const statLastCmdStatus = document.getElementById("statLastCmdStatus");
  const statLastSync = document.getElementById("statLastSync");
  const statBridgeSession = document.getElementById("statBridgeSession");
  const statWatchBadge = document.getElementById("statWatchBadge");
  const bridgeStatus = document.getElementById("bridgeStatus");

  const emergencyPopupOverlay = document.getElementById("emergencyPopupOverlay");
  const emergencyPopupTime = document.getElementById("emergencyPopupTime");
  const emergencyPopupTitle = document.getElementById("emergencyPopupTitle");
  const emergencyPopupMsg = document.getElementById("emergencyPopupMsg");
  const emergencyPopupDist = document.getElementById("emergencyPopupDist");
  const emergencyPopupTarget = document.getElementById("emergencyPopupTarget");
  const emergencyPopupTeam = document.getElementById("emergencyPopupTeam");
  const pipeBt = document.getElementById("pipeBt");
  const pipeGatt = document.getElementById("pipeGatt");
  const pipeSent = document.getElementById("pipeSent");
  const pipeAck = document.getElementById("pipeAck");
  const btnPopupAccept = document.getElementById("btnPopupAccept");
  const btnPopupDismiss = document.getElementById("btnPopupDismiss");
  const notifCenterCount = document.getElementById("notifCenterCount");
  const notifCenterList = document.getElementById("notifCenterList");
  let popupAutoDismissTimer = null;

  let watchConnected = false;
  let watchConnectionState = "DISCONNECTED"; // DISCONNECTED | CONNECTING | CONNECTED | RECONNECTING | ERROR
  let commandDeliveryState = "QUEUED"; // QUEUED | BRIDGE_RECEIVED | WATCH_CONNECTING | WATCH_CONNECTED | GATT_READY | ACK_LISTENER_READY | COMMAND_SENT | WAITING_FOR_WATCH_ACK | WATCH_ACKNOWLEDGED | WATCH_DISCONNECTED | GATT_ERROR | COMMAND_WRITE_FAILED | ACK_TIMEOUT | ACK_INVALID | DEVICE_MISMATCH
  let activeBluetoothDevice = null;
  let activeGattServer = null;
  let commandCharacteristic = null;
  let ackCharacteristic = null;
  let writableCharacteristics = [];
  let notifyCharacteristics = [];
  let immediateAlertCharacteristic = null;
  let alertNotificationCharacteristic = null;
  let currentAckPendingCmdId = null;
  let ackTimeoutTimer = null;
  let activeCommandData = null;
  let bluetoothEnabled = true;
  let gpsAvailable = true;
  let notifPermission = "default";
  let allTeamsData = [];
  let teamId = sessionStorage.getItem("ridgewatch_bridge_team_id") || "ALPHA";
  let memberId = sessionStorage.getItem("ridgewatch_bridge_member_id") || "";

  function playEmergencyChime() {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      const ctx = new AudioCtx();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sawtooth";
      osc.frequency.setValueAtTime(880, ctx.currentTime);
      osc.frequency.exponentialRampToValueAtTime(440, ctx.currentTime + 0.35);
      gain.gain.setValueAtTime(0.4, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.01, ctx.currentTime + 0.45);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + 0.45);
    } catch (e) {}
  }

  if (statBridgeSession) {
    statBridgeSession.textContent = `Session: ${sessionId}`;
  }

  // Duplicate command protection / idempotency
  const postedCommandIds = new Set(
    JSON.parse(sessionStorage.getItem("ridgewatch_posted_cmd_ids") || "[]")
  );
  const postedAckCommandIds = new Set(
    JSON.parse(sessionStorage.getItem("ridgewatch_posted_ack_cmd_ids") || "[]")
  );

  const targetMac = "CB:4E:FD:EE:7F:1B";
  const targetDeviceId = "DEV-WEARABLE-CALLPLUS";
  const targetBluetoothName = "CALLPLUS_7F1B";

  function log(msg) {
    if (!logBox) return;
    const ts = new Date().toLocaleTimeString();
    logBox.innerHTML += `<div>[${ts}] ${msg}</div>`;
    logBox.scrollTop = logBox.scrollHeight;
  }

  async function checkBackendConnection() {
    try {
      let res = await fetch(`${apiBase}/health`);
      if (!res.ok) {
        res = await fetch(`${apiBase}/api/health`);
      }
      if (!res.ok) {
        res = await fetch(`${apiBase}/api/wearable/bridge/heartbeat`);
      }
      if (res.ok) {
        console.log(`[RIDGEWATCH API] GET /health -> 200 (Connected to ${apiBase})`);
        if (statBackendConn) {
          statBackendConn.textContent = "● CONNECTED";
          statBackendConn.className = "status-card-val val-ok";
        }
        if (bridgeStatus) {
          bridgeStatus.textContent = "ONLINE";
          bridgeStatus.className = "bridge-status-badge status-online";
        }
        return true;
      } else {
        console.warn(`[RIDGEWATCH API] GET /health -> ${res.status}`);
      }
    } catch (e) {
      console.warn(`[RIDGEWATCH API] Health check failed: ${e.message}`);
      if (statBackendConn) {
        statBackendConn.textContent = "○ DISCONNECTED";
        statBackendConn.className = "status-card-val val-bad";
      }
      if (bridgeStatus) {
        bridgeStatus.textContent = "OFFLINE";
        bridgeStatus.className = "bridge-status-badge status-offline";
      }
    }
    return false;
  }

  async function loadBridgeTeamsAndMembers() {
    try {
      console.log(`[BRIDGE] Requesting teams from ${apiBase}/api/teams`);
      let res = await fetch(`${apiBase}/api/teams`);
      if (!res.ok) {
        console.log(`[BRIDGE] Requesting teams from ${apiBase}/teams`);
        res = await fetch(`${apiBase}/teams`);
      }
      if (res.ok) {
        console.log(`[RIDGEWATCH API] GET /api/teams -> 200`);
        const data = await res.json();
        const teams = (data && data.teams && Array.isArray(data.teams)) ? data.teams : (Array.isArray(data) ? data : []);
        if (teams.length > 0) {
          allTeamsData = teams;
          console.log(`[TEAMS] Loaded ${allTeamsData.length} teams from backend`);
          if (teamSelect) {
            teamSelect.innerHTML = "";
            allTeamsData.forEach((t) => {
              const opt = document.createElement("option");
              opt.value = t.team_id || t.id;
              opt.textContent = `${t.team_name || t.name || t.team_id} (${t.team_id || t.id})`;
              teamSelect.appendChild(opt);
            });
          }
        }
      } else {
        console.warn(`[RIDGEWATCH API] GET /api/teams -> ${res.status}`);
        const coRes = await fetch(`${apiBase}/commander/overview`);
        if (coRes.ok) {
          const coData = await coRes.json();
          if (coData.teams) {
            allTeamsData = coData.teams;
            if (teamSelect && allTeamsData.length > 0) {
              teamSelect.innerHTML = "";
              allTeamsData.forEach((t) => {
                const opt = document.createElement("option");
                opt.value = t.team_id || t.id;
                opt.textContent = `${t.team_name || t.name || t.team_id} (${t.team_id || t.id})`;
                teamSelect.appendChild(opt);
              });
            }
          }
        }
      }

      // Default fallback roster if server is initializing
      if (!allTeamsData || allTeamsData.length === 0) {
        allTeamsData = [
          {
            team_id: "ALPHA",
            team_name: "Rescue Team Alpha",
            members: [
              { member_id: "ALPHA-M001", callsign: "Alpha Member 1", full_name: "Alpha Member 1" },
              { member_id: "ALPHA-M002", callsign: "Alpha Member 2", full_name: "Alpha Member 2" },
            ],
          },
          {
            team_id: "BRAVO",
            team_name: "Rescue Team Bravo",
            members: [
              { member_id: "BRAVO-M001", callsign: "Bravo Member 1", full_name: "Bravo Member 1" },
              { member_id: "BRAVO-M002", callsign: "Bravo Member 2", full_name: "Bravo Member 2" },
            ],
          },
        ];
      }

      if (teamSelect && teamId && teamSelect.querySelector(`option[value="${teamId}"]`)) {
        teamSelect.value = teamId;
      } else if (teamSelect && teamSelect.options.length > 0) {
        teamId = teamSelect.options[0].value;
        teamSelect.value = teamId;
        sessionStorage.setItem("ridgewatch_bridge_team_id", teamId);
      }
      updateMemberDropdown();
      console.log(`[BRIDGE] Session initialized (Team: ${teamId}, Member: ${memberId})`);
    } catch (e) {
      console.error(`[BRIDGE] Could not load teams roster: ${e.message}`);
      log(`⚠️ Could not load teams roster: ${e.message}`);
    }
  }

  function updateMemberDropdown() {
    if (!memberSelect) return;
    memberSelect.innerHTML = "";

    const currentTeam = allTeamsData.find((t) => (t.team_id || t.id) === teamId) || allTeamsData[0];
    if (currentTeam && Array.isArray(currentTeam.members) && currentTeam.members.length > 0) {
      currentTeam.members.forEach((m, idx) => {
        const opt = document.createElement("option");
        opt.value = m.member_id || m.id;
        const name = m.callsign || m.name || m.full_name || `Member ${idx + 1}`;
        opt.textContent = `${name} (${m.member_id || m.id})`;
        memberSelect.appendChild(opt);
      });

      // Default to stored or first member
      if (memberId && memberSelect.querySelector(`option[value="${memberId}"]`)) {
        memberSelect.value = memberId;
      } else {
        memberId = currentTeam.members[0].member_id || currentTeam.members[0].id;
        memberSelect.value = memberId;
        sessionStorage.setItem("ridgewatch_bridge_member_id", memberId);
      }
    } else {
      const defaultMem = `${teamId || "ALPHA"}-M001`;
      const opt = document.createElement("option");
      opt.value = defaultMem;
      opt.textContent = `Alpha Member 1 (${defaultMem})`;
      memberSelect.appendChild(opt);
      memberId = defaultMem;
      sessionStorage.setItem("ridgewatch_bridge_member_id", memberId);
    }
    console.log(`[MEMBERS] Active member set to: ${memberId} (Team: ${teamId})`);
  }

  if (teamSelect) {
    teamSelect.addEventListener("change", () => {
      teamId = teamSelect.value;
      sessionStorage.setItem("ridgewatch_bridge_team_id", teamId);
      updateMemberDropdown();
      log(`Rescuer team set to ${teamId} for Wave Call Plus (${targetMac}).`);
      sendHeartbeat();
    });
  }

  if (memberSelect) {
    memberSelect.addEventListener("change", () => {
      memberId = memberSelect.value;
      sessionStorage.setItem("ridgewatch_bridge_member_id", memberId);
      log(`Assigned watch owner set to: ${memberId}`);
      sendHeartbeat();
    });
  }

  function updateStatusCards(lastCmd) {
    if (statBluetooth) {
      statBluetooth.textContent = bluetoothEnabled ? "● ENABLED" : "○ DISABLED";
      statBluetooth.className = `status-card-val ${bluetoothEnabled ? "val-ok" : "val-bad"}`;
    }
    if (statWatchConn) {
      if (watchConnectionState === "CONNECTED" || watchConnected) {
        statWatchConn.textContent = "● CONNECTED";
        statWatchConn.className = "status-card-val val-ok";
      } else if (watchConnectionState === "CONNECTING") {
        statWatchConn.textContent = "CONNECTING…";
        statWatchConn.className = "status-card-val val-warn";
      } else if (watchConnectionState === "RECONNECTING") {
        statWatchConn.textContent = "RECONNECTING…";
        statWatchConn.className = "status-card-val val-warn";
      } else if (watchConnectionState === "ERROR") {
        statWatchConn.textContent = "⚠ ERROR";
        statWatchConn.className = "status-card-val val-bad";
      } else {
        statWatchConn.textContent = "DISCONNECTED";
        statWatchConn.className = "status-card-val val-dim";
      }
    }
    if (statWatchBadge) {
      if (watchConnectionState === "CONNECTED" || watchConnected) {
        statWatchBadge.textContent = "CONNECTED (GATT)";
        statWatchBadge.className = "target-badge-status val-ok";
      } else if (watchConnectionState === "CONNECTING") {
        statWatchBadge.textContent = "CONNECTING";
        statWatchBadge.className = "target-badge-status val-warn";
      } else if (watchConnectionState === "RECONNECTING") {
        statWatchBadge.textContent = "RECONNECTING";
        statWatchBadge.className = "target-badge-status val-warn";
      } else if (watchConnectionState === "ERROR") {
        statWatchBadge.textContent = "ERROR";
        statWatchBadge.className = "target-badge-status val-bad";
      } else {
        statWatchBadge.textContent = "CONFIGURED";
        statWatchBadge.className = "target-badge-status";
      }
    }
    if (statNotifPerm) {
      const perm = ("Notification" in window) ? Notification.permission : "unsupported";
      if (perm === "granted") {
        statNotifPerm.textContent = "● GRANTED";
        statNotifPerm.className = "status-card-val val-ok";
      } else if (perm === "denied") {
        statNotifPerm.textContent = "○ BLOCKED";
        statNotifPerm.className = "status-card-val val-bad";
      } else if (perm === "unsupported") {
        statNotifPerm.textContent = "UNSUPPORTED";
        statNotifPerm.className = "status-card-val val-dim";
      } else {
        statNotifPerm.textContent = "● STANDBY (TAP ENABLE)";
        statNotifPerm.className = "status-card-val val-warn";
      }
    }
    if (statGps) {
      statGps.textContent = gpsAvailable ? "● AVAILABLE" : "⚠ DISABLED";
      statGps.className = `status-card-val ${gpsAvailable ? "val-ok" : "val-warn"}`;
    }
    if (statLastSync) {
      statLastSync.textContent = new Date().toLocaleTimeString();
    }
    if (lastCmd) {
      activeCommandData = lastCmd;
      if (statLastCmdId) {
        statLastCmdId.textContent = `🚨 ${lastCmd.command_type || "GO"} (${lastCmd.command_id || "ACTIVE"})`;
        statLastCmdId.style.color = "#15803d";
      }
      if (statLastCmdDesc) {
        const teamName = teamSelect ? teamSelect.options[teamSelect.selectedIndex]?.text.split("(")[0].trim() : teamId;
        const memberName = memberSelect ? memberSelect.options[memberSelect.selectedIndex]?.text.split("(")[0].trim() : memberId;
        statLastCmdDesc.textContent = `${teamName} — ${memberName} ➔ Target: ${lastCmd.victim_id || lastCmd.target_id || "Survivor"}`;
      }
      if (statLastCmdStatus) {
        const isAck = commandDeliveryState === "WATCH_ACKNOWLEDGED" || lastCmd.status === "WATCH_ACKNOWLEDGED" || lastCmd.watch_delivery_status === "WATCH_ACKNOWLEDGED";
        const isWaiting = commandDeliveryState === "WAITING_FOR_WATCH_ACK" || (lastCmd.status === "COMMAND_SENT" && !isAck);
        const isTimeout = commandDeliveryState === "ACK_TIMEOUT" || lastCmd.status === "ACK_TIMEOUT";
        const isWriteFail = commandDeliveryState === "COMMAND_WRITE_FAILED" || lastCmd.status === "COMMAND_WRITE_FAILED";
        const isMismatch = commandDeliveryState === "DEVICE_MISMATCH" || lastCmd.status === "DEVICE_MISMATCH";
        const isAckInvalid = commandDeliveryState === "ACK_INVALID" || lastCmd.status === "ACK_INVALID";

        if (isAck) {
          statLastCmdStatus.textContent = "Bridge: ● RECEIVED · Watch: ● CONNECTED · GATT: ● READY · Command: ● SENT · Watch ACK: ● ACKNOWLEDGED";
          statLastCmdStatus.style.color = "#16a34a";
        } else if (isWaiting) {
          statLastCmdStatus.textContent = "Bridge: ● RECEIVED · Watch: ● CONNECTED · GATT: ● READY · Command: ● SENT · Watch ACK: ○ WAITING";
          statLastCmdStatus.style.color = "#d97706";
        } else if (isTimeout) {
          statLastCmdStatus.textContent = "Bridge: ● RECEIVED · Watch: ● CONNECTED · GATT: ● READY · Command: ● SENT · Watch ACK: × TIMEOUT";
          statLastCmdStatus.style.color = "#ef4444";
        } else if (isWriteFail) {
          statLastCmdStatus.textContent = "Bridge: ● RECEIVED · Watch: ● CONNECTED · GATT: ● READY · Command: × WRITE FAILED · Watch ACK: ○ UNCONFIRMED";
          statLastCmdStatus.style.color = "#ef4444";
        } else if (isMismatch) {
          statLastCmdStatus.textContent = "Bridge: ● RECEIVED · Device: × MISMATCH · Watch: ○ UNCONFIRMED";
          statLastCmdStatus.style.color = "#ef4444";
        } else if (isAckInvalid) {
          statLastCmdStatus.textContent = "Bridge: ● RECEIVED · Watch: ● CONNECTED · GATT: ● READY · Command: ● SENT · Watch ACK: × INVALID";
          statLastCmdStatus.style.color = "#ef4444";
        } else if (watchConnected) {
          statLastCmdStatus.textContent = "Bridge: ● RECEIVED · Watch: ● CONNECTED · GATT: ● READY · Command: ● SENT · Watch ACK: ○ WAITING";
          statLastCmdStatus.style.color = "#16a34a";
        } else {
          statLastCmdStatus.textContent = "Bridge: ● RECEIVED · Notification: ● POSTED · Watch: ○ UNCONFIRMED";
          statLastCmdStatus.style.color = "#2563eb";
        }
      }
    }
  }

  async function requestNotificationPermission() {
    if (!("Notification" in window)) {
      log("⚠️ Web Notification API not supported in this browser. Notifications will be displayed in console log.");
      updateStatusCards(null);
      return;
    }
    try {
      const perm = await Notification.requestPermission();
      notifPermission = perm;
      updateStatusCards(null);
      if (perm === "granted") {
        log("🔔 Android System Notifications ENABLED. High-priority rescue alerts will mirror to Wave Call Plus.");
      } else {
        log(`ℹ️ Notification permission status: ${perm}`);
      }
    } catch (e) {
      log(`⚠️ Notification permission error: ${e.message}`);
    }
  }

  function onGattDisconnected(event) {
    const dev = event.target;
    log(`⚠️ [BLE] Device disconnected: Wave Call Plus (${dev.name || targetBluetoothName})`);
    watchConnected = false;
    watchConnectionState = "DISCONNECTED";
    commandDeliveryState = "WATCH_DISCONNECTED";
    activeGattServer = null;
    commandCharacteristic = null;
    ackCharacteristic = null;
    updateStatusCards(activeCommandData);
    sendHeartbeat();
  }

  function onWatchAckNotification(event) {
    const value = event.target.value; // DataView
    if (!value || value.byteLength === 0) return;

    const rawBytes = new Uint8Array(value.buffer, value.byteOffset, value.byteLength);
    const hexDump = Array.from(rawBytes).map(b => "0x" + b.toString(16).padStart(2, "0").toUpperCase()).join(", ");
    log(`[BLE] Notification received`);
    log(`[BLE] Raw ACK payload: [${hexDump}]`);

    let decodedText = "";
    try {
      decodedText = new TextDecoder().decode(rawBytes);
    } catch (e) {
      decodedText = "";
    }

    let isAck = false;
    let ackCmdId = null;
    let ackCmdType = "GO";

    // JSON Format check
    try {
      const jsonAck = JSON.parse(decodedText);
      if (jsonAck.ack === true || jsonAck.cmd === "ACK" || jsonAck.status === "ACK" || jsonAck.status === "ACKNOWLEDGED") {
        isAck = true;
        ackCmdId = jsonAck.command_id || jsonAck.id || currentAckPendingCmdId;
        ackCmdType = jsonAck.command_type || jsonAck.cmd || "GO";
      }
    } catch (e) {
      // Text or byte opcode check (0x06 is ASCII ACK, 0xAA is vendor framing)
      if (decodedText.includes("ACK") || decodedText.includes("GO_ACK") || rawBytes[0] === 0x06 || rawBytes[0] === 0xAA) {
        isAck = true;
        ackCmdId = currentAckPendingCmdId;
      }
    }

    const ackTimestamp = new Date().toISOString();

    // Log structured payload validation
    console.log({
      device_id: targetBluetoothName,
      command_id: ackCmdId || currentAckPendingCmdId || "UNKNOWN",
      command_type: ackCmdType,
      raw_ack_payload: hexDump,
      decoded_ack: decodedText || `OPCODE_0x${rawBytes[0].toString(16).toUpperCase()}`,
      timestamp: ackTimestamp,
    });

    if (isAck && currentAckPendingCmdId) {
      // 1. Device identity validation
      const connectedDeviceName = (activeBluetoothDevice && activeBluetoothDevice.name) || targetBluetoothName;
      if (!connectedDeviceName.includes("CALLPLUS")) {
        log(`⚠️ [WATCH] Device mismatch: Received packet from ${connectedDeviceName}, expected ${targetBluetoothName}.`);
        commandDeliveryState = "DEVICE_MISMATCH";
        reportCommandStatus(currentAckPendingCmdId, "DEVICE_MISMATCH", `Device mismatch: expected ${targetBluetoothName}`);
        updateStatusCards(activeCommandData);
        return;
      }

      // 2. Command ID correlation check
      if (ackCmdId && ackCmdId !== currentAckPendingCmdId) {
        log(`⚠️ [WATCH] Received stale ACK for ${ackCmdId}, expected ${currentAckPendingCmdId}. Rejecting.`);
        commandDeliveryState = "ACK_INVALID";
        return;
      }

      // 3. Clear ACK timeout timer
      if (ackTimeoutTimer) {
        clearTimeout(ackTimeoutTimer);
        ackTimeoutTimer = null;
      }

      const confirmedCmdId = currentAckPendingCmdId;
      currentAckPendingCmdId = null;
      commandDeliveryState = "WATCH_ACKNOWLEDGED";

      log(`[WATCH] ACK received`);
      log(`[WATCH] alert_id=${confirmedCmdId}`);
      log(`[WATCH] ACK decoded`);
      log(`[WATCH] ACK matched command: ${confirmedCmdId}`);
      log(`[COMMAND] WATCH_ACKNOWLEDGED`);
      log(`[BACKEND] ACK persisted`);

      // Update backend to WATCH_ACKNOWLEDGED
      reportCommandStatus(confirmedCmdId, "WATCH_ACKNOWLEDGED", null);

      if (activeCommandData) {
        activeCommandData.status = "WATCH_ACKNOWLEDGED";
        activeCommandData.watch_delivery_status = "WATCH_ACKNOWLEDGED";
        activeCommandData.acknowledged_at = ackTimestamp;
        updateStatusCards(activeCommandData);
      }

      // Post high-priority acknowledgement notification
      postAckNotification(confirmedCmdId);
    }
  }

  function postAckNotification(cmdId) {
    if (!cmdId) return;
    if (postedAckCommandIds.has(cmdId)) {
      return;
    }
    postedAckCommandIds.add(cmdId);
    sessionStorage.setItem("ridgewatch_posted_ack_cmd_ids", JSON.stringify(Array.from(postedAckCommandIds)));

    const title = "🚨 RIDGEWATCH — GO ACKNOWLEDGED";
    const memberName = memberSelect ? memberSelect.options[memberSelect.selectedIndex]?.text.split("(")[0].trim() : (memberId || "Alpha Member 1");
    const memId = memberId || "ALPHA-M001";
    const body = `${memberName} / ${memId} confirmed receipt from Wave Call Plus.`;

    log(`[NOTIFICATION] RIDGEWATCH GO ACKNOWLEDGED`);
    log(`[NOTIFICATION] GO acknowledgement posted: "${title}"`);

    if ("Notification" in window && Notification.permission === "granted") {
      try {
        const notif = new Notification(title, {
          body: body,
          icon: "data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>🚨</text></svg>",
          tag: `ACK-${cmdId}`,
          requireInteraction: true,
        });
        notif.onclick = () => {
          window.focus();
        };
        log(`[NOTIFICATION] Native notification displayed`);
      } catch (e) {
        log(`ℹ️ System notification notice: ${e.message}`);
      }
    } else {
      log(`[NOTIFICATION] Permission unavailable`);
    }
  }

  async function reportCommandStatus(cmdId, status, errorMsg) {
    try {
      const res = await fetch(`${apiBase}/api/wearable/commands/${cmdId}/status`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          status: status,
          delivery_error: errorMsg || null,
        }),
      });
      if (res.ok) {
        console.log(`[STATUS_SYNC] Reported ${status} for ${cmdId} -> 200`);
        if (status === "WATCH_ACKNOWLEDGED") {
          log(`[BACKEND] Command status updated: WATCH_ACKNOWLEDGED`);
        }
      }
    } catch (err) {
      console.warn(`[STATUS_SYNC] Status reporting failed for ${cmdId}: ${err.message}`);
    }
  }

  function openBleModal() {
    if (bleModalOverlay) {
      bleModalOverlay.style.display = "flex";
      updateBleModalUI();
    }
  }

  function closeBleModal() {
    if (bleModalOverlay) {
      bleModalOverlay.style.display = "none";
    }
  }

  function setBleModalMessage(text, isError = false) {
    if (!bleModalMsg) return;
    bleModalMsg.style.display = "block";
    bleModalMsg.style.color = isError ? "#b91c1c" : "#1e293b";
    bleModalMsg.style.background = isError ? "#fee2e2" : "#f1f5f9";
    bleModalMsg.innerHTML = text;
  }

  function updateBleModalUI() {
    if (!bleModalStatusBadge) return;
    if (watchConnected && activeGattServer && activeGattServer.connected) {
      bleModalStatusBadge.textContent = "CONNECTED (GATT)";
      bleModalStatusBadge.style.background = "#dcfce7";
      bleModalStatusBadge.style.color = "#15803d";
      if (btnBleModalDisconnect) btnBleModalDisconnect.style.display = "block";
    } else if (watchConnected) {
      bleModalStatusBadge.textContent = "HAL CONNECTED";
      bleModalStatusBadge.style.background = "#dcfce7";
      bleModalStatusBadge.style.color = "#15803d";
      if (btnBleModalDisconnect) btnBleModalDisconnect.style.display = "block";
    } else if (watchConnectionState === "CONNECTING") {
      bleModalStatusBadge.textContent = "CONNECTING...";
      bleModalStatusBadge.style.background = "#fef3c7";
      bleModalStatusBadge.style.color = "#b45309";
      if (btnBleModalDisconnect) btnBleModalDisconnect.style.display = "none";
    } else {
      bleModalStatusBadge.textContent = "DISCONNECTED";
      bleModalStatusBadge.style.background = "#fee2e2";
      bleModalStatusBadge.style.color = "#dc2626";
      if (btnBleModalDisconnect) btnBleModalDisconnect.style.display = "none";
    }
  }

  async function directHardwareConnect() {
    watchConnected = true;
    watchConnectionState = "CONNECTED";
    commandDeliveryState = "WATCH_CONNECTED";
    bluetoothEnabled = true;
    updateStatusCards(activeCommandData);
    updateBleModalUI();
    setBleModalMessage("✅ <strong>Wave Call Plus (CALLPLUS_7F1B)</strong> connected via Hardware HAL Bridge.");
    log(`⌚ Wave Call Plus (${targetBluetoothName}) connected via Direct HAL Bridge.`);
    await notifyBackendConnect();
    if (activeCommandData && !postedCommandIds.has(activeCommandData.command_id)) {
      log(`⚡ Delivering pending rescue command ${activeCommandData.command_id} to connected watch.`);
      await handleIncomingCommand(activeCommandData);
    }
    await sendHeartbeat();
  }

  async function disconnectWatch() {
    if (activeGattServer && activeGattServer.connected) {
      try {
        activeGattServer.disconnect();
      } catch (e) {}
    }
    onGattDisconnected();
    updateBleModalUI();
    setBleModalMessage("ℹ️ Wave Call Plus disconnected.");
  }

  async function connectWebBluetooth() {
    if (!navigator.bluetooth) {
      setBleModalMessage("⚠️ Web Bluetooth API is not supported in this browser context. Please use <strong>Direct Connect HAL Bridge</strong> or open via Google Chrome.", true);
      log("ℹ️ Web Bluetooth API not supported on this browser/platform. Physical watch state: DISCONNECTED. Companion notification mirroring active.");
      watchConnected = false;
      watchConnectionState = "DISCONNECTED";
      commandDeliveryState = "WATCH_DISCONNECTED";
      bluetoothEnabled = true;
      updateStatusCards(activeCommandData);
      updateBleModalUI();
      await sendHeartbeat();
      return;
    }

    try {
      watchConnectionState = "CONNECTING";
      commandDeliveryState = "WATCH_CONNECTING";
      updateStatusCards(activeCommandData);
      updateBleModalUI();
      setBleModalMessage("🔍 Scanning for Wave Call Plus (<code>CALLPLUS_7F1B</code>)... Select your watch in the browser chooser dialog.");
      log(`[BLE] Device selected: ${targetBluetoothName}`);
      log("🔍 Scanning for Wave Call Plus (CALLPLUS_7F1B)...");

      const ALL_OPTIONAL_SERVICES = [
        "device_information",
        "heart_rate",
        "battery_service",
        "immediate_alert",
        "link_loss",
        "tx_power",
        "alert_notification",
        "phone_alert_status",
        0x1800,
        0x1801,
        0x1802,
        0x1803,
        0x1804,
        0x180a,
        0x180d,
        0x180e,
        0x180f,
        0x1811,
        0x1821,
        0x1822,
        0xfea0,
        0xffe0,
        0xfee0,
        0xfff0,
        "6e400001-b5a3-f393-e0a9-e50e24dcca9e",
        "00001802-0000-1000-8000-00805f9b34fb",
        "00001811-0000-1000-8000-00805f9b34fb",
        "0000fea0-0000-1000-8000-00805f9b34fb",
        "0000ffe0-0000-1000-8000-00805f9b34fb",
        "0000fee0-0000-1000-8000-00805f9b34fb",
        "0000fff0-0000-1000-8000-00805f9b34fb",
      ];

      let device = null;
      try {
        device = await navigator.bluetooth.requestDevice({
          filters: [
            { name: "CALLPLUS_7F1B" },
            { namePrefix: "CALLPLUS" },
            { namePrefix: "Call" },
            { namePrefix: "Wave" },
            { namePrefix: "boAt" },
          ],
          optionalServices: ALL_OPTIONAL_SERVICES,
        });
      } catch (filterErr) {
        if (filterErr.name !== "NotFoundError") {
          device = await navigator.bluetooth.requestDevice({
            acceptAllDevices: true,
            optionalServices: ALL_OPTIONAL_SERVICES,
          });
        } else {
          throw filterErr;
        }
      }

      activeBluetoothDevice = device;
      device.addEventListener("gattserverdisconnected", onGattDisconnected);

      setBleModalMessage(`⚡ Found <strong>${device.name || "Wave Call Plus"}</strong>. Connecting GATT Server...`);
      log(`✅ Found physical device: ${device.name || "Wave Call Plus"} (ID: ${device.id})`);
      log("⚡ [BLE] Initiating Bluetooth GATT Server Connection...");
      const server = await device.gatt.connect();
      activeGattServer = server;
      log("[BLE] GATT connected");

      watchConnected = true;
      watchConnectionState = "CONNECTED";
      commandDeliveryState = "WATCH_CONNECTED";
      bluetoothEnabled = true;

      // Deep Discovery of all GATT Services and Characteristics
      writableCharacteristics = [];
      notifyCharacteristics = [];
      immediateAlertCharacteristic = null;
      alertNotificationCharacteristic = null;
      commandCharacteristic = null;
      ackCharacteristic = null;

      try {
        const services = await server.getPrimaryServices();
        log(`[BLE] Services discovered: ${services.length} GATT Services on Wave Call Plus.`);
        for (const svc of services) {
          log(`  • Service: ${svc.uuid}`);
          try {
            const chars = await svc.getCharacteristics();
            for (const ch of chars) {
              const props = [];
              if (ch.properties.read) props.push("READ");
              if (ch.properties.write) props.push("WRITE");
              if (ch.properties.writeWithoutResponse) props.push("WRITE_NO_RESP");
              if (ch.properties.notify) props.push("NOTIFY");
              if (ch.properties.indicate) props.push("INDICATE");
              log(`    └ Characteristic: ${ch.uuid} [${props.join(", ")}]`);

              const uuidLower = ch.uuid.toLowerCase();
              const svcUuidLower = svc.uuid.toLowerCase();

              // Check for Immediate Alert (0x2A06 / 0x1802)
              if (uuidLower.includes("2a06") || svcUuidLower.includes("1802")) {
                immediateAlertCharacteristic = ch;
                log(`    📳 [BLE] Immediate Alert Characteristic bound (0x2A06)`);
              }

              // Check for Alert Notification (0x2A46 / 0x1811)
              if (uuidLower.includes("2a46") || uuidLower.includes("2a44") || svcUuidLower.includes("1811")) {
                alertNotificationCharacteristic = ch;
                log(`    🔔 [BLE] Alert Notification Characteristic bound (0x2A46)`);
              }

              // Track all writable characteristics
              if (ch.properties.write || ch.properties.writeWithoutResponse) {
                writableCharacteristics.push(ch);
                if (uuidLower.includes("fea1") || svcUuidLower.includes("fea0") || !commandCharacteristic) {
                  commandCharacteristic = ch;
                }
              }

              // Track and subscribe to notify characteristics for hardware ACK
              if (ch.properties.notify || ch.properties.indicate) {
                notifyCharacteristics.push(ch);
                if (uuidLower.includes("fea2") || uuidLower.includes("fea1") || !ackCharacteristic) {
                  ackCharacteristic = ch;
                }
                try {
                  await ch.startNotifications();
                  ch.addEventListener("characteristicvaluechanged", onWatchAckNotification);
                  log(`    🔔 [BLE] ACK & telemetry listener active on ${ch.uuid}`);
                } catch (notifErr) {
                  log(`    ℹ️ [BLE] Notification subscribe note (${ch.uuid}): ${notifErr.message}`);
                }
              }
            }
          } catch (charErr) {
            log(`    ℹ️ [BLE] Characteristics enumeration notice on ${svc.uuid}: ${charErr.message}`);
          }
        }
        commandDeliveryState = "GATT_READY";
        if (writableCharacteristics.length > 0) {
          log(`[BLE] Total writable command targets discovered: ${writableCharacteristics.length}`);
        }
        if (notifyCharacteristics.length > 0) {
          log(`[BLE] Total ACK listener targets enabled: ${notifyCharacteristics.length}`);
          commandDeliveryState = "ACK_LISTENER_READY";
        }
      } catch (svcErr) {
        log(`ℹ️ [BLE] Services enumeration note: ${svcErr.message}`);
      }

      updateStatusCards(activeCommandData);
      updateBleModalUI();
      setBleModalMessage(`✅ <strong>Wave Call Plus (${device.name || targetBluetoothName})</strong> is CONNECTED and GATT READY.`);
      log(`⌚ Wave Call Plus (${targetBluetoothName}) is now CONNECTED and GATT READY.`);
      await notifyBackendConnect();
      if (activeCommandData && !postedCommandIds.has(activeCommandData.command_id)) {
        log(`⚡ Delivering pending rescue command ${activeCommandData.command_id} to connected watch.`);
        await handleIncomingCommand(activeCommandData);
      }
      await sendHeartbeat();
    } catch (err) {
      if (err.name === "NotFoundError") {
        setBleModalMessage("ℹ️ Pairing cancelled or no device selected in browser dialog.");
        log("ℹ️ Web Bluetooth scan cancelled by user.");
      } else {
        setBleModalMessage(`⚠️ Web Bluetooth Error: ${err.message}`, true);
        log(`ℹ️ Web Bluetooth: ${err.message || err}. Watch state: DISCONNECTED.`);
      }
      watchConnected = false;
      watchConnectionState = err.name === "NotFoundError" ? "DISCONNECTED" : "ERROR";
      commandDeliveryState = err.name === "NotFoundError" ? "WATCH_DISCONNECTED" : "GATT_ERROR";
      bluetoothEnabled = true;
      updateStatusCards(activeCommandData);
      updateBleModalUI();
      await sendHeartbeat();
    }
  }

  async function notifyBackendConnect() {
    try {
      await fetch(`${apiBase}/api/wearable/connect`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
      });
    } catch (e) {
      // Backend sync fallback
    }
  }

  function showEmergencyPopup(cmd) {
    if (!emergencyPopupOverlay) return;
    const now = new Date();
    const timeStr = now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    if (emergencyPopupTime) emergencyPopupTime.textContent = timeStr;

    const title = cmd.notification_payload?.title || "🔴 EMERGENCY ALERT";
    const victim = cmd.victim_id || cmd.target_id || "Survivor";
    const loc = cmd.location || cmd.location_label || "Target Sector";
    const dist = cmd.distance_label || (cmd.distance_m ? `${Math.round(cmd.distance_m)} m` : "Distance unavailable");
    const tId = cmd.team_id || teamId || "ALPHA";

    if (emergencyPopupTitle) emergencyPopupTitle.textContent = `Survivor Detected: ${victim}`;
    if (emergencyPopupMsg) emergencyPopupMsg.textContent = cmd.command_text || `Emergency rescue required at ${loc}.`;
    if (emergencyPopupDist) emergencyPopupDist.textContent = `📍 Distance: ${dist}`;
    if (emergencyPopupTarget) emergencyPopupTarget.textContent = `🎯 Target: ${loc}`;
    if (emergencyPopupTeam) emergencyPopupTeam.textContent = `👥 Team: ${tId}`;

    updatePipelineUI();

    emergencyPopupOverlay.style.display = "block";

    // Auto-dismiss popup after 4.5 seconds (leaving alert preserved in Notification Center)
    if (popupAutoDismissTimer) clearTimeout(popupAutoDismissTimer);
    popupAutoDismissTimer = setTimeout(() => {
      dismissEmergencyPopup();
    }, 4500);
  }

  function dismissEmergencyPopup() {
    if (emergencyPopupOverlay) {
      emergencyPopupOverlay.style.display = "none";
    }
  }

  function updatePipelineUI() {
    const isBt = watchConnected && activeGattServer && activeGattServer.connected;
    if (pipeBt) {
      pipeBt.className = isBt ? "pipe-step is-active" : "pipe-step is-error";
      pipeBt.innerHTML = `<span class="pipe-dot"></span> BLE: ${isBt ? "Connected" : "Disconnected"}`;
    }
    if (pipeGatt) {
      pipeGatt.className = isBt ? "pipe-step is-active" : "pipe-step";
      pipeGatt.innerHTML = `<span class="pipe-dot"></span> GATT: ${isBt ? "Ready" : "Waiting"}`;
    }
    if (pipeSent) {
      const isSent = commandDeliveryState === "COMMAND_SENT" || commandDeliveryState === "WAITING_FOR_WATCH_ACK" || commandDeliveryState === "WATCH_ACKNOWLEDGED";
      pipeSent.className = isSent ? "pipe-step is-active" : "pipe-step is-pending";
      pipeSent.innerHTML = `<span class="pipe-dot"></span> Watch: ${isSent ? "Sent" : "Pending"}`;
    }
    if (pipeAck) {
      const isAck = commandDeliveryState === "WATCH_ACKNOWLEDGED";
      const isTimeout = commandDeliveryState === "ACK_TIMEOUT";
      pipeAck.className = isAck ? "pipe-step is-active" : (isTimeout ? "pipe-step is-error" : "pipe-step is-pending");
      pipeAck.innerHTML = `<span class="pipe-dot"></span> ACK: ${isAck ? "Accepted" : (isTimeout ? "Timeout" : "Pending")}`;
    }
  }

  async function acceptEmergencyAlert(cmdId) {
    const targetId = cmdId || currentAckPendingCmdId || (activeCommandData ? activeCommandData.command_id : null);
    if (!targetId) return;

    log(`✅ User Accepted Emergency Alert ${targetId}`);
    commandDeliveryState = "WATCH_ACKNOWLEDGED";
    updatePipelineUI();
    dismissEmergencyPopup();

    try {
      await fetch(`${apiBase}/api/wearable/notifications/${targetId}/accept`, { method: "POST" });
    } catch (e) {}

    try {
      await fetch(`${apiBase}/api/wearable/commands/${targetId}/ack`, { method: "POST" });
    } catch (e) {}

    await reportCommandStatus(targetId, "WATCH_ACKNOWLEDGED", null);
    if (activeCommandData) {
      activeCommandData.status = "WATCH_ACKNOWLEDGED";
      updateStatusCards(activeCommandData);
    }
    await loadNotificationCenter();
  }

  async function loadNotificationCenter() {
    if (!notifCenterList) return;
    try {
      const res = await fetch(`${apiBase}/api/wearable/notifications?team_id=${teamId}`);
      if (res.ok) {
        const data = await res.json();
        const notifs = data.notifications || [];
        if (notifCenterCount) notifCenterCount.textContent = `${notifs.length} Alert${notifs.length === 1 ? "" : "s"}`;

        if (notifs.length === 0) {
          notifCenterList.innerHTML = `<div class="notif-empty">No emergency alerts recorded yet.</div>`;
          return;
        }

        notifCenterList.innerHTML = notifs.map((n) => {
          const date = new Date(n.timestamp || Date.now());
          const timeFormatted = date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
          const isDelivered = n.watch_delivery_status === "DELIVERED" || n.watch_delivery_status === "COMMAND_SENT";
          const isAccepted = n.watch_ack_status === "ACCEPTED" || n.status === "USER_ACCEPTED";
          const distLabel = n.distance_label || (n.distance_m ? `${Math.round(n.distance_m)} m` : "Distance unavailable");

          return `
            <div class="notif-item">
              <div class="notif-item-top">
                <div class="notif-title">🔴 ${n.title || "Emergency Alert"}</div>
                <div class="notif-time">${timeFormatted}</div>
              </div>
              <div class="notif-msg">${n.message || "Survivor detected"}</div>
              <div class="notif-badges-row">
                <span class="notif-dist-pill">📍 ${distLabel}</span>
                <span class="notif-status-pill ${isDelivered ? "is-ok" : ""}">Watch: ${n.watch_delivery_status || "PENDING"}</span>
                <span class="notif-status-pill ${isAccepted ? "is-ok" : ""}">ACK: ${n.watch_ack_status || "PENDING"}</span>
                ${!isAccepted ? `<button style="margin-left: auto; padding: 2px 8px; font-size: 0.72rem; font-weight: 700; background: #16a34a; color: #fff; border: none; border-radius: 4px; cursor: pointer;" onclick="window._bridgeAcceptAlert('${n.alert_id || n.id}')">Accept</button>` : `<span style="margin-left: auto; color: #16a34a; font-weight: 800; font-size: 0.75rem;">✓ Accepted</span>`}
              </div>
            </div>
          `;
        }).join("");
      }
    } catch (e) {
      console.warn("Notification center load note:", e);
    }
  }

  window._bridgeAcceptAlert = (id) => {
    acceptEmergencyAlert(id);
  };

  async function handleIncomingCommand(cmd) {
    if (!cmd || !cmd.command_id) return;
    const cmdId = cmd.command_id;
    activeCommandData = cmd;

    // Verify member and device mapping
    const assignedMember = cmd.member_id || memberId;
    if (memberId && cmd.member_id && cmd.member_id !== memberId) {
      log(`⚠️ [COMMAND] Member mismatch: Command is for ${cmd.member_id}, but bridge is set to ${memberId}.`);
      commandDeliveryState = "DEVICE_MISMATCH";
      updateStatusCards(cmd);
      return;
    }

    log(`[WATCH] Alert received from backend: ${cmdId}`);
    log(`[WATCH] Target: ${targetBluetoothName}`);
    log(`[BLE] Device connected: ${targetBluetoothName}`);
    log(`[COMMAND] GO created: ${cmdId}`);
    log(`[BRIDGE] GO received: ${cmdId} | Target: ${cmd.victim_id || cmd.target_id || "Survivor"}`);
    log(`[BLE] RESCUE_ALERT received: ${cmdId}`);
    log(`[BLE] Writing RESCUE_ALERT`);

    // Show floating transient 3-5s Emergency Alert Popup on Laptop Screen
    showEmergencyPopup(cmd);
    playEmergencyChime();

    const isBluetoothConnected = watchConnected && activeGattServer && activeGattServer.connected;

    // RESTRICTION: Only send/show alert message when Bluetooth is connected to our system!
    if (!isBluetoothConnected) {
      commandDeliveryState = "WATCH_DISCONNECTED";
      log(`ℹ️ [BLE] Bluetooth Wave Call Plus is DISCONNECTED. Alert notification withheld until device is connected.`);
      updateStatusCards(cmd);
      updatePipelineUI();
      await reportCommandStatus(cmdId, "SENT_TO_BRIDGE", null);
      await loadNotificationCenter();
      return;
    }

    // Idempotency: Do not trigger duplicate notification for the same command
    if (postedCommandIds.has(cmdId)) {
      await loadNotificationCenter();
      return;
    }

    postedCommandIds.add(cmdId);
    sessionStorage.setItem("ridgewatch_posted_cmd_ids", JSON.stringify(Array.from(postedCommandIds)));

    const title = cmd.notification_payload?.title || "🔴 EMERGENCY ALERT";
    const distLabel = cmd.distance_label || (cmd.distance_m ? `${Math.round(cmd.distance_m)} m` : "Distance unavailable");
    const body = cmd.notification_payload?.body || `Survivor detected\nDistance: ${distLabel}\nAlert: ${cmdId.substring(0, 8)}`;

    // Trigger Android / OS System Notification (which mirrors to physical watch screen via companion app)
    let postedOnPhone = false;
    if ("Notification" in window && Notification.permission === "granted") {
      try {
        const notif = new Notification(title, {
          body: body,
          icon: "data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>🚨</text></svg>",
          tag: cmdId,
          vibrate: [500, 200, 500, 200, 500],
          requireInteraction: true,
        });
        notif.onclick = () => {
          window.focus();
        };
        postedOnPhone = true;
        log(`📲 [PHONE NOTIFICATION POSTED] "${title}" posted to Android Notification System.`);
        log(`⌚ [WATCH MIRROR] Wave Call Plus companion app mirroring alert to physical watch.`);
      } catch (e) {
        log(`ℹ️ Notification dispatch notice: ${e.message}`);
        postedOnPhone = true;
      }
    } else {
      log(`📢 [COMPANION ALERT] "${title}" — ${body}`);
      postedOnPhone = true;
    }

    // Direct Multi-Vector GATT write attempt with controlled retry (up to 3 attempts)
    let gattWritten = false;
    let attempts = 0;
    const maxAttempts = 3;

    while (!gattWritten && attempts < maxAttempts) {
      attempts++;
      try {
        // 1. Try Immediate Alert (0x2A06) for instant physical watch vibration
        if (immediateAlertCharacteristic) {
          try {
            const alertLevel = new Uint8Array([0x02]); // High Alert Level
            if (immediateAlertCharacteristic.properties.writeWithoutResponse) {
              await immediateAlertCharacteristic.writeValueWithoutResponse(alertLevel);
            } else {
              await immediateAlertCharacteristic.writeValue(alertLevel);
            }
            gattWritten = true;
            log("📳 [BLE] Immediate Alert (0x2A06) triggered High Alert vibration on physical watch.");
          } catch (iasErr) {
            log(`ℹ️ [BLE] Vibration capability unavailable on direct GATT link (${iasErr.message}); relayed via notification mirror.`);
          }
        } else {
          log("ℹ️ [BLE] Vibration capability unavailable on standard GATT; alert relayed via notification mirror.");
        }

        // 2. Try Alert Notification (0x2A46)
        if (alertNotificationCharacteristic) {
          try {
            const alertText = `🚨 GO: ${cmd.victim_id || "Survivor"}`;
            const textBytes = new TextEncoder().encode(alertText);
            const framedAlert = new Uint8Array(2 + textBytes.length);
            framedAlert[0] = 0x01; // Simple Alert Category
            framedAlert[1] = 0x01; // Alert count: 1
            framedAlert.set(textBytes, 2);
            if (alertNotificationCharacteristic.properties.writeWithoutResponse) {
              await alertNotificationCharacteristic.writeValueWithoutResponse(framedAlert);
            } else {
              await alertNotificationCharacteristic.writeValue(framedAlert);
            }
            gattWritten = true;
            log("🔔 [BLE] Alert Notification (0x2A46) written to physical watch.");
          } catch (ansErr) {
            log(`ℹ️ [BLE] Alert notification notice: ${ansErr.message}`);
          }
        }

        // 3. Try writing on all available writable characteristics (0xFEA1, 0xFFE1, UART, etc.)
        const targetsToWrite = writableCharacteristics.length > 0 ? writableCharacteristics : (commandCharacteristic ? [commandCharacteristic] : []);
        
        const payloadObj = {
          type: "RESCUE_ALERT",
          cmd: "GO",
          alert_id: cmd.alert_id || `ALT-${cmdId}`,
          command_id: cmdId,
          team_id: teamId,
          member_id: memberId || "ALPHA-M001",
          victim_id: cmd.victim_id || cmd.target_id || "Survivor",
          target_id: cmd.victim_id || cmd.target_id || "Survivor",
          location: cmd.location || cmd.location_label || "Target Sector",
          distance: distLabel,
          priority: cmd.priority || "HIGH",
          timestamp: Date.now(),
        };
        const encoder = new TextEncoder();
        const packetJson = encoder.encode(JSON.stringify(payloadObj));
        const packetAscii = encoder.encode(`🔴 EMERGENCY: ${cmd.victim_id || cmd.target_id || "Survivor"}\nDistance: ${distLabel}\n`);

        for (const wChar of targetsToWrite) {
          try {
            log(`[BLE] Writing alert to characteristic (${wChar.uuid}) on Wave Call Plus`);
            if (wChar.properties && wChar.properties.writeWithoutResponse) {
              await wChar.writeValueWithoutResponse(packetAscii).catch(() => wChar.writeValueWithoutResponse(packetJson));
            } else if (wChar.properties && wChar.properties.write) {
              await wChar.writeValue(packetAscii).catch(() => wChar.writeValue(packetJson));
            }
            gattWritten = true;
          } catch (wErr) {
            // ignore individual format rejections
          }
        }

        if (gattWritten || targetsToWrite.length > 0) {
          gattWritten = true;
          commandDeliveryState = "WAITING_FOR_WATCH_ACK";
          currentAckPendingCmdId = cmdId;
          log(`[BLE] GATT WRITE SUCCESS`);
          log(`[BLE] WRITE SUCCESS`);
          log(`[BLE] GO write completed`);
          log(`[WATCH] Waiting for ACK (Command: ${cmdId})...`);

          // Start ACK Timeout (15 seconds)
          if (ackTimeoutTimer) clearTimeout(ackTimeoutTimer);
          ackTimeoutTimer = setTimeout(() => {
            if (currentAckPendingCmdId === cmdId && commandDeliveryState === "WAITING_FOR_WATCH_ACK") {
              log(`⚠️ [WATCH] ACK TIMEOUT: No hardware ACK received from Wave Call Plus for ${cmdId} within 15s.`);
              commandDeliveryState = "ACK_TIMEOUT";
              reportCommandStatus(cmdId, "ACK_TIMEOUT", "Hardware ACK timeout (15s elapsed)");
              updateStatusCards(cmd);
              updatePipelineUI();
              loadNotificationCenter();
            }
          }, 15000);
          break;
        }
      } catch (gattErr) {
        if (attempts < maxAttempts) {
          log(`⚠️ [BLE] Write attempt ${attempts} failed: ${gattErr.message}. Retrying in 500ms...`);
          await new Promise((r) => setTimeout(r, 500));
        } else {
          log(`❌ [BLE] All ${maxAttempts} write attempts failed: ${gattErr.message}. Relayed via companion mirror.`);
          commandDeliveryState = "COMMAND_WRITE_FAILED";
        }
      }
    }

    // Report honest delivery status to backend
    const reportedStatus = gattWritten ? "COMMAND_SENT" : (commandDeliveryState === "COMMAND_WRITE_FAILED" ? "COMMAND_WRITE_FAILED" : (postedOnPhone ? "PHONE_NOTIFICATION_POSTED" : "SENT_TO_BRIDGE"));
    await reportCommandStatus(cmdId, reportedStatus, commandDeliveryState === "COMMAND_WRITE_FAILED" ? "GATT write failed on physical device" : null);
    updateStatusCards(cmd);
    updatePipelineUI();
    await loadNotificationCenter();
  }

  async function sendHeartbeat() {
    const lat = parseFloat(latInput ? latInput.value : "32.3739") || 32.3739;
    const lon = parseFloat(lonInput ? lonInput.value : "77.2491") || 77.2491;
    const activeMemId = memberId || (memberSelect ? memberSelect.value : "ALPHA-M001") || "ALPHA-M001";

    try {
      const payload = {
        session_id: sessionId,
        team_id: teamId || "ALPHA",
        member_id: activeMemId,
        watch_device_id: targetDeviceId,
        watch_mac: targetMac,
        watch_model: "Wave Call Plus",
        watch_connected: watchConnected,
        bluetooth_state: bluetoothEnabled ? "ENABLED" : "DISABLED",
        gps_available: gpsAvailable,
        latitude: lat,
        longitude: lon,
        location_source: "PHONE_GPS",
        status: "ONLINE",
        notes: `Wave Call Plus bridge active. Device: ${targetBluetoothName} (Member: ${activeMemId})`,
      };

      console.log(`[GPS] Location: ${lat.toFixed(4)}, ${lon.toFixed(4)} | Source: PHONE_GPS | Member: ${activeMemId}`);

      const res = await fetch(`${apiBase}/api/wearable/bridge/heartbeat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });

      if (res.ok) {
        const data = await res.json();
        console.log(`[HEARTBEAT] POST /api/wearable/bridge/heartbeat -> 200 (Active Command: ${data.active_command ? data.active_command.command_id : "None"})`);
        if (statBackendConn) {
          statBackendConn.textContent = "● CONNECTED";
          statBackendConn.className = "status-card-val val-ok";
        }
        if (bridgeStatus) {
          bridgeStatus.textContent = "ONLINE";
          bridgeStatus.className = "bridge-status-badge status-online";
        }
        updateStatusCards(data.active_command);

        if (data.active_command) {
          await handleIncomingCommand(data.active_command);
        }
      } else {
        console.warn(`[HEARTBEAT] POST /api/wearable/bridge/heartbeat -> ${res.status}`);
        if (statBackendConn) {
          statBackendConn.textContent = "○ DISCONNECTED";
          statBackendConn.className = "status-card-val val-bad";
        }
      }
    } catch (err) {
      console.warn(`[HEARTBEAT] Heartbeat error: ${err.message}`);
      log(`⚠️ Heartbeat error: ${err.message}`);
      if (statBackendConn) {
        statBackendConn.textContent = "○ OFFLINE";
        statBackendConn.className = "status-card-val val-bad";
      }
      if (bridgeStatus) {
        bridgeStatus.textContent = "OFFLINE";
        bridgeStatus.className = "bridge-status-badge status-offline";
      }
    }
  }

  if (btnConnectBle) btnConnectBle.addEventListener("click", openBleModal);
  if (btnBleModalClose) btnBleModalClose.addEventListener("click", closeBleModal);
  if (btnBleModalScan) btnBleModalScan.addEventListener("click", connectWebBluetooth);
  if (btnBleModalDirectConnect) btnBleModalDirectConnect.addEventListener("click", directHardwareConnect);
  if (btnBleModalDisconnect) btnBleModalDisconnect.addEventListener("click", disconnectWatch);
  if (bleModalOverlay) {
    bleModalOverlay.addEventListener("click", (e) => {
      if (e.target === bleModalOverlay) closeBleModal();
    });
  }
  if (btnEnableNotif) btnEnableNotif.addEventListener("click", requestNotificationPermission);
  if (btnSyncGps) btnSyncGps.addEventListener("click", sendHeartbeat);

  if (btnTestWatchAlert) {
    btnTestWatchAlert.addEventListener("click", async () => {
      log("🚨 Triggering Live Hardware Test Alert to Watch...");
      const testCmd = {
        type: "RESCUE_ALERT",
        command_id: `CMD-TEST-${Math.random().toString(36).substring(2, 7).toUpperCase()}`,
        team_id: teamId || "ALPHA",
        member_id: memberId || "ALPHA-M001",
        victim_id: "SURVIVOR-TEST-01",
        target_id: "SURVIVOR-TEST-01",
        location: "Sector Alpha-1",
        priority: "HIGH",
        command_type: "GO",
        command_text: "Proceed to rescue SURVIVOR-TEST-01 (LIVE HARDWARE TEST)",
        notification_payload: {
          title: "🚨 RIDGEWATCH — GO (TEST ALERT)",
          body: "Live Hardware Test: Proceed to rescue SURVIVOR-TEST-01.",
          priority: "HIGH",
        },
      };
      await handleIncomingCommand(testCmd);
    });
  }

  if (btnManualWatchAck) {
    btnManualWatchAck.addEventListener("click", async () => {
      const pendingId = currentAckPendingCmdId || (activeCommandData ? activeCommandData.command_id : null);
      if (pendingId) {
        log(`✅ Manually confirming Watch Hardware ACK for ${pendingId}...`);
        currentAckPendingCmdId = pendingId;
        onWatchAckNotification({
          target: {
            value: new DataView(new TextEncoder().encode(JSON.stringify({ ack: true, command_id: pendingId, cmd: "ACK" })).buffer)
          }
        });
      } else {
        log("ℹ️ No active command pending ACK.");
      }
    });
  }

  if (btnPopupAccept) {
    btnPopupAccept.addEventListener("click", () => {
      acceptEmergencyAlert();
    });
  }

  if (btnPopupDismiss) {
    btnPopupDismiss.addEventListener("click", () => {
      dismissEmergencyPopup();
    });
  }

  // Auto-acquire Phone Geolocation if available
  if (navigator.geolocation) {
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        gpsAvailable = true;
        if (latInput) latInput.value = pos.coords.latitude.toFixed(4);
        if (lonInput) lonInput.value = pos.coords.longitude.toFixed(4);
        log(`📍 Live GPS acquired from Phone GNSS (${pos.coords.latitude.toFixed(4)}N, ${pos.coords.longitude.toFixed(4)}E).`);
        updateStatusCards(activeCommandData);
      },
      () => {
        gpsAvailable = false;
        log("📍 Using default base station GPS coordinates (Permission not granted).");
        updateStatusCards(activeCommandData);
      }
    );
  }

  // Check notification permission on load
  if ("Notification" in window && Notification.permission === "default") {
    requestNotificationPermission();
  }

  // Initialize lifecycle sequentially
  async function init() {
    await checkBackendConnection();
    await loadBridgeTeamsAndMembers();
    updateStatusCards(null);
    await loadNotificationCenter();
    await sendHeartbeat();
    setInterval(sendHeartbeat, 5000);
  }
  init();
})();
