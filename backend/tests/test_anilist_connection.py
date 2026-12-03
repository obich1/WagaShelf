"""Tests for connecting an AniList account (#37): the encryption, the OAuth helpers and the routes.

AniList itself is replaced with fakes, so these tests never use the network or a real account.
"""

import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.fernet import Fernet
from sqlmodel import select

import anilist_auth
import crypto
from models import AniListConnection

TOKEN = "fake-anilist-access-token"
APP = "https://app.example.test"


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    """The server's settings, as if Render had them."""
    monkeypatch.setenv("ANILIST_CLIENT_ID", "12345")
    monkeypatch.setenv("ANILIST_CLIENT_SECRET", "the-client-secret")
    monkeypatch.setenv("ANILIST_REDIRECT_URI", "https://api.example.test/anilist/callback")
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("FRONTEND_ORIGINS", f"{APP},http://other.example.test")


@pytest.fixture
def anilist_says(monkeypatch):
    """AniList accepts any code and says the token belongs to obi. Returns the codes it was given."""
    calls = []

    def exchange_code(code):
        calls.append(code)
        return TOKEN

    monkeypatch.setattr(anilist_auth, "exchange_code", exchange_code)
    monkeypatch.setattr(anilist_auth, "fetch_viewer", lambda token: (987654, "obi"))
    monkeypatch.setattr(anilist_auth, "token_expiry", lambda token: datetime.now(timezone.utc) + timedelta(days=300))
    return calls


def start(client):
    """Press "Connect": returns the state value AniList would hand back."""
    response = client.post("/anilist/connect")
    assert response.status_code == 200
    return parse_qs(urlparse(response.json()["url"]).query)["state"][0]


def callback(client, **params):
    return client.get("/anilist/callback", params=params, follow_redirects=False)


# --- Encryption -----------------------------------------------------------


def test_encrypted_text_is_unreadable_and_decrypts_back():
    secret = crypto.encrypt("hello", "p")
    assert "hello" not in secret
    assert crypto.decrypt(secret, "p") == "hello"


def test_a_value_made_for_one_purpose_is_refused_for_another():
    assert crypto.decrypt(crypto.encrypt("hello", "state"), "token") is None


def test_a_changed_or_foreign_value_is_refused(monkeypatch):
    secret = crypto.encrypt("hello", "p")
    assert crypto.decrypt(secret[:-3] + "AAA", "p") is None
    assert crypto.decrypt("not even encrypted", "p") is None
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    assert crypto.decrypt(secret, "p") is None  # another key


def test_an_old_value_is_refused(monkeypatch):
    secret = crypto.encrypt("hello", "p")
    real_time = time.time
    monkeypatch.setattr(time, "time", lambda: real_time() + 700)
    assert crypto.decrypt(secret, "p", max_age_seconds=600) is None
    assert crypto.decrypt(secret, "p") == "hello"  # no age limit asked for


@pytest.mark.parametrize("key", ["", "not-a-valid-key"])
def test_encrypting_without_a_valid_key_says_so(monkeypatch, key):
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", key)
    with pytest.raises(crypto.EncryptionNotConfigured):
        crypto.encrypt("hello", "p")


# --- Talking to AniList ---------------------------------------------------


def fake_post(monkeypatch, response=None, error=None):
    """Replace httpx.post; remembers the request it was given."""
    seen = {}

    def post(url, **kwargs):
        seen.update(url=url, **kwargs)
        if error:
            raise error
        return response

    monkeypatch.setattr(anilist_auth.httpx, "post", post)
    return seen


def reply(status, body):
    return httpx.Response(status, json=body, request=httpx.Request("POST", "https://anilist.co"))


def test_the_code_is_exchanged_with_the_documented_request(monkeypatch):
    seen = fake_post(monkeypatch, reply(200, {"access_token": TOKEN, "token_type": "Bearer"}))

    assert anilist_auth.exchange_code("the-code") == TOKEN
    assert seen["url"] == "https://anilist.co/api/v2/oauth/token"
    assert seen["json"] == {
        "grant_type": "authorization_code",
        "client_id": "12345",
        "client_secret": "the-client-secret",
        "redirect_uri": "https://api.example.test/anilist/callback",
        "code": "the-code",
    }


@pytest.mark.parametrize(
    "response",
    [reply(400, {"error": "invalid_request"}), reply(200, {"nothing": "useful"}), reply(200, {"access_token": ""})],
)
def test_a_refused_exchange_fails_without_leaking_credentials(monkeypatch, response):
    fake_post(monkeypatch, response)
    with pytest.raises(anilist_auth.ConnectionFailed) as problem:
        anilist_auth.exchange_code("the-code")
    assert "the-client-secret" not in str(problem.value)
    assert "the-code" not in str(problem.value)


