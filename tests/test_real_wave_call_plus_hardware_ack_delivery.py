"""
Tests for Real Wave Call Plus Delivery + Hardware Acknowledgement Layer.
Validates the complete hardware delivery lifecycle, state machine, ACK correlation,
timeout handling, live state API, and truthful status matrix without faking hardware success.
"""

import pytest
from fastapi.testclient import TestClient
from datetime import datetime, timezone
import uuid

from backend.api import app, global_wearable_gateway
from backend import db


@pytest.fixture
def client():
    return TestClient(app)


def test_command_live_state_endpoint_standby(client):
    """Verify live state returns graceful standby data when no command is active."""
    res = client.get("/api/wearable/commands/current_state?team_id=ALPHA&member_id=ALPHA-M001")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "success"
    assert "watch_connected" in data
    assert "gatt_ready" in data
    assert "command_sent" in data
    assert "watch_acknowledged" in data
    assert "command_status" in data
    assert data["watch_device_id"] == "DEV-WEARABLE-CALLPLUS"
    assert data["device_name"] == "CALLPLUS_7F1B"


def test_commander_go_creation_and_live_state(client):
    """Verify Commander assigning ALPHA-M001 generates a GO command and exposes live state."""
    # Ensure staff & team exist
    client.post("/api/wearable/bridge/heartbeat", json={
        "session_id": "BRG-TEST-ACK-01",
        "team_id": "ALPHA",
        "member_id": "ALPHA-M001",
        "watch_device_id": "DEV-WEARABLE-CALLPLUS",
        "watch_mac": "CB:4E:FD:EE:7F:1B",
        "watch_model": "Wave Call Plus",
        "watch_connected": True,
        "bluetooth_state": "ENABLED",
        "gps_available": True,
        "latitude": 32.3739,
        "longitude": 77.2491,
        "location_source": "PHONE_GPS",
        "status": "ONLINE"
    })

    cmd_id = f"CMD-ACK-{uuid.uuid4().hex[:6].upper()}"
    db.create_rescue_command(
        command_id=cmd_id,
        team_id="ALPHA",
        member_id="ALPHA-M001",
        victim_id="V-ACK-01",
        priority="HIGH",
        command_type="GO",
        command_text="Proceed to rescue Survivor V-ACK-01",
        target_device_id="DEV-WEARABLE-CALLPLUS",
        location_source="PHONE_GPS"
    )
    global_wearable_gateway.dispatch_rescue_command({
        "command_id": cmd_id,
        "team_id": "ALPHA",
        "member_id": "ALPHA-M001",
        "victim_id": "V-ACK-01",
        "target_id": "V-ACK-01",
        "priority": "HIGH",
        "command_type": "GO",
        "watch_device_id": "DEV-WEARABLE-CALLPLUS",
        "watch_mac": "CB:4E:FD:EE:7F:1B",
        "watch_name": "CALLPLUS_7F1B",
    })

    # Retrieve live state for this command
    res = client.get(f"/api/wearable/commands/{cmd_id}/live_state")
    assert res.status_code == 200
    st = res.json()
    assert st["has_command"] is True
    assert st["command_id"] == cmd_id
    assert st["command"] == "GO"
    assert st["member_id"] == "ALPHA-M001"
    assert st["watch_acknowledged"] is False


def test_command_state_machine_transitions(client):
    """
    Verify complete strict state machine transitions:
    QUEUED -> BRIDGE_RECEIVED -> COMMAND_SENT (WAITING_FOR_WATCH_ACK) -> WATCH_ACKNOWLEDGED
    """
    cmd_id = f"CMD-TRANS-{uuid.uuid4().hex[:6].upper()}"
    db.create_rescue_command(
        command_id=cmd_id,
        team_id="ALPHA",
        member_id="ALPHA-M001",
        victim_id="V-TRANS-01",
        priority="HIGH",
        command_type="GO",
        target_device_id="DEV-WEARABLE-CALLPLUS",
    )
    global_wearable_gateway.dispatch_rescue_command({
        "command_id": cmd_id,
        "team_id": "ALPHA",
        "member_id": "ALPHA-M001",
        "victim_id": "V-TRANS-01",
        "status": "QUEUED",
        "watch_device_id": "DEV-WEARABLE-CALLPLUS",
    })

    # 1. Bridge receives command
    res1 = client.post(f"/api/wearable/commands/{cmd_id}/status", json={"status": "BRIDGE_RECEIVED"})
    assert res1.status_code == 200

    # 2. Command is written over GATT -> WAITING_FOR_WATCH_ACK
    res2 = client.post(f"/api/wearable/commands/{cmd_id}/status", json={"status": "COMMAND_SENT"})
    assert res2.status_code == 200
    live2 = client.get(f"/api/wearable/commands/{cmd_id}/live_state").json()
    assert live2["command_sent"] is True
    assert live2["watch_acknowledged"] is False  # Must not fake ACK!

    # 3. Real ACK arrives from physical watch
    res3 = client.post(f"/api/wearable/commands/{cmd_id}/status", json={"status": "WATCH_ACKNOWLEDGED"})
    assert res3.status_code == 200
    live3 = client.get(f"/api/wearable/commands/{cmd_id}/live_state").json()
    assert live3["watch_acknowledged"] is True
    assert live3["command_status"] == "WATCH_ACKNOWLEDGED"


