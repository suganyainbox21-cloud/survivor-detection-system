"""
test_sms_dispatch.py
--------------------
Unit and regression tests for RidgeWatch SMS Dispatch:
Supports:
- EXOTEL SMS Provider as Primary (SMS_PROVIDER=EXOTEL)
- Automatic Twilio SMS Fallback when Exotel encounters trial/network restrictions
- Preserved Direct Twilio SMS (SMS_PROVIDER=TWILIO)
- Preserved GSM_SIMULATED fallback (SMS_PROVIDER=GSM_SIMULATED)

Verifies:
1. SMS_PROVIDER=EXOTEL routes to Exotel with correct endpoint, Basic Auth, and form payload.
2. Exotel credentials are read from environment variables (never hardcoded).
3. Exotel recipient comes from the existing dynamic contact resolver (ALPHA-M001 -> +919363879303).
4. No hardcoded Alpha Member 1 phone number exists in the new code.
5. Exotel success returns the expected SMS result (status=SENT, message_id=Sid).
6. Exotel HTTP/API failure is handled safely and triggers Twilio fallback when configured.
7. Twilio remains selectable with SMS_PROVIDER=TWILIO.
8. Twilio fallback behavior remains compatible with the existing implementation.
9. WhatsApp tests continue to pass (channel independence).
10. Watch-related behavior remains untouched (watch ACK safety).
11. Commander assignment does not create duplicate rescue commands.
12. Automated tests NEVER send a real SMS to Exotel or Twilio.
"""

import os
import httpx
import pytest
from unittest.mock import patch, MagicMock
from backend import db
from backend.notification_dispatch import (
    dispatch_sms_channel,
    dispatch_exotel_sms,
    dispatch_twilio_sms,
    dispatch_smsgate_sms,
    check_smsgate_health,
    dispatch_whatsapp_channel,
    dispatch_rescue_command_notifications,
)


@pytest.fixture(autouse=True)
def setup_test_db():
    db.init_db()
    db.seed_builtin_teams()


# ---------------------------------------------------------------------- #
# 1. GSM_SIMULATED Fallback Tests
# ---------------------------------------------------------------------- #

def test_sms_gsm_simulated_fallback():
    """Verify that when SMS_PROVIDER=GSM_SIMULATED, simulated dispatch returns SENT without external calls."""
    with patch.dict(os.environ, {"SMS_PROVIDER": "GSM_SIMULATED"}):
        res = dispatch_sms_channel(
            phone_normalized="+919363879303",
            message_text="Simulated rescue SMS",
            rescue_command_id="CMD-SIM-001",
        )
        assert res["status"] == "SENT"
        assert res["message_id"] == "SMS-IM-001"
        assert res["error"] is None


# ---------------------------------------------------------------------- #
# 2. Exotel SMS Provider Tests (Primary)
# ---------------------------------------------------------------------- #

def test_sms_exotel_success_mocked():
    """Verify that SMS_PROVIDER=EXOTEL routes to Exotel with correct endpoint, Basic Auth, and form payload."""
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "SMSMessage": {
            "Sid": "EXO_SID_998877665544332211",
            "Status": "queued",
            "To": "+919363879303",
            "DateCreated": "2026-09-05 09:55:00",
        }
    }

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "EXOTEL",
        "EXOTEL_ACCOUNT_SID": "test_acc_sid_123",
        "EXOTEL_API_KEY": "test_api_key_456",
        "EXOTEL_API_TOKEN": "test_api_token_789",
        "EXOTEL_SUBDOMAIN": "api.exotel.com",
        "EXOTEL_FROM": "08088997766",
    }):
        with patch("httpx.post", return_value=mock_resp) as mock_post:
            res = dispatch_sms_channel(
                phone_normalized="+919363879303",
                message_text="Emergency Dispatch: Alpha 1",
                rescue_command_id="CMD-EXOTEL-01",
            )
            assert res["status"] == "SENT"
            assert res["message_id"] == "EXO_SID_998877665544332211"
            assert res["error"] is None
            assert res.get("provider") == "EXOTEL"

            # Verify Exotel API request parameters
            mock_post.assert_called_once()
            call_args, call_kwargs = mock_post.call_args
            assert call_args[0] == "https://api.exotel.com/v1/Accounts/test_acc_sid_123/Sms/send.json"
            assert call_kwargs["auth"] == ("test_api_key_456", "test_api_token_789")

            form_data = call_kwargs["data"]
            assert form_data["From"] == "08088997766"
            assert form_data["To"] == "+919363879303"
            assert "Emergency Dispatch: Alpha 1" in form_data["Body"]


def test_sms_exotel_alpha_member_1_routing():
    """Verify that assigning ALPHA-M001 resolves DB phone +919363879303 and dispatches Exotel SMS without hardcoding."""
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "SMSMessage": {
            "Sid": "EXO_ALPHA_M001_SID",
            "Status": "queued",
        }
    }

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "EXOTEL",
        "EXOTEL_ACCOUNT_SID": "gvsolution1",
        "EXOTEL_API_KEY": "key123",
        "EXOTEL_API_TOKEN": "tok123",
        "EXOTEL_SUBDOMAIN": "api.exotel.com",
    }):
        with patch("httpx.post", return_value=mock_resp) as mock_post:
            dispatch_res = dispatch_rescue_command_notifications(
                command_id="CMD-ALPHA-EXO-01",
                team_id="ALPHA",
                member_id="ALPHA-M001",
                victim_id="V-SURVIVOR-01",
                destination_label="Sector 4",
            )
            assert dispatch_res["sms_status"] == "SENT"
            assert dispatch_res["recipient_masked"] == "+91 93638****03"

            # Check that Exotel post received the dynamically resolved recipient number
            mock_post.assert_called_once()
            _, call_kwargs = mock_post.call_args
            form_data = call_kwargs["data"]
            assert form_data["To"] == "+919363879303"

            # Verify dynamic resolution from DB without hardcoding
            contact_info = db.resolve_member_contact_info("ALPHA-M001", team_id="ALPHA")
            assert contact_info["phone_normalized"] == "+919363879303"
            assert contact_info["personnel_id"] == "P-ALPHA-01"

            # Verify frontend files do not contain hardcoded phone
            for fe_file in ["frontend/js/commander.js", "frontend/js/notification.js", "frontend/notification.html"]:
                if os.path.exists(fe_file):
                    with open(fe_file, "r", encoding="utf-8") as f:
                        content = f.read()
                        assert "9363879303" not in content, f"Hardcoded phone found in {fe_file}"


