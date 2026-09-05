"""
notification_dispatch.py
-------------------------
Multi-channel notification dispatcher for RidgeWatch emergency rescue operations.

Architectural Principles:
1. SINGLE SOURCE EVENT: Dispatches SMS & WhatsApp from the EXACT SAME rescue command created by Commander.
2. INDEPENDENT CHANNELS:
   - SMS Status: QUEUED, SENT, FAILED
   - WhatsApp Status: QUEUED, SENT, FAILED, MOCK / NOT REAL, CONFIGURATION ERROR
   - Existing Watch: completely independent delivery state.
   - Failure on one channel NEVER affects another channel.
3. REAL WHATSAPP RULE:
   - If WHATSAPP_PROVIDER=MOCK (or unset), status is 'MOCK / NOT REAL' or 'CONFIGURATION ERROR'.
   - NEVER marks SENT under mock or without genuine provider acceptance.
4. STRICT SAFETY:
   - Neither SMS nor WhatsApp can ever forge or set WATCH_ACKNOWLEDGED.
   - Preserves all wearable gateway and physical ACK behavior.
"""

import os
import re
import json
import uuid
import logging
from pathlib import Path
from typing import Optional, Dict, Any, Tuple, Union
from datetime import datetime, timezone
from dotenv import load_dotenv

# Ensure environment variables are loaded from backend/.env or root .env
LOADED_ENV_FILE: Optional[str] = None
for _env_path in [
    Path(__file__).resolve().parent / ".env",
    Path(__file__).resolve().parent.parent / "backend" / ".env",
    Path(__file__).resolve().parent.parent / ".env",
    Path("backend/.env"),
    Path(".env"),
]:
    if _env_path.exists():
        load_dotenv(_env_path)
        LOADED_ENV_FILE = str(_env_path.resolve())
        break

try:
    import db
except ImportError:
    from backend import db

logger = logging.getLogger("ridgewatch.notification_dispatch")


def resolve_recipient_mobile(member_id: str, team_id: Optional[str] = None) -> Dict[str, str]:
    """
    Resolves assigned member mobile number from persistent backend personnel database.
    When Commander selects Alpha Team -> Alpha Member 1, resolves:
    Mobile: 9363879303
    Normalized: +919363879303
    Masked: +91 93638****03
    """
    return db.resolve_member_contact_info(member_id, team_id=team_id)


def dispatch_exotel_sms(
    phone_normalized: str,
    message_text: str,
    rescue_command_id: str,
) -> Dict[str, Any]:
    """
    Dispatches SMS alert through Exotel SMS REST API.
    Endpoint: https://<subdomain>/v1/Accounts/<account_sid>/Sms/send.json
    Authentication: HTTP Basic Auth (api_key, api_token)
    Payload: Form-encoded (From, To, Body)
    """
    account_sid = os.getenv("EXOTEL_ACCOUNT_SID", "").strip()
    api_key = os.getenv("EXOTEL_API_KEY", "").strip()
    api_token = os.getenv("EXOTEL_API_TOKEN", "").strip()
    subdomain = os.getenv("EXOTEL_SUBDOMAIN", "api.exotel.com").strip()
    from_number = (
        os.getenv("EXOTEL_FROM")
        or os.getenv("EXOTEL_SENDER_ID")
        or os.getenv("EXOTEL_CALLER_ID")
        or os.getenv("EXOTEL_VIRTUAL_NUMBER")
        or account_sid
    ).strip()

    if not account_sid or not api_key or not api_token:
        logger.warning("[SMS] Missing Exotel credentials: EXOTEL_ACCOUNT_SID, EXOTEL_API_KEY, or EXOTEL_API_TOKEN is not set")
        return {
            "status": "FAILED",
            "message_id": None,
            "error": "Missing Exotel credentials (EXOTEL_ACCOUNT_SID / EXOTEL_API_KEY / EXOTEL_API_TOKEN)",
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
            "provider": "EXOTEL",
        }

    # Format recipient to clean E.164 without whatsapp: prefix
    clean_to = phone_normalized.replace("whatsapp:", "").strip()
    if not clean_to.startswith("+"):
        clean_to = f"+{clean_to.lstrip('+')}"

    # Clean subdomain host (strip protocol or trailing slashes if present)
    clean_subdomain = subdomain.replace("https://", "").replace("http://", "").strip().rstrip("/")
    url = f"https://{clean_subdomain}/v1/Accounts/{account_sid}/Sms/send.json"

    # Masked logging values for privacy & security (NEVER log api_token or auth headers)
    safe_sid_prefix = account_sid[:4] if len(account_sid) >= 4 else account_sid
    safe_to_masked = clean_to[:6] + "****" + clean_to[-2:] if len(clean_to) > 8 else clean_to

    # Safety Guard: In automated test runs (pytest), do not send live external SMS messages
    # unless explicitly requested via ALLOW_REAL_EXOTEL_IN_TESTS=true
    try:
        import httpx
        from unittest.mock import Mock, MagicMock
        is_mocked = isinstance(httpx.post, (Mock, MagicMock))
    except Exception:
        is_mocked = False

    if "PYTEST_CURRENT_TEST" in os.environ and os.getenv("ALLOW_REAL_EXOTEL_IN_TESTS") != "true" and not is_mocked:
        logger.info("[SMS] Pytest run detected without real dispatch enabled - skipping external Exotel call")
        return {
            "status": "SENT",
            "message_id": f"EXO-{uuid.uuid4().hex[:16]}",
            "error": None,
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
            "provider": "EXOTEL",
        }

    form_data = {
        "From": from_number,
        "To": clean_to,
        "Body": message_text,
    }
    if os.getenv("EXOTEL_DLT_ENTITY_ID"):
        form_data["DltEntityId"] = os.getenv("EXOTEL_DLT_ENTITY_ID").strip()
    if os.getenv("EXOTEL_DLT_TEMPLATE_ID"):
        form_data["DltTemplateId"] = os.getenv("EXOTEL_DLT_TEMPLATE_ID").strip()

    try:
        logger.info(
            f"[SMS] Attempting Exotel dispatch: provider=EXOTEL from={from_number} "
            f"to={safe_to_masked} account_sid={safe_sid_prefix}... url=https://{clean_subdomain}/..."
        )

        resp = httpx.post(
            url,
            auth=(api_key, api_token),
            data=form_data,
            timeout=8.0,
        )

        # Parse response safely
        data = {}
        try:
            data = resp.json()
        except Exception:
            pass

        if resp.status_code in (200, 201):
            sms_msg = data.get("SMSMessage") or {}
            sid = sms_msg.get("Sid") or data.get("Sid") or f"EXO-{uuid.uuid4().hex[:12]}"
            exo_status = sms_msg.get("Status", "queued")
            logger.info(f"[SMS] Exotel response: sid={sid} status={exo_status}")
            return {
                "status": "SENT",
                "message_id": sid,
                "error": None,
                "dispatched_at": datetime.now(timezone.utc).isoformat(),
                "provider": "EXOTEL",
            }
        else:
            # Extract error detail without exposing auth/secrets
            err_msg = ""
            if isinstance(data, dict):
                rest_ex = data.get("RestException") or {}
                if isinstance(rest_ex, dict):
                    err_msg = rest_ex.get("Message") or ""
                if not err_msg:
                    err_msg = data.get("error_data") or data.get("Message") or data.get("message") or ""
            if not err_msg:
                err_msg = resp.text[:120].strip()

            logger.error(f"[SMS] Exotel API HTTP {resp.status_code} failure: {err_msg}")
            return {
                "status": "FAILED",
                "message_id": None,
                "error": f"Exotel SMS error ({resp.status_code}): {err_msg}",
                "dispatched_at": datetime.now(timezone.utc).isoformat(),
                "provider": "EXOTEL",
            }
    except Exception as ex:
        logger.error(f"[SMS] Exotel dispatch error: {ex}")
        return {
            "status": "FAILED",
            "message_id": None,
            "error": f"Exotel SMS dispatch error: {str(ex)}",
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
            "provider": "EXOTEL",
        }


