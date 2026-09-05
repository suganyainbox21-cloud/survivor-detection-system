/**
 * notification.js
 * ----------------
 * Dedicated Frontend Controller for RidgeWatch Notification Center.
 * Handles live multi-channel monitoring: SMS, WhatsApp, and Watch Delivery.
 */

(function () {
  "use strict";

  const apiBase = (typeof RidgeWatchConfig !== "undefined" && RidgeWatchConfig.getApiBase)
    ? RidgeWatchConfig.getApiBase()
    : "http://127.0.0.1:8000";
  let notificationsList = [];
  let activeFilter = "all";
  let activeSearch = "";
  let pollInterval = null;

  // DOM Elements
  const el = {
    totalCount: document.getElementById("kpiTotalCount"),
    smsCount: document.getElementById("kpiSmsCount"),
    waCount: document.getElementById("kpiWhatsAppCount"),
    failedCount: document.getElementById("kpiFailedCount"),
    tableBody: document.getElementById("notifTableBody"),
    searchInput: document.getElementById("notifSearchInput"),
    refreshBtn: document.getElementById("notifRefreshBtn"),
    filterBtns: document.querySelectorAll(".notif-filter-btn"),
    drawerOverlay: document.getElementById("notifDrawerOverlay"),
    drawer: document.getElementById("notifDrawer"),
    drawerClose: document.getElementById("drawerCloseBtn"),
    // Drawer Fields
    dTitle: document.getElementById("drawerTitle"),
    dSub: document.getElementById("drawerSub"),
    dPriority: document.getElementById("drawerPriority"),
    dNotifId: document.getElementById("drawerNotifId"),
    dCommandId: document.getElementById("drawerCommandId"),
    dMissionId: document.getElementById("drawerMissionId"),
    dTimestamp: document.getElementById("drawerTimestamp"),
    dTeam: document.getElementById("drawerTeam"),
    dMember: document.getElementById("drawerMember"),
    dRecipient: document.getElementById("drawerRecipient"),
    dSurvivor: document.getElementById("drawerSurvivor"),
    dSps: document.getElementById("drawerSps"),
    dDistance: document.getElementById("drawerDistance"),
    dCoords: document.getElementById("drawerCoords"),
    dGmaps: document.getElementById("drawerGmapsLink"),
    dAction: document.getElementById("drawerAction"),
    dSmsBadge: document.getElementById("drawerSmsBadge"),
    dSmsSub: document.getElementById("drawerSmsSub"),
    dWaBadge: document.getElementById("drawerWaBadge"),
    dWaSub: document.getElementById("drawerWaSub"),
    dWatchBadge: document.getElementById("drawerWatchBadge"),
    dWatchSub: document.getElementById("drawerWatchSub"),
  };

  /**
   * Escape HTML to prevent XSS
   */
  function escapeHtml(str) {
    if (str == null) return "";
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }

  /**
   * Format ISO Timestamp
   */
  function formatTime(isoString) {
    if (!isoString) return "-";
    try {
      const d = new Date(isoString);
      if (isNaN(d.getTime())) return isoString;
      return d.toLocaleDateString(undefined, {
        month: "short",
        day: "2-digit",
        year: "numeric",
      }) + " " + d.toLocaleTimeString(undefined, {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hour12: false,
      });
    } catch (e) {
      return isoString;
    }
  }

  /**
   * Channel Status Badge Generator
   */
  function getChannelBadge(channel, status) {
    const s = (status || "QUEUED").toUpperCase();
    if (channel === "sms") {
      if (s === "SENT") return `<span class="badge-channel badge-sent">🟢 SENT</span>`;
      if (s === "FAILED") return `<span class="badge-channel badge-failed">🔴 FAILED</span>`;
      return `<span class="badge-channel badge-queued">🟡 QUEUED</span>`;
    }

    if (channel === "whatsapp") {
      if (s === "SENT") return `<span class="badge-channel badge-sent">🟢 SENT</span>`;
      if (s === "FAILED") return `<span class="badge-channel badge-failed">🔴 FAILED</span>`;
      if (s.includes("MOCK") || s.includes("NOT REAL")) return `<span class="badge-channel badge-mock">⚪ MOCK / NOT REAL</span>`;
      if (s.includes("CONFIG") || s.includes("ERROR")) return `<span class="badge-channel badge-config-error">⚠️ CONFIG ERROR</span>`;
      return `<span class="badge-channel badge-queued">🟡 QUEUED</span>`;
    }

    if (channel === "watch") {
      if (s === "DELIVERED" || s === "DELIVERED_TO_BRIDGE" || s === "ACCEPTED") {
        return `<span class="badge-channel badge-sent">🟢 ${escapeHtml(s)}</span>`;
      }
      if (s === "WATCH_DISCONNECTED" || s === "FAILED") {
        return `<span class="badge-channel badge-failed">🔴 ${escapeHtml(s)}</span>`;
      }
      return `<span class="badge-channel badge-queued">🟡 ${escapeHtml(s)}</span>`;
    }

    return `<span class="badge-channel badge-mock">${escapeHtml(status)}</span>`;
  }

  /**
   * Priority Badge Generator
   */
  function getPriorityBadge(priority) {
    const p = (priority || "HIGH").toUpperCase();
    let cls = "priority-high";
    if (p === "CRITICAL") cls = "priority-critical";
    else if (p === "MEDIUM") cls = "priority-medium";
    else if (p === "LOW") cls = "priority-low";
    return `<span class="badge-priority ${cls}">${escapeHtml(p)}</span>`;
  }

  /**
   * Fetch Notifications from Backend
   */
  async function fetchNotifications() {
    try {
      const res = await fetch(`${apiBase}/notifications?limit=100`);
      if (!res.ok) {
        // Fallback endpoint check
        const fallbackRes = await fetch(`${apiBase}/api/notifications?limit=100`);
        if (!fallbackRes.ok) throw new Error("Failed to load notifications");
        const data = await fallbackRes.json();
        notificationsList = data.notifications || [];
      } else {
        const data = await res.json();
        notificationsList = data.notifications || [];
      }
      updateKpis();
      renderTable();
    } catch (err) {
      console.warn("Notifications fetch error:", err);
    }
  }

  /**
   * Update KPI Cards
   */
  function updateKpis() {
    const total = notificationsList.length;
    let smsSent = 0;
    let waSent = 0;
    let failedCount = 0;

    notificationsList.forEach((n) => {
      const sms = (n.sms_status || "").toUpperCase();
      const wa = (n.whatsapp_status || "").toUpperCase();

      if (sms === "SENT") smsSent++;
      if (wa === "SENT") waSent++;
      if (sms === "FAILED" || wa === "FAILED" || wa.includes("ERROR")) failedCount++;
    });

    if (el.totalCount) el.totalCount.textContent = total;
    if (el.smsCount) el.smsCount.textContent = smsSent;
    if (el.waCount) el.waCount.textContent = waSent;
    if (el.failedCount) el.failedCount.textContent = failedCount;
  }

  /**
   * Filter & Search Notifications
   */
  function getFilteredNotifications() {
    return notificationsList.filter((n) => {
      // Filter tab
      if (activeFilter === "sms_sent" && (n.sms_status || "").toUpperCase() !== "SENT") return false;
      if (activeFilter === "wa_sent" && (n.whatsapp_status || "").toUpperCase() !== "SENT") return false;
      if (activeFilter === "mock" && !(n.whatsapp_status || "").toUpperCase().includes("MOCK")) return false;
      if (activeFilter === "failed") {
        const smsF = (n.sms_status || "").toUpperCase() === "FAILED";
        const waF = (n.whatsapp_status || "").toUpperCase().includes("FAIL") || (n.whatsapp_status || "").toUpperCase().includes("ERROR");
        if (!smsF && !waF) return false;
      }

      // Search term
      if (activeSearch) {
        const q = activeSearch.toLowerCase();
        const cmdId = (n.rescue_command_id || n.alert_id || "").toLowerCase();
        const mem = (n.member_id || "").toLowerCase();
        const phone = (n.phone_number_masked || n.phone_number || "").toLowerCase();
        const vic = (n.victim_id || "").toLowerCase();
        const pri = (n.priority || "").toLowerCase();
        return cmdId.includes(q) || mem.includes(q) || phone.includes(q) || vic.includes(q) || pri.includes(q);
      }

      return true;
    });
  }

  /**
   * Render History Table
   */
  function renderTable() {
    if (!el.tableBody) return;
    const items = getFilteredNotifications();

    if (items.length === 0) {
      el.tableBody.innerHTML = `
        <tr>
          <td colspan="10" style="text-align:center; padding: 36px; color: var(--ink-faint);">
            No rescue command notifications found.
          </td>
        </tr>
      `;
      return;
    }

    el.tableBody.innerHTML = items.map((n) => {
      const cmdId = n.rescue_command_id || (n.alert_id ? n.alert_id.replace("ALT-", "") : "RC-GEN");
      const maskedPhone = n.phone_number_masked || (n.phone_number ? n.phone_number.slice(0, 5) + "****" + n.phone_number.slice(-2) : "+91 93638****03");
      const memberDisp = n.member_id === "ALPHA-M001" ? "Alpha Member 1" : (n.member_id || "Rescuer");

      return `
        <tr data-notif-id="${escapeHtml(n.id || n.alert_id)}">
          <td style="font-family: var(--font-mono); font-size: 0.75rem; white-space: nowrap;">
            ${escapeHtml(formatTime(n.timestamp))}
          </td>
          <td style="font-family: var(--font-mono); font-weight: 700; color: var(--accent-ice);">
            ${escapeHtml(cmdId)}
          </td>
          <td style="font-weight: 600;">
            ${escapeHtml(memberDisp)}
          </td>
          <td>
            <span class="phone-masked">${escapeHtml(maskedPhone)}</span>
          </td>
          <td style="font-weight: 600;">
            ${escapeHtml(n.victim_id || "Survivor")}
          </td>
          <td>
            ${getPriorityBadge(n.priority)}
          </td>
          <td>
            ${getChannelBadge("sms", n.sms_status)}
          </td>
          <td>
            ${getChannelBadge("whatsapp", n.whatsapp_status)}
          </td>
          <td>
            ${getChannelBadge("watch", n.watch_delivery_status)}
          </td>
          <td style="text-align: right;">
            <button type="button" class="btn btn-secondary btn-small notif-view-btn" data-notif-id="${escapeHtml(n.id || n.alert_id)}" style="padding: 3px 8px; font-size: 0.72rem;">
              Details ➔
            </button>
          </td>
        </tr>
      `;
    }).join("");

    // Attach row click events
    el.tableBody.querySelectorAll("tr").forEach((row) => {
      row.addEventListener("click", () => {
        const id = row.getAttribute("data-notif-id");
        if (id) openDetailDrawer(id);
      });
    });
  }

  /**
   * Open Detail Drawer
   */
  function openDetailDrawer(notifId) {
    const item = notificationsList.find((n) => (n.id === notifId || n.alert_id === notifId));
    if (!item) return;

    const cmdId = item.rescue_command_id || (item.alert_id ? item.alert_id.replace("ALT-", "") : "RC-GEN");
    const maskedPhone = item.phone_number_masked || "+91 93638****03";
    const memberDisp = item.member_id === "ALPHA-M001" ? "Alpha Member 1" : (item.member_id || "Alpha Team Member");
    const lat = item.latitude || 34.22564;
    const lon = item.longitude || 77.56142;

    if (el.dTitle) el.dTitle.textContent = `Notification · ${cmdId}`;
    if (el.dSub) el.dSub.textContent = `Mission Multi-Channel Dispatch · Dispatched ${formatTime(item.timestamp)}`;
    if (el.dPriority) {
      el.dPriority.textContent = (item.priority || "HIGH").toUpperCase();
      el.dPriority.className = `badge-priority priority-${(item.priority || "high").toLowerCase()}`;
    }
    if (el.dNotifId) el.dNotifId.textContent = item.id || `NOTIF-${cmdId}`;
    if (el.dCommandId) el.dCommandId.textContent = cmdId;
    if (el.dMissionId) el.dMissionId.textContent = item.mission_id || `MSN-${cmdId}`;
    if (el.dTimestamp) el.dTimestamp.textContent = formatTime(item.timestamp);
    if (el.dTeam) el.dTeam.textContent = item.team_id || "ALPHA";
    if (el.dMember) el.dMember.textContent = `${memberDisp} (${item.member_id || "ALPHA-M001"})`;
    if (el.dRecipient) el.dRecipient.textContent = maskedPhone;
    if (el.dSurvivor) el.dSurvivor.textContent = item.victim_id || "Survivor";
    if (el.dSps) el.dSps.textContent = `${item.sps || 88.5}%`;
    if (el.dDistance) el.dDistance.textContent = item.distance_label || `${item.distance_m || 62} m`;
    if (el.dCoords) el.dCoords.textContent = `${Number(lat).toFixed(5)}, ${Number(lon).toFixed(5)}`;
    if (el.dGmaps) el.dGmaps.href = `https://www.google.com/maps?q=${lat},${lon}`;
    if (el.dAction) el.dAction.textContent = item.required_action || item.message || `Proceed to rescue ${item.victim_id}`;

    // Channel details
    if (el.dSmsBadge) el.dSmsBadge.outerHTML = getChannelBadge("sms", item.sms_status);
    el.dSmsBadge = document.getElementById("drawerSmsBadge");
    if (el.dSmsSub) {
      const smsStatus = (item.sms_status || "").toUpperCase();
      const prov = (item.sms_provider || "").toUpperCase();
      if (item.sms_error) {
        el.dSmsSub.textContent = `Error: ${item.sms_error}`;
      } else if (smsStatus === "SENT") {
        if (prov === "SMSGATE") {
          el.dSmsSub.textContent = "SMSGate Android gateway delivered";
        } else if (prov === "EXOTEL") {
          el.dSmsSub.textContent = "Exotel gateway delivered";
        } else if (prov === "TWILIO") {
          el.dSmsSub.textContent = "Twilio gateway delivered";
        } else {
          el.dSmsSub.textContent = "SMS dispatched successfully";
        }
      } else if (smsStatus === "FAILED") {
        el.dSmsSub.textContent = "SMS delivery failed";
      } else if (smsStatus === "QUEUED") {
        el.dSmsSub.textContent = "SMS queued for delivery";
      } else {
        el.dSmsSub.textContent = "Emergency Carrier SMS Alert";
      }
    }

    if (el.dWaBadge) el.dWaBadge.outerHTML = getChannelBadge("whatsapp", item.whatsapp_status);
    el.dWaBadge = document.getElementById("drawerWaBadge");
    if (el.dWaSub) {
      const waStatus = (item.whatsapp_status || "").toUpperCase();
      if (waStatus.includes("MOCK")) {
        el.dWaSub.textContent = "Provider = MOCK. Real WhatsApp API is not active.";
      } else if (waStatus.includes("ERROR")) {
        el.dWaSub.textContent = item.whatsapp_error || "Configuration error on provider credentials.";
      } else if (waStatus === "SENT") {
        el.dWaSub.textContent = `Provider Message ID: ${item.whatsapp_message_id || "WA-ACCEPTED"}`;
      } else {
        el.dWaSub.textContent = item.whatsapp_error || "Independent channel status.";
      }
    }

    if (el.dWatchBadge) el.dWatchBadge.outerHTML = getChannelBadge("watch", item.watch_delivery_status);
    el.dWatchBadge = document.getElementById("drawerWatchBadge");
    if (el.dWatchSub) el.dWatchSub.textContent = `Wave Call Plus (CALLPLUS_7F1B) · State: ${item.watch_delivery_status || "PENDING"}`;

    if (el.drawerOverlay) el.drawerOverlay.classList.add("is-open");
    if (el.drawer) el.drawer.classList.add("is-open");
  }

  /**
   * Close Detail Drawer
   */
  function closeDetailDrawer() {
    if (el.drawerOverlay) el.drawerOverlay.classList.remove("is-open");
    if (el.drawer) el.drawer.classList.remove("is-open");
  }

  /**
   * Setup Event Listeners
   */
  function setupListeners() {
    if (el.refreshBtn) {
      el.refreshBtn.addEventListener("click", () => {
        fetchNotifications();
      });
    }

    if (el.searchInput) {
      el.searchInput.addEventListener("input", (e) => {
        activeSearch = e.target.value.trim();
        renderTable();
      });
    }

    el.filterBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        el.filterBtns.forEach((b) => b.classList.remove("is-active"));
        btn.classList.add("is-active");
        activeFilter = btn.getAttribute("data-filter") || "all";
        renderTable();
      });
    });

    document.querySelectorAll(".notif-kpi-card").forEach((card) => {
      card.addEventListener("click", () => {
        const filter = card.getAttribute("data-filter");
        el.filterBtns.forEach((b) => {
          if (b.getAttribute("data-filter") === filter || (filter === "all" && b.getAttribute("data-filter") === "all")) {
            b.click();
          }
        });
      });
    });

    if (el.drawerClose) el.drawerClose.addEventListener("click", closeDetailDrawer);
    if (el.drawerOverlay) el.drawerOverlay.addEventListener("click", closeDetailDrawer);
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeDetailDrawer();
    });
  }

  // Initialize
  setupListeners();
  fetchNotifications();

  // Real-time live polling every 4 seconds
  pollInterval = setInterval(fetchNotifications, 4000);
})();