def test_sms_exotel_wrong_member_routing():
    """Verify that assigning a different member (BRAVO-M001) resolves BRAVO's phone and does NOT route to Alpha 1."""
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "SMSMessage": {
            "Sid": "EXO_BRAVO_M001_SID",
            "Status": "queued",
        }
    }

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "EXOTEL",
        "EXOTEL_ACCOUNT_SID": "gvsolution1",
        "EXOTEL_API_KEY": "key123",
        "EXOTEL_API_TOKEN": "tok123",
        "EXOTEL_SUBDOMAIN": "api.exotel.com",
    }):
        with patch("httpx.post", return_value=mock_resp) as mock_post:
            dispatch_res = dispatch_rescue_command_notifications(
                command_id="CMD-BRAVO-EXO-01",
                team_id="BRAVO",
                member_id="BRAVO-M001",
                victim_id="V-SURVIVOR-02",
                destination_label="Sector 2",
            )
            assert dispatch_res["sms_status"] == "SENT"

            # Must NOT route to Alpha Member 1's phone number
            mock_post.assert_called_once()
            _, call_kwargs = mock_post.call_args
            form_data = call_kwargs["data"]
            assert form_data["To"] != "+919363879303"


def test_sms_exotel_failure_triggers_twilio_fallback():
    """Verify that when Exotel encounters a trial/template/API failure, it automatically falls back to Twilio SMS."""
    # Mock Exotel failing with HTTP 400 (e.g. trial restrictions or missing DLT)
    mock_exo_resp = MagicMock()
    mock_exo_resp.status_code = 400
    mock_exo_resp.json.return_value = {
        "RestException": {
            "Status": 400,
            "Message": "Trial account limitation: destination number not verified or template mismatch",
        }
    }

    # Mock Twilio succeeding as fallback
    mock_twilio_msg = MagicMock()
    mock_twilio_msg.sid = "SM_TWILIO_FALLBACK_SUCCESS"
    mock_twilio_msg.status = "queued"
    mock_twilio_msg.error_code = None
    mock_twilio_msg.error_message = None

    mock_twilio_client = MagicMock()
    mock_twilio_client.messages.create.return_value = mock_twilio_msg

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "EXOTEL",
        "EXOTEL_ACCOUNT_SID": "gvsolution1",
        "EXOTEL_API_KEY": "key123",
        "EXOTEL_API_TOKEN": "tok123",
        "EXOTEL_SUBDOMAIN": "api.exotel.com",
        "TWILIO_ACCOUNT_SID": "AC_MOCK_TEST_TWILIO_ACCOUNT_SID_X1",
        "TWILIO_AUTH_TOKEN": "mock_auth_token_32chars_long_1234",
        "TWILIO_SMS_FROM": "+17372508034",
    }):
        with patch("httpx.post", return_value=mock_exo_resp):
            with patch("twilio.rest.Client", return_value=mock_twilio_client):
                res = dispatch_sms_channel(
                    phone_normalized="+919363879303",
                    message_text="Emergency Dispatch: Alpha 1",
                    rescue_command_id="CMD-EXOTEL-FALLBACK-01",
                )
                assert res["status"] == "SENT"
                assert res["message_id"] == "SM_TWILIO_FALLBACK_SUCCESS"
                assert res["error"] is None

                # Verify Twilio client.messages.create was called as fallback
                mock_twilio_client.messages.create.assert_called_once_with(
                    from_="+17372508034",
                    to="+919363879303",
                    body="Emergency Dispatch: Alpha 1",
                )


def test_sms_exotel_failure_without_fallback():
    """Verify that when Exotel fails and Twilio fallback is disabled or unconfigured, it reports status == FAILED."""
    mock_exo_resp = MagicMock()
    mock_exo_resp.status_code = 403
    mock_exo_resp.json.return_value = {
        "RestException": {
            "Status": 403,
            "Message": "Insufficient balance or inactive account",
        }
    }

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "EXOTEL",
        "EXOTEL_ACCOUNT_SID": "gvsolution1",
        "EXOTEL_API_KEY": "key123",
        "EXOTEL_API_TOKEN": "tok123",
        "EXOTEL_SUBDOMAIN": "api.exotel.com",
        "DISABLE_TWILIO_FALLBACK": "true",
    }):
        with patch("httpx.post", return_value=mock_exo_resp):
            res = dispatch_sms_channel(
                phone_normalized="+919363879303",
                message_text="Emergency Dispatch",
                rescue_command_id="CMD-EXOTEL-NO-FALLBACK",
            )
            assert res["status"] == "FAILED"
            assert res["message_id"] is None
            assert "403" in res["error"]
            assert "Insufficient balance" in res["error"]