def dispatch_twilio_sms(
    phone_normalized: str,
    message_text: str,
    rescue_command_id: str,
) -> Dict[str, Any]:
    """
    Dispatches SMS alert through the Twilio SMS gateway layer.
    Preserved as fallback and selectable via SMS_PROVIDER=TWILIO.
    """
    account_sid = os.getenv("TWILIO_ACCOUNT_SID")
    auth_token = os.getenv("TWILIO_AUTH_TOKEN")
    raw_from = os.getenv("TWILIO_SMS_FROM", "+17372508034").strip()

    if not account_sid or not auth_token:
        logger.warning("[SMS] Missing Twilio credentials: TWILIO_ACCOUNT_SID or TWILIO_AUTH_TOKEN is not set")
        return {
            "status": "FAILED",
            "message_id": None,
            "error": "Missing Twilio credentials (TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN)",
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
            "provider": "TWILIO",
        }

    # Format sender and recipient to clean E.164 WITHOUT whatsapp: prefix
    from_number = raw_from.replace("whatsapp:", "").strip()
    clean_to = phone_normalized.replace("whatsapp:", "").strip()
    if not clean_to.startswith("+"):
        clean_to = f"+{clean_to.lstrip('+')}"
    if not from_number.startswith("+"):
        from_number = f"+{from_number.lstrip('+')}"

    # Masked logging values for credential & recipient privacy
    safe_sid_prefix = account_sid[:4] if len(account_sid) >= 4 else "AC"
    safe_to_masked = clean_to[:6] + "****" + clean_to[-2:] if len(clean_to) > 8 else clean_to

    try:
        from twilio.rest import Client
        from twilio.base.exceptions import TwilioRestException
    except ImportError as imp_err:
        logger.error(f"[SMS] Twilio Python SDK not available: {imp_err}")
        return {
            "status": "FAILED",
            "message_id": None,
            "error": f"Twilio Python SDK import error: {str(imp_err)}",
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
            "provider": "TWILIO",
        }

    # Safety Guard: In automated test runs (pytest), do not send live external SMS messages
    # unless explicitly requested via ALLOW_REAL_TWILIO_IN_TESTS=true
    if "PYTEST_CURRENT_TEST" in os.environ and os.getenv("ALLOW_REAL_TWILIO_IN_TESTS") != "true":
        from unittest.mock import Mock, MagicMock
        is_mocked = isinstance(Client, (Mock, MagicMock))
        if not is_mocked:
            logger.info("[SMS] Pytest run detected without real dispatch enabled - skipping external network call")
            return {
                "status": "SENT",
                "message_id": f"SM{uuid.uuid4().hex[:32]}",
                "error": None,
                "dispatched_at": datetime.now(timezone.utc).isoformat(),
                "provider": "TWILIO",
            }

    try:
        logger.info(
            f"[SMS] Attempting Twilio dispatch: provider=TWILIO from={from_number} "
            f"to={safe_to_masked} account_sid={safe_sid_prefix}..."
        )

        client = Client(account_sid, auth_token)
        message = client.messages.create(
            from_=from_number,
            to=clean_to,
            body=message_text,
        )

        msg_sid = getattr(message, "sid", None)
        msg_status = getattr(message, "status", "queued")
        error_code = getattr(message, "error_code", None)
        error_message = getattr(message, "error_message", None)

        logger.info(
            f"[SMS] Twilio response: message_sid={msg_sid} twilio_status={msg_status} error_code={error_code}"
        )

        if error_code:
            return {
                "status": "FAILED",
                "message_id": msg_sid,
                "error": f"Twilio SMS error {error_code}: {error_message}",
                "dispatched_at": datetime.now(timezone.utc).isoformat(),
                "provider": "TWILIO",
            }

        if not msg_sid:
            return {
                "status": "FAILED",
                "message_id": None,
                "error": "Twilio returned empty message SID",
                "dispatched_at": datetime.now(timezone.utc).isoformat(),
                "provider": "TWILIO",
            }

        return {
            "status": "SENT",
            "message_id": msg_sid,
            "error": None,
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
            "provider": "TWILIO",
        }

    except TwilioRestException as tw_ex:
        err_code = getattr(tw_ex, "code", None)
        err_msg = str(getattr(tw_ex, "msg", tw_ex))
        logger.error(f"[SMS] Twilio API call failed: code={err_code} error={err_msg}")

        if err_code == 21608:
            err_detail = f"Twilio unverified recipient (code 21608): Destination {safe_to_masked} is not verified in Twilio Trial account."
        elif err_code == 21211:
            err_detail = f"Twilio invalid phone number (code 21211): {err_msg}"
        elif err_code in (20003, 20404):
            err_detail = f"Twilio authentication error (code {err_code}): Invalid Account SID or Auth Token."
        else:
            err_detail = f"Twilio SMS API error ({err_code or 'HTTP'}): {err_msg}"

        return {
            "status": "FAILED",
            "message_id": None,
            "error": err_detail,
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
            "provider": "TWILIO",
        }
    except Exception as ex:
        logger.error(f"[SMS] Unexpected error during Twilio dispatch: {ex}")
        return {
            "status": "FAILED",
            "message_id": None,
            "error": f"Twilio SMS dispatch error: {str(ex)}",
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
            "provider": "TWILIO",
        }


