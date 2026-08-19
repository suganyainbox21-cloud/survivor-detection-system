"""
test_landslide_end_to_end_operations.py
---------------------------------------
End-to-end integration and operations tests for Landslide Hazard Detection,
Simulation Advancement, Active Alert Generation, Resolution, and DB Logging.
"""

import pytest
from fastapi.testclient import TestClient
from backend.api import app
import backend.db as db


@pytest.fixture
def client():
    return TestClient(app)


def test_landslide_end_to_end_simulation_lifecycle(client):
    """Full lifecycle: start scenario, tick cycles, verify DB logging, trigger hazard, verify alerts."""
    # 1. Start Wayanad Landslide scenario
    start_res = client.post("/scenario/start", json={"scenario_id": "wayanad_landslide"})
    assert start_res.status_code == 200

    # 2. Advance 3 cycles
    for _ in range(3):
        tick_res = client.post("/scenario/tick")
        assert tick_res.status_code == 200

    # 3. Verify history has records
    hist_res = client.get("/hazards/landslide/history?limit=10")
    assert hist_res.status_code == 200
    assert len(hist_res.json()["history"]) >= 3

    # 4. Trigger Critical Landslide Profile
    prof_res = client.post("/hazards/landslide/profile", json={"profile": "CRITICAL_LANDSLIDE"})
    assert prof_res.status_code == 200

    # 5. Advance 3 more cycles to allow persistence filter to confirm critical condition
    for _ in range(3):
        client.post("/scenario/tick")

    # 6. Check scenario assessment contains Landslide hazard evidence and alerts
    assess_res = client.get("/scenario/assessment")
    assert assess_res.status_code == 200
    assess_data = assess_res.json()
    assert "assessment" in assess_data
    assess = assess_data["assessment"]
    assert assess["primary_scenario"]["scenario_id"] == "landslide"
    assert assess["overall_risk"] == "CRITICAL"

    # 7. Check active alerts in database
    alerts = db.list_active_alerts(status="ACTIVE")
    landslide_alerts = [a for a in alerts if "landslide" in a.get("hazard_type", "").lower() or "landslide" in a.get("alert_title", "").lower()]
    assert len(landslide_alerts) > 0, f"Expected active landslide alert in DB, got: {alerts}"

    # 8. Resolve the alert in DB
    alert_key = landslide_alerts[0]["alert_key"]
    res_resolve = db.resolve_active_alert(alert_key)
    assert res_resolve is True

    # 9. Verify resolved in DB
    active_now = db.list_active_alerts(status="ACTIVE")
    assert alert_key not in [a["alert_key"] for a in active_now]
    resolved_alerts = db.list_active_alerts(status="RESOLVED")
    assert alert_key in [a["alert_key"] for a in resolved_alerts]


def test_landslide_multi_operations_isolation(client):
    """Verify independent operations maintain isolated landslide simulation states."""
    # Start Operation 1
    op1_res = client.post("/scenario/start", json={
        "scenario_id": "wayanad_landslide",
    })
    assert op1_res.status_code == 200
    op1_id = op1_res.json()["operation_id"]

    # Start Operation 2
    op2_res = client.post("/scenario/start", json={
        "scenario_id": "himalaya_avalanche",
    })
    assert op2_res.status_code == 200
    op2_id = op2_res.json()["operation_id"]

    # Set different profiles
    client.post(f"/operations/{op1_id}/hazards/landslide/profile", json={"profile": "CRITICAL_LANDSLIDE"})
    client.post(f"/operations/{op2_id}/hazards/landslide/profile", json={"profile": "NORMAL"})

    # Tick both operations
    client.post(f"/operations/{op1_id}/scenario/tick")
    client.post(f"/operations/{op1_id}/scenario/tick")
    client.post(f"/operations/{op2_id}/scenario/tick")

    # Op 1 should have elevated/critical score, Op 2 should have nominal score
    op1_risk = client.get(f"/operations/{op1_id}/hazards/landslide/current").json()["assessment"]
    op2_risk = client.get(f"/operations/{op2_id}/hazards/landslide/current").json()["assessment"]

    assert op1_risk["soil_moisture_pct"] > op2_risk["soil_moisture_pct"]