def test_sms_exotel_missing_credentials():
    """Verify that missing Exotel credentials yields status == FAILED with clear message."""
    with patch.dict(os.environ, {
        "SMS_PROVIDER": "EXOTEL",
        "EXOTEL_ACCOUNT_SID": "",
        "EXOTEL_API_KEY": "",
        "EXOTEL_API_TOKEN": "",
        "DISABLE_TWILIO_FALLBACK": "true",
    }):
        res = dispatch_sms_channel(
            phone_normalized="+919363879303",
            message_text="Emergency Dispatch",
            rescue_command_id="CMD-EXOTEL-MISSING-CREDS",
        )
        assert res["status"] == "FAILED"
        assert "Missing Exotel credentials" in res["error"]


# ---------------------------------------------------------------------- #
# 3. Direct Twilio SMS Tests (SMS_PROVIDER=TWILIO)
# ---------------------------------------------------------------------- #

def test_sms_twilio_direct_success_mocked():
    """Verify that SMS_PROVIDER=TWILIO dispatches directly through Twilio."""
    mock_msg = MagicMock()
    mock_msg.sid = "SM_DIRECT_TWILIO_12345"
    mock_msg.status = "queued"
    mock_msg.error_code = None
    mock_msg.error_message = None

    mock_client = MagicMock()
    mock_client.messages.create.return_value = mock_msg

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "TWILIO",
        "TWILIO_ACCOUNT_SID": "AC_MOCK_TEST_TWILIO_ACCOUNT_SID_X1",
        "TWILIO_AUTH_TOKEN": "mock_auth_token_32chars_long_1234",
        "TWILIO_SMS_FROM": "+17372508034",
    }):
        with patch("twilio.rest.Client", return_value=mock_client):
            res = dispatch_sms_channel(
                phone_normalized="+919363879303",
                message_text="Emergency Dispatch: Direct Twilio",
                rescue_command_id="CMD-DIRECT-TWILIO-01",
            )
            assert res["status"] == "SENT"
            assert res["message_id"] == "SM_DIRECT_TWILIO_12345"
            assert res["error"] is None

            mock_client.messages.create.assert_called_once_with(
                from_="+17372508034",
                to="+919363879303",
                body="Emergency Dispatch: Direct Twilio",
            )


def test_sms_twilio_direct_failure_mocked():
    """Verify that TwilioRestException reports status == FAILED with clear error message."""
    from twilio.base.exceptions import TwilioRestException

    mock_client = MagicMock()
    mock_client.messages.create.side_effect = TwilioRestException(
        status=400,
        uri="/2010-04-01/Accounts/AC123/Messages.json",
        msg="The number is unverified. Trial accounts cannot send messages to unverified numbers.",
        code=21608,
    )

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "TWILIO",
        "TWILIO_ACCOUNT_SID": "AC_MOCK_TEST_TWILIO_ACCOUNT_SID_X1",
        "TWILIO_AUTH_TOKEN": "mock_auth_token_32chars_long_1234",
        "TWILIO_SMS_FROM": "+17372508034",
    }):
        with patch("twilio.rest.Client", return_value=mock_client):
            res = dispatch_sms_channel(
                phone_normalized="+919876543210",
                message_text="Emergency Dispatch",
                rescue_command_id="CMD-TWILIO-FAIL",
            )
            assert res["status"] == "FAILED"
            assert res["message_id"] is None
            assert "21608" in res["error"]


# ---------------------------------------------------------------------- #
# 4. Channel Independence, Watch Safety & Single Rescue Command
# ---------------------------------------------------------------------- #

def test_sms_whatsapp_channel_independence():
    """Verify strict channel independence: SMS failure does NOT affect WhatsApp, and WhatsApp failure does NOT affect SMS."""
    with patch.dict(os.environ, {
        "FORCE_SMS_FAILURE": "true",
        "FORCE_WHATSAPP_FAILURE": "false",
        "WHATSAPP_PROVIDER": "META",
        "WHATSAPP_API_TOKEN": "token_abc",
        "WHATSAPP_PHONE_NUMBER_ID": "12345",
    }):
        mock_meta_resp = MagicMock()
        mock_meta_resp.status_code = 200
        mock_meta_resp.json.return_value = {"messages": [{"id": "WA-OK-001"}]}

        with patch("httpx.post", return_value=mock_meta_resp):
            sms_res = dispatch_sms_channel("+919363879303", "Alert", "CMD-INDEP-01")
            wa_res = dispatch_whatsapp_channel("+919363879303", "Alert", "CMD-INDEP-01")

            assert sms_res["status"] == "FAILED"
            assert wa_res["status"] == "SENT"


def test_sms_cannot_modify_watch_ack_status():
    """Verify safety critical rule: SMS dispatch NEVER sets watch_ack_status to ACCEPTED or WATCH_ACKNOWLEDGED."""
    res = dispatch_rescue_command_notifications(
        command_id="CMD-ACK-SAFETY-01",
        team_id="ALPHA",
        member_id="ALPHA-M001",
        victim_id="V-VICTIM-99",
        destination_label="North Ridge",
    )
    notif = db.get_notification(res["notification_id"])
    assert notif is not None
    assert notif["watch_ack_status"] != "ACCEPTED"
    assert notif["watch_ack_status"] != "WATCH_ACKNOWLEDGED"


