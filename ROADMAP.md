# Crate roadmap

Agreed on 2026-12-08. Each phase is one release through the normal pipeline (push to `main` → GitHub Actions →
Releases page → Settings → Check for update).

| Release | What | Needs from Paul | Status |
|---|---|---|---|
| **0.2** | Look and feel: Material 3 redesign, search filters, Settings behind the ⋮ menu | Nothing | **Done** |
| **0.3** | Away from home through Cloudflare | Three steps in the Cloudflare dashboard | **Done**, live at crate.paulholmes.xyz |
| **0.4** | Your library: "In library" / "Requested" flags in search | Nothing | **Done** (app 0.4.0) |
| **0.5** | Proper notifications | Nothing: uses the ntfy app already on the phone | **Done** (app 0.5.0) |
| **0.6** | Picks: the weekly newsletter inside the app | OK to change the newsletter prompt | **Done** in the app and server (app 0.6.0); the prompt edit awaits Paul's OK |

## 0.2: Look and feel (done)

- **Material 3 throughout.** Colours from the wallpaper (Material You) on Android 12+, with an amber fallback. Light and
  dark modes follow the system. The status chips use the theme's own colours.
- **Requests.** A large collapsing title, and sections in order: **Needs you · In progress · Waiting · In library ·
  Not found**. Pull to refresh, a badge on the tab counting what needs you, and proper empty and offline states.
- **Find.** The M3 search bar. Filter chips: **Albums / EPs / Singles**, **Studio only** (hides live albums,
  compilations and remixes), **Search in** (anywhere, artist name or album title) and **Year** (one year or a range).
  Results not out yet show "Out 11 Dec".
- **Request detail.** A large cover over a gradient coloured from the album art. The reason, actions, sources and
  history each sit in their own card. "What happened" is collapsed to the latest six events.
- **Settings** moved to the ⋮ menu, as set-and-forget. The bottom bar is just **Requests · Find**.
- **Server:** `GET /search` takes `field`, `type`, `year_from`, `year_to` and `studio_only`.
- **Tests:** the app runs on the JVM (Robolectric) in CI: tab and menu navigation, first launch, and the filter chips.
  `./gradlew testDebugUnitTest -Pscreenshots=<server url>` renders every screen in light and dark mode to
  `android/app/build/screenshots/` for design review.

## 0.3: Away from home (Cloudflare) (done)

Built as planned below. Setup steps are in the README under "Away from home". The hostname is
`crate.paulholmes.xyz`, and the tunnel target is `http://crate:8689`, because cloudflared shares Docker's
`docker_default` network with Crate.

The same pattern as Reads.

- **Paul, in the Cloudflare dashboard:**
  1. Add a public hostname on the existing tunnel (e.g. `crate.paulholmes.xyz` → `http://host.docker.internal:8689`).
  2. Add an Access self-hosted app for it.
  3. Create a service token and a **Service Auth** policy allowing it.
- **Server:** verify the Cloudflare Access JWT (`CRATE_ACCESS_TEAM_DOMAIN`, `CRATE_ACCESS_AUD`) on requests that come
  through the tunnel, as a second lock beside the token. Requests on the home network are not checked.
- **App:** Settings gains an "Away from home" address and the service token's Client ID and Secret, sent as
  `CF-Access-Client-Id` / `CF-Access-Client-Secret`. The app tries the home address first and falls back to the
  tunnel, and says which one it's using. If Access rejects the token, it says so clearly instead of showing
  Cloudflare's login page.
- **Notification links** (`CRATE_PUBLIC_URL`) switch to the public address.

## 0.4: Your library (done)

- **Server:** a library index, a SQLite table of albums in `/music`.
  - It reads one audio file per album folder (mutagen) for the MusicBrainz release-group ID that Crate writes.
    Albums without one are matched on normalised artist + album name.
  - The first scan is full. After that it re-reads only folders whose modification time changed; it runs nightly,
    after every import, and on demand.
- **API:** `/search` results gain `in_library` (with how it matched: `mbid` or `name`) and `request_id` / `request_status`
  for anything already requested. Add `GET /library/status`: album count and last scan.
- **App:** an **In library** badge on results, and a check plus status for anything already requested. Tapping a
  requested result opens its request. A library line in Settings: "4,213 albums, scanned 2 h ago", with Rescan.
- **Risk:** the first scan of a large library on the exFAT LaCie drive could take a while. It runs in the background
  and the app shows progress.

## 0.5: Notifications (done)

As planned, except: "Not out yet" and "Still looking" share a **Waiting** channel, "Started downloading" is a
quiet (minimum-importance) channel rather than off, and Settings has **Send a test**.

- **Delivery:** UnifiedPush with the ntfy app as distributor: instant, no Google services, no battery cost.
  - The app registers and gets an endpoint (an ntfy.sh topic URL), which it sends to the server.
  - The server pushes a small JSON event to it on each status change.
  - If UnifiedPush isn't set up, a WorkManager check every 15 minutes is the fallback.
- **The app shows its own notifications**, each type on its own channel so it can be muted separately:
  - **In library** (tap: open the request)
  - **Needs you** (actions: open, or "Use best source")
  - **Not out yet** (with the date it'll start)
  - **Gave up**
  - **Started downloading** (off by default)

  Notifications are grouped per album, and Android 13+ asks for permission.
- **Server:** `POST /devices` (endpoint registration) and an event fan-out in the worker. Crate's plain-text ntfy
  pushes stop once a device is registered, so nothing arrives twice.

## 0.6: Picks (the weekly newsletter)

Built as planned, with two changes. The server looks up missing MusicBrainz IDs itself, so the newsletter run doesn't
have to. And the ntfy push's tap opens Picks (`crate://picks?week=`) instead of each pick carrying its own link,
because ntfy doesn't make `crate://` links tappable in the message text. Issues are told apart by date, so two
newsletters sent on the same date would share one.

- **The newsletter prompt** (`~/docker/music-newsletter-prompt.txt`) changes in two places; Paul approves the edit first:
  - **Step 3b:** resolve each pick's MusicBrainz release group and `POST /picks` to Crate (artist, album, MBID, blurb,
    score, review URL, week).
  - **Step 5:** each "Add:" link becomes a Crate "Get it" link, replacing the DroppedNeedle link.
- **Server:** a `picks` table, `POST /picks` and `GET /picks?week=`.
- **App:** a third tab, **Picks**: each week's list with covers, blurb and score, In library flags (from 0.4) and a
  Get button. The ntfy newsletter push opens it.
- Optionally the AOTY aggregation (`aoty-aggregation-prompt.txt`) can feed Picks the same way.

## Backlog

- **Album details from search** (asked for 8 Dec 2026): tap a search result to see its track listing and other useful
  details before getting it: tracks with lengths, release date, label, editions (CD, deluxe, remaster), type
  (album/EP/single, live, compilation), and whether it's in the library or requested. Server: `GET /albums/{mbid}`
  from MusicBrainz (release group, then its main release's tracklist), cached. App: a detail screen like a
  request's, with **Get** at the bottom.

## Later ideas

- Spectral "fake FLAC" detection.
- Per-request format preference (FLAC only / MP3 OK).
- A home-screen widget showing what's downloading.
