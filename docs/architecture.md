# WagaShelf architecture

This document describes how WagaShelf is built, using the [C4 model](https://c4model.com):
Level 1 (System Context) shows WagaShelf and what it talks to; Level 2 (Containers) shows the
separately running parts inside it. The last section lists the main design decisions and their
trade-offs.

## Level 1: System Context

```mermaid
flowchart TB
    user["👤 User<br/>Someone who watches and reads<br/>many kinds of media"]
    waga["WagaShelf<br/>Search titles, save them to personal shelves,<br/>track progress, find official links"]
    clerk["Clerk<br/>(sign-in service)"]
    anilist["AniList<br/>(anime, manga, manhwa,<br/>manhua, Light novels)"]
    openlib["Open Library<br/>(books)"]

    user -->|"uses, in a browser or<br/>as an installed app"| waga
    waga -->|"signs users in with"| clerk
    waga -->|"gets title data from"| anilist
    waga -->|"gets title data from"| openlib
```

## Level 2: Containers

```mermaid
flowchart TB
    user["👤 User"]

    subgraph waga["WagaShelf"]
        spa["Web app (PWA)<br/>React + Vite<br/>Hosted on Vercel"]
        api["API<br/>Python, FastAPI<br/>Hosted on Render"]
        db[("Database<br/>PostgreSQL (Neon) in production<br/>SQLite locally and in tests")]
    end

    clerk["Clerk"]
    anilist["AniList GraphQL API"]
    openlib["Open Library API"]

    user -->|"HTTPS"| spa
    spa -->|"sign-in screens"| clerk
    spa -->|"JSON over HTTPS,<br/>Clerk session token"| api
    api -->|"checks token signatures<br/>with Clerk's public keys"| clerk
    api -->|"SQL, via SQLModel"| db
    api -->|"GraphQL over HTTPS"| anilist
    api -->|"REST over HTTPS"| openlib
```

### How a request flows: saving a title

1. On a title page, the user picks a status (optional) and clicks **Add to My Shelf**.
2. The React app asks Clerk for the user's current session token and sends
   `POST /library` with `{source, source_id, status}` and `Authorization: Bearer <token>`.
3. FastAPI checks the token (signature, expiry, issuer, website) and reads the user id from it.
4. Pydantic validates the body (allowed status values, rating 1–10, and so on). Invalid data is
   rejected with a `422`.
5. The catalogue service looks for the title in the shared `titles` table, fetching it from
   AniList or Open Library if WagaShelf doesn't have it yet.
6. A `library_entries` row links the user to the title. The database's unique rule on
   (user, title) makes duplicates impossible; the API answers `409` if it's already saved.
7. The API returns the entry with its title, and the React app adds it to the shared library
   state, so Home and the shelves update without reloading.

## Data model

```mermaid
erDiagram
    users ||--o{ library_entries : "has"
    users ||--o| anilist_connections : "may connect"
    titles ||--o{ library_entries : "is saved in"

    users {
        string id PK "Clerk user id"
        string username UK "copy of the Clerk username, optional"
        timestamptz created_at
    }
    titles {
        int id PK
        string source "anilist or openlibrary"
        string source_id "unique together with source"
        string media_type
        string title
        json creators
        string cover_url
        text description
        json genres
        int release_year
        string release_status
        int total_episodes
        int total_chapters
        int total_volumes
        int total_pages
        json external_links
    }
    library_entries {
        int id PK
        string user_id FK
        int title_id FK "unique together with user_id"
        string status "optional"
        int progress "optional"
        float rating "optional, 1-10"
        text notes "optional, private"
        timestamptz added_at
        timestamptz updated_at
    }
    anilist_connections {
        string user_id PK, FK "one connection per user"
        int anilist_id
        string anilist_name
        text token_encrypted "Fernet-encrypted, never sent to the browser"
        timestamptz expires_at "from the token, optional"
        timestamptz connected_at
    }
```

## API

| Method | Path | Sign-in | Purpose |
|---|---|---|---|
| GET | `/health` | No | The server is running |
| GET | `/search?q=&category=` | No | Universal search; `category` is `all` or a media type |
| GET | `/trending?category=` | No | Popular titles, for Discover before searching |
| GET | `/titles/{source}/{source_id}` | No | Title details (refreshed and stored in the catalogue) |
| GET | `/library?media_type=&status=` | Yes | The user's saved titles, newest first |
| POST | `/library` | Yes | Save a title (`201`, or `409` if already saved) |
| PATCH | `/library/{id}` | Yes | Change status, progress, rating or notes |
| DELETE | `/library/{id}` | Yes | Remove from the shelf (`204`) |
| POST | `/anilist/connect` | Yes | Start connecting AniList: returns the AniList page to open (ADR 008) |
| GET | `/anilist/callback` | No (uses `state`) | Where AniList sends the browser back; stores the encrypted token, then redirects to Settings |
| GET | `/anilist/connection` | Yes | Whether AniList is connected, as whom, and whether the token has expired (never the token) |
| DELETE | `/anilist/connection` | Yes | Delete our copy of the token (`204`) |

Interactive documentation is generated by FastAPI at `/docs`.

## Frontend structure

```
src/
├─ main.jsx               ThemeProvider → AuthProvider (Clerk) → LibraryProvider → hash data router → App
├─ App.jsx                Header, navigation, routes and scroll restoration (ADR 007)
├─ auth.jsx               The only file that uses Clerk directly
├─ theme.jsx              Light/dark theme: the choice, saved in localStorage (ADR 011)
├─ config.js              API URL and Clerk publishable key (from VITE_ variables)
├─ api/client.js          fetch wrapper: adds the token, turns errors into readable messages
├─ library/LibraryContext.jsx   The user's library, loaded once and shared by all pages
├─ lib/media.js           Media types, status wording, progress labels
├─ components/            Cover, TitleCard, EntryEditor, loading/error/empty states
└─ pages/                 Home, Discover, TitleDetail, Shelves, Shelf, Settings (connect AniList, ADR 008)
```

## Key decisions and trade-offs

| Decision | Why | Trade-off / alternative |
|---|---|---|
| **Shared catalogue + personal entries** (`titles` and `library_entries`) | Matches the product principle: facts about a title are shared, each user's relationship to it is private. No duplicated title data. | More joins than one flat table. |
| **Themes are sets of CSS variables** (ADR 011) | Every colour is a variable, so a theme is a block of values and a new theme needs no component changes. Follows the device until the person picks. | The choice is saved per browser, not per account (needs the users table to change). Clerk's sign-in screens need their colours repeated in `auth.jsx`. |
| **Backend calls AniList and Open Library** | One common title format; the frontend doesn't know each source's API; sources can be added without frontend changes. | An extra network hop; more backend code. |
| **AniList connects through OAuth, with the token encrypted** (#37, ADR 008) | Lets people use their own AniList list. The browser comes back to the backend, which swaps a one-time code for the token (with a secret only the server knows) and keeps it encrypted in its own table; `state` tells the callback who is connecting. | A new secret (`TOKEN_ENCRYPTION_KEY`) to look after; AniList tokens can't be refreshed or cancelled from our side, so people reconnect when one expires. |
| **Sources are asked in parallel** (#46) | A search for "All" or Discover's trending row asks AniList and Open Library at the same time, so it takes as long as the slower one instead of both added together. | One short-lived thread per source; results are still combined in a fixed order. |
| **Partial results when a source is down** | One outage shouldn't break search. Each source has a short timeout (AniList 4 s, Open Library 6 s, 2 s to connect), so a slow source counts as unavailable instead of holding up the page. Stored titles are used if a source is down when viewing them. | Responses must say which source was unavailable. A source that is merely slow on one request is reported as unavailable. |
| **Clerk for sign-in** | Security-critical and not what makes WagaShelf different; includes sign-in UI, email verification and password reset. | Depends on an outside service; production needs a custom domain. Alternative: own password hashing and JWTs. |
| **Token verification with Clerk's public keys (JWKS)** | The API checks tokens itself, without calling Clerk on every request. | Keys are cached; a key rotation is picked up on the next unknown key id. |
| **Alembic migrations** (ADR 012) | Schema changes are versioned scripts that run the same way on SQLite, tests and Neon, and can alter tables that already hold data. | One more tool and a step on deploy; autogenerated migrations must be reviewed. |
| **SQLModel** | Tables and validation models in one style; works with SQLite and PostgreSQL. | A new library instead of raw SQL. |
| **PostgreSQL in production, SQLite in tests** | Hosted PostgreSQL keeps data safe across restarts; SQLite makes tests fast and isolated. | Small differences between the two (time zones, foreign keys) need care. |
| **Constraints in the database** (unique, foreign keys) | Rules hold even if application code has a bug. | Errors must be translated into friendly API responses. |
| **Clerk navigates through the router** (#97) | After signing in or out, Clerk moves to the right page. By default it sets the browser's address and waits for the page to load, which never happens with hash URLs when you stay on the same page, so the app never learned you were signed in until a reload. `routerPush`/`routerReplace` make Clerk use React Router instead (`lib/clerkRouting.js`). | `AuthProvider` needs the router's `navigate` passed in from `Root.jsx`. |
| **React + React Router with hash URLs** | Several pages; chosen on GitHub Pages, which only serves real files, so `#/` URLs avoid 404s on refresh. | URLs contain `#`. Vercel supports rewrite rules, so clean URLs are now possible (a later change). |
| **One shared library state (React context)** | Every page sees the same data; changes appear everywhere immediately. | The whole library loads at sign-in (fine at personal-library sizes). |
| **PWA with a network-first service worker** | Installable on phones; always shows the newest version when online. | No full offline mode (deferred). |
| **Vercel + Render + Neon** (frontend moved from GitHub Pages, ADR 010) | Free tiers; each part deploys independently; Vercel builds every pull request as a preview. | Render's free tier sleeps when idle, so the first request after a while is slow. Vercel's free plan is for non-commercial use. |