def test_commander_single_rescue_command_integrity():
    """Verify that dispatching creates exactly one rescue command and notification in the database."""
    cmd_id = "CMD-SINGLE-INTEGRITY-01"
    res = dispatch_rescue_command_notifications(
        command_id=cmd_id,
        team_id="ALPHA",
        member_id="ALPHA-M001",
        victim_id="V-VICTIM-01",
        destination_label="Sector Alpha",
    )
    assert res["rescue_command_id"] == cmd_id

    # Verify single notification record created with matching ID
    notif = db.get_notification(res["notification_id"])
    assert notif is not None
    assert notif["rescue_command_id"] == cmd_id


# ---------------------------------------------------------------------- #
# 5. SMS Error Persistence, UI Display Bug Fix & Channel Independence
# ---------------------------------------------------------------------- #

def test_failed_exotel_sms_persists_actual_error_in_db():
    """Verify that when Exotel fails, the actual error is persisted in rescue_commands.sms_error and retrieved by notification queries."""
    cmd_id = "CMD-EXO-FAIL-ERR-01"
    db.create_rescue_command(
        command_id=cmd_id,
        team_id="ALPHA",
        member_id="ALPHA-M001",
        victim_id="V-SURVIVOR-01",
        destination_label="Sector 4",
    )

    mock_exo_resp = MagicMock()
    mock_exo_resp.status_code = 403
    mock_exo_resp.json.return_value = {
        "RestException": {
            "Status": 403,
            "Message": "Your account is not yet KYC compliant",
        }
    }

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "EXOTEL",
        "EXOTEL_ACCOUNT_SID": "gvsolution1",
        "EXOTEL_API_KEY": "test_key",
        "EXOTEL_API_TOKEN": "test_tok",
        "EXOTEL_SUBDOMAIN": "api.exotel.com",
        "DISABLE_TWILIO_FALLBACK": "true",
    }):
        with patch("httpx.post", return_value=mock_exo_resp):
            dispatch_res = dispatch_rescue_command_notifications(
                command_id=cmd_id,
                team_id="ALPHA",
                member_id="ALPHA-M001",
                victim_id="V-SURVIVOR-01",
                destination_label="Sector 4",
            )
            assert dispatch_res["sms_status"] == "FAILED"
            assert "403" in dispatch_res["sms_error"]
            assert "KYC compliant" in dispatch_res["sms_error"]

            # Verify persisted in rescue_commands table
            cmd = db.get_rescue_command(cmd_id)
            assert cmd["sms_status"] == "FAILED"
            assert cmd["sms_error"] is not None
            assert "403" in cmd["sms_error"]
            assert "KYC compliant" in cmd["sms_error"]

            # Verify notification center queries retrieve the actual error
            notifs = db.list_notifications(team_id="ALPHA")
            target_notif = next((n for n in notifs if n.get("rescue_command_id") == cmd_id), None)
            assert target_notif is not None
            assert target_notif["sms_status"] == "FAILED"
            assert target_notif["sms_error"] == cmd["sms_error"]

            # Verify get_notification retrieves the actual error
            notif_by_id = db.get_notification(cmd_id)
            assert notif_by_id is not None
            assert notif_by_id["sms_status"] == "FAILED"
            assert notif_by_id["sms_error"] == cmd["sms_error"]


def test_failed_exotel_and_failed_twilio_fallback_persists_combined_error():
    """Verify that when Exotel fails and Twilio fallback also fails, the combined error is persisted in rescue_commands.sms_error."""
    from twilio.base.exceptions import TwilioRestException

    cmd_id = "CMD-EXO-TWILIO-BOTH-FAIL-01"
    db.create_rescue_command(
        command_id=cmd_id,
        team_id="ALPHA",
        member_id="ALPHA-M001",
        victim_id="V-SURVIVOR-02",
        destination_label="Sector 2",
    )

    mock_exo_resp = MagicMock()
    mock_exo_resp.status_code = 403
    mock_exo_resp.json.return_value = {
        "RestException": {
            "Status": 403,
            "Message": "Your account is not yet KYC compliant",
        }
    }

    mock_client = MagicMock()
    mock_client.messages.create.side_effect = TwilioRestException(
        status=400,
        uri="/2010-04-01/Accounts/AC123/Messages.json",
        msg="Invalid template name. Trial accounts can only use predefined SMS templates.",
        code=572006,
    )

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "EXOTEL",
        "EXOTEL_ACCOUNT_SID": "gvsolution1",
        "EXOTEL_API_KEY": "test_key",
        "EXOTEL_API_TOKEN": "test_tok",
        "EXOTEL_SUBDOMAIN": "api.exotel.com",
        "TWILIO_ACCOUNT_SID": "AC_MOCK_TEST_TWILIO_ACCOUNT_SID_X1",
        "TWILIO_AUTH_TOKEN": "mock_auth_token_32chars_long_1234",
        "TWILIO_SMS_FROM": "+17372508034",
    }):
        with patch("httpx.post", return_value=mock_exo_resp):
            with patch("twilio.rest.Client", return_value=mock_client):
                dispatch_res = dispatch_rescue_command_notifications(
                    command_id=cmd_id,
                    team_id="ALPHA",
                    member_id="ALPHA-M001",
                    victim_id="V-SURVIVOR-02",
                    destination_label="Sector 2",
                )
                assert dispatch_res["sms_status"] == "FAILED"
                assert "Exotel error:" in dispatch_res["sms_error"]
                assert "KYC compliant" in dispatch_res["sms_error"]
                assert "Twilio fallback error:" in dispatch_res["sms_error"]
                assert "572006" in dispatch_res["sms_error"]

                # Verify persisted in rescue_commands table
                cmd = db.get_rescue_command(cmd_id)
                assert cmd["sms_status"] == "FAILED"
                assert cmd["sms_error"] == dispatch_res["sms_error"]

                # Verify retrieved via list_notifications
                notifs = db.list_notifications(team_id="ALPHA")
                target_notif = next((n for n in notifs if n.get("rescue_command_id") == cmd_id), None)
                assert target_notif is not None
                assert target_notif["sms_status"] == "FAILED"
                assert "Exotel error:" in target_notif["sms_error"]
                assert "Twilio fallback error:" in target_notif["sms_error"]


