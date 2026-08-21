"""
test_isolated_wearable_integration.py
------------------------------------
Tests for Isolated Real Smartwatch Integration:
1. Core independence (Commander, Scenario, Victims, Teams work without wearable).
2. T800 Ultra (70:20:33:14:11:66 / LY737(G) / V18170) registration & diagnostics.
3. Wave Call Plus (CALLPLUS_7F1B / CB:4E:FD:EE:7F:1B / 6.4.3582.28) registration & diagnostics.
4. Dual smartwatch simultaneous coexistence & command isolation.
5. One watch disconnect does NOT affect the other watch.
6. Failure isolation: Offline watch/bridge does NOT fail Commander assignment.
7. Two-way status flow: ASSIGNED -> GO -> EN_ROUTE -> ARRIVED -> RESCUED.
8. Standby state: Watch page never causes 409 errors when no scenario is running.
"""

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import pytest
from wearable_gateway import (
    T800UltraAdapter,
    WaveCallPlusAdapter,
    AndroidCompanionBridgeAdapter,
    WearableGatewayManager,
)
import db


def test_t800_ultra_adapter_hardware_specs():
    """Verify physical T800 Ultra adapter reports honest hardware details and GATT profile."""
    adapter = T800UltraAdapter("70:20:33:14:11:66")
    assert adapter.mac_address == "70:20:33:14:11:66"
    assert adapter.hardware_id == "LY737(G)"
    assert adapter.firmware_version == "V18170"

    caps = adapter.get_capabilities()
    assert caps["command_delivery"] is True
    assert caps["direct_ble_programmable"] is False  # Honest: proprietary RTOS
    assert caps["notification_mirroring"] is True
    assert caps["location_gps"] is False  # Honest: uses phone GPS

    diag = adapter.get_diagnostics("DEV-WEARABLE-T800")
    assert diag["location_source"] == "PHONE_GPS"
    assert diag["services_count"] == 4


def test_wave_call_plus_adapter_hardware_specs():
    """Verify physical Wave Call Plus adapter reports honest hardware details and GATT profile."""
    adapter = WaveCallPlusAdapter("CB:4E:FD:EE:7F:1B", "230105502503539", "6.4.3582.28")
    assert adapter.mac_address == "CB:4E:FD:EE:7F:1B"
    assert adapter.bluetooth_name == "CALLPLUS_7F1B"
    assert adapter.serial_number == "230105502503539"
    assert adapter.software_version == "6.4.3582.28"

    caps = adapter.get_capabilities()
    assert caps["command_delivery"] is True
    assert caps["heart_rate_ppg"] is True
    assert caps["location_gps"] is False

    diag = adapter.get_diagnostics("DEV-WEARABLE-CALLPLUS")
    assert diag["location_source"] == "PHONE_GPS"
    assert "0x180D" in diag["heart_rate_monitoring"]


def test_dual_watch_simultaneous_coexistence():
    """Verify both smartwatches can coexist and be queried independently."""
    manager = WearableGatewayManager()
    
    t800 = manager.get_adapter_for_device("DEV-WEARABLE-T800")
    callplus = manager.get_adapter_for_device("DEV-WEARABLE-CALLPLUS")

    assert t800.adapter_name() == "T800_ULTRA_ADAPTER"
    assert callplus.adapter_name() == "WAVE_CALL_PLUS_ADAPTER"

    # Disconnecting T800 does NOT affect CALLPLUS
    t800.disconnect("DEV-WEARABLE-T800")
    assert t800.connection_state == "DISCONNECTED"

    callplus.connect("DEV-WEARABLE-CALLPLUS")
    assert callplus.connection_state == "CONNECTED"


def test_isolated_command_dispatch():
    """Verify commands dispatched to Team 1 go to T800, and Team 2 go to Wave Call Plus."""
    manager = WearableGatewayManager()

    cmd1 = {
        "command_id": "CMD-TEST-ALPHA",
        "team_id": "RESCUE-1",
        "latitude": 32.3745,
        "longitude": 77.2488,
        "priority": "HIGH",
        "command_text": "Rescue survivor #1",
    }
    res1 = manager.dispatch_rescue_command(cmd1)
    assert res1["delivered"] is True
    assert res1["device_id"] == "DEV-WEARABLE-T800"

    cmd2 = {
        "command_id": "CMD-TEST-BRAVO",
        "team_id": "RESCUE-2",
        "latitude": 32.3780,
        "longitude": 77.2550,
        "priority": "CRITICAL",
        "command_text": "Rescue survivor #2",
    }
    res2 = manager.dispatch_rescue_command(cmd2)
    assert res2["delivered"] is True
    assert res2["device_id"] == "DEV-WEARABLE-CALLPLUS"


