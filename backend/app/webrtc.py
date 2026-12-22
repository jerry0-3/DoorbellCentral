"""LiveKit SFU JWT token generator and webhook signature verifier (100% LAN-only)."""

import base64
import hashlib
import hmac
import json
import time
import uuid
from typing import Any, Dict

import jwt


class LiveKitWebhookError(ValueError):
    """Raised when a LiveKit webhook request fails signature or body digest validation."""


class LiveKitService:
    """Generates short-lived LiveKit access tokens tied to FSM call leases."""

    def __init__(self, api_key: str, api_secret: str, ws_url: str) -> None:
        self.api_key = api_key
        self.api_secret = api_secret
        self.ws_url = ws_url

    def create_participant_token(
        self,
        *,
        room_name: str,
        identity: str,
        display_name: str,
        ttl_sec: int = 600,
        can_publish: bool = True,
        can_subscribe: bool = True,
    ) -> str:
        """Creates a standard LiveKit HS256 JWT granting scoped access to one call room."""
        now = int(time.time())
        payload: Dict[str, Any] = {
            "iss": self.api_key,
            "sub": identity,
            "name": display_name,
            "nbf": now - 5,
            "iat": now,
            "exp": now + max(30, ttl_sec),
            "jti": str(uuid.uuid4()),
            "video": {
                "roomJoin": True,
                "room": room_name,
                "canPublish": can_publish,
                "canSubscribe": can_subscribe,
                "canPublishData": True,
            },
        }
        return jwt.encode(payload, self.api_secret, algorithm="HS256")

    def verify_webhook(self, raw_body: bytes, auth_header: str) -> Dict[str, Any]:
        """Verifies LiveKit webhook JWT signature and SHA-256 body checksum."""
        token = auth_header.strip()
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        if not token:
            raise LiveKitWebhookError("Missing Authorization header")

        try:
            claims = jwt.decode(
                token,
                self.api_secret,
                algorithms=["HS256"],
                issuer=self.api_key,
                options={"verify_sub": False},
            )
        except jwt.PyJWTError as err:
            raise LiveKitWebhookError(f"Invalid webhook JWT: {err}") from err

        claimed_sha = claims.get("sha256")
        if not claimed_sha or not isinstance(claimed_sha, str):
            raise LiveKitWebhookError("Missing sha256 claim in webhook JWT")

        digest = hashlib.sha256(raw_body).digest()
        b64_std = base64.b64encode(digest).decode("ascii")
        b64_url = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
        hex_digest = digest.hex()

        claimed_trimmed = claimed_sha.rstrip("=")
        valid_digest = (
            hmac.compare_digest(claimed_sha, b64_std)
            or hmac.compare_digest(claimed_trimmed, b64_std.rstrip("="))
            or hmac.compare_digest(claimed_trimmed, b64_url)
            or hmac.compare_digest(claimed_sha.lower(), hex_digest)
        )
        if not valid_digest:
            raise LiveKitWebhookError("Webhook body SHA-256 mismatch")

        try:
            return json.loads(raw_body.decode("utf-8"))
        except Exception as err:
            raise LiveKitWebhookError(f"Malformed webhook JSON: {err}") from err