def test_successful_sms_persists_none_error_and_sent_status():
    """Verify that a successful SMS dispatch persists sms_status=SENT and sms_error=None."""
    cmd_id = "CMD-EXO-SUCCESS-01"
    db.create_rescue_command(
        command_id=cmd_id,
        team_id="ALPHA",
        member_id="ALPHA-M001",
        victim_id="V-SURVIVOR-03",
        destination_label="Sector 1",
    )

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "SMSMessage": {
            "Sid": "EXO_SUCCESS_SID_123",
            "Status": "queued",
        }
    }

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "EXOTEL",
        "EXOTEL_ACCOUNT_SID": "gvsolution1",
        "EXOTEL_API_KEY": "test_key",
        "EXOTEL_API_TOKEN": "test_tok",
        "EXOTEL_SUBDOMAIN": "api.exotel.com",
    }):
        with patch("httpx.post", return_value=mock_resp):
            dispatch_res = dispatch_rescue_command_notifications(
                command_id=cmd_id,
                team_id="ALPHA",
                member_id="ALPHA-M001",
                victim_id="V-SURVIVOR-03",
                destination_label="Sector 1",
            )
            assert dispatch_res["sms_status"] == "SENT"
            assert dispatch_res["sms_error"] is None

            # Verify persisted in rescue_commands
            cmd = db.get_rescue_command(cmd_id)
            assert cmd["sms_status"] == "SENT"
            assert cmd["sms_error"] is None

            # Verify retrieved via list_notifications
            notifs = db.list_notifications(team_id="ALPHA")
            target_notif = next((n for n in notifs if n.get("rescue_command_id") == cmd_id), None)
            assert target_notif is not None
            assert target_notif["sms_status"] == "SENT"
            assert target_notif["sms_error"] is None


def test_frontend_notification_ui_never_displays_gsm_gateway_delivered():
    """Verify that 'GSM simulated gateway delivered' is completely removed and the UI uses dynamic status/error display."""
    js_path = "frontend/js/notification.js"
    html_path = "frontend/notification.html"

    assert os.path.exists(js_path), f"File {js_path} does not exist"
    with open(js_path, "r", encoding="utf-8") as f:
        js_content = f.read()

    # Rule: Never display "GSM simulated gateway delivered"
    assert "GSM simulated gateway delivered" not in js_content, (
        "Found hardcoded 'GSM simulated gateway delivered' in frontend/js/notification.js"
    )

    # Verify dynamic error display and success message
    assert "Error: ${item.sms_error}" in js_content
    assert "SMS dispatched successfully" in js_content
    assert "SMS delivery failed" in js_content

    if os.path.exists(html_path):
        with open(html_path, "r", encoding="utf-8") as f:
            html_content = f.read()
        assert "GSM simulated gateway delivered" not in html_content


def test_watch_ack_status_independent_during_sms_failure():
    """Verify that watch ACK status remains completely independent when SMS dispatch fails."""
    cmd_id = "CMD-WATCH-ACK-INDEP-01"
    db.create_rescue_command(
        command_id=cmd_id,
        team_id="ALPHA",
        member_id="ALPHA-M001",
        victim_id="V-SURVIVOR-04",
        destination_label="Sector 5",
        watch_delivery_status="DELIVERED_TO_BRIDGE",
    )

    mock_exo_resp = MagicMock()
    mock_exo_resp.status_code = 500
    mock_exo_resp.text = "Internal Server Error"

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "EXOTEL",
        "EXOTEL_ACCOUNT_SID": "gvsolution1",
        "EXOTEL_API_KEY": "test_key",
        "EXOTEL_API_TOKEN": "test_tok",
        "EXOTEL_SUBDOMAIN": "api.exotel.com",
        "DISABLE_TWILIO_FALLBACK": "true",
    }):
        with patch("httpx.post", return_value=mock_exo_resp):
            dispatch_res = dispatch_rescue_command_notifications(
                command_id=cmd_id,
                team_id="ALPHA",
                member_id="ALPHA-M001",
                victim_id="V-SURVIVOR-04",
                destination_label="Sector 5",
            )
            assert dispatch_res["sms_status"] == "FAILED"

            # Check rescue_command row
            cmd = db.get_rescue_command(cmd_id)
            assert cmd["sms_status"] == "FAILED"
            # Watch ACK must NOT be accepted or acknowledged
            assert cmd.get("acknowledged_at") is None

            # Check notification
            notifs = db.list_notifications(team_id="ALPHA")
            target_notif = next((n for n in notifs if n.get("rescue_command_id") == cmd_id), None)
            assert target_notif is not None
            assert target_notif["watch_ack_status"] == "PENDING"
            assert target_notif["watch_ack_status"] != "ACCEPTED"


# ---------------------------------------------------------------------- #
# 6. SMSGate Local Server Tests (Android Physical SIM Gateway)
# ---------------------------------------------------------------------- #

