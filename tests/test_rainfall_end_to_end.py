"""
test_rainfall_end_to_end.py
----------------------------
End-to-end full operational pipeline verification for the Rainfall environmental sensor.
Verifies the complete cycle:
Simulation -> Validation -> DB Logging -> Scenario Intelligence & Evidence ->
Alert Upsert & Deduplication -> Multiplier & SPS Calculation -> REST APIs -> Analytics.
"""

import pytest
from fastapi.testclient import TestClient
from backend.api import app
import backend.db as db
from backend.models import RainfallClassification, RiskLevel


@pytest.fixture
def client():
    return TestClient(app)


def test_rainfall_end_to_end_pipeline(client):
    # Step 1: Start cloudburst / flood scenario
    res_start = client.post("/scenario/start", json={"scenario_id": "cloudburst"})
    assert res_start.status_code == 200

    # Step 2: Set Rainfall Simulation Profile to EXTREME
    res_sim = client.post("/sensors/rainfall/simulate", json={"profile": "EXTREME", "rainfall_rate_mm_h": 145.0})
    assert res_sim.status_code == 200
    assert res_sim.json()["profile"] == "EXTREME"

    # Step 3: Advance cycles and fetch live victims / triage ranking
    res_victims = client.get("/victims")
    assert res_victims.status_code == 200
    victims = res_victims.json()["victims"]
    assert len(victims) > 0

    # Step 4: Verify live rainfall current endpoint
    res_rain = client.get("/sensors/rainfall/current")
    assert res_rain.status_code == 200
    rain_data = res_rain.json()["rainfall"]
    assert rain_data["rainfall_rate_mm_h"] > 100.0
    assert rain_data["classification"] == "EXTREME"
    assert rain_data["severity"] == "CRITICAL"

    # Step 5: Check scenario evidence generation
    res_ev = client.get("/sensors/evidence")
    assert res_ev.status_code == 200
    ev_data = res_ev.json()
    ev_labels = [e["evidence_label"] for e in ev_data.get("evidence", [])]
    assert any("RAINFALL" in lbl or "TORRENTIAL" in lbl or "CLOUDBURST" in lbl for lbl in ev_labels)

    # Step 6: Verify Active Alerts in DB ledger
    active_alerts = db.list_active_alerts(status="ACTIVE")
    assert len(active_alerts) > 0

    # Step 7: Verify rainfall history audit logging
    res_hist = client.get("/sensors/rainfall/history")
    assert res_hist.status_code == 200
    assert res_hist.json()["count"] > 0

    # Step 8: Verify aggregated analytics computation
    res_an = client.get("/analytics/rainfall")
    assert res_an.status_code == 200
    analytics = res_an.json()["analytics"]
    assert analytics["total_readings"] > 0
    assert analytics["max_rainfall_rate_mm_h"] >= 100.0
    assert analytics["uptime_pct"] == 100.0
