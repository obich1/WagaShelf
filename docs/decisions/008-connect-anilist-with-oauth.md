# 008. Connect AniList accounts with OAuth, and keep the token encrypted

- **Date:** 2026-12-02
- **Status:** Proposed (the wider plan depends on AniList's answer to the email about using their API this way; only story 1, connecting an account, is built so far)

## Context

Issue #37 wants people who already track anime and manga on AniList to use WagaShelf without
copying anything: their lists are read from AniList and changes are written back (books stay in
WagaShelf). That needs WagaShelf to act on a person's AniList account, which AniList only allows
with an access token the person grants through OAuth.

Story 1 (#37) is the connection itself. The questions were how the person grants access, how the
backend learns who is connecting, and where the token is kept. AniList has no scopes, so a token
gives full access to the person's AniList account, and it has no refresh tokens, so a token that
runs out means connecting again.

## Options considered

**How the browser comes back after the person clicks Authorize**

1. **To the backend (`/anilist/callback`).** The backend swaps the one-time code for the token without the browser ever seeing it. The callback is a plain redirect, so it can't carry the Clerk sign-in; the backend reads who is connecting from a `state` value it made earlier.
2. **To the frontend.** The app's hash addresses (`/#/…`) don't suit a redirect that carries a code, and the code would pass through the browser and JavaScript.

**How the callback knows who is connecting**

1. **`state` holds the user id, encrypted and signed, with a 10-minute limit.** Nobody without the server's key can make or change one, and no database table or session is needed.
2. **A random `state` stored in the database.** Equally safe, but needs a table, clean-up of old rows and a lookup.

**Where the token is kept**

1. **Encrypted with Fernet in its own table (`anilist_connections`)**, with the key in a new secret (`TOKEN_ENCRYPTION_KEY`) that lives only in Render and `backend/.env`. A leaked database alone doesn't reveal tokens, and ordinary queries on `users` never touch them.
2. **Plain text.** Simplest, but anyone who can read the database gets full access to every connected AniList account.
3. **In the browser.** Then every page could read it and any script on the page could steal it.

## Decision

- The browser returns to the **backend**. `POST /anilist/connect` (signed in) returns the AniList authorize page; `GET /anilist/callback` checks `state`, swaps the code for a token, asks AniList who the token belongs to, stores the encrypted token and sends the browser to the Settings page.
- `state` is a **Fernet value** with a 10-minute limit. Values are sealed with a purpose (`anilist-state`, `anilist-token`), so one can't be accepted as the other.
- The token goes into `anilist_connections` (migration `0003`), **encrypted**, one row per user. It is never returned by the API or logged. `GET /anilist/connection` says only who is connected and whether the token has expired; `DELETE /anilist/connection` removes our copy.
- The token's expiry date is read from the token itself (AniList's tokens are JWTs). When it passes, the Settings page offers to connect again.

## Consequences

- One new secret to look after (`TOKEN_ENCRYPTION_KEY`), plus the AniList client id and secret. If the key is lost, stored tokens become unreadable and people connect again; nothing else breaks.
- `cryptography` is now a direct dependency (it was already installed through `pyjwt[crypto]`).
- AniList allows one redirect address per client, so the live site and local development need separate clients.
- Disconnecting deletes only our copy: AniList has no way to cancel a token, so the person can also remove WagaShelf under AniList > Settings > Apps.
- Details AniList's documentation doesn't state were handled defensively and then **checked with a real client on 2026-12-03**: `state` is passed back unchanged, the token is a JWT that carries its own expiry date, and that date was one year after connecting. There are still no refresh tokens, so after a year the person connects again.
- Stories 2 to 4 (reading the list, editing it, merging local entries) are not covered here and will extend or supersede this record.
- Revisit if AniList says this use isn't allowed, or when tokens need refreshing (e.g. if AniList adds refresh tokens).