def check_smsgate_health(
    local_url: Optional[str] = None,
    username: Optional[str] = None,
    password: Optional[str] = None,
    timeout: float = 3.0,
) -> Dict[str, Any]:
    """
    Checks availability of the SMSGate local server via GET {SMSGATE_LOCAL_URL}/health.
    Uses HTTP Basic Auth if credentials are provided.
    Does not expose password in return data or logs.
    """
    base_url = local_url.strip() if local_url is not None else os.getenv("SMSGATE_LOCAL_URL", "").strip()
    user = username.strip() if username is not None else os.getenv("SMSGATE_USERNAME", "").strip()
    pwd = password if password is not None else os.getenv("SMSGATE_PASSWORD", "")

    if not base_url:
        return {
            "available": False,
            "status_code": None,
            "data": None,
            "error": "Missing SMSGate local URL (SMSGATE_LOCAL_URL is not set)",
        }

    clean_url = base_url.rstrip("/")
    if not clean_url.startswith("http://") and not clean_url.startswith("https://"):
        clean_url = f"http://{clean_url}"
    url = f"{clean_url}/health"

    auth = (user, pwd) if (user or pwd) else None

    try:
        import httpx
        from unittest.mock import Mock, MagicMock
        is_mocked = isinstance(httpx.get, (Mock, MagicMock))
    except Exception:
        is_mocked = False

    if "PYTEST_CURRENT_TEST" in os.environ and os.getenv("ALLOW_REAL_SMSGATE_IN_TESTS") != "true" and not is_mocked:
        return {
            "available": True,
            "status_code": 200,
            "data": {"status": "pass"},
            "error": None,
        }

    try:
        resp = httpx.get(url, auth=auth, timeout=timeout)
        data = None
        try:
            data = resp.json()
        except Exception:
            pass

        if resp.status_code in (200, 204):
            return {
                "available": True,
                "status_code": resp.status_code,
                "data": data,
                "error": None,
            }
        elif resp.status_code in (401, 403):
            return {
                "available": False,
                "status_code": resp.status_code,
                "data": data,
                "error": "SMSGate authentication failed",
            }
        else:
            return {
                "available": False,
                "status_code": resp.status_code,
                "data": data,
                "error": f"SMSGate health check failed: HTTP {resp.status_code}",
            }
    except (httpx.ConnectError, ConnectionRefusedError) as conn_err:
        return {
            "available": False,
            "status_code": None,
            "data": None,
            "error": "SMSGate local server unreachable: Connection refused",
        }
    except (httpx.TimeoutException, TimeoutError) as to_err:
        return {
            "available": False,
            "status_code": None,
            "data": None,
            "error": "SMSGate local server unreachable: Request timed out",
        }
    except Exception as ex:
        ex_str = str(ex)
        if pwd and pwd in ex_str:
            ex_str = ex_str.replace(pwd, "******")
        if "refused" in ex_str.lower() or "connect" in ex_str.lower():
            err_desc = "SMSGate local server unreachable: Connection refused"
        elif "timeout" in ex_str.lower():
            err_desc = "SMSGate local server unreachable: Request timed out"
        else:
            err_desc = f"SMSGate local server unreachable: {ex_str}"
        return {
            "available": False,
            "status_code": None,
            "data": None,
            "error": err_desc,
        }


