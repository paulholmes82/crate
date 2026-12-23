# Crate roadmap

Agreed on 2026-12-08. Each phase is one release through the normal pipeline (push to `main` → GitHub Actions →
Releases page → Settings → Check for update).

| Release | What | Needs from Paul | Status |
|---|---|---|---|
| **0.2** | Look and feel: Material 3 redesign, search filters, Settings behind the ⋮ menu | Nothing | **Done** |
| **0.3** | Away from home through Cloudflare | Three steps in the Cloudflare dashboard | **Done**, live at crate.paulholmes.xyz |
| **0.4** | Your library: "In library" / "Requested" flags in search | Nothing | **Done** (app 0.4.0) |
| **0.5** | Proper notifications | Nothing: uses the ntfy app already on the phone | **Done** (app 0.5.0) |
| **0.6** | Picks: the weekly newsletter inside the app | OK to change the newsletter prompt | **Done** (app 0.6.0; both newsletter prompts send their picks) |
| **0.7** | Album pages, and albums MusicBrainz doesn't have | Nothing (a Discogs token is optional) | **Done** (app 0.7.0) |
| **0.8** | New releases from your artists, and Picks polish | Nothing | **Done** (app 0.8.0) |
| **0.8.1** | Plex: scan on import, Play in Plexamp | A Plex token in Crate's `.env` | **Done** (token added 23 Dec) |
| **0.8.2** | Pause searching while the internet is down | Nothing | **Done** (server only) |
| **0.8.3** | A now-playing widget on the phone's home screen | The Plex token (as 0.8.1) | **Done** (app 0.8.3) |
| **0.8.4** | The widget's cover fills the whole widget; sharp buttons | Nothing | **Done** (app 0.8.4) |
| **0.8.5** | Plex: instant widget updates, and checking imports in Plex | Turning on the webhook (Settings → Plex) | **Done** (app 0.8.5) |
| **0.9** | Artist pages, library upgrades, and Share to Crate | Nothing (one full library rescan, automatic) | **Done** (app 0.9.0, server live 23 Dec) |
| **0.9.1** | Status card in Settings, and waiting while the Mac is short of memory | Installing a small launchd job on the Mac (host/README.md) | **Built** (app 0.9.1) |
| **0.10** | Smarter suggestions and buying | Nothing (uses Plex's play counts and ratings) | **Built** (app 0.11.0, with 0.11) |
| **0.11** | Extras on import and artist pages | Two lines in docker-compose.yml passing the Lidarr and Ticketmaster keys | **Built** (app 0.11.0) |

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

## 0.7: Album pages, and albums MusicBrainz doesn't have (done)

- **Album pages** (the backlog item from 8 Dec 2026). Tap a search result or a pick to see:
  - the tracklist with lengths (the earliest official edition's, split by disc);
  - type, release date and label;
  - the other editions (format, year, country, label, track count);
  - In library, the request, or Get.

  Server: `GET /albums/{id}` and `GET /albums?artist=&album=`, cached for 3 days.
- **Not on MusicBrainz** (asked for 8 Dec 2026, e.g. Theoxenia's *Two*):
  1. The tracklist comes from Deezer or Apple Music through their official public APIs, or from Discogs with a
     token. Bandcamp has no public API, and its pages sit behind a bot check, so it isn't used.
  2. With no tracklist anywhere, Soulseek folders are judged on their own (name, numbering, agreement, format,
     peer), and you always pick.
  3. MusicBrainz is asked again every 3 days, and a request that hasn't started downloading switches to its
     tracklist. Picks MusicBrainz lacks are re-checked every 3 days for 60 days, and get their cover and album page
     from Deezer or Apple Music meanwhile.
- Coming back from an album page keeps the search results and Picks where you left them.

## 0.8: New releases from your artists, and Picks polish (done)

- **From your artists.** Once a week Crate checks MusicBrainz for albums and EPs by every artist in the library,
  from the last 6 weeks and up to 6 months ahead. Anything you don't have, haven't asked for and haven't hidden goes into
  Picks as a **From your artists** issue, with a notification. Upcoming albums show their release date, and Get
  waits for release day as usual. Artists are matched to MusicBrainz once (from an album's MusicBrainz tags where
  possible) and remembered.
- **Picks polish:**
  - **Get all** for an issue;
  - **Not interested** hides a pick, and the artist check never suggests it again;
  - a badge on the Picks tab when a new issue arrives;
  - issues are told apart by name as well as date, so two on the same day no longer collide.
- Settings → New releases shows the last check and has **Check now**; the notifications have their own **New picks**
  channel. Server options: `CRATE_WATCH_ENABLED`, `CRATE_WATCH_EVERY_DAYS`, `CRATE_WATCH_TYPES` (add `single`).

## 0.8.2: Pause searching while the internet is down

Added 23 Dec 2026, after the house internet went down on the 17th. Crate asks slskd whether it's logged in to
Soulseek on every pass. While it isn't:

- no searches start, and the request says it's waiting ("Soulseek is offline (is the internet down?)");
- a search that comes back empty because the connection dropped part-way is searched again, not counted;
- download timeouts are paused, and start afresh once Soulseek is back;
- transfers that broke off because of the outage are asked for again from the same peer (once per file).

None of it uses up a request's tries (6 over about 11½ days). MusicBrainz being unreachable already retried without
using a try.

## 0.8.3: Now-playing widget

Added 23 Dec 2026. An Android home-screen widget: the cover, track, artist and player of what's playing on Plex,
with previous, play/pause and next buttons that work from the widget itself. Crate's server talks to Plex (it holds
the token), so the phone needs nothing new. Below it, what Crate is downloading (replacing the "what's downloading"
widget idea). Built with Glance; it refreshes about every 30 seconds while music plays and the screen is on (every
5 minutes with the screen off, every 15 with nothing playing), and straight after a button press.

Server: `GET /nowplaying` (sessions with covers inline, and active downloads) and
`POST /nowplaying/{player}/{previous|next|play|pause}`, sent through Plex, or straight to the player on port 32500 if
Plex can't pass it on. Some players, like Plexamp on a phone, may not accept remote control.

## 0.8.4: A prettier widget

Added 23 Dec 2026. The cover fills the widget edge to edge, faded to dark at the bottom so the white text reads on
any artwork, with frosted previous/next buttons and a white play/pause. Covers come at 640 px for it
(`/nowplaying?art=`, capped at 800). The blurry built-in media icons became Material vector icons.

## 0.8.5: More from Plex

Added 23 Dec 2026 (Paul has Plex Pass).

- **Instant widget updates.** Plex calls Crate's webhook (`POST /plex/webhook?key=…`, the key made from the API
  token) when playback starts, pauses, resumes or stops; Crate sends a silent push to the phones and the widget
  redraws within a second or two. The 30-second checks drop to a 10-minute backstop while the webhook is live.
  Settings → Plex → **Turn on instant updates** adds the webhook to the Plex account, keeping any already there
  (and putting the list back if Plex drops one). Only app 0.8.5 and later get these pushes.
- **Check each import in Plex.** When Plex says it has added an album (its `library.new` webhook, or a few minutes
  after the scan otherwise), Crate checks Plex filed it under the right artist, with a cover and all its tracks. If
  not, Crate notifies you with a link to that album in Plex, where Fix Match is.
- *Moved to 0.9:* **Get the FLAC / Get the rest** for what's playing. It needs Crate to replace or add to an album
  already in the library, which 0.9's library upgrades build.

## 0.9: Artist pages, library upgrades, and Share to Crate

Built 23 Dec 2026. How it turned out:

- **Artist pages:** tap the artist on an album page, or the track on the widget. Albums / + EPs / Everything, and
  "Get the N you don't have" (studio albums only, with a confirm). Which MusicBrainz artist a name means is worked
  out from the library's tags first and shared with the weekly new-releases check; if a name could be several
  artists, the app asks once.
- **Share to Crate:** checked against the real sites. Apple Music and Deezer are looked up by ID; Spotify by its
  page titles; YouTube by oEmbed; Bandcamp shows scripts a bot check, so its links use the words shared with them
  or the link's own names. Tidal is untested live.
- **Library upgrades:** Settings → Library → Upgrades. The index now records each album's format and track count
  (the first scan after updating reads every album once). Albums tagged with a MusicBrainz ID are checked in the
  background, about 2,900 a day at most, for fewer tracks than any official release. Upgrades are FLAC-only
  requests; the old copy is moved to `<library>/.crate-replaced/`, never deleted (clear it out yourself when
  happy). Plex's play history for an upgraded album may start again, as Plex sees it as a new album.
- **Get the FLAC / Get the rest** for what's playing: a line on the widget under the track.

The original plan:

- **Artist pages.** Tap an artist to see their discography with In library and requested marked, and Get the gaps.
- **Library upgrades.** The library scan also finds albums you only have as MP3 (offering the FLAC) and albums missing
  tracks compared with MusicBrainz (offering to fill the gaps, reusing the per-track fetching). Albums you play a lot
  in Plex but only have as MP3 come first.
- **Share to Crate** (added 23 Dec 2026). Crate appears in Android's share sheet: share a Bandcamp, Spotify, Apple
  Music or YouTube link (from a review, a friend or a playlist), and Crate works out the album and requests it.
- **Get the FLAC / Get the rest** for what's playing (moved from 0.8.5): when the track playing is an MP3, or the
  album is missing tracks, the app offers the upgrade.
- **More by this artist** from what's playing (added 23 Dec 2026): Plex knows the current track, so Crate can open
  that artist's page. The Plex Now Playing menu-bar app (`~/docker/plex-now-playing`) could link to it too.

## 0.8.1: Plex and Plexamp

- **Scan on import.** After filing an album, Crate asks Plex to scan just that folder
  (`/library/sections/{id}/refresh?path=`). Plex already watches the folder and scans every 15 minutes, so this
  mostly saves the wait when the drive's change events are missed.
- **Play in Plexamp** on album pages and finished requests, once Plex has the album. Plexamp's links aren't
  documented, so the link is a template (`CRATE_PLEXAMP_LINK`), built from a link Plexamp's Share gives. Until
  then it opens Plex's web player.
- Server options: `CRATE_PLEX_URL`, `CRATE_PLEX_TOKEN`, `CRATE_PLEX_MUSIC_DIR`, `CRATE_PLEXAMP_LINK`.

## 0.9.1: Status card

Built 23 Dec 2026, ahead of 0.10, because the 8 GB Mac froze on 28 Nov and came close on 10 and 19 Dec. Settings
opens with a card checking Soulseek, the music drive, the downloads folder, Plex, the Mac's memory and swap (and
the biggest apps), and Crate's and slskd's memory. Crate runs in OrbStack's VM and can't see the Mac's memory, so a
small launchd job (`host/crate-host-stats.sh`, every minute, read-only) writes it to Crate's data folder. At 5 GB of
swap (the OrbStack watchdog's level) or critical memory pressure, new downloads wait; running ones carry on. Figures
more than 5 minutes old are ignored, so a stopped job never holds anything up.

## 0.10: Smarter suggestions and buying

- **Suggestions weighted by what you play.** The weekly artist check ranks new releases by your Plex (or
  ListenBrainz) play counts, and Picks gains "Because you play X" from similar artists. Artists you rate highly in
  Plex but own few albums of are offered as gaps on their artist page.
- **A "From Crate" shelf in Plex** (added 23 Dec 2026): each album Crate files gets a Plex label and collection
  (with where it came from: a request, Picks, a new release), so Plexamp can browse "New from Crate".
- **Requested but never played** (added 23 Dec 2026): a quiet monthly list of albums Crate fetched that you haven't
  played since, to help prune the library. Nothing is ever deleted by Crate.
- **Buy on Bandcamp** next to Get on album pages and picks, for the artists you want to support.
- **Search fallback:** when MusicBrainz is busy or doesn't know an album, search Deezer and Apple Music instead of
  showing an error.

Built 23 Dec 2026. How it turned out:

- **By what you play:** the weekly new-release check puts the artists you play most in Plex first ("120 plays").
  A new weekly Picks issue, **For you**, has "Because you play X": ListenBrainz's similar artists that aren't in
  your library (their latest studio album; no ListenBrainz account needed), for the artists whose tracks you rate 4
  or 5 stars in Plex and your ten most played, taking turns so one big name can't fill it; and "Rated highly, few
  albums": artists you rate highly but own 3 or fewer albums of, with the studio albums you're missing. Bootleg-only
  releases are left out (as on MusicBrainz's own artist pages, and now Crate's too).
- **From Crate shelf:** each album Crate files goes into a Plex collection, "From Crate", with a label saying where
  it came from (Crate: Requested / Picks / New release / For you / Upgrade). Albums filed before 0.10 are added
  once, matched by name, as plain "Crate". Turn off with `CRATE_PLEX_SHELF=false`.
- **Never played:** Settings → Library → the third tab, and a quiet notification once a month.
- **Buy on Bandcamp:** on album pages, and a bag icon on picks (Bandcamp's search for the album).
- **Search fallback:** when MusicBrainz is busy or finds nothing, Deezer and Apple Music results, marked
  "from Deezer" / "from Apple Music". Getting one works as for any album MusicBrainz doesn't have.

## 0.11: Extras on import and artist pages

Built 23 Dec 2026. How it turned out:

- **Lyrics on import:** Crate does the same LRCLIB lookup as the Mac's nightly fetch-lyrics.py straight after filing
  (exact match, then the closest duration within 10 s), so lyrics are there at once; the nightly run skips files
  that already have a `.lrc`. Turn off with `CRATE_LYRICS=false`.
- **Lidarr:** albums Lidarr is looking for say so in search, album pages, artist pages and picks, and a request
  for one notes it. Lidarr shows on the status card. Needs `CRATE_LIDARR_API_KEY`.
- **Tour dates on artist pages:** from Ticketmaster, near Silverstone, London and Birmingham (as tour alerts), real
  acts only. Needs `CRATE_TICKETMASTER_API_KEY`.

The plan:

- **Lyrics on import:** hand each filed album to the fetch-lyrics service, and save synced lyrics as `.lrc` files
  next to the tracks, which Plexamp shows as scrolling lyrics.
- **Lidarr overlap:** mark albums Lidarr already monitors, so the two don't fetch the same thing.
- **Tour dates on artist pages** from the tour-alerts service.
- ~~Status card in Settings~~: brought forward as 0.9.1.

## Backlog

- **Back up Crate's database** (`crate.db`: requests, picks, phones, library index) in the nightly backup. Needs
  Paul's OK, as it changes the backup script.
- **Auto-get for chosen artists:** new releases from artists you pick are requested without asking.
- **Album pages when MusicBrainz is busy:** show the cached page rather than an error.
- **Deezer's capitals:** tidy titles like "KOOL FAITH / LOOSIES II" on album pages.

Added 23 Dec 2026:

- **Check the whole library's tags.** A one-off pass compares each Crate-filed album's dates and album artist with
  MusicBrainz, and offers to fix the ones that disagree, changing nothing without Paul's OK. New downloads are already
  fixed (the *Sod in Heaven* "2025" problem, 407c31c).
- **Duplicates in the library:** the same album filed twice (e.g. "Album" and "Album (Deluxe Edition)", or one from
  Crate and one from Lidarr), listed so you can choose which to keep.
- **A weekly summary:** one notification on Sunday with what arrived, what's still being looked for, what gave up,
  and new picks, instead of several separate pushes.
- **Play on…:** move what's playing to another Plex player (the queue and the position), from the widget or the app.
  Plexamp on a phone only shows up as a player while it's open with remote control allowed.
- **Tidy slskd's leftovers:** part-downloaded folders from sources Crate gave up on are cleared out after a week.

## Later ideas

- Spectral "fake FLAC" detection: reject FLACs that were converted from MP3, like any other bad file.
- Per-request format preference (FLAC only / MP3 OK).