def test_an_unreachable_anilist_fails_the_exchange(monkeypatch):
    fake_post(monkeypatch, error=httpx.ConnectTimeout("timed out, secret=the-client-secret"))
    with pytest.raises(anilist_auth.ConnectionFailed) as problem:
        anilist_auth.exchange_code("the-code")
    assert "the-client-secret" not in str(problem.value)


def test_the_viewer_is_asked_with_the_token_as_a_bearer(monkeypatch):
    seen = fake_post(monkeypatch, reply(200, {"data": {"Viewer": {"id": 987654, "name": "obi"}}}))

    assert anilist_auth.fetch_viewer(TOKEN) == (987654, "obi")
    assert seen["headers"]["Authorization"] == f"Bearer {TOKEN}"


def test_a_token_anilist_rejects_fails_the_viewer_lookup(monkeypatch):
    fake_post(monkeypatch, reply(401, {"errors": [{"message": "Invalid token"}]}))
    with pytest.raises(anilist_auth.ConnectionFailed):
        anilist_auth.fetch_viewer(TOKEN)


def test_the_expiry_is_read_from_the_token():
    exp = int(time.time()) + 1000
    token = jwt.encode({"exp": exp}, "any-key-that-is-long-enough-for-hs256-ok", algorithm="HS256")
    assert anilist_auth.token_expiry(token) == datetime.fromtimestamp(exp, tz=timezone.utc)


@pytest.mark.parametrize("token", ["not a jwt", jwt.encode({"sub": "1"}, "any-key-that-is-long-enough-for-hs256-ok", algorithm="HS256")])
def test_a_token_without_a_readable_expiry_has_none(token):
    assert anilist_auth.token_expiry(token) is None


# --- Starting the connection ----------------------------------------------


def test_connect_gives_the_anilist_authorize_page(sign_in):
    client = sign_in("user_a")

    url = urlparse(client.post("/anilist/connect").json()["url"])
    query = parse_qs(url.query)

    assert f"{url.scheme}://{url.netloc}{url.path}" == "https://anilist.co/api/v2/oauth/authorize"
    assert query["client_id"] == ["12345"]
    assert query["redirect_uri"] == ["https://api.example.test/anilist/callback"]
    assert query["response_type"] == ["code"]
    assert query["state"][0]
    assert "the-client-secret" not in url.query


def test_connect_needs_a_signed_in_user(client):
    assert client.post("/anilist/connect").status_code in (401, 503)


def test_connect_says_so_when_the_server_isnt_set_up(sign_in, monkeypatch):
    monkeypatch.delenv("ANILIST_CLIENT_ID")
    assert sign_in("user_a").post("/anilist/connect").status_code == 503


# --- The callback ---------------------------------------------------------


def test_a_good_callback_stores_the_encrypted_token_and_returns_to_settings(sign_in, session, anilist_says):
    client = sign_in("user_a")
    state = start(client)

    response = callback(client, code="the-code", state=state)

    assert response.status_code == 302
    assert response.headers["location"] == f"{APP}/#/settings?anilist=connected"
    assert anilist_says == ["the-code"]
    row = session.exec(select(AniListConnection)).one()
    assert (row.user_id, row.anilist_id, row.anilist_name) == ("user_a", 987654, "obi")
    assert TOKEN not in row.token_encrypted  # not stored readably
    assert crypto.decrypt(row.token_encrypted, "anilist-token") == TOKEN
    assert row.expires_at is not None


def test_a_forged_state_is_refused(sign_in, session, anilist_says):
    client = sign_in("user_a")
    start(client)  # makes the user

    response = callback(client, code="the-code", state="forged")

    assert response.headers["location"] == f"{APP}/#/settings?anilist=error"
    assert anilist_says == []  # AniList was never even asked
    assert session.exec(select(AniListConnection)).all() == []


def test_someones_plain_user_id_is_not_a_state(sign_in, session, anilist_says):
    # An attacker who knows a user's id must not be able to connect their own AniList account to it.
    client = sign_in("user_a")
    start(client)  # makes user_a exist

    response = callback(client, code="the-code", state="user_a")

    assert response.headers["location"].endswith("anilist=error")
    assert anilist_says == []
    assert session.exec(select(AniListConnection)).all() == []


def test_a_changed_state_is_refused(sign_in, session, anilist_says):
    client = sign_in("user_a")
    state = start(client)

    response = callback(client, code="the-code", state=state[:-3] + "AAA")

    assert response.headers["location"].endswith("anilist=error")
    assert session.exec(select(AniListConnection)).all() == []


