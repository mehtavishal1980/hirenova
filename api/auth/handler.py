"""
Google OAuth 2.0 handler for HireNova.

Routes:
    GET  /auth/google/connect   — Build and return the Google OAuth consent URL
    GET  /auth/google/callback  — Exchange code for tokens, save to DynamoDB, close popup

The popup flow:
    1. Frontend calls /connect → gets auth_url
    2. Frontend opens auth_url in a small popup window
    3. User consents → Google redirects to /callback?code=...&state=user_id:scope_type
    4. This handler exchanges the code, saves tokens, returns HTML that
       posts an 'oauth_result' message to window.opener and closes itself.
"""
import base64
import hashlib
import json
import logging
import os
import secrets
from typing import Optional

import boto3
from google_auth_oauthlib.flow import Flow

# Google normalizes "email" → "https://www.googleapis.com/auth/userinfo.email"
# in the token response. Relax scope validation so this doesn't raise.
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")

logger = logging.getLogger(__name__)

STAGE = os.environ.get("STAGE", "dev")
TOKENS_TABLE = os.environ.get("USER_TOKENS_TABLE", f"hirenova-{STAGE}-tokens")
SECRETS_ARN = os.environ.get("SECRETS_ARN", "")
# Optional override — set to the API Gateway base URL in the Lambda env so the
# redirect URI is stable and always matches Google Cloud Console.
# e.g. "https://dl5x6x1tdk.execute-api.us-east-1.amazonaws.com/dev"
OAUTH_REDIRECT_BASE_URL = os.environ.get("OAUTH_REDIRECT_BASE_URL", "")

# Gmail scopes needed for all agent operations
GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",   # read + mark as read
    "https://www.googleapis.com/auth/gmail.compose",  # create drafts
    "openid",
    "email",
]

CALENDAR_SCOPES = [
    "https://www.googleapis.com/auth/calendar.readonly",
]

_secrets_cache: Optional[dict] = None


def _load_secrets() -> dict:
    global _secrets_cache
    if _secrets_cache:
        return _secrets_cache
    sm = boto3.client("secretsmanager")
    resp = sm.get_secret_value(SecretId=SECRETS_ARN)
    _secrets_cache = json.loads(resp["SecretString"])
    return _secrets_cache


def _callback_url(event: dict) -> str:
    # Prefer the explicit env var (set to API Gateway base URL during deploy)
    if OAUTH_REDIRECT_BASE_URL:
        return f"{OAUTH_REDIRECT_BASE_URL.rstrip('/')}/auth/google/callback"
    # Fall back to deriving it from the request context
    ctx = event.get("requestContext", {})
    domain = ctx.get("domainName", "")
    stage = ctx.get("stage", STAGE)
    return f"https://{domain}/{stage}/auth/google/callback"


def _pkce_pair() -> tuple[str, str]:
    """Return (code_verifier, code_challenge) for PKCE."""
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()
    ).rstrip(b"=").decode()
    return verifier, challenge


def _build_flow(scopes: list, callback_url: str) -> Flow:
    secrets = _load_secrets()
    client_config = {
        "web": {
            "client_id": secrets["GOOGLE_CLIENT_ID"],
            "client_secret": secrets["GOOGLE_CLIENT_SECRET"],
            "redirect_uris": [callback_url],
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }
    return Flow.from_client_config(client_config, scopes=scopes, redirect_uri=callback_url)


def _cors() -> dict:
    return {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Headers": "Content-Type,Authorization",
        "Access-Control-Allow-Methods": "GET,OPTIONS",
    }


# ── /auth/google/connect ─────────────────────────────────────────────────────

def handle_connect(event: dict) -> dict:
    """Return {auth_url} for the frontend to open in a popup."""
    claims = event.get("requestContext", {}).get("authorizer", {}).get("claims", {})
    user_id = claims.get("sub", "")
    if not user_id:
        return {"statusCode": 401, "headers": _cors(), "body": json.dumps({"error": "Unauthorized"})}

    qs = event.get("queryStringParameters") or {}
    include_calendar = qs.get("include_calendar", "false").lower() == "true"

    scopes = GMAIL_SCOPES.copy()
    scope_key = "gmail"
    if include_calendar:
        scopes += CALENDAR_SCOPES
        scope_key = "calendar"

    code_verifier, code_challenge = _pkce_pair()
    flow = _build_flow(scopes, _callback_url(event))
    auth_url, state = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="false",
        state=f"{user_id}:{scope_key}:{code_verifier}",
        prompt="consent",  # Always request refresh_token
        code_challenge=code_challenge,
        code_challenge_method="S256",
    )

    return {
        "statusCode": 200,
        "headers": _cors(),
        "body": json.dumps({"auth_url": auth_url, "state": state}),
    }