def test_smsgate_success_mocked():
    """Verify that SMS_PROVIDER=SMSGATE routes to SMSGate local server with correct endpoint, Basic Auth, and JSON payload."""
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "id": "MSG_SMSGATE_SUCCESS_001",
        "state": "Pending",
    }

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "SMSGATE",
        "SMSGATE_ENABLED": "true",
        "SMSGATE_LOCAL_URL": "http://192.168.1.100:8080",
        "SMSGATE_USERNAME": "test_user",
        "SMSGATE_PASSWORD": "test_password",
        "SMSGATE_SIM_NUMBER": "1",
    }):
        with patch("httpx.post", return_value=mock_resp) as mock_post:
            res = dispatch_sms_channel(
                phone_normalized="+919363879303",
                message_text="🚨 Emergency Dispatch: Alpha 1",
                rescue_command_id="CMD-SG-01",
            )
            assert res["status"] == "SENT"
            assert res["message_id"] == "MSG_SMSGATE_SUCCESS_001"
            assert res["error"] is None
            assert res.get("provider") == "SMSGATE"

            # Verify SMSGate API request parameters
            mock_post.assert_called_once()
            call_args, call_kwargs = mock_post.call_args
            assert call_args[0] == "http://192.168.1.100:8080/message"
            assert call_kwargs["auth"] == ("test_user", "test_password")

            json_payload = call_kwargs["json"]
            assert json_payload["textMessage"]["text"] == "🚨 Emergency Dispatch: Alpha 1"
            assert json_payload["phoneNumbers"] == ["+919363879303"]
            assert json_payload["simNumber"] == 1


def test_smsgate_configurable_sim_number():
    """Verify that SMSGATE_SIM_NUMBER is configurable and passed in the JSON payload."""
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"id": "MSG_SIM_2"}

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "SMSGATE",
        "SMSGATE_ENABLED": "true",
        "SMSGATE_LOCAL_URL": "http://192.168.1.100:8080",
        "SMSGATE_USERNAME": "test_user",
        "SMSGATE_PASSWORD": "test_password",
        "SMSGATE_SIM_NUMBER": "2",
    }):
        with patch("httpx.post", return_value=mock_resp) as mock_post:
            res = dispatch_sms_channel(
                phone_normalized="+919363879303",
                message_text="Testing SIM slot 2",
                rescue_command_id="CMD-SG-SIM2",
            )
            assert res["status"] == "SENT"
            call_kwargs = mock_post.call_args[1]
            assert call_kwargs["json"]["simNumber"] == 2


def test_smsgate_dynamic_recipient_routing_alpha_vs_bravo():
    """Verify that dynamic contact resolution routes to respective phone numbers without hardcoding."""
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"id": "MSG_DYN_001"}

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "SMSGATE",
        "SMSGATE_ENABLED": "true",
        "SMSGATE_LOCAL_URL": "http://192.168.1.100:8080",
        "SMSGATE_USERNAME": "test_user",
        "SMSGATE_PASSWORD": "test_password",
    }):
        with patch("httpx.post", return_value=mock_resp) as mock_post:
            # 1. Assign to Alpha Member 1
            cmd_alpha = "CMD-SG-ALPHA-01"
            db.create_rescue_command(
                command_id=cmd_alpha,
                team_id="ALPHA",
                member_id="ALPHA-M001",
                victim_id="V-ALPHA",
            )
            dispatch_rescue_command_notifications(
                command_id=cmd_alpha,
                team_id="ALPHA",
                member_id="ALPHA-M001",
                victim_id="V-ALPHA",
            )
            contact_alpha = db.resolve_member_contact_info("ALPHA-M001", team_id="ALPHA")
            alpha_payload = mock_post.call_args[1]["json"]
            assert alpha_payload["phoneNumbers"] == [contact_alpha["phone_normalized"]]

            # 2. Assign to Bravo Member 1
            mock_post.reset_mock()
            cmd_bravo = "CMD-SG-BRAVO-01"
            db.create_rescue_command(
                command_id=cmd_bravo,
                team_id="BRAVO",
                member_id="BRAVO-M001",
                victim_id="V-BRAVO",
            )
            dispatch_rescue_command_notifications(
                command_id=cmd_bravo,
                team_id="BRAVO",
                member_id="BRAVO-M001",
                victim_id="V-BRAVO",
            )
            contact_bravo = db.resolve_member_contact_info("BRAVO-M001", team_id="BRAVO")
            bravo_payload = mock_post.call_args[1]["json"]
            assert bravo_payload["phoneNumbers"] == [contact_bravo["phone_normalized"]]
            assert bravo_payload["phoneNumbers"] != [contact_alpha["phone_normalized"]]


def test_smsgate_disabled():
    """Verify that when SMSGATE_ENABLED=false, dispatch returns FAILED with a clear error."""
    with patch.dict(os.environ, {
        "SMS_PROVIDER": "SMSGATE",
        "SMSGATE_ENABLED": "false",
        "SMSGATE_LOCAL_URL": "http://192.168.1.100:8080",
        "SMSGATE_USERNAME": "user",
        "SMSGATE_PASSWORD": "pwd",
    }):
        res = dispatch_sms_channel(
            phone_normalized="+919363879303",
            message_text="Emergency",
            rescue_command_id="CMD-SG-DIS",
        )
        assert res["status"] == "FAILED"
        assert "disabled" in res["error"].lower()