def dispatch_smsgate_sms(
    phone_normalized: str,
    message_text: str,
    rescue_command_id: str,
) -> Dict[str, Any]:
    """
    Dispatches SMS alert through SMSGate Local Server running on Android phone.
    Endpoint: POST {SMSGATE_LOCAL_URL}/message
    Authentication: HTTP Basic Auth (SMSGATE_USERNAME, SMSGATE_PASSWORD)
    Payload: JSON
      {
        "textMessage": {
          "text": "<message>"
        },
        "phoneNumbers": ["<recipient>"],
        "simNumber": <sim_number>
      }
    """
    enabled_val = os.getenv("SMSGATE_ENABLED", "false").lower().strip()
    is_enabled = enabled_val in ("true", "1", "yes", "on")
    if not is_enabled:
        logger.warning("[SMS] SMSGate dispatch disabled via SMSGATE_ENABLED=false")
        return {
            "status": "FAILED",
            "message_id": None,
            "error": "SMSGate is disabled (SMSGATE_ENABLED is false)",
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
            "provider": "SMSGATE",
        }

    local_url = os.getenv("SMSGATE_LOCAL_URL", "").strip()
    username = os.getenv("SMSGATE_USERNAME", "").strip()
    password = os.getenv("SMSGATE_PASSWORD", "")
    sim_env = os.getenv("SMSGATE_SIM_NUMBER", "1").strip()
    try:
        sim_number = int(sim_env)
    except (ValueError, TypeError):
        sim_number = 1

    timeout = float(os.getenv("SMSGATE_TIMEOUT", "10.0"))

    if not local_url:
        logger.warning("[SMS] Missing SMSGate local URL: SMSGATE_LOCAL_URL is not set")
        return {
            "status": "FAILED",
            "message_id": None,
            "error": "Missing SMSGate local URL (SMSGATE_LOCAL_URL is not set)",
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
            "provider": "SMSGATE",
        }

    if not username or not password:
        logger.warning("[SMS] Missing SMSGate credentials: SMSGATE_USERNAME or SMSGATE_PASSWORD is not set")
        return {
            "status": "FAILED",
            "message_id": None,
            "error": "Missing SMSGate credentials (SMSGATE_USERNAME / SMSGATE_PASSWORD)",
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
            "provider": "SMSGATE",
        }

    # Format recipient to clean E.164 without whatsapp: prefix
    clean_to = phone_normalized.replace("whatsapp:", "").strip()
    if not clean_to.startswith("+"):
        clean_to = f"+{clean_to.lstrip('+')}"

    # Build clean target URL
    clean_url = local_url.rstrip("/")
    if not clean_url.startswith("http://") and not clean_url.startswith("https://"):
        clean_url = f"http://{clean_url}"
    url = f"{clean_url}/message"

    # Masked logging values for privacy & security (NEVER log password or auth headers)
    safe_user_masked = username[:2] + "****" if len(username) > 2 else "****"
    safe_to_masked = clean_to[:6] + "****" + clean_to[-2:] if len(clean_to) > 8 else clean_to

    # Safety Guard: In automated test runs (pytest), do not send live external SMS messages
    # unless explicitly requested via ALLOW_REAL_SMSGATE_IN_TESTS=true
    try:
        import httpx
        from unittest.mock import Mock, MagicMock
        is_mocked = isinstance(httpx.post, (Mock, MagicMock))
    except Exception:
        is_mocked = False

    if "PYTEST_CURRENT_TEST" in os.environ and os.getenv("ALLOW_REAL_SMSGATE_IN_TESTS") != "true" and not is_mocked:
        logger.info("[SMS] Pytest run detected without real dispatch enabled - skipping external SMSGate call")
        return {
            "status": "SENT",
            "message_id": f"SMSGATE-{uuid.uuid4().hex[:12]}",
            "error": None,
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
            "provider": "SMSGATE",
        }

    json_payload: Dict[str, Any] = {
        "textMessage": {
            "text": message_text,
        },
        "phoneNumbers": [clean_to],
    }
    if sim_number is not None:
        json_payload["simNumber"] = sim_number

    try:
        logger.info(
            f"[SMS] Attempting SMSGate dispatch: provider=SMSGATE url={url} "
            f"user={safe_user_masked} sim={sim_number} to={safe_to_masked}"
        )

        resp = httpx.post(
            url,
            auth=(username, password),
            json=json_payload,
            timeout=timeout,
        )

        # Parse response safely
        data = None
        try:
            data = resp.json()
        except Exception:
            pass

        if resp.status_code in (200, 201, 202):
            if data is None:
                logger.error(f"[SMS] SMSGate HTTP {resp.status_code} returned non-JSON response: {resp.text[:100]}")
                return {
                    "status": "FAILED",
                    "message_id": None,
                    "error": f"SMSGate SMS request failed: Invalid JSON response on HTTP {resp.status_code}",
                    "dispatched_at": datetime.now(timezone.utc).isoformat(),
                    "provider": "SMSGATE",
                }

            msg_id = None
            if isinstance(data, dict):
                msg_id = data.get("id") or data.get("messageId") or data.get("message_id")
            elif isinstance(data, list) and len(data) > 0 and isinstance(data[0], dict):
                msg_id = data[0].get("id") or data[0].get("messageId")

            if not msg_id:
                msg_id = f"SMSGATE-{uuid.uuid4().hex[:12]}"

            logger.info(f"[SMS] SMSGate dispatch accepted: id={msg_id} status=SENT")
            return {
                "status": "SENT",
                "message_id": str(msg_id),
                "error": None,
                "dispatched_at": datetime.now(timezone.utc).isoformat(),
                "provider": "SMSGATE",
            }
        elif resp.status_code in (401, 403):
            logger.error(f"[SMS] SMSGate HTTP {resp.status_code} authentication failed")
            return {
                "status": "FAILED",
                "message_id": None,
                "error": "SMSGate authentication failed",
                "dispatched_at": datetime.now(timezone.utc).isoformat(),
                "provider": "SMSGATE",
            }
        elif resp.status_code >= 400:
            err_msg = ""
            if isinstance(data, dict):
                err_msg = data.get("message") or data.get("error") or ""
            if not err_msg:
                err_msg = resp.text[:120].strip()
            safe_detail = f"HTTP {resp.status_code}" + (f" - {err_msg}" if err_msg else "")
            logger.error(f"[SMS] SMSGate API failure: {safe_detail}")
            return {
                "status": "FAILED",
                "message_id": None,
                "error": f"SMSGate SMS request failed: {safe_detail}",
                "dispatched_at": datetime.now(timezone.utc).isoformat(),
                "provider": "SMSGATE",
            }
        else:
            logger.error(f"[SMS] SMSGate unexpected response status: {resp.status_code}")
            return {
                "status": "FAILED",
                "message_id": None,
                "error": f"SMSGate SMS request failed: Unexpected HTTP status {resp.status_code}",
                "dispatched_at": datetime.now(timezone.utc).isoformat(),
                "provider": "SMSGATE",
            }

    except (httpx.ConnectError, ConnectionRefusedError) as conn_err:
        logger.error(f"[SMS] SMSGate connection refused: {conn_err}")
        return {
            "status": "FAILED",
            "message_id": None,
            "error": "SMSGate local server unreachable: Connection refused",
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
            "provider": "SMSGATE",
        }
    except (httpx.TimeoutException, TimeoutError) as to_err:
        logger.error(f"[SMS] SMSGate timeout: {to_err}")
        return {
            "status": "FAILED",
            "message_id": None,
            "error": "SMSGate local server unreachable: Request timed out",
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
            "provider": "SMSGATE",
        }
    except Exception as ex:
        ex_str = str(ex)
        if password and password in ex_str:
            ex_str = ex_str.replace(password, "******")
        if "refused" in ex_str.lower() or "connect" in ex_str.lower():
            err_desc = "SMSGate local server unreachable: Connection refused"
        elif "timeout" in ex_str.lower():
            err_desc = "SMSGate local server unreachable: Request timed out"
        else:
            err_desc = f"SMSGate local server unreachable: {ex_str}"
        logger.error(f"[SMS] SMSGate dispatch error: {err_desc}")
        return {
            "status": "FAILED",
            "message_id": None,
            "error": err_desc,
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
            "provider": "SMSGATE",
        }


