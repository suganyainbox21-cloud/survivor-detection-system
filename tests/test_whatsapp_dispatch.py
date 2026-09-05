"""
test_whatsapp_dispatch.py
-------------------------
Regression and verification test suite for RidgeWatch WhatsApp Notification Dispatch.

Verifies:
1. Truth-in-delivery: When WHATSAPP_PROVIDER=MOCK, status is 'MOCK / NOT REAL' (NEVER fake SENT).
2. Configuration Error detection: Real provider without credentials reports 'CONFIGURATION ERROR'.
3. Real provider acceptance: Only genuine provider 200/201 response yields 'SENT'.
4. Channel Independence: WhatsApp failure does NOT affect SMS status, and SMS failure does NOT affect WhatsApp.
5. Watch Non-Forgery: WhatsApp/SMS dispatch NEVER creates or sets WATCH_ACKNOWLEDGED.
"""

import os
import pytest
from unittest.mock import patch, MagicMock
from backend import db
from backend.notification_dispatch import (
    dispatch_whatsapp_channel,
    dispatch_sms_channel,
    dispatch_rescue_command_notifications,
)


@pytest.fixture(autouse=True)
def setup_test_db():
    db.init_db()
    db.seed_builtin_teams()


def test_whatsapp_mock_provider_truthful_status():
    """Verify that WHATSAPP_PROVIDER=MOCK reports 'MOCK / NOT REAL' and NEVER 'SENT'."""
    with patch.dict(os.environ, {"WHATSAPP_PROVIDER": "MOCK"}, clear=False):
        res = dispatch_whatsapp_channel(
            phone_normalized="+919363879303",
            message_text="Test rescue alert",
            rescue_command_id="CMD-TEST01",
        )
        assert res["status"] == "MOCK / NOT REAL"
        assert res["status"] != "SENT"
        assert res["message_id"] is None


def test_whatsapp_configuration_error_when_credentials_missing():
    """Verify that selecting META or TWILIO provider without credentials yields CONFIGURATION ERROR."""
    with patch.dict(os.environ, {"WHATSAPP_PROVIDER": "META", "WHATSAPP_API_TOKEN": "", "WHATSAPP_PHONE_NUMBER_ID": ""}):
        res = dispatch_whatsapp_channel(
            phone_normalized="+919363879303",
            message_text="Test rescue alert",
            rescue_command_id="CMD-TEST02",
        )
        assert res["status"] == "CONFIGURATION ERROR"
        assert "Missing" in res["error"]

    with patch.dict(os.environ, {"WHATSAPP_PROVIDER": "TWILIO", "TWILIO_ACCOUNT_SID": "", "TWILIO_AUTH_TOKEN": ""}):
        res = dispatch_whatsapp_channel(
            phone_normalized="+919363879303",
            message_text="Test rescue alert",
            rescue_command_id="CMD-TEST03",
        )
        assert res["status"] == "CONFIGURATION ERROR"


def test_whatsapp_real_acceptance_sets_sent():
    """Verify that a successful real provider response marks WhatsApp as SENT with message_id."""
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"messages": [{"id": "WAMID-12345ABC"}]}

    with patch.dict(os.environ, {
        "WHATSAPP_PROVIDER": "META",
        "WHATSAPP_API_TOKEN": "valid_token_xyz",
        "WHATSAPP_PHONE_NUMBER_ID": "10023456789",
    }):
        with patch("httpx.post", return_value=mock_resp):
            res = dispatch_whatsapp_channel(
                phone_normalized="+919363879303",
                message_text="Live dispatch alert",
                rescue_command_id="CMD-TEST04",
            )
            assert res["status"] == "SENT"
            assert res["message_id"] == "WAMID-12345ABC"
            assert res["error"] is None


def test_whatsapp_failure_does_not_affect_sms():
    """Verify strict channel independence: WhatsApp failure does NOT degrade or change SMS status."""
    with patch.dict(os.environ, {"FORCE_WHATSAPP_FAILURE": "true", "FORCE_SMS_FAILURE": "false"}):
        wa_res = dispatch_whatsapp_channel("+919363879303", "Test Alert", "CMD-FAIL-WA")
        sms_res = dispatch_sms_channel("+919363879303", "Test Alert", "CMD-FAIL-WA")

        assert wa_res["status"] == "FAILED"
        assert sms_res["status"] == "SENT"


