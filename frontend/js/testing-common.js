/* ==========================================================================
   RIDGEWATCH Testing Module — Shared Utilities & Client
   Direct, unauthenticated testing client for simulation & control operations.
   ========================================================================== */

(() => {
  "use strict";

  function apiBase() {
    return RidgeWatchConfig.getApiBase();
  }

  // ------------------------------------------------------------------ //
  // Direct fetch helper for testing controls (no authentication)
  // ------------------------------------------------------------------ //

  async function testingFetch(path, options = {}) {
    const headers = Object.assign(
      { "Content-Type": "application/json" },
      options.headers || {}
    );

    const res = await fetch(`${apiBase()}${path}`, {
      ...options,
      headers,
    });

    if (!res.ok) {
      let detail = `Request failed with status ${res.status}`;
      try {
        const err = await res.json();
        if (err && err.detail) detail = err.detail;
      } catch (_) {}
      throw new Error(detail);
    }

    return res.json();
  }

  // ------------------------------------------------------------------ //
  // Date & Time formatting helpers
  // ------------------------------------------------------------------ //

  const MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  function parseDateObj(isoStr) {
    if (!isoStr) return null;
    const d = new Date(isoStr);
    return isNaN(d.getTime()) ? null : d;
  }

  function formatDate(isoStr) {
    const d = parseDateObj(isoStr);
    if (!d) return isoStr || "—";
    const day = String(d.getDate()).padStart(2, "0");
    const month = MONTH_NAMES[d.getMonth()];
    const year = d.getFullYear();
    return `${day} ${month} ${year}`;
  }

  function formatTime(isoStr) {
    const d = parseDateObj(isoStr);
    if (!d) return "—";
    let hours = d.getHours();
    const minutes = String(d.getMinutes()).padStart(2, "0");
    const ampm = hours >= 12 ? "PM" : "AM";
    hours = hours % 12;
    hours = hours ? hours : 12;
    const strHours = String(hours).padStart(2, "0");
    return `${strHours}:${minutes} ${ampm}`;
  }

  function formatDateTime(isoStr) {
    if (!isoStr) return "—";
    const d = parseDateObj(isoStr);
    if (!d) return isoStr;
    return `${formatDate(isoStr)}, ${formatTime(isoStr)}`;
  }

  // ------------------------------------------------------------------ //
  // Shared testing utilities object
  // ------------------------------------------------------------------ //

  const TestingCommon = {
    apiBase,
    testingFetch,
    adminFetch: testingFetch,
    formatDate,
    formatTime,
    formatDateTime,
    requireAdminOrRedirect: () => "testing-active",
    wireHeaderAuthToggle: () => {},
    logoutAdmin: () => {},
  };

  window.TestingCommon = TestingCommon;
  window.AdminCommon = TestingCommon; // legacy compatibility alias
})();
