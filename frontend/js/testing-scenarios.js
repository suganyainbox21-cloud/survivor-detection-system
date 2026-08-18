/* ==========================================================================
   RIDGEWATCH Testing Module — Scenarios Ledger Controller (View-Only)
   ========================================================================== */

(() => {
  "use strict";

  const scenariosTableBody = document.getElementById("scenariosTableBody");
  const scenariosTotalCount = document.getElementById("scenariosTotalCount");
  const scenariosSearchInput = document.getElementById("scenariosSearchInput");

  let allScenarios = [];

  async function loadScenariosLedger() {
    try {
      const data = await TestingCommon.testingFetch("/admin/scenarios");
      allScenarios = data.scenarios || [];
      renderTable();
    } catch (err) {
      if (scenariosTableBody) {
        scenariosTableBody.innerHTML = `
          <tr>
            <td colspan="8" style="text-align: center; color: var(--tri-high); padding: 32px;">
              ⚠️ Failed to load scenarios ledger: ${escapeHtml(err.message)}
            </td>
          </tr>
        `;
      }
    }
  }

  function renderTable() {
    if (!scenariosTableBody) return;
    const query = (scenariosSearchInput ? scenariosSearchInput.value : "").toLowerCase().trim();

    const filtered = allScenarios.filter(s => {
      const nameMatch = (s.scenario_name || "").toLowerCase().includes(query);
      const hazardMatch = (s.hazard_type || "").toLowerCase().includes(query);
      const idMatch = (s.scenario_ref_id || "").toLowerCase().includes(query);
      return nameMatch || hazardMatch || idMatch;
    });

    if (scenariosTotalCount) {
      scenariosTotalCount.textContent = allScenarios.length;
    }

    if (filtered.length === 0) {
      scenariosTableBody.innerHTML = `
        <tr>
          <td colspan="8" style="text-align: center; color: var(--ink-faint); padding: 32px;">
            ${allScenarios.length === 0 ? "No disaster scenarios created yet." : "No matching scenarios found."}
          </td>
        </tr>
      `;
      return;
    }

    // Records are sorted newest first by SQLite created_at DESC
    const rows = filtered.map(s => {
      const hazardClass = (s.hazard_type || "").toLowerCase().replace(/\s+/g, "");
      const createdDate = TestingCommon.formatDate(s.created_at);
      const createdTime = TestingCommon.formatTime(s.created_at);
      
      const lat = s.latitude != null ? Number(s.latitude).toFixed(4) : "—";
      const lng = s.longitude != null ? Number(s.longitude).toFixed(4) : "—";
      const locStr = lat !== "—" && lng !== "—" ? `${lat}, ${lng}` : "—";

      return `
        <tr>
          <td><span class="id-badge">${escapeHtml(s.scenario_ref_id)}</span></td>
          <td><strong>${escapeHtml(s.scenario_name || 'Custom Scenario')}</strong></td>
          <td>
            <span class="hazard-badge hazard-${hazardClass}">
              ${hazardIcon(hazardClass)} ${escapeHtml(s.hazard_type || 'Unknown')}
            </span>
          </td>
          <td><span style="font-weight: 600;">${s.victim_count || 0}</span> <span style="color: var(--ink-dim); font-size: 11px;">victims</span></td>
          <td class="coord-cell">${escapeHtml(locStr)}</td>
          <td>
            <span class="status-pill status-pill-active">
              ${escapeHtml(s.status || 'Active')}
            </span>
          </td>
          <td class="datetime-cell"><span class="datetime-date">${escapeHtml(createdDate)}</span></td>
          <td class="datetime-cell"><span class="datetime-time">${escapeHtml(createdTime)}</span></td>
        </tr>
      `;
    }).join("");

    scenariosTableBody.innerHTML = rows;
  }

  function hazardIcon(type) {
    if (type.includes("earthquake")) return "🌋";
    if (type.includes("flood")) return "🌊";
    if (type.includes("avalanche")) return "❄️";
    return "⚠️";
  }

  if (scenariosSearchInput) {
    scenariosSearchInput.addEventListener("input", renderTable);
  }

  function escapeHtml(str) {
    if (!str) return "";
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }

  // Initialize
  loadScenariosLedger();
})();