def test_sms_failure_does_not_affect_whatsapp():
    """Verify strict channel independence: SMS failure does NOT degrade or change WhatsApp status."""
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"messages": [{"id": "WA-INDEPENDENT-1"}]}

    with patch.dict(os.environ, {
        "FORCE_SMS_FAILURE": "true",
        "FORCE_WHATSAPP_FAILURE": "false",
        "WHATSAPP_PROVIDER": "META",
        "WHATSAPP_API_TOKEN": "token_abc",
        "WHATSAPP_PHONE_NUMBER_ID": "12345",
    }):
        with patch("httpx.post", return_value=mock_resp):
            sms_res = dispatch_sms_channel("+919363879303", "Test Alert", "CMD-FAIL-SMS")
            wa_res = dispatch_whatsapp_channel("+919363879303", "Test Alert", "CMD-FAIL-SMS")

            assert sms_res["status"] == "FAILED"
            assert wa_res["status"] == "SENT"


def test_whatsapp_cannot_create_watch_acknowledged():
    """Safety Critical: WhatsApp/SMS dispatch can NEVER set watch_ack_status to WATCH_ACKNOWLEDGED."""
    res = dispatch_rescue_command_notifications(
        command_id="CMD-SAFETY-01",
        team_id="ALPHA",
        member_id="ALPHA-M001",
        victim_id="V-VICTIM-1",
        destination_label="Sector 4",
        destination_latitude=34.123,
        destination_longitude=77.456,
        priority="HIGH",
    )

    notif = db.get_notification(res["notification_id"])
    assert notif is not None
    assert notif["watch_ack_status"] != "WATCH_ACKNOWLEDGED"
    assert notif["watch_ack_status"] != "ACCEPTED"


def test_whatsapp_twilio_dispatch_real_acceptance():
    """Verify that Twilio SDK client.messages.create returns SENT and records real message SID."""
    mock_msg = MagicMock()
    mock_msg.sid = "SM99887766554433221100aabbccddeeff"
    mock_msg.status = "queued"
    mock_msg.error_code = None
    mock_msg.error_message = None

    mock_client_instance = MagicMock()
    mock_client_instance.messages.create.return_value = mock_msg

    with patch.dict(os.environ, {
        "WHATSAPP_PROVIDER": "TWILIO",
        "WHATSAPP_ENABLED": "true",
        "TWILIO_ACCOUNT_SID": "AC_MOCK_TEST_TWILIO_ACCOUNT_SID_X1",
        "TWILIO_AUTH_TOKEN": "mock_auth_token_32chars_long_1234",
        "TWILIO_WHATSAPP_FROM": "whatsapp:+14155238886",
        "TWILIO_WHATSAPP_CONTENT_SID": "",
        "TWILIO_WHATSAPP_CONTENT_VARIABLES": "",
    }):
        with patch("twilio.rest.Client", return_value=mock_client_instance):
            res = dispatch_whatsapp_channel(
                phone_normalized="+919363879303",
                message_text="Live Twilio dispatch test",
                rescue_command_id="CMD-TWILIO-01",
            )
            assert res["status"] == "SENT"
            assert res["message_id"] == "SM99887766554433221100aabbccddeeff"
            assert res["error"] is None

            # Verify client.messages.create was called with expected arguments
            mock_client_instance.messages.create.assert_called_once_with(
                from_="whatsapp:+14155238886",
                to="whatsapp:+919363879303",
                body="Live Twilio dispatch test",
            )


def test_whatsapp_twilio_sandbox_error_yields_failed():
    """Verify that Twilio Sandbox error code 63015 is reported as FAILED with actionable guidance (never MOCK)."""
    from twilio.base.exceptions import TwilioRestException

    mock_client_instance = MagicMock()
    mock_client_instance.messages.create.side_effect = TwilioRestException(
        status=400,
        uri="/2010-04-01/Accounts/AC123/Messages.json",
        msg="Channel Sandbox Message was not delivered because the recipient has not joined the sandbox",
        code=63015,
    )

    with patch.dict(os.environ, {
        "WHATSAPP_PROVIDER": "TWILIO",
        "WHATSAPP_ENABLED": "true",
        "TWILIO_ACCOUNT_SID": "AC_MOCK_TEST_TWILIO_ACCOUNT_SID_X1",
        "TWILIO_AUTH_TOKEN": "mock_auth_token_32chars_long_1234",
        "TWILIO_WHATSAPP_FROM": "whatsapp:+14155238886",
    }):
        with patch("twilio.rest.Client", return_value=mock_client_instance):
            res = dispatch_whatsapp_channel(
                phone_normalized="+919363879303",
                message_text="Live Twilio Sandbox test",
                rescue_command_id="CMD-TWILIO-02",
            )
            # Must be FAILED, NEVER MOCK / NOT REAL and NEVER SENT
            assert res["status"] == "FAILED"
            assert res["status"] != "MOCK / NOT REAL"
            assert res["status"] != "SENT"
            assert res["message_id"] is None
            assert "63015" in res["error"] or "Sandbox" in res["error"]