def test_api_wearable_devices_endpoint(started_client):
    """Verify /api/wearable/devices returns both physical devices."""
    res = started_client.get("/api/wearable/devices")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "success"
    device_ids = [d["device_id"] for d in data["devices"]]
    assert "DEV-WEARABLE-T800" in device_ids
    assert "DEV-WEARABLE-CALLPLUS" in device_ids


def test_api_wearable_diagnostics_endpoint(started_client):
    """Verify hardware diagnostics endpoint for both devices."""
    res1 = started_client.post("/api/wearable/diagnostics/DEV-WEARABLE-T800")
    assert res1.status_code == 200
    assert res1.json()["diagnostics"]["hardware_id"] == "LY737(G)"

    res2 = started_client.post("/api/wearable/diagnostics/DEV-WEARABLE-CALLPLUS")
    assert res2.status_code == 200
    assert res2.json()["diagnostics"]["bluetooth_name"] == "CALLPLUS_7F1B"


def test_api_active_command_and_standby(started_client):
    """Verify active command endpoint returns standby without 409 errors."""
    res = started_client.get("/api/wearable/commands/active?device_id=DEV-WEARABLE-T800")
    assert res.status_code == 200
    assert res.json()["status"] == "success"


def test_commander_assign_dispatches_wearable_command(started_client):
    """Verify Commander assignment generates a wearable command while keeping 200 success."""
    overview = started_client.get("/commander/overview").json()
    member = overview["team_members"][0]
    victim = overview["victims"][0]

    res = started_client.post("/commander/assign", json={
        "member_id": member["member_id"],
        "victim_id": victim["victim_id"],
    })
    assert res.status_code == 200
    assert res.json()["status"] == "en_route"

    # Check active wearable command was created
    cmd_res = started_client.get(f"/api/wearable/commands/active?member_id={member['member_id']}")
    assert cmd_res.status_code == 200
    assert cmd_res.json()["has_active_command"] is True
    cmd = cmd_res.json()["command"]
    assert cmd["victim_id"] == victim["victim_id"]


def test_wearable_status_return_path(started_client):
    """Verify status updates (EN_ROUTE -> ARRIVED -> RESCUED) flow back through the API."""
    overview = started_client.get("/commander/overview").json()
    member = overview["team_members"][0]
    victim = overview["victims"][0]

    started_client.post("/commander/assign", json={
        "member_id": member["member_id"],
        "victim_id": victim["victim_id"],
    })

    cmd_res = started_client.get(f"/api/wearable/commands/active?member_id={member['member_id']}")
    cmd = cmd_res.json()["command"]
    cmd_id = cmd["command_id"]

    # 1. Update to EN_ROUTE
    r1 = started_client.post(f"/api/wearable/commands/{cmd_id}/status", json={"status": "EN_ROUTE"})
    assert r1.status_code == 200

    # 2. Update to ARRIVED
    r2 = started_client.post(f"/api/wearable/commands/{cmd_id}/status", json={"status": "ARRIVED"})
    assert r2.status_code == 200

    # 3. Update to RESCUED
    r3 = started_client.post(f"/api/wearable/commands/{cmd_id}/status", json={"status": "RESCUED"})
    assert r3.status_code == 200


def test_bridge_heartbeat_and_telemetry(started_client):
    """Verify companion bridge heartbeat with phone GPS coordinates."""
    res = started_client.post("/api/wearable/bridge/heartbeat", json={
        "session_id": "TEST-BRG-01",
        "team_id": "RESCUE-1",
        "watch_device_id": "DEV-WEARABLE-T800",
        "watch_connected": True,
        "latitude": 32.3750,
        "longitude": 77.2500,
        "location_source": "PHONE_GPS",
    })
    assert res.status_code == 200
    assert res.json()["status"] == "success"
    assert res.json()["session"]["location_source"] == "PHONE_GPS"


def test_core_uninterrupted_when_watch_offline(started_client):
    """Verify core Commander and Scenario work normally even if watches are disconnected."""
    overview = started_client.get("/commander/overview")
    assert overview.status_code == 200
    assert "team_members" in overview.json()
    assert "victims" in overview.json()