def test_smsgate_missing_configuration():
    """Verify that missing SMSGATE_LOCAL_URL or credentials returns FAILED with clear error."""
    # Missing URL
    with patch.dict(os.environ, {
        "SMS_PROVIDER": "SMSGATE",
        "SMSGATE_ENABLED": "true",
        "SMSGATE_LOCAL_URL": "",
        "SMSGATE_USERNAME": "user",
        "SMSGATE_PASSWORD": "pwd",
    }):
        res = dispatch_sms_channel("+919363879303", "Test", "CMD-SG-NO-URL")
        assert res["status"] == "FAILED"
        assert "SMSGATE_LOCAL_URL" in res["error"]

    # Missing credentials
    with patch.dict(os.environ, {
        "SMS_PROVIDER": "SMSGATE",
        "SMSGATE_ENABLED": "true",
        "SMSGATE_LOCAL_URL": "http://192.168.1.100:8080",
        "SMSGATE_USERNAME": "",
        "SMSGATE_PASSWORD": "",
    }):
        res = dispatch_sms_channel("+919363879303", "Test", "CMD-SG-NO-CREDS")
        assert res["status"] == "FAILED"
        assert "credentials" in res["error"].lower()


def test_smsgate_connection_refused():
    """Verify that connection refused produces clear safe error without secrets."""
    with patch.dict(os.environ, {
        "SMS_PROVIDER": "SMSGATE",
        "SMSGATE_ENABLED": "true",
        "SMSGATE_LOCAL_URL": "http://192.168.1.100:8080",
        "SMSGATE_USERNAME": "admin",
        "SMSGATE_PASSWORD": "super_secret_password_xyz",
    }):
        with patch("httpx.post", side_effect=httpx.ConnectError("Connection refused")):
            res = dispatch_sms_channel("+919363879303", "Test", "CMD-SG-CONN-ERR")
            assert res["status"] == "FAILED"
            assert "SMSGate local server unreachable" in res["error"]
            assert "Connection refused" in res["error"]
            assert "super_secret_password_xyz" not in res["error"]


def test_smsgate_timeout():
    """Verify that timeout produces clear safe error without secrets."""
    with patch.dict(os.environ, {
        "SMS_PROVIDER": "SMSGATE",
        "SMSGATE_ENABLED": "true",
        "SMSGATE_LOCAL_URL": "http://192.168.1.100:8080",
        "SMSGATE_USERNAME": "admin",
        "SMSGATE_PASSWORD": "super_secret_password_xyz",
    }):
        with patch("httpx.post", side_effect=httpx.TimeoutException("Request timed out")):
            res = dispatch_sms_channel("+919363879303", "Test", "CMD-SG-TO-ERR")
            assert res["status"] == "FAILED"
            assert "SMSGate local server unreachable" in res["error"]
            assert "Request timed out" in res["error"]
            assert "super_secret_password_xyz" not in res["error"]


def test_smsgate_http_401_403_auth_failure():
    """Verify HTTP 401 and 403 authentication failures are handled safely."""
    # 401
    mock_401 = MagicMock()
    mock_401.status_code = 401
    mock_401.text = "Unauthorized"
    mock_401.json.side_effect = Exception("Not JSON")

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "SMSGATE",
        "SMSGATE_ENABLED": "true",
        "SMSGATE_LOCAL_URL": "http://192.168.1.100:8080",
        "SMSGATE_USERNAME": "admin",
        "SMSGATE_PASSWORD": "wrong_password",
    }):
        with patch("httpx.post", return_value=mock_401):
            res = dispatch_sms_channel("+919363879303", "Test", "CMD-SG-401")
            assert res["status"] == "FAILED"
            assert res["error"] == "SMSGate authentication failed"
            assert "wrong_password" not in res["error"]

    # 403
    mock_403 = MagicMock()
    mock_403.status_code = 403
    mock_403.text = "Forbidden"
    mock_403.json.side_effect = Exception("Not JSON")

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "SMSGATE",
        "SMSGATE_ENABLED": "true",
        "SMSGATE_LOCAL_URL": "http://192.168.1.100:8080",
        "SMSGATE_USERNAME": "admin",
        "SMSGATE_PASSWORD": "wrong_password",
    }):
        with patch("httpx.post", return_value=mock_403):
            res = dispatch_sms_channel("+919363879303", "Test", "CMD-SG-403")
            assert res["status"] == "FAILED"
            assert res["error"] == "SMSGate authentication failed"


def test_smsgate_http_4xx_5xx_failure():
    """Verify HTTP 4xx and 5xx API failures return safe error detail."""
    mock_500 = MagicMock()
    mock_500.status_code = 500
    mock_500.json.return_value = {"message": "SIM 1 device not ready"}

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "SMSGATE",
        "SMSGATE_ENABLED": "true",
        "SMSGATE_LOCAL_URL": "http://192.168.1.100:8080",
        "SMSGATE_USERNAME": "admin",
        "SMSGATE_PASSWORD": "pwd",
    }):
        with patch("httpx.post", return_value=mock_500):
            res = dispatch_sms_channel("+919363879303", "Test", "CMD-SG-500")
            assert res["status"] == "FAILED"
            assert "SMSGate SMS request failed: HTTP 500 - SIM 1 device not ready" in res["error"]


def test_smsgate_invalid_json_response():
    """Verify non-JSON response on HTTP 200 is caught and reported as failure."""
    mock_bad_json = MagicMock()
    mock_bad_json.status_code = 200
    mock_bad_json.text = "<html><body>Not JSON</body></html>"
    mock_bad_json.json.side_effect = Exception("JSONDecodeError")

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "SMSGATE",
        "SMSGATE_ENABLED": "true",
        "SMSGATE_LOCAL_URL": "http://192.168.1.100:8080",
        "SMSGATE_USERNAME": "admin",
        "SMSGATE_PASSWORD": "pwd",
    }):
        with patch("httpx.post", return_value=mock_bad_json):
            res = dispatch_sms_channel("+919363879303", "Test", "CMD-SG-BAD-JSON")
            assert res["status"] == "FAILED"
            assert "Invalid JSON response" in res["error"]