def test_whatsapp_disabled_via_env_flag():
    """Verify that WHATSAPP_ENABLED=false truthfully yields MOCK / NOT REAL."""
    with patch.dict(os.environ, {"WHATSAPP_ENABLED": "false", "WHATSAPP_PROVIDER": "TWILIO"}):
        res = dispatch_whatsapp_channel(
            phone_normalized="+919363879303",
            message_text="Test with disabled flag",
            rescue_command_id="CMD-TWILIO-03",
        )
        assert res["status"] == "MOCK / NOT REAL"
        assert "disabled" in res["error"].lower()


def test_whatsapp_twilio_dispatch_with_content_sid():
    """Verify that when TWILIO_WHATSAPP_CONTENT_SID is configured, client.messages.create uses content_sid and omits body."""
    mock_msg = MagicMock()
    mock_msg.sid = "SMcontentid1234567890abcdef123456"
    mock_msg.status = "queued"
    mock_msg.error_code = None
    mock_msg.error_message = None

    mock_client_instance = MagicMock()
    mock_client_instance.messages.create.return_value = mock_msg

    with patch.dict(os.environ, {
        "WHATSAPP_PROVIDER": "TWILIO",
        "WHATSAPP_ENABLED": "true",
        "TWILIO_ACCOUNT_SID": "AC_MOCK_TEST_TWILIO_ACCOUNT_SID_X1",
        "TWILIO_AUTH_TOKEN": "mock_auth_token_32chars_long_1234",
        "TWILIO_WHATSAPP_FROM": "whatsapp:+14155238886",
        "TWILIO_WHATSAPP_CONTENT_SID": "HX1234567890abcdef1234567890abcdef",
        "TWILIO_WHATSAPP_CONTENT_VARIABLES": '{"1":"Rescue Alpha"}',
    }):
        with patch("twilio.rest.Client", return_value=mock_client_instance):
            res = dispatch_whatsapp_channel(
                phone_normalized="+919363879303",
                message_text="Free form text that should be omitted when content_sid is set",
                rescue_command_id="CMD-TWILIO-CONTENT-01",
            )
            assert res["status"] == "SENT"
            assert res["message_id"] == "SMcontentid1234567890abcdef123456"
            assert res["error"] is None

            # Verify that client.messages.create was called with content_sid, content_variables, and NO body
            call_kwargs = mock_client_instance.messages.create.call_args[1]
            assert call_kwargs.get("content_sid") == "HX1234567890abcdef1234567890abcdef"
            assert "content_variables" in call_kwargs
            assert "body" not in call_kwargs


def test_whatsapp_twilio_error_21654_returns_failed():
    """Verify that Twilio error 21654 (ContentSid Required) is reported as FAILED with clear guidance."""
    from twilio.base.exceptions import TwilioRestException

    mock_client_instance = MagicMock()
    mock_client_instance.messages.create.side_effect = TwilioRestException(
        status=400,
        uri="/2010-04-01/Accounts/AC123/Messages.json",
        msg="Unable to create record: ContentSid Required",
        code=21654,
    )

    with patch.dict(os.environ, {
        "WHATSAPP_PROVIDER": "TWILIO",
        "WHATSAPP_ENABLED": "true",
        "TWILIO_ACCOUNT_SID": "AC_MOCK_TEST_TWILIO_ACCOUNT_SID_X1",
        "TWILIO_AUTH_TOKEN": "mock_auth_token_32chars_long_1234",
        "TWILIO_WHATSAPP_FROM": "whatsapp:+14155238886",
    }):
        with patch("twilio.rest.Client", return_value=mock_client_instance):
            res = dispatch_whatsapp_channel(
                phone_normalized="+919363879303",
                message_text="Live Twilio test requiring ContentSid",
                rescue_command_id="CMD-TWILIO-ERR21654",
            )
            assert res["status"] == "FAILED"
            assert res["status"] != "MOCK / NOT REAL"
            assert res["status"] != "SENT"
            assert res["message_id"] is None
            assert "21654" in res["error"]
            assert "ContentSid Required" in res["error"]
            assert "TWILIO_WHATSAPP_CONTENT_SID" in res["error"]
            assert "Twilio WhatsApp requires a valid ContentSid/template for this message" in res["error"]
            assert "+919363879303" not in res["error"]