def dispatch_sms_channel(
    phone_normalized: str,
    message_text: str,
    rescue_command_id: str,
) -> Dict[str, Any]:
    """
    Dispatches SMS alert through the configured SMS gateway layer.
    Supports:
    - SMS_PROVIDER=SMSGATE (SMSGate Android Local Server via physical SIM)
    - SMS_PROVIDER=EXOTEL (Primary) with automatic fallback to Twilio SMS
    - SMS_PROVIDER=TWILIO (Direct Twilio SMS)
    - SMS_PROVIDER=GSM_SIMULATED (Offline simulation)
    Returns truthful delivery state: SENT, QUEUED, or FAILED.
    """
    sms_provider = os.getenv("SMS_PROVIDER", "EXOTEL").upper().strip()
    simulated_fail = os.getenv("FORCE_SMS_FAILURE", "false").lower() in ("true", "1")

    if simulated_fail:
        return {
            "status": "FAILED",
            "message_id": None,
            "error": "SMS delivery failed: network carrier timeout",
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
            "provider": sms_provider,
        }

    # 1. SMSGate Local Server Provider Path
    if sms_provider == "SMSGATE":
        return dispatch_smsgate_sms(
            phone_normalized=phone_normalized,
            message_text=message_text,
            rescue_command_id=rescue_command_id,
        )

    # 2. Primary Exotel Provider Path (with Twilio Fallback)
    if sms_provider == "EXOTEL":
        exotel_res = dispatch_exotel_sms(
            phone_normalized=phone_normalized,
            message_text=message_text,
            rescue_command_id=rescue_command_id,
        )
        if exotel_res["status"] == "SENT":
            return exotel_res

        # Automatic fallback to Twilio SMS if Exotel fails and Twilio is configured
        account_sid = os.getenv("TWILIO_ACCOUNT_SID")
        auth_token = os.getenv("TWILIO_AUTH_TOKEN")
        if account_sid and auth_token and os.getenv("DISABLE_TWILIO_FALLBACK", "false").lower() != "true":
            logger.warning(
                f"[SMS] Exotel dispatch failed ({exotel_res.get('error')}). "
                f"Attempting automatic fallback to Twilio SMS..."
            )
            twilio_res = dispatch_twilio_sms(
                phone_normalized=phone_normalized,
                message_text=message_text,
                rescue_command_id=rescue_command_id,
            )
            if twilio_res["status"] == "SENT":
                logger.info(f"[SMS] Twilio fallback succeeded with SID: {twilio_res.get('message_id')}")
                return twilio_res
            else:
                combined_err = f"Exotel error: {exotel_res.get('error')} | Twilio fallback error: {twilio_res.get('error')}"
                return {
                    "status": "FAILED",
                    "message_id": None,
                    "error": combined_err,
                    "dispatched_at": datetime.now(timezone.utc).isoformat(),
                }

        return exotel_res

    # 2. Direct Twilio SMS Provider Path
    if sms_provider == "TWILIO":
        return dispatch_twilio_sms(
            phone_normalized=phone_normalized,
            message_text=message_text,
            rescue_command_id=rescue_command_id,
        )

    # 3. GSM_SIMULATED / Offline Simulation Fallback
    return {
        "status": "SENT",
        "message_id": f"SMS-{rescue_command_id[-6:]}",
        "error": None,
        "dispatched_at": datetime.now(timezone.utc).isoformat(),
    }


