"""Connecting the signed-in user's AniList account (#37, ADR 008).

  POST   /anilist/connect     start: returns the AniList page to send the person to
  GET    /anilist/callback    where AniList sends the browser back to (no sign-in header here)
  GET    /anilist/connection  is this user connected, and as whom (never returns the token)
  DELETE /anilist/connection  forget the connection (deletes our copy of the token)

The callback is a plain browser redirect, so it can't carry the Clerk token. It finds out who is
connecting from `state`: a value /connect made (an encrypted, 10-minute-old-at-most copy of the user
id) that AniList returns unchanged. Nobody without the server's key can make or alter one.
"""

import logging
import os
from datetime import timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import RedirectResponse
from sqlmodel import Session

import anilist_auth
import crypto
from auth import CurrentUser
from database import get_session
from models import AniListConnection, AniListConnectionRead, User, utc_now

router = APIRouter(prefix="/anilist", tags=["anilist"])
logger = logging.getLogger(__name__)

SessionDep = Annotated[Session, Depends(get_session)]

STATE_PURPOSE = "anilist-state"
TOKEN_PURPOSE = "anilist-token"
STATE_MAX_AGE_SECONDS = 600  # the person has 10 minutes to click Authorize


def settings_url(result: str) -> str:
    """Where the browser goes when the flow ends: the app's Settings page, told how it went.

    Built from our own configuration and a fixed set of results, never from the request, so the
    callback can't be used to send people to another website.
    """
    app = os.getenv("FRONTEND_ORIGINS", "http://localhost:5173").split(",")[0].strip().rstrip("/")
    return f"{app}/#/settings?anilist={result}"


def finish(result: str) -> RedirectResponse:
    return RedirectResponse(settings_url(result), status_code=302)


@router.post("/connect")
def connect(user: CurrentUser) -> dict:
    """Start connecting: give the frontend the AniList page to open."""
    try:
        state = crypto.encrypt(user.id, STATE_PURPOSE)
        return {"url": anilist_auth.authorize_url(state)}
    except (anilist_auth.NotConfigured, crypto.EncryptionNotConfigured):
        raise HTTPException(status_code=503, detail="Connecting AniList isn't set up on the server")


@router.get("/callback")
def callback(
    session: SessionDep,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
):
    """AniList sends the browser here after the person answers. Always ends with a redirect to the
    Settings page, because the person is looking at a browser tab, not at JSON."""
    if error:  # for example access_denied: they pressed "Cancel" on AniList
        return finish("denied")

    user_id = crypto.decrypt(state, STATE_PURPOSE, STATE_MAX_AGE_SECONDS) if state else None
    if not code or user_id is None or session.get(User, user_id) is None:
        return finish("error")

    try:
        token = anilist_auth.exchange_code(code)
        anilist_id, anilist_name = anilist_auth.fetch_viewer(token)
        encrypted = crypto.encrypt(token, TOKEN_PURPOSE)
    except (anilist_auth.ConnectionFailed, anilist_auth.NotConfigured, crypto.EncryptionNotConfigured) as problem:
        logger.warning("AniList connection failed: %s", problem)  # messages never contain credentials
        return finish("error")

    # One connection per user: connecting again replaces it.
    connection = session.get(AniListConnection, user_id)
    if connection is None:
        connection = AniListConnection(
            user_id=user_id, anilist_id=anilist_id, anilist_name=anilist_name, token_encrypted=encrypted
        )
    connection.anilist_id = anilist_id
    connection.anilist_name = anilist_name
    connection.token_encrypted = encrypted
    connection.expires_at = anilist_auth.token_expiry(token)
    connection.connected_at = utc_now()
    session.add(connection)
    session.commit()
    return finish("connected")


@router.get("/connection", response_model=AniListConnectionRead)
def get_connection(user: CurrentUser, session: SessionDep):
    connection = session.get(AniListConnection, user.id)
    if connection is None:
        return AniListConnectionRead(connected=False)

    expires_at = connection.expires_at
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)  # SQLite hands back times without a zone
    return AniListConnectionRead(
        connected=True,
        anilist_id=connection.anilist_id,
        anilist_name=connection.anilist_name,
        connected_at=connection.connected_at,
        expires_at=expires_at,
        expired=expires_at is not None and expires_at <= utc_now(),
    )


@router.delete("/connection", status_code=204)
def disconnect(user: CurrentUser, session: SessionDep) -> Response:
    """Delete our copy of the token. (AniList can't be told to cancel it: the person can also
    remove WagaShelf under AniList > Settings > Apps.) Safe to call when nothing is connected."""
    connection = session.get(AniListConnection, user.id)
    if connection is not None:
        session.delete(connection)
        session.commit()
    return Response(status_code=204)