def test_ack_timeout_failure_state(client):
    """Verify when no hardware ACK arrives, status transitions to ACK_TIMEOUT without claiming success."""
    cmd_id = f"CMD-TOUT-{uuid.uuid4().hex[:6].upper()}"
    db.create_rescue_command(
        command_id=cmd_id,
        team_id="ALPHA",
        member_id="ALPHA-M001",
        victim_id="V-TOUT-01",
        command_type="GO",
        target_device_id="DEV-WEARABLE-CALLPLUS",
    )
    global_wearable_gateway.dispatch_rescue_command({
        "command_id": cmd_id,
        "team_id": "ALPHA",
        "member_id": "ALPHA-M001",
        "victim_id": "V-TOUT-01",
        "status": "COMMAND_SENT",
        "watch_device_id": "DEV-WEARABLE-CALLPLUS",
    })

    # Report ACK Timeout
    res = client.post(f"/api/wearable/commands/{cmd_id}/status", json={
        "status": "ACK_TIMEOUT",
        "delivery_error": "Hardware ACK timeout (15s elapsed)"
    })
    assert res.status_code == 200
    live = client.get(f"/api/wearable/commands/{cmd_id}/live_state").json()
    assert live["command_status"] == "ACK_TIMEOUT"
    assert live["watch_acknowledged"] is False
    assert live["error"] == "Hardware ACK timeout (15s elapsed)"


def test_disconnected_watch_stays_unconfirmed(client):
    """Verify disconnected watch stays UNCONFIRMED and does not claim delivered."""
    cmd_id = f"CMD-DISC-{uuid.uuid4().hex[:6].upper()}"
    db.create_rescue_command(
        command_id=cmd_id,
        team_id="ALPHA",
        member_id="ALPHA-M001",
        victim_id="V-DISC-01",
        command_type="GO",
        target_device_id="DEV-WEARABLE-CALLPLUS",
    )
    global_wearable_gateway.dispatch_rescue_command({
        "command_id": cmd_id,
        "team_id": "ALPHA",
        "member_id": "ALPHA-M001",
        "victim_id": "V-DISC-01",
        "status": "PHONE_NOTIFICATION_POSTED",
        "watch_device_id": "DEV-WEARABLE-CALLPLUS",
    })

    client.post(f"/api/wearable/commands/{cmd_id}/status", json={"status": "PHONE_NOTIFICATION_POSTED"})
    live = client.get(f"/api/wearable/commands/{cmd_id}/live_state").json()
    assert live["watch_delivery_status"] == "WATCH_DELIVERY_UNCONFIRMED"
    assert live["watch_acknowledged"] is False