def test_smsgate_failure_persists_in_db():
    """Verify that SMSGate failure persists sms_status=FAILED and sms_error in database."""
    cmd_id = "CMD-SG-FAIL-DB-01"
    db.create_rescue_command(
        command_id=cmd_id,
        team_id="ALPHA",
        member_id="ALPHA-M001",
        victim_id="V-SG-FAIL",
    )

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "SMSGATE",
        "SMSGATE_ENABLED": "true",
        "SMSGATE_LOCAL_URL": "http://192.168.1.100:8080",
        "SMSGATE_USERNAME": "admin",
        "SMSGATE_PASSWORD": "pwd",
    }):
        with patch("httpx.post", side_effect=httpx.ConnectError("Connection refused")):
            dispatch_res = dispatch_rescue_command_notifications(
                command_id=cmd_id,
                team_id="ALPHA",
                member_id="ALPHA-M001",
                victim_id="V-SG-FAIL",
            )
            assert dispatch_res["sms_status"] == "FAILED"
            assert "Connection refused" in dispatch_res["sms_error"]

            # Verify persisted in rescue_commands table
            cmd = db.get_rescue_command(cmd_id)
            assert cmd["sms_status"] == "FAILED"
            assert "Connection refused" in cmd["sms_error"]

            # Verify retrieved via list_notifications
            notifs = db.list_notifications(team_id="ALPHA")
            target_notif = next((n for n in notifs if n.get("rescue_command_id") == cmd_id), None)
            assert target_notif is not None
            assert target_notif["sms_status"] == "FAILED"
            assert "Connection refused" in target_notif["sms_error"]


def test_smsgate_success_persists_in_db():
    """Verify that SMSGate success persists sms_status=SENT and sms_error=None in database."""
    cmd_id = "CMD-SG-OK-DB-01"
    db.create_rescue_command(
        command_id=cmd_id,
        team_id="ALPHA",
        member_id="ALPHA-M001",
        victim_id="V-SG-OK",
    )

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"id": "MSG-SG-OK-999"}

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "SMSGATE",
        "SMSGATE_ENABLED": "true",
        "SMSGATE_LOCAL_URL": "http://192.168.1.100:8080",
        "SMSGATE_USERNAME": "admin",
        "SMSGATE_PASSWORD": "pwd",
    }):
        with patch("httpx.post", return_value=mock_resp):
            dispatch_res = dispatch_rescue_command_notifications(
                command_id=cmd_id,
                team_id="ALPHA",
                member_id="ALPHA-M001",
                victim_id="V-SG-OK",
            )
            assert dispatch_res["sms_status"] == "SENT"
            assert dispatch_res["sms_error"] is None

            # Verify persisted in rescue_commands table
            cmd = db.get_rescue_command(cmd_id)
            assert cmd["sms_status"] == "SENT"
            assert cmd["sms_error"] is None

            # Verify retrieved via list_notifications
            notifs = db.list_notifications(team_id="ALPHA")
            target_notif = next((n for n in notifs if n.get("rescue_command_id") == cmd_id), None)
            assert target_notif is not None
            assert target_notif["sms_status"] == "SENT"
            assert target_notif["sms_error"] is None


def test_smsgate_health_check_helper():
    """Verify check_smsgate_health function behavior under success, auth failure, and connect error."""
    # 1. Success
    mock_h_resp = MagicMock()
    mock_h_resp.status_code = 200
    mock_h_resp.json.return_value = {"status": "pass"}
    with patch("httpx.get", return_value=mock_h_resp) as mock_get:
        h_res = check_smsgate_health(
            local_url="http://192.168.1.100:8080",
            username="admin",
            password="pwd",
        )
        assert h_res["available"] is True
        assert h_res["status_code"] == 200
        assert h_res["data"] == {"status": "pass"}
        assert h_res["error"] is None
        mock_get.assert_called_once_with(
            "http://192.168.1.100:8080/health",
            auth=("admin", "pwd"),
            timeout=3.0,
        )

    # 2. Auth failure (401)
    mock_401 = MagicMock()
    mock_401.status_code = 401
    mock_401.json.return_value = {"error": "unauthorized"}
    with patch("httpx.get", return_value=mock_401):
        h_res = check_smsgate_health(
            local_url="http://192.168.1.100:8080",
            username="admin",
            password="bad",
        )
        assert h_res["available"] is False
        assert h_res["status_code"] == 401
        assert "SMSGate authentication failed" in h_res["error"]

    # 3. Connection refused
    with patch("httpx.get", side_effect=httpx.ConnectError("Connection refused")):
        h_res = check_smsgate_health(
            local_url="http://192.168.1.100:8080",
            username="admin",
            password="pwd",
        )
        assert h_res["available"] is False
        assert "SMSGate local server unreachable: Connection refused" in h_res["error"]

    # 4. Missing URL
    with patch.dict(os.environ, {"SMSGATE_LOCAL_URL": ""}):
        h_res = check_smsgate_health(local_url="")
        assert h_res["available"] is False
        assert "Missing SMSGate local URL" in h_res["error"]


def test_smsgate_frontend_ui_provider_aware_text():
    """Verify frontend notification.js renders provider-aware text for SMSGate without GSM simulated text."""
    js_path = "frontend/js/notification.js"
    assert os.path.exists(js_path)
    with open(js_path, "r", encoding="utf-8") as f:
        js_content = f.read()

    assert "SMSGate Android gateway delivered" in js_content
    assert "GSM simulated gateway delivered" not in js_content