def test_whatsapp_twilio_dispatch_with_content_variables_parameter():
    """Verify that passing content_variables as dict to dispatch_whatsapp_channel serializes to JSON string in messages.create."""
    mock_msg = MagicMock()
    mock_msg.sid = "SMcontentvars1234567890abcdef"
    mock_msg.status = "queued"
    mock_msg.error_code = None
    mock_msg.error_message = None

    mock_client_instance = MagicMock()
    mock_client_instance.messages.create.return_value = mock_msg

    with patch.dict(os.environ, {
        "WHATSAPP_PROVIDER": "TWILIO",
        "WHATSAPP_ENABLED": "true",
        "TWILIO_ACCOUNT_SID": "AC_MOCK_TEST_TWILIO_ACCOUNT_SID_X1",
        "TWILIO_AUTH_TOKEN": "mock_auth_token_32chars_long_1234",
        "TWILIO_WHATSAPP_FROM": "whatsapp:+14155238886",
        "TWILIO_WHATSAPP_CONTENT_SID": "HX99887766554433221100aabbccddeeff",
        "TWILIO_WHATSAPP_CONTENT_VARIABLES": "",
    }):
        with patch("twilio.rest.Client", return_value=mock_client_instance):
            vars_input = {"1": "CMD-VAR-001", "2": "Alpha Member 1", "3": "Sector 4"}
            res = dispatch_whatsapp_channel(
                phone_normalized="+919363879303",
                message_text="Fallback message text",
                rescue_command_id="CMD-VAR-001",
                content_variables=vars_input,
            )
            assert res["status"] == "SENT"
            assert res["message_id"] == "SMcontentvars1234567890abcdef"
            assert res["error"] is None

            call_kwargs = mock_client_instance.messages.create.call_args[1]
            assert call_kwargs.get("content_sid") == "HX99887766554433221100aabbccddeeff"
            assert "content_variables" in call_kwargs
            import json
            parsed = json.loads(call_kwargs["content_variables"])
            assert parsed["1"] == "CMD-VAR-001"
            assert parsed["2"] == "Alpha Member 1"
            assert "body" not in call_kwargs


def test_whatsapp_missing_contentsid_reporting():
    """Verify that when ContentSid is missing and Twilio rejects free-form with 21654, clear actionable error is reported."""
    from twilio.base.exceptions import TwilioRestException

    mock_client_instance = MagicMock()
    mock_client_instance.messages.create.side_effect = TwilioRestException(
        status=400,
        uri="/2010-04-01/Accounts/AC123/Messages.json",
        msg="Unable to create record: ContentSid Required",
        code=21654,
    )

    with patch.dict(os.environ, {
        "WHATSAPP_PROVIDER": "TWILIO",
        "WHATSAPP_ENABLED": "true",
        "TWILIO_ACCOUNT_SID": "AC_MOCK_TEST_TWILIO_ACCOUNT_SID_X1",
        "TWILIO_AUTH_TOKEN": "mock_auth_token_32chars_long_1234",
        "TWILIO_WHATSAPP_FROM": "whatsapp:+14155238886",
        "TWILIO_WHATSAPP_CONTENT_SID": "",
    }):
        with patch("twilio.rest.Client", return_value=mock_client_instance):
            res = dispatch_whatsapp_channel(
                phone_normalized="+919363879303",
                message_text="Emergency Dispatch",
                rescue_command_id="CMD-MISSING-SID",
            )
            assert res["status"] == "FAILED"
            assert "Twilio WhatsApp requires a valid ContentSid/template for this message" in res["error"]
            assert "+919363879303" not in res["error"]


