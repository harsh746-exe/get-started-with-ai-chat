from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass
from typing import Any, Dict, Optional

from fastapi import HTTPException, Request, status


@dataclass
class AuthenticatedUser:
    user_id: str
    email: str
    name: str


def _decode_client_principal(raw_header: str) -> Dict[str, Any]:
    padded = raw_header + "=" * (-len(raw_header) % 4)
    decoded = base64.b64decode(padded)
    return json.loads(decoded)


def _claim_value(claims: list[dict[str, Any]], keys: list[str]) -> Optional[str]:
    key_set = {k.lower() for k in keys}
    for claim in claims:
        claim_type = str(claim.get("typ", "")).lower()
        if claim_type in key_set:
            value = claim.get("val")
            if value:
                return str(value)
    return None


def resolve_authenticated_user(request: Request) -> AuthenticatedUser:
    """
    Resolve the authenticated user from Azure platform auth headers.

    In local development (without platform auth), fallback to DEV_USER_ID/DEV_USER_EMAIL.
    """
    raw = request.headers.get("X-MS-CLIENT-PRINCIPAL")
    if raw:
        try:
            decoded = _decode_client_principal(raw)
            claims = decoded.get("claims", [])
            user_id = _claim_value(
                claims,
                [
                    "http://schemas.microsoft.com/identity/claims/objectidentifier",
                    "oid",
                    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier",
                    "nameidentifier",
                ],
            )
            email = _claim_value(
                claims,
                [
                    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress",
                    "preferred_username",
                    "upn",
                    "email",
                ],
            )
            name = _claim_value(
                claims,
                [
                    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name",
                    "name",
                ],
            )
            if not user_id:
                raise ValueError("Could not resolve user id claim")
            return AuthenticatedUser(
                user_id=user_id,
                email=email or f"{user_id}@unknown.local",
                name=name or email or user_id,
            )
        except Exception as exc:  # pragma: no cover - defensive path
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"Invalid platform auth headers: {exc}",
            )

    dev_user_id = os.getenv("DEV_USER_ID")
    dev_user_email = os.getenv("DEV_USER_EMAIL")
    if dev_user_id:
        return AuthenticatedUser(
            user_id=dev_user_id,
            email=dev_user_email or f"{dev_user_id}@local.dev",
            name=dev_user_email or dev_user_id,
        )

    if not os.getenv("RUNNING_IN_PRODUCTION"):
        return AuthenticatedUser(
            user_id="local-dev-user",
            email=dev_user_email or "local-dev-user@local.dev",
            name=dev_user_email or "Local Dev User",
        )

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Unable to resolve authenticated user.",
    )