def test_an_old_state_is_refused(sign_in, session, anilist_says, monkeypatch):
    client = sign_in("user_a")
    state = start(client)
    real_time = time.time
    monkeypatch.setattr(time, "time", lambda: real_time() + 700)  # 11+ minutes later

    response = callback(client, code="the-code", state=state)

    assert response.headers["location"].endswith("anilist=error")
    assert session.exec(select(AniListConnection)).all() == []


def test_a_stored_token_cant_be_used_as_a_state(sign_in, session, anilist_says):
    client = sign_in("user_a")
    start(client)
    not_a_state = crypto.encrypt("user_a", "anilist-token")  # same key and text, wrong purpose

    response = callback(client, code="the-code", state=not_a_state)

    assert response.headers["location"].endswith("anilist=error")
    assert session.exec(select(AniListConnection)).all() == []


def test_a_callback_without_a_code_or_state_is_refused(sign_in, anilist_says):
    client = sign_in("user_a")
    state = start(client)

    assert callback(client, state=state).headers["location"].endswith("anilist=error")
    assert callback(client, code="the-code").headers["location"].endswith("anilist=error")
    assert anilist_says == []


def test_pressing_cancel_on_anilist_stores_nothing(sign_in, session, anilist_says):
    client = sign_in("user_a")
    state = start(client)

    response = callback(client, error="access_denied", state=state)

    assert response.headers["location"] == f"{APP}/#/settings?anilist=denied"
    assert anilist_says == []
    assert session.exec(select(AniListConnection)).all() == []


def test_a_refusal_from_anilist_stores_nothing(sign_in, session, monkeypatch):
    def refuse(code):
        raise anilist_auth.ConnectionFailed("AniList refused the code (status 400)")

    monkeypatch.setattr(anilist_auth, "exchange_code", refuse)
    client = sign_in("user_a")
    state = start(client)

    response = callback(client, code="the-code", state=state)

    assert response.headers["location"].endswith("anilist=error")
    assert session.exec(select(AniListConnection)).all() == []


def test_connecting_again_replaces_the_connection(sign_in, session, anilist_says, monkeypatch):
    client = sign_in("user_a")
    callback(client, code="one", state=start(client))
    monkeypatch.setattr(anilist_auth, "fetch_viewer", lambda token: (555, "obi-new-account"))

    callback(client, code="two", state=start(client))

    row = session.exec(select(AniListConnection)).one()  # still just one
    assert (row.anilist_id, row.anilist_name) == (555, "obi-new-account")


# --- Looking at and removing the connection -------------------------------


def test_connection_is_not_connected_by_default(sign_in):
    assert sign_in("user_a").get("/anilist/connection").json()["connected"] is False


def test_connection_says_who_without_revealing_the_token(sign_in, anilist_says):
    client = sign_in("user_a")
    callback(client, code="the-code", state=start(client))

    response = client.get("/anilist/connection")

    body = response.json()
    assert (body["connected"], body["anilist_id"], body["anilist_name"], body["expired"]) == (True, 987654, "obi", False)
    assert TOKEN not in response.text
    assert "token" not in "".join(body.keys())


def test_an_expired_token_is_reported_as_expired(sign_in, anilist_says, monkeypatch):
    monkeypatch.setattr(anilist_auth, "token_expiry", lambda token: datetime.now(timezone.utc) - timedelta(days=1))
    client = sign_in("user_a")
    callback(client, code="the-code", state=start(client))

    body = client.get("/anilist/connection").json()

    assert body["connected"] is True
    assert body["expired"] is True


def test_disconnecting_deletes_the_stored_token(sign_in, session, anilist_says):
    client = sign_in("user_a")
    callback(client, code="the-code", state=start(client))

    assert client.delete("/anilist/connection").status_code == 204

    assert session.exec(select(AniListConnection)).all() == []
    assert client.get("/anilist/connection").json()["connected"] is False


def test_disconnecting_when_not_connected_is_fine(sign_in):
    assert sign_in("user_a").delete("/anilist/connection").status_code == 204


def test_one_user_cant_see_or_remove_anothers_connection(sign_in, session, anilist_says):
    client = sign_in("user_a")
    callback(client, code="the-code", state=start(client))

    client = sign_in("user_b")
    assert client.get("/anilist/connection").json()["connected"] is False
    client.delete("/anilist/connection")

    assert len(session.exec(select(AniListConnection)).all()) == 1  # user_a's is untouched