def test_duplicate_command_protection(client):
    """Verify unique command IDs and idempotency preventing duplicate GO actions."""
    cmd_id_1 = f"CMD-DUP-{uuid.uuid4().hex[:6].upper()}"
    cmd_id_2 = f"CMD-DUP-{uuid.uuid4().hex[:6].upper()}"
    assert cmd_id_1 != cmd_id_2

    # Persist first command
    db.create_rescue_command(
        command_id=cmd_id_1,
        team_id="ALPHA",
        member_id="ALPHA-M001",
        victim_id="V-DUP-01",
        command_type="GO",
        target_device_id="DEV-WEARABLE-CALLPLUS",
    )
    global_wearable_gateway.dispatch_rescue_command({
        "command_id": cmd_id_1,
        "team_id": "ALPHA",
        "member_id": "ALPHA-M001",
        "victim_id": "V-DUP-01",
        "status": "ASSIGNED",
        "watch_device_id": "DEV-WEARABLE-CALLPLUS",
    })

    # Repeated heartbeat should return existing command without duplicating
    res1 = client.post("/api/wearable/bridge/heartbeat", json={
        "session_id": "BRG-DUP-TEST",
        "team_id": "ALPHA",
        "member_id": "ALPHA-M001",
        "watch_device_id": "DEV-WEARABLE-CALLPLUS",
        "watch_mac": "CB:4E:FD:EE:7F:1B",
        "watch_connected": True,
    })
    assert res1.status_code == 200
    assert res1.json()["active_command"]["command_id"] == cmd_id_1

    res2 = client.post("/api/wearable/bridge/heartbeat", json={
        "session_id": "BRG-DUP-TEST",
        "team_id": "ALPHA",
        "member_id": "ALPHA-M001",
        "watch_device_id": "DEV-WEARABLE-CALLPLUS",
        "watch_mac": "CB:4E:FD:EE:7F:1B",
        "watch_connected": True,
    })
    assert res2.status_code == 200
    assert res2.json()["active_command"]["command_id"] == cmd_id_1


def test_device_mismatch_failure_state(client):
    """Verify that reporting DEVICE_MISMATCH failure state records properly and leaves watch_acknowledged False."""
    cmd_id = f"CMD-MIS-{uuid.uuid4().hex[:6].upper()}"
    db.create_rescue_command(
        command_id=cmd_id,
        team_id="ALPHA",
        member_id="ALPHA-M001",
        victim_id="V-MIS-01",
        command_type="GO",
        target_device_id="DEV-WEARABLE-CALLPLUS",
    )
    global_wearable_gateway.dispatch_rescue_command({
        "command_id": cmd_id,
        "team_id": "ALPHA",
        "member_id": "ALPHA-M001",
        "victim_id": "V-MIS-01",
        "status": "QUEUED",
        "watch_device_id": "DEV-WEARABLE-CALLPLUS",
    })

    res = client.post(f"/api/wearable/commands/{cmd_id}/status", json={
        "status": "DEVICE_MISMATCH",
        "delivery_error": "Connected device CALLPLUS_OTHER does not match CALLPLUS_7F1B"
    })
    assert res.status_code == 200
    live = client.get(f"/api/wearable/commands/{cmd_id}/live_state").json()
    assert live["command_status"] == "DEVICE_MISMATCH"
    assert live["watch_acknowledged"] is False
    assert "Connected device" in live["error"]


def test_command_write_failure_state(client):
    """Verify that COMMAND_WRITE_FAILED records error and does not produce ACK."""
    cmd_id = f"CMD-FAIL-{uuid.uuid4().hex[:6].upper()}"
    db.create_rescue_command(
        command_id=cmd_id,
        team_id="ALPHA",
        member_id="ALPHA-M001",
        victim_id="V-FAIL-01",
        command_type="GO",
        target_device_id="DEV-WEARABLE-CALLPLUS",
    )
    global_wearable_gateway.dispatch_rescue_command({
        "command_id": cmd_id,
        "team_id": "ALPHA",
        "member_id": "ALPHA-M001",
        "victim_id": "V-FAIL-01",
        "status": "QUEUED",
        "watch_device_id": "DEV-WEARABLE-CALLPLUS",
    })

    res = client.post(f"/api/wearable/commands/{cmd_id}/status", json={
        "status": "COMMAND_WRITE_FAILED",
        "delivery_error": "GATT write failed on physical device (Connection lost)"
    })
    assert res.status_code == 200
    live = client.get(f"/api/wearable/commands/{cmd_id}/live_state").json()
    assert live["command_status"] == "COMMAND_WRITE_FAILED"
    assert live["watch_acknowledged"] is False
    assert live["error"] == "GATT write failed on physical device (Connection lost)"


def test_reconnection_lifecycle_states(client):
    """Verify clean state transitions during watch disconnect and reconnection."""
    conn_mgr = global_wearable_gateway.wave_call_plus_adapter.connection_manager
    ok, msg = conn_mgr.connect("DEV-WEARABLE-CALLPLUS", "CB:4E:FD:EE:7F:1B")
    assert ok is True
    assert conn_mgr.is_connected() is True

    # Disconnect
    ok_d, msg_d = conn_mgr.disconnect("DEV-WEARABLE-CALLPLUS")
    assert ok_d is True
    assert conn_mgr.get_state() == "DISCONNECTED"

    # Reconnect
    ok_r, msg_r = conn_mgr.reconnect()
    assert ok_r is True
    assert conn_mgr.is_connected() is True