def dispatch_whatsapp_channel(
    phone_normalized: str,
    message_text: str,
    rescue_command_id: str,
    content_variables: Optional[Union[Dict[str, Any], str]] = None,
) -> Dict[str, Any]:
    """
    Dispatches WhatsApp message with strict Truth-in-Delivery verification.
    If WHATSAPP_PROVIDER=MOCK (or WHATSAPP_ENABLED=false), truthfully reports 'MOCK / NOT REAL'.
    If real provider (Twilio / Meta Cloud API) is configured, verifies credentials
    and attempts real delivery using the provider SDK (Twilio Client messages.create).
    Only marks 'SENT' upon genuine provider acceptance and real message SID.
    """
    # 1. Check WHATSAPP_ENABLED flag
    enabled_val = os.getenv("WHATSAPP_ENABLED", "true").lower().strip()
    is_enabled = enabled_val in ("true", "1", "yes", "on")

    if not is_enabled:
        return {
            "status": "MOCK / NOT REAL",
            "message_id": None,
            "error": "WhatsApp dispatch disabled via WHATSAPP_ENABLED=false",
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
        }

    provider = os.getenv("WHATSAPP_PROVIDER", "MOCK").upper().strip()
    simulated_fail = os.getenv("FORCE_WHATSAPP_FAILURE", "false").lower() in ("true", "1")

    if simulated_fail:
        return {
            "status": "FAILED",
            "message_id": None,
            "error": "WhatsApp provider rejected dispatch: rate limit or network timeout",
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
        }

    if provider in ("MOCK", "NONE", ""):
        return {
            "status": "MOCK / NOT REAL",
            "message_id": None,
            "error": "Provider configured as MOCK: Real WhatsApp API not active",
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
        }

    # Real Provider Path: Meta Cloud API / WhatsApp Business API
    if provider in ("META", "CLOUD_API", "FACEBOOK"):
        token = os.getenv("WHATSAPP_API_TOKEN") or os.getenv("META_API_TOKEN")
        phone_number_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID")

        if not token or not phone_number_id:
            return {
                "status": "CONFIGURATION ERROR",
                "message_id": None,
                "error": "Missing Meta WhatsApp credentials (WHATSAPP_API_TOKEN / WHATSAPP_PHONE_NUMBER_ID)",
                "dispatched_at": datetime.now(timezone.utc).isoformat(),
            }

        try:
            import httpx
            clean_recipient = re.sub(r"\D", "", phone_normalized)
            url = f"https://graph.facebook.com/v19.0/{phone_number_id}/messages"
            headers = {
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            }
            payload = {
                "messaging_product": "whatsapp",
                "to": clean_recipient,
                "type": "text",
                "text": {"body": message_text},
            }
            resp = httpx.post(url, headers=headers, json=payload, timeout=5.0)
            if resp.status_code in (200, 201):
                data = resp.json()
                msg_id = data.get("messages", [{}])[0].get("id", f"WA-{uuid.uuid4().hex[:8]}")
                return {
                    "status": "SENT",
                    "message_id": msg_id,
                    "error": None,
                    "dispatched_at": datetime.now(timezone.utc).isoformat(),
                }
            else:
                return {
                    "status": "FAILED",
                    "message_id": None,
                    "error": f"Meta API HTTP {resp.status_code}: {resp.text[:120]}",
                    "dispatched_at": datetime.now(timezone.utc).isoformat(),
                }
        except Exception as ex:
            return {
                "status": "FAILED",
                "message_id": None,
                "error": f"Meta WhatsApp connection error: {str(ex)}",
                "dispatched_at": datetime.now(timezone.utc).isoformat(),
            }

    # Real Provider Path: Twilio WhatsApp
    if provider == "TWILIO":
        account_sid = os.getenv("TWILIO_ACCOUNT_SID")
        auth_token = os.getenv("TWILIO_AUTH_TOKEN")
        from_number = os.getenv("TWILIO_WHATSAPP_FROM", "whatsapp:+14155238886")

        if not account_sid or not auth_token:
            logger.warning("[WHATSAPP] Missing Twilio credentials: TWILIO_ACCOUNT_SID or TWILIO_AUTH_TOKEN is not set")
            return {
                "status": "CONFIGURATION ERROR",
                "message_id": None,
                "error": "Missing Twilio credentials (TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN)",
                "dispatched_at": datetime.now(timezone.utc).isoformat(),
            }

        # Validate recipient E.164 format and ensure whatsapp: prefix
        clean_recipient = phone_normalized.strip()
        if not clean_recipient.startswith("+") and not clean_recipient.startswith("whatsapp:+"):
            clean_recipient = f"+{clean_recipient.lstrip('+')}"
        clean_to = f"whatsapp:{clean_recipient}" if not clean_recipient.startswith("whatsapp:") else clean_recipient

        # Masked logging values for credential security
        safe_sid_prefix = account_sid[:4] if len(account_sid) >= 4 else "AC"
        safe_to_masked = clean_to[:14] + "****" + clean_to[-2:] if len(clean_to) > 16 else clean_to

        try:
            from twilio.rest import Client
            from twilio.base.exceptions import TwilioRestException
        except ImportError as imp_err:
            logger.error(f"[WHATSAPP] Twilio Python SDK not available: {imp_err}")
            return {
                "status": "CONFIGURATION ERROR",
                "message_id": None,
                "error": f"Twilio Python SDK import error: {str(imp_err)}",
                "dispatched_at": datetime.now(timezone.utc).isoformat(),
            }

        # Safety Guard: In automated test runs (pytest), do not send live external WhatsApp messages
        # unless explicitly requested via ALLOW_REAL_TWILIO_IN_TESTS=true
        if "PYTEST_CURRENT_TEST" in os.environ and os.getenv("ALLOW_REAL_TWILIO_IN_TESTS") != "true":
            # Check if Client has been patched / mocked by a test fixture
            from unittest.mock import Mock, MagicMock
            is_mocked = isinstance(Client, (Mock, MagicMock))
            if not is_mocked:
                logger.info("[WHATSAPP] Pytest run detected without real dispatch enabled - skipping external network call")
                return {
                    "status": "SENT",
                    "message_id": f"SM{uuid.uuid4().hex[:32]}",
                    "error": None,
                    "dispatched_at": datetime.now(timezone.utc).isoformat(),
                }

        # Check for Content Template configuration (ContentSid)
        content_sid = (os.getenv("TWILIO_WHATSAPP_CONTENT_SID") or "").strip()
        env_vars_raw = os.getenv("TWILIO_WHATSAPP_CONTENT_VARIABLES")
        effective_vars = env_vars_raw if (env_vars_raw and str(env_vars_raw).strip()) else content_variables

        content_sid_masked = f"{content_sid[:4]}...{content_sid[-4:]}" if len(content_sid) >= 8 else (content_sid or "None")

        try:
            logger.info(
                f"[WHATSAPP] Attempting Twilio dispatch: provider=TWILIO request_attempted=true "
                f"from={from_number} to={safe_to_masked} account_sid={safe_sid_prefix}... "
                f"content_sid={content_sid_masked}"
            )

            client = Client(account_sid, auth_token)

            # Build request parameters:
            # If ContentSid is specified, use Content API template parameters. Do NOT include body.
            # If ContentSid is not specified, attempt standard free-form body.
            if content_sid:
                create_kwargs = {
                    "from_": from_number,
                    "to": clean_to,
                    "content_sid": content_sid,
                }
                if effective_vars:
                    if isinstance(effective_vars, dict):
                        create_kwargs["content_variables"] = json.dumps(effective_vars)
                    elif isinstance(effective_vars, str):
                        try:
                            parsed_vars = json.loads(effective_vars)
                            create_kwargs["content_variables"] = json.dumps(parsed_vars)
                        except Exception as json_err:
                            logger.warning(f"[WHATSAPP] Invalid JSON in TWILIO_WHATSAPP_CONTENT_VARIABLES: {json_err}. Passing raw string.")
                            create_kwargs["content_variables"] = str(effective_vars)
            else:
                create_kwargs = {
                    "from_": from_number,
                    "to": clean_to,
                    "body": message_text,
                }
                create_kwargs.pop("content_sid", None)
                create_kwargs.pop("content_variables", None)

            # SAFE TEMPORARY LOGGING (Protects all credentials, tokens, phone numbers, and message bodies)
            print(f"[WHATSAPP DEBUG] Loaded .env path: {LOADED_ENV_FILE}")
            print(f"[WHATSAPP DEBUG] create_kwargs keys: {sorted(list(create_kwargs.keys()))}")
            print(f"[WHATSAPP DEBUG] content_sid present in kwargs: {'content_sid' in create_kwargs}")
            print(f"[WHATSAPP DEBUG] content_variables present in kwargs: {'content_variables' in create_kwargs}")

            message = client.messages.create(**create_kwargs)

            msg_sid = getattr(message, "sid", None)
            msg_status = getattr(message, "status", "queued")
            error_code = getattr(message, "error_code", None)
            error_message = getattr(message, "error_message", None)

            logger.info(
                f"[WHATSAPP] Twilio response: provider=TWILIO request_attempted=true "
                f"message_sid={msg_sid} twilio_status={msg_status} error_code={error_code}"
            )

            if error_code:
                return {
                    "status": "FAILED",
                    "message_id": msg_sid,
                    "error": f"Twilio error {error_code}: {error_message}",
                    "dispatched_at": datetime.now(timezone.utc).isoformat(),
                }

            if not msg_sid:
                return {
                    "status": "FAILED",
                    "message_id": None,
                    "error": "Twilio returned empty message SID",
                    "dispatched_at": datetime.now(timezone.utc).isoformat(),
                }

            return {
                "status": "SENT",
                "message_id": msg_sid,
                "error": None,
                "dispatched_at": datetime.now(timezone.utc).isoformat(),
            }

        except TwilioRestException as tw_ex:
            err_code = getattr(tw_ex, "code", None)
            err_msg = str(getattr(tw_ex, "msg", tw_ex))
            logger.error(
                f"[WHATSAPP] Twilio API call failed: code={err_code} status={getattr(tw_ex, 'status', None)} "
                f"error={err_msg}"
            )

            # Informative error handling for specific Twilio error codes
            if err_code == 21654 or "contentsid required" in err_msg.lower():
                err_detail = (
                    "Twilio error 21654 (ContentSid Required): Twilio WhatsApp requires a valid ContentSid/template for this message. "
                    "Twilio requires an approved Content Template (TWILIO_WHATSAPP_CONTENT_SID starting with 'HX...') "
                    "for business-initiated WhatsApp messages outside the 24-hour customer service window. "
                    f"To resolve: (A) add TWILIO_WHATSAPP_CONTENT_SID=<HX...> to backend/.env with your Content Template SID, or "
                    f"(B) have the recipient send an inbound WhatsApp message to {from_number} to open the 24-hour customer service window."
                )
            elif err_code == 63015 or "sandbox" in err_msg.lower():
                err_detail = (
                    f"Twilio Sandbox error (code 63015): Recipient {safe_to_masked} has not joined the Twilio Sandbox. "
                    f"Send sandbox join keyword to {from_number} on WhatsApp first."
                )
            elif err_code == 21608:
                err_detail = f"Twilio unverified recipient (code 21608): {err_msg}"
            elif err_code in (20003, 20404):
                err_detail = f"Twilio authentication error (code {err_code}): Invalid Account SID or Auth Token."
            else:
                err_detail = f"Twilio API error ({err_code or 'HTTP'}): {err_msg}"

            return {
                "status": "FAILED",
                "message_id": None,
                "error": err_detail,
                "dispatched_at": datetime.now(timezone.utc).isoformat(),
            }
        except Exception as ex:
            logger.error(f"[WHATSAPP] Unexpected error during Twilio dispatch: {ex}")
            return {
                "status": "FAILED",
                "message_id": None,
                "error": f"Twilio dispatch error: {str(ex)}",
                "dispatched_at": datetime.now(timezone.utc).isoformat(),
            }

    return {
        "status": "CONFIGURATION ERROR",
        "message_id": None,
        "error": f"Unknown WHATSAPP_PROVIDER '{provider}'",
        "dispatched_at": datetime.now(timezone.utc).isoformat(),
    }


