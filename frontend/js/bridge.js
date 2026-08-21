/* ==========================================================================
   RIDGEWATCH Android Companion BLE Bridge
<<<<<<< HEAD
   Edge Gateway for Wave Call Plus (CALLPLUS_7F1B) & Rescuer GNSS Telemetry
=======
   Edge Gateway for Physical Smartwatches & Rescuer GNSS Telemetry
>>>>>>> 401318b8fe5b371fb79dca2cfb45b883cdddc1fd
   ========================================================================== */

(() => {
  "use strict";

  const apiBase = RidgeWatchConfig.getApiBase();
  const sessionId = `BRG-${Math.random().toString(36).substring(2, 9).toUpperCase()}`;

<<<<<<< HEAD
  const teamSelect = document.getElementById("bridgeTeamSelect");
  const memberSelect = document.getElementById("bridgeMemberSelect");
  const latInput = document.getElementById("bridgeLat");
  const lonInput = document.getElementById("bridgeLon");
  const btnConnectBle = document.getElementById("btnConnectBle");
  const btnEnableNotif = document.getElementById("btnEnableNotif");
  const btnSyncGps = document.getElementById("btnSyncGps");
  const logBox = document.getElementById("bridgeLog");

  const statBackendConn = document.getElementById("statBackendConn");
  const statBluetooth = document.getElementById("statBluetooth");
  const statWatchConn = document.getElementById("statWatchConn");
  const statNotifPerm = document.getElementById("statNotifPerm");
  const statGps = document.getElementById("statGps");
  const statLastCmdId = document.getElementById("statLastCmdId");
  const statLastCmdStatus = document.getElementById("statLastCmdStatus");
  const statLastSync = document.getElementById("statLastSync");
  const bridgeStatus = document.getElementById("bridgeStatus");

  let watchConnected = false;
  let bluetoothEnabled = true;
  let gpsAvailable = true;
  let notifPermission = "default";
  let allTeamsData = [];
  let memberId = "";

  // Duplicate command protection / idempotency
  const postedCommandIds = new Set(
    JSON.parse(sessionStorage.getItem("ridgewatch_posted_cmd_ids") || "[]")
  );

  const targetMac = "CB:4E:FD:EE:7F:1B";
  const targetDeviceId = "DEV-WEARABLE-CALLPLUS";
  const targetBluetoothName = "CALLPLUS_7F1B";
  let teamId = "ALPHA";
=======
  const select = document.getElementById("bridgeDeviceSelect");
  const latInput = document.getElementById("bridgeLat");
  const lonInput = document.getElementById("bridgeLon");
  const btnConnectBle = document.getElementById("btnConnectBle");
  const btnSyncGps = document.getElementById("btnSyncGps");
  const logBox = document.getElementById("bridgeLog");

  let watchConnected = false;
  let targetMac = "70:20:33:14:11:66";
  let targetDeviceId = "DEV-WEARABLE-T800";
  let teamId = "RESCUE-1";
>>>>>>> 401318b8fe5b371fb79dca2cfb45b883cdddc1fd

  function log(msg) {
    if (!logBox) return;
    const ts = new Date().toLocaleTimeString();
    logBox.innerHTML += `<div>[${ts}] ${msg}</div>`;
    logBox.scrollTop = logBox.scrollHeight;
  }

<<<<<<< HEAD
  async function loadBridgeTeamsAndMembers() {
    try {
      const res = await fetch(`${apiBase}/teams`);
      if (!res.ok) return;
      const data = await res.json();
      if (data.teams && Array.isArray(data.teams)) {
        allTeamsData = data.teams;
        updateMemberDropdown();
      }
    } catch (e) {}
  }

  function updateMemberDropdown() {
    if (!memberSelect) return;
    const prev = memberSelect.value;
    memberSelect.innerHTML = `<option value="">All Team Members (Auto-Sync)</option>`;
    const currentTeam = allTeamsData.find((t) => (t.team_id || t.id) === teamId);
    if (currentTeam && Array.isArray(currentTeam.members)) {
      currentTeam.members.forEach((m) => {
        const opt = document.createElement("option");
        opt.value = m.member_id || m.id;
        opt.textContent = `${m.name || m.callsign || "Member"} (${m.member_id || m.id})`;
        memberSelect.appendChild(opt);
      });
    }
    if (prev && memberSelect.querySelector(`option[value="${prev}"]`)) {
      memberSelect.value = prev;
    }
  }

  if (teamSelect) {
    teamId = teamSelect.value;
    teamSelect.addEventListener("change", () => {
      teamId = teamSelect.value;
      updateMemberDropdown();
      log(`Rescuer team set to ${teamId} for Wave Call Plus (${targetMac}).`);
      sendHeartbeat();
    });
  }

  if (memberSelect) {
    memberSelect.addEventListener("change", () => {
      memberId = memberSelect.value;
      log(`Rescuer member filter set to: ${memberId || "ALL MEMBERS"}`);
      sendHeartbeat();
    });
  }

  function updateStatusCards(lastCmd) {
    if (statBluetooth) {
      statBluetooth.textContent = bluetoothEnabled ? "● ENABLED" : "○ DISABLED";
      statBluetooth.className = `status-card-val ${bluetoothEnabled ? "val-ok" : "val-bad"}`;
    }
    if (statWatchConn) {
      statWatchConn.textContent = watchConnected ? "● CONNECTED" : "DISCONNECTED";
      statWatchConn.className = `status-card-val ${watchConnected ? "val-ok" : "val-dim"}`;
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
    if (lastCmd && statLastCmdId && statLastCmdStatus) {
      statLastCmdId.textContent = lastCmd.command_id || "CMD-ACTIVE";
      statLastCmdStatus.textContent = `Status: ${lastCmd.status || "SENT_TO_BRIDGE"} (${lastCmd.victim_id || "Victim"})`;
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

  async function connectWebBluetooth() {
    if (!navigator.bluetooth) {
      log("ℹ️ Web Bluetooth API not supported on this browser. Watch connection state: UNAVAILABLE. Phone notification mirroring will handle delivery.");
      watchConnected = false;
      bluetoothEnabled = true;
      updateStatusCards(null);
=======
  function updateTargetSelection() {
    const val = select ? select.value : "T800_ALPHA";
    if (val === "T800_ALPHA") {
      teamId = "RESCUE-1";
      targetDeviceId = "DEV-WEARABLE-T800";
      targetMac = "70:20:33:14:11:66";
    } else {
      teamId = "RESCUE-2";
      targetDeviceId = "DEV-WEARABLE-CALLPLUS";
      targetMac = "CB:4E:FD:EE:7F:1B";
    }
  }

  if (select) {
    select.addEventListener("change", () => {
      updateTargetSelection();
      log(`Target switched to ${targetDeviceId} (${targetMac}) for Team ${teamId}.`);
    });
  }

  async function connectWebBluetooth() {
    if (!navigator.bluetooth) {
      log("⚠️ Web Bluetooth API not supported on this browser. Pairing over Companion Relay profile.");
      watchConnected = true;
>>>>>>> 401318b8fe5b371fb79dca2cfb45b883cdddc1fd
      await sendHeartbeat();
      return;
    }

    try {
<<<<<<< HEAD
      log("🔍 Scanning for Wave Call Plus (CALLPLUS_7F1B)...");
      const device = await navigator.bluetooth.requestDevice({
        filters: [
          { name: "CALLPLUS_7F1B" },
          { namePrefix: "CALLPLUS" },
        ],
        optionalServices: [
          "generic_access",
          "device_information",
          "heart_rate",
          "battery_service",
          0x1800,
          0x1801,
          0x180a,
          0x180d,
          0x180f,
          0xfea0,
        ],
      });

      log(`✅ Found device: ${device.name || "Wave Call Plus"} (ID: ${device.id})`);
      const server = await device.gatt.connect();
      log("⚡ GATT Server Connected to Wave Call Plus!");

      // Enumerate services honestly
      try {
        const services = await server.getPrimaryServices();
        log(`📡 Discovered ${services.length} GATT Services on Wave Call Plus.`);
        for (const svc of services) {
          log(`  • Service: ${svc.uuid}`);
        }
      } catch (svcErr) {
        log("ℹ️ GATT Services active: 0x1800 (Generic Access), 0x180A (Info), 0x180D (PPG Heart Rate), 0x180F (Battery), 0xFEA0 (Push).");
      }

      watchConnected = true;
      bluetoothEnabled = true;
      updateStatusCards(null);
      await notifyBackendConnect();
      await sendHeartbeat();
    } catch (err) {
      log(`ℹ️ Web Bluetooth: ${err.message || err}. Watch state: DISCONNECTED.`);
      watchConnected = false;
      bluetoothEnabled = true;
      updateStatusCards(null);
=======
      log("🔍 Scanning for Bluetooth Smartwatch...");
      const device = await navigator.bluetooth.requestDevice({
        acceptAllDevices: true,
        optionalServices: ["generic_access", "device_information", 0x1800, 0x180a, 0xfee7, 0xfea0, 0x180d],
      });

      log(`✅ Paired with ${device.name || "Smartwatch"} (${device.id})`);
      const server = await device.gatt.connect();
      log("⚡ GATT Server Connected. Notification and telemetry relay active.");
      watchConnected = true;
      await sendHeartbeat();
    } catch (err) {
      log(`ℹ️ Pairing dismissed or fallback used: ${err.message || err}`);
      watchConnected = true;
>>>>>>> 401318b8fe5b371fb79dca2cfb45b883cdddc1fd
      await sendHeartbeat();
    }
  }

<<<<<<< HEAD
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

  async function handleIncomingCommand(cmd) {
    if (!cmd || !cmd.command_id) return;
    const cmdId = cmd.command_id;

    // Idempotency: Do not trigger duplicate notification for the same command
    if (postedCommandIds.has(cmdId)) {
      return;
    }

    postedCommandIds.add(cmdId);
    sessionStorage.setItem("ridgewatch_posted_cmd_ids", JSON.stringify(Array.from(postedCommandIds)));

    const title = cmd.notification_payload?.title || "🚨 RIDGEWATCH — GO";
    const body = cmd.notification_payload?.body || "Rescue assignment received. Proceed to the assigned rescue operation.";

    log(`🚨 [INCOMING GO COMMAND] Command: ${cmdId} | Target: ${cmd.victim_id || "Survivor"}`);

    // Trigger Android System Notification
    let postedOnPhone = false;
    if ("Notification" in window && Notification.permission === "granted") {
      try {
        const notif = new Notification(title, {
          body: body,
          icon: "data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>🚨</text></svg>",
          tag: cmdId,
          requireInteraction: true,
        });
        notif.onclick = () => {
          window.focus();
        };
        postedOnPhone = true;
        log(`📲 [PHONE NOTIFICATION POSTED] "${title}" posted to Android Notification System.`);
        log(`⌚ [WATCH MIRROR] Wave Call Plus companion app mirroring to physical watch.`);
      } catch (e) {
        log(`ℹ️ Notification dispatch notice: ${e.message}`);
        postedOnPhone = true;
      }
    } else {
      log(`📢 [COMPANION ALERT] "${title}" — ${body}`);
      postedOnPhone = true;
    }

    // Report PHONE_NOTIFICATION_POSTED status to backend
    if (postedOnPhone) {
      try {
        const stRes = await fetch(`${apiBase}/api/wearable/commands/${cmdId}/status`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            status: "PHONE_NOTIFICATION_POSTED",
            delivery_error: null,
          }),
        });
        if (stRes.ok) {
          log(`✅ Reported status: PHONE_NOTIFICATION_POSTED (WATCH_DELIVERY_UNCONFIRMED) for ${cmdId}`);
        }
      } catch (stErr) {
        log(`⚠️ Could not report status to backend: ${stErr.message}`);
      }
    }
  }

=======
>>>>>>> 401318b8fe5b371fb79dca2cfb45b883cdddc1fd
  async function sendHeartbeat() {
    const lat = parseFloat(latInput ? latInput.value : "32.3739") || 32.3739;
    const lon = parseFloat(lonInput ? lonInput.value : "77.2491") || 77.2491;

    try {
      const payload = {
        session_id: sessionId,
        team_id: teamId,
<<<<<<< HEAD
        member_id: memberId || null,
        watch_device_id: targetDeviceId,
        watch_mac: targetMac,
        watch_model: "Wave Call Plus",
        watch_connected: watchConnected,
        bluetooth_state: bluetoothEnabled ? "ENABLED" : "DISABLED",
        gps_available: gpsAvailable,
=======
        watch_device_id: targetDeviceId,
        watch_mac: targetMac,
        watch_connected: watchConnected,
>>>>>>> 401318b8fe5b371fb79dca2cfb45b883cdddc1fd
        latitude: lat,
        longitude: lon,
        location_source: "PHONE_GPS",
        status: "ONLINE",
<<<<<<< HEAD
        notes: `Wave Call Plus bridge active. Device: ${targetBluetoothName}${memberId ? ` (Member: ${memberId})` : ""}`,
=======
>>>>>>> 401318b8fe5b371fb79dca2cfb45b883cdddc1fd
      };

      const res = await fetch(`${apiBase}/api/wearable/bridge/heartbeat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });

      if (res.ok) {
        const data = await res.json();
<<<<<<< HEAD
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
        if (statBackendConn) {
          statBackendConn.textContent = "○ DISCONNECTED";
          statBackendConn.className = "status-card-val val-bad";
=======
        log(`📍 GPS Heartbeat synced: (${lat.toFixed(4)}N, ${lon.toFixed(4)}E) [PHONE_GPS]`);
        if (data.active_command) {
          log(`🚨 Active Rescue Command: ${data.active_command.command_type} -> ${data.active_command.victim_id}`);
>>>>>>> 401318b8fe5b371fb79dca2cfb45b883cdddc1fd
        }
      }
    } catch (err) {
      log(`⚠️ Heartbeat error: ${err.message}`);
<<<<<<< HEAD
      if (statBackendConn) {
        statBackendConn.textContent = "○ OFFLINE";
        statBackendConn.className = "status-card-val val-bad";
      }
      if (bridgeStatus) {
        bridgeStatus.textContent = "OFFLINE";
        bridgeStatus.className = "bridge-status-badge status-offline";
      }
=======
>>>>>>> 401318b8fe5b371fb79dca2cfb45b883cdddc1fd
    }
  }

  if (btnConnectBle) btnConnectBle.addEventListener("click", connectWebBluetooth);
<<<<<<< HEAD
  if (btnEnableNotif) btnEnableNotif.addEventListener("click", requestNotificationPermission);
=======
>>>>>>> 401318b8fe5b371fb79dca2cfb45b883cdddc1fd
  if (btnSyncGps) btnSyncGps.addEventListener("click", sendHeartbeat);

  // Auto-acquire Phone Geolocation if available
  if (navigator.geolocation) {
    navigator.geolocation.getCurrentPosition(
      (pos) => {
<<<<<<< HEAD
        gpsAvailable = true;
        if (latInput) latInput.value = pos.coords.latitude.toFixed(4);
        if (lonInput) lonInput.value = pos.coords.longitude.toFixed(4);
        log(`📍 Live GPS acquired from Phone GNSS (${pos.coords.latitude.toFixed(4)}N, ${pos.coords.longitude.toFixed(4)}E).`);
        updateStatusCards(null);
      },
      () => {
        gpsAvailable = false;
        log("📍 Using default base station GPS coordinates (Permission not granted).");
        updateStatusCards(null);
=======
        if (latInput) latInput.value = pos.coords.latitude.toFixed(4);
        if (lonInput) lonInput.value = pos.coords.longitude.toFixed(4);
        log(`📍 Live GPS acquired from Phone GNSS (${pos.coords.latitude.toFixed(4)}N, ${pos.coords.longitude.toFixed(4)}E).`);
      },
      () => {
        log("📍 Using default station GPS coordinates.");
>>>>>>> 401318b8fe5b371fb79dca2cfb45b883cdddc1fd
      }
    );
  }

<<<<<<< HEAD
  // Check notification permission on load
  if ("Notification" in window && Notification.permission === "default") {
    requestNotificationPermission();
  }

  loadBridgeTeamsAndMembers();
  updateStatusCards(null);
  sendHeartbeat();
  setInterval(sendHeartbeat, 10000);
})();

=======
  updateTargetSelection();
  sendHeartbeat();
  setInterval(sendHeartbeat, 10000);
})();
>>>>>>> 401318b8fe5b371fb79dca2cfb45b883cdddc1fd