# ── /auth/google/callback ─────────────────────────────────────────────────────

def handle_callback(event: dict) -> dict:
    """Exchange OAuth code → tokens, save to DynamoDB, return popup-close HTML."""
    qs = event.get("queryStringParameters") or {}
    code = qs.get("code")
    state = qs.get("state", "")
    error = qs.get("error")

    if error or not code:
        return _popup_html(success=False, provider="google", error=error or "missing_code")

    # state = "user_id:scope_key:code_verifier"
    parts = state.split(":", 2)
    user_id = parts[0] if parts else ""
    scope_key = parts[1] if len(parts) > 1 else "gmail"
    code_verifier = parts[2] if len(parts) > 2 else None

    if not user_id:
        return _popup_html(success=False, provider="google", error="invalid_state")

    scopes = GMAIL_SCOPES.copy()
    if scope_key == "calendar":
        scopes += CALENDAR_SCOPES

    try:
        flow = _build_flow(scopes, _callback_url(event))
        fetch_kwargs = {"code": code}
        if code_verifier:
            fetch_kwargs["code_verifier"] = code_verifier
        flow.fetch_token(**fetch_kwargs)
        creds = flow.credentials

        token_record = {
            "token": creds.token,
            "refresh_token": creds.refresh_token,
            "token_uri": creds.token_uri,
            "client_id": creds.client_id,
            "client_secret": creds.client_secret,
            "scopes": list(creds.scopes or []),
        }

        ddb = boto3.resource("dynamodb")
        table = ddb.Table(TOKENS_TABLE)

        # Always save/overwrite the gmail token entry
        table.put_item(Item={"user_id": user_id, "provider": "google", "tokens": token_record})

        provider_out = "google"
        if scope_key == "calendar":
            # Also store a calendar-specific entry so agents can find it by provider name
            table.put_item(Item={"user_id": user_id, "provider": "google_calendar", "tokens": token_record})
            provider_out = "google_calendar"

        logger.info("[Auth] Saved %s tokens for user %s", provider_out, user_id)
        return _popup_html(success=True, provider=provider_out)

    except Exception as exc:
        logger.exception("[Auth] Callback exchange failed: %s", exc)
        return _popup_html(success=False, provider="google", error="exchange_failed")


def _popup_html(success: bool, provider: str, error: str = "") -> dict:
    """HTML page that posts an oauth_result message to the opener then self-closes."""
    payload = json.dumps({
        "type": "oauth_result",
        "success": success,
        "provider": provider,
        "error": error,
    })
    status_text = "Connected! Closing…" if success else "Connection failed. Closing…"
    html = f"""<!DOCTYPE html>
<html>
<head><title>Connecting…</title></head>
<body style="background:#0a0a0f;color:#e8e8f0;font-family:sans-serif;
             display:flex;align-items:center;justify-content:center;
             height:100vh;margin:0;font-size:14px;">
  <p>{status_text}</p>
  <script>
    try {{ window.opener.postMessage({payload}, '*'); }} catch(e) {{}}
    setTimeout(function() {{ window.close(); }}, 900);
  </script>
</body>
</html>"""
    return {"statusCode": 200, "headers": {"Content-Type": "text/html"}, "body": html}


# ── Entry point ───────────────────────────────────────────────────────────────

def handler(event: dict, context) -> dict:
    method = event.get("httpMethod", "GET")
    path = event.get("path", "")

    if method == "OPTIONS":
        return {"statusCode": 200, "headers": _cors(), "body": ""}

    if path.endswith("/connect"):
        return handle_connect(event)
    if path.endswith("/callback"):
        return handle_callback(event)

    return {"statusCode": 404, "headers": _cors(), "body": json.dumps({"error": "Not found"})}