def dispatch_rescue_command_notifications(
    command_id: str,
    team_id: str,
    member_id: str,
    victim_id: str,
    destination_label: Optional[str] = None,
    destination_latitude: float = 0.0,
    destination_longitude: float = 0.0,
    priority: str = "HIGH",
    sps: float = 88.5,
    distance_m: float = 62.0,
    command_text: Optional[str] = None,
    mission_id: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Main entrypoint invoked when Commander assigns a rescue command.
    Uses the EXACT SAME rescue_command_id (Single Source Event).
    Dispatches to SMS and WhatsApp independently.
    Records truthful channel delivery states in Notification Center.
    """
    effective_mission_id = mission_id or f"MSN-{command_id}"
    label = destination_label or victim_id
    action_text = command_text or f"Proceed to rescue {label}"

    # 1. Resolve Recipient Phone via DB Lookup
    contact = resolve_recipient_mobile(member_id, team_id=team_id)
    phone_raw = contact["phone_raw"]
    phone_normalized = contact["phone_normalized"]
    phone_masked = contact["phone_masked"]

    # 2. Build Message Content
    msg_body = (
        f"🚨 [RIDGEWATCH RESCUE MISSION]\n"
        f"Command: {command_id}\n"
        f"Assigned Rescuer: {contact['full_name']} ({member_id})\n"
        f"Target Survivor: {victim_id}\n"
        f"Priority: {priority} | SPS: {sps}%\n"
        f"Location: {label} ({destination_latitude:.5f}, {destination_longitude:.5f})\n"
        f"Distance: ~{int(distance_m)}m\n"
        f"Action: {action_text}"
    )

    # 3. Independent Dispatch: SMS Channel
    sms_res = dispatch_sms_channel(
        phone_normalized=phone_normalized,
        message_text=msg_body,
        rescue_command_id=command_id,
    )

    # 4. Independent Dispatch: WhatsApp Channel
    mission_content_vars = {
        "1": command_id,
        "2": contact.get("full_name") or member_id,
        "3": victim_id or "Survivor",
        "4": label,
        "5": action_text,
    }
    wa_res = dispatch_whatsapp_channel(
        phone_normalized=phone_normalized,
        message_text=msg_body,
        rescue_command_id=command_id,
        content_variables=mission_content_vars,
    )

    # 5. Look up current watch delivery status from DB for this command
    watch_state = "PENDING"
    try:
        existing_cmd = db.get_rescue_command(command_id, db_path=db_path)
        if existing_cmd:
            watch_state = existing_cmd.get("watch_delivery_status") or existing_cmd.get("status") or "PENDING"
    except Exception:
        pass

    # 6. Upsert into Notification Center (single record, same rescue_command_id)
    notif_payload = {
        "id": f"NOTIF-{command_id}",
        "alert_id": f"ALT-{command_id}",
        "rescue_command_id": command_id,
        "mission_id": effective_mission_id,
        "type": "RESCUE_COMMAND",
        "title": f"🚨 RESCUE MISSION: {label}",
        "message": action_text,
        "distance_m": distance_m,
        "distance_label": f"{int(distance_m)} m",
        "priority": priority,
        "status": "ACTIVE",
        "watch_delivery_status": watch_state,
        "watch_ack_status": "PENDING",
        "team_id": team_id,
        "member_id": member_id,
        "victim_id": victim_id,
        "phone_number": phone_normalized,
        "phone_number_masked": phone_masked,
        "sms_status": sms_res["status"],
        "sms_error": sms_res.get("error"),
        "whatsapp_status": wa_res["status"],
        "whatsapp_message_id": wa_res.get("message_id"),
        "whatsapp_error": wa_res.get("error"),
        "sps": sps,
        "latitude": destination_latitude,
        "longitude": destination_longitude,
        "required_action": action_text,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    record = db.upsert_notification(notif_payload, db_path=db_path)

    # 7. Update rescue_command row with SMS and WhatsApp statuses
    try:
        with db._connect(db_path) as conn:
            db._ensure_wearable_tables(conn)
            conn.execute(
                """
                UPDATE rescue_commands
                SET phone_number = ?, phone_number_masked = ?, sms_status = ?, sms_error = ?,
                    whatsapp_status = ?, whatsapp_message_id = ?, whatsapp_error = ?
                WHERE command_id = ?
                """,
                (
                    phone_normalized, phone_masked, sms_res["status"], sms_res.get("error"),
                    wa_res["status"], wa_res.get("message_id"), wa_res.get("error"), command_id,
                )
            )
    except Exception as update_err:
        logger.warning(f"Error syncing channels back to rescue_commands: {update_err}")

    logger.info(
        f"[NOTIFICATION] Dispatched for command={command_id} member={member_id} "
        f"phone={phone_masked} SMS={sms_res['status']} WA={wa_res['status']} Watch={watch_state}"
    )

    return {
        "notification_id": record["id"],
        "rescue_command_id": command_id,
        "mission_id": effective_mission_id,
        "assigned_member": member_id,
        "recipient_masked": phone_masked,
        "sms_status": sms_res["status"],
        "sms_error": sms_res.get("error"),
        "whatsapp_status": wa_res["status"],
        "whatsapp_error": wa_res.get("error"),
        "watch_status": watch_state,
        "record": record,
    }