def test_whatsapp_twilio_api_failure_general():
    """Verify that general Twilio API exceptions report status=FAILED with clear error info without leaking auth credentials."""
    from twilio.base.exceptions import TwilioRestException

    mock_client_instance = MagicMock()
    mock_client_instance.messages.create.side_effect = TwilioRestException(
        status=401,
        uri="/2010-04-01/Accounts/AC123/Messages.json",
        msg="Authenticate failure",
        code=20003,
    )

    with patch.dict(os.environ, {
        "WHATSAPP_PROVIDER": "TWILIO",
        "WHATSAPP_ENABLED": "true",
        "TWILIO_ACCOUNT_SID": "AC_MOCK_TEST_TWILIO_ACCOUNT_SID_X1",
        "TWILIO_AUTH_TOKEN": "mock_auth_token_32chars_long_1234",
        "TWILIO_WHATSAPP_FROM": "whatsapp:+14155238886",
    }):
        with patch("twilio.rest.Client", return_value=mock_client_instance):
            res = dispatch_whatsapp_channel(
                phone_normalized="+919363879303",
                message_text="Test Auth Failure",
                rescue_command_id="CMD-AUTH-FAIL",
            )
            assert res["status"] == "FAILED"
            assert "20003" in res["error"]
            assert "authentication error" in res["error"].lower()
            assert "mock_auth_token" not in res["error"]


def test_whatsapp_failure_preserves_sms_channel_and_watch_ack():
    """Verify that WhatsApp ContentSid failure does NOT affect SMS channel success or alter watch ACK status."""
    from twilio.base.exceptions import TwilioRestException

    cmd_id = "CMD-WA-FAIL-SMS-OK-01"
    db.create_rescue_command(
        command_id=cmd_id,
        team_id="ALPHA",
        member_id="ALPHA-M001",
        victim_id="V-SURVIVOR-WA-TEST",
        destination_label="Sector Alpha",
        watch_delivery_status="DELIVERED_TO_BRIDGE",
    )

    # Mock Exotel SMS succeeding
    mock_exo_resp = MagicMock()
    mock_exo_resp.status_code = 200
    mock_exo_resp.json.return_value = {
        "SMSMessage": {
            "Sid": "EXO_SMS_OK_9988",
            "Status": "queued",
        }
    }

    # Mock Twilio WhatsApp failing with 21654
    mock_client_instance = MagicMock()
    mock_client_instance.messages.create.side_effect = TwilioRestException(
        status=400,
        uri="/2010-04-01/Accounts/AC123/Messages.json",
        msg="Unable to create record: ContentSid Required",
        code=21654,
    )

    with patch.dict(os.environ, {
        "SMS_PROVIDER": "EXOTEL",
        "EXOTEL_ACCOUNT_SID": "gvsolution1",
        "EXOTEL_API_KEY": "test_key",
        "EXOTEL_API_TOKEN": "test_tok",
        "EXOTEL_SUBDOMAIN": "api.exotel.com",
        "WHATSAPP_PROVIDER": "TWILIO",
        "WHATSAPP_ENABLED": "true",
        "TWILIO_ACCOUNT_SID": "AC_MOCK_TEST_TWILIO_ACCOUNT_SID_X1",
        "TWILIO_AUTH_TOKEN": "mock_auth_token_32chars_long_1234",
        "TWILIO_WHATSAPP_FROM": "whatsapp:+14155238886",
        "TWILIO_WHATSAPP_CONTENT_SID": "",
    }):
        with patch("httpx.post", return_value=mock_exo_resp):
            with patch("twilio.rest.Client", return_value=mock_client_instance):
                dispatch_res = dispatch_rescue_command_notifications(
                    command_id=cmd_id,
                    team_id="ALPHA",
                    member_id="ALPHA-M001",
                    victim_id="V-SURVIVOR-WA-TEST",
                    destination_label="Sector Alpha",
                )
                # SMS MUST succeed independently
                assert dispatch_res["sms_status"] == "SENT"
                assert dispatch_res["sms_error"] is None

                # WhatsApp reports FAILED with actionable ContentSid message
                assert dispatch_res["whatsapp_status"] == "FAILED"
                assert "Twilio WhatsApp requires a valid ContentSid/template for this message" in dispatch_res["whatsapp_error"]

                # Watch ACK must remain PENDING (independent)
                cmd = db.get_rescue_command(cmd_id)
                assert cmd["watch_delivery_status"] == "DELIVERED_TO_BRIDGE"
                assert cmd.get("acknowledged_at") is None

                notif = db.get_notification(cmd_id)
                assert notif is not None
                assert notif["watch_ack_status"] == "PENDING"
                assert notif["watch_ack_status"] != "ACCEPTED"


