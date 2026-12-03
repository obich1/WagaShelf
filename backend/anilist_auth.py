"""Connecting a WagaShelf account to an AniList account with OAuth (#37, ADR 008).

AniList's "authorization code" flow, in the steps this file covers:
  1. authorize_url(): where to send the person so they can click "Authorize" on AniList.
  2. exchange_code(): after they do, AniList sends back a one-time `code`; the backend trades it
     (with the client secret, which only the server knows) for the access token.
  3. fetch_viewer(): asks AniList who owns that token.

Nothing here logs or returns the code, the secret or the token inside an error message: they are
credentials. Docs: https://anilist.gitbook.io/anilist-apiv2-docs/docs/guide/auth/authorization-code
"""

import os
from datetime import datetime, timezone
from urllib.parse import urlencode

import httpx
import jwt

from sources.anilist import URL as GRAPHQL_URL

AUTHORIZE_URL = "https://anilist.co/api/v2/oauth/authorize"
TOKEN_URL = "https://anilist.co/api/v2/oauth/token"
# Connecting happens once and the person is waiting, so this is more patient than catalogue search.
TIMEOUT = httpx.Timeout(10.0, connect=3.0)


class NotConfigured(Exception):
    """ANILIST_CLIENT_ID, ANILIST_CLIENT_SECRET or ANILIST_REDIRECT_URI isn't set."""


class ConnectionFailed(Exception):
    """AniList couldn't be reached, or refused the code or the token."""


def _setting(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise NotConfigured(f"{name} isn't set")
    return value


def authorize_url(state: str) -> str:
    """The AniList page where the person allows WagaShelf. `state` comes back unchanged."""
    query = urlencode(
        {
            "client_id": _setting("ANILIST_CLIENT_ID"),
            "redirect_uri": _setting("ANILIST_REDIRECT_URI"),
            "response_type": "code",
            "state": state,
        }
    )
    return f"{AUTHORIZE_URL}?{query}"


def exchange_code(code: str) -> str:
    """Trade the one-time code for the access token."""
    body = {
        "grant_type": "authorization_code",
        "client_id": _setting("ANILIST_CLIENT_ID"),
        "client_secret": _setting("ANILIST_CLIENT_SECRET"),
        "redirect_uri": _setting("ANILIST_REDIRECT_URI"),
        "code": code,
    }
    try:
        response = httpx.post(TOKEN_URL, json=body, headers={"Accept": "application/json"}, timeout=TIMEOUT)
    except httpx.HTTPError as error:
        # Only the kind of error, never its text: it could contain the request.
        raise ConnectionFailed(f"Couldn't reach AniList ({type(error).__name__})") from None
    if response.status_code != 200:
        raise ConnectionFailed(f"AniList refused the code (status {response.status_code})")
    try:
        token = response.json().get("access_token")
    except ValueError:
        token = None
    if not isinstance(token, str) or not token:
        raise ConnectionFailed("AniList's answer had no access token")
    return token


def fetch_viewer(token: str) -> tuple[int, str]:
    """The AniList account (id, name) that this token belongs to."""
    try:
        response = httpx.post(
            GRAPHQL_URL,
            json={"query": "query { Viewer { id name } }"},
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=TIMEOUT,
        )
    except httpx.HTTPError as error:
        raise ConnectionFailed(f"Couldn't reach AniList ({type(error).__name__})") from None
    if response.status_code != 200:
        raise ConnectionFailed(f"AniList refused the token (status {response.status_code})")
    try:
        viewer = response.json()["data"]["Viewer"]
        return int(viewer["id"]), str(viewer["name"])
    except (ValueError, KeyError, TypeError):
        raise ConnectionFailed("AniList's answer didn't say who the token belongs to") from None


def token_expiry(token: str) -> datetime | None:
    """When the token stops working, or None if it doesn't say.

    AniList's tokens are JWTs that carry their own expiry date (its docs say so but not how long they
    last), so it's read from the token. Nothing is verified here: AniList is the one who decides
    whether the token works. We only want the date, to show "reconnect" before things start failing.
    """
    try:
        claims = jwt.decode(token, options={"verify_signature": False})
        return datetime.fromtimestamp(float(claims["exp"]), tz=timezone.utc)
    except (jwt.PyJWTError, KeyError, TypeError, ValueError, OverflowError, OSError):
        return None
