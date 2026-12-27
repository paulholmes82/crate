# Crate

Find an album on your phone, tap **Get**, and it turns up in your music library. Crate searches Soulseek
(through slskd), checks every file against MusicBrainz, and tries the next source when one fails.

- **`android/`**: the app (Kotlin, Jetpack Compose).
- **`server/`**: the service that does the work (Python, FastAPI), running in Docker on the Mac Mini next to slskd.

## What happens when you tap Get

1. **Look it up on MusicBrainz.** Crate gets every edition of the release, with tracklists and track lengths. If the
   release date is in the future it waits, marks the request "Not out yet", and starts on release day.
2. **Search Soulseek.** It runs several searches, including the album title alone, because the Soulseek server
   silently blocks some artist names.
3. **Score every folder found.** A folder scores on track coverage, title match, track lengths, format and the peer
   (free slot, queue, speed). Bonus tracks lower the score. CD1/CD2 folders are merged.
4. **Download from the best source, and move on when it fails.** It moves on when a source stays queued (10 min),
   stalls (3 min) or errors. Abandoned transfers are removed from slskd.
5. **Check every file.** Each file is checked for length against MusicBrainz and decoded in full to catch truncated
   files; an AcoustID check is optional. A bad file rules out only that track from that source.
6. **Fill the gaps.** If 11 of 12 tracks arrived, only the missing track is fetched elsewhere, in the same format.
7. **Search again later** when a round runs out of sources: after 1 h, 6 h, 1 day, 3 days and 1 week. Peers that
   already failed are tried last.
8. **File and tag it.** Files go to `Music/Artist/Album (Year)/Artist - Album - 01 - Title.flac`, tagged with the
   MusicBrainz IDs, with the cover copied across. The download folder is cleared, and you get an ntfy notification.

If the best match is weak, Crate doesn't guess. It marks the request "Needs you", and you pick a source in the app.

**When the internet is down** (slskd isn't logged in to Soulseek), Crate starts no searches, pauses the download
timeouts, and asks peers again for transfers the outage broke off once it's back. None of that uses up a request's
searches in step 7.

**Albums MusicBrainz doesn't have yet** (new and small releases often take weeks to appear):

- Crate takes the tracklist from **Deezer** or **Apple Music** instead, then from **Discogs** if you've set a token
  (`CRATE_DISCOGS_TOKEN`, free at discogs.com/settings/developers). Everything else works as above, but the tags
  get no MusicBrainz IDs.
- If no catalogue has it either, Crate searches Soulseek anyway and judges folders on their own: the folder name, tracks
  numbered 1 to N with none missing, other people sharing the same number of tracks, format and peer. With nothing
  to check against, it never downloads by itself: the request goes to **Needs you** and you pick. The files keep
  their own track titles.
- Every few days Crate asks MusicBrainz again. When MusicBrainz has the album, a request that hasn't started
  downloading starts again with MusicBrainz's tracklist. **Search again** also looks it up from scratch.

## The app

- **Requests:** everything you've asked for, grouped (Needs you · In progress · Waiting · In library · Not found), with
  live progress. The tab shows a badge when something needs you.
- **Status** (top of Settings): Soulseek, the music drive, the downloads folder, Plex, the Mac's memory and swap
  (with the biggest apps) and Crate's own memory, each with a coloured dot. While the Mac is critically short of
  memory (5 GB of swap, or pressure critical), new downloads wait and the card says so. The Mac's figures come from
  a small launchd job, `host/crate-host-stats.sh` (install steps in `host/README.md`).
- **Artist pages:** tap the artist on an album page (or the track on the Now playing widget) for their albums and
  EPs, newest first, with what you have marked and **Get the N you don't have**.
- **Share to Crate:** share a Spotify, Apple Music, Bandcamp, Deezer, Tidal or YouTube link to Crate and it opens
  that album's page.
- **For you** (in Picks, weekly): "Because you play X" (similar artists from ListenBrainz) and "Rated highly,
  few albums" (from your Plex ratings). New releases from your artists come most-played first.
- **Your library** (Settings → Library): albums only as MP3, missing tracks, and **never played** (fetched over a
  month ago, not played since; a quiet monthly notification too).
- **In twice** (the same place): albums in your library more than once, such as one from Crate and one from Lidarr, or
  a deluxe edition beside the original, with the best copy first and which folders they're in. It only lists them:
  Crate never deletes anything. Two that only share a name are marked as maybe different albums.
- **Get new releases** (a switch on an artist's page): when the weekly check finds a new album or EP by them, Crate
  requests it for you instead of putting it in Picks (at most five per artist each time). Ones not out yet wait for
  release day. It skips albums you said **Not interested** to, and ones Lidarr has or is looking for.
- **Your week:** a notification on Sunday at 6 pm with what arrived, what needs you, what Crate gave up on or is still
  looking for, and new picks. A week with no news sends nothing. `CRATE_WEEKLY_SUMMARY=false` turns it off.
- **Buy on Bandcamp** on album pages and picks. **Search** falls back to Deezer and Apple Music when MusicBrainz is
  busy or doesn't know an album.
- **Plex:** each album Crate files goes into a "From Crate" collection, labelled with where it came from, and gets
  synced lyrics (`.lrc`, from LRCLIB) for Plexamp.
- **Artist pages** show upcoming shows near you (needs `CRATE_TICKETMASTER_API_KEY`), and albums Lidarr is already
  looking for are marked everywhere (needs `CRATE_LIDARR_API_KEY`).
- **Upgrades** (Settings → Library): albums you only have as MP3, and albums missing tracks, most played first,
  each with **Get FLAC** / **Get the rest**. The old copy is moved to `.crate-replaced` in the library, not deleted.
- **Find:** search MusicBrainz, then tap **Get**. The filter chips narrow it: Albums / EPs / Singles, Studio only,
  where to search (artist or album title) and a year or year range. Typing a year ("hammock 2026") also works.
  Albums you already have show **In library**; albums you've already asked for show their status, and tapping one
  opens the request.
- **Picks:** the weekly music newsletter's recommendations, newest first, with cover, outlet and score, the
  blurb, a link to the review and **Get** (or In library / where the request is at). Chips switch between issues
  (each week's newsletter, AOTY Picks, From your artists). **Get all** requests everything in an issue you don't have;
  **Not interested** hides a pick for good (with Undo). The tab shows a badge when an issue arrives you haven't
  opened. The newsletter sends its picks to Crate (`POST /picks`), and Crate sends a **New picks**
  notification for each new issue (once; a quiet week says so) that opens it (`crate://picks?week=YYYY-MM-DD&title=…`). Picks sent without a MusicBrainz ID are looked up by the server.
- **From your artists:** once a week the server looks up every artist in your library on MusicBrainz and finds their
  albums and EPs from the last six weeks and the next six months. Anything you don't have, haven't asked for and
  haven't hidden arrives in Picks as a **From your artists** issue, with a **New picks** notification. Artists are
  matched once (from an album's MusicBrainz tags where possible; names shared by several artists are skipped) and
  remembered. Settings → New releases shows the last check, with **Check now**.
- **Album pages:** tap any search result or pick to see its tracklist with lengths, type, release date, label and
  other editions (CD, vinyl, deluxe), with **Get** (or In library / its request). For albums MusicBrainz doesn't have,
  the page says where the tracklist came from (Deezer, Apple Music or Discogs). If no catalogue has it, the page
  offers **Look on Soulseek**.
- **Request detail:** what's happening and why, with **Search again**, **Cancel request**, and the sources found with
  **Use this**.
- **Notifications:** instant, through the **ntfy app** (UnifiedPush), with no Google services. Each kind has its
  own channel, so you can mute any of them: **In library**, **Needs you** (with **Use best source**), **Waiting**
  (not out yet, still looking), **Gave up**, a quiet **Started downloading**, **New picks** and **Your week**. Tapping one opens
  the request (or, for New picks, the issue).
  Without the ntfy app, the app checks every 15 minutes instead. Settings → Notifications shows which, with **Send
  a test**. Once a phone is registered, Crate stops posting plain-text messages to the ntfy topic, so nothing
  arrives twice. If no phone takes an event, it still goes to the topic.
- **Share to Crate:** share text from another app (a review, a post) to start a search.
- **Links:** `crate://get?artist=…&album=…` (or `?mbid=<release group>`) requests an album, and `crate://request/<id>`
  opens one, and `crate://picks?week=…` opens Picks. Crate's ntfy notifications use these.
- **⋮ → Settings:** the home address (`http://<mac-mini>:8689`) and token, the away-from-home address and Cloudflare
  service token, the library (album count, last scan, **Rescan now**) and **Check for update**. The app tries home first, falls back to Cloudflare, and remembers which
  one worked.

Material 3 throughout. It uses colours from your wallpaper on Android 12+, and light or dark with the system.
What's next is in [ROADMAP.md](ROADMAP.md).

### Building and installing

**APKs are built by GitHub Actions** (`.github/workflows/android.yml`) on every push to `main` that touches the
app or the server, or by hand from the Actions tab. Each build:

1. runs the server tests and the app tests,
2. builds the release APK,
3. checks it's signed with the Crate key,
4. publishes it on the repo's **Releases** page.

Open the Releases page on the phone and tap the `.apk` to install or update, or use **Settings → Check for
update** in the app. The version name is in `android/version.txt`; the build number is the Actions run number,
so every build installs over the last.

To build locally instead (JDK 17 and the Android SDK):

```sh
cd android
./gradlew testDebugUnitTest  # the app on the JVM (Robolectric): navigation, first launch, filters
./gradlew testDebugUnitTest -Pscreenshots=http://<server>:8689  # also renders every screen to app/build/screenshots
./gradlew assembleRelease    # → app/build/outputs/apk/release/app-release.apk
```

Release builds are signed with the key named in `~/.gradle/gradle.properties` (`CRATE_KEYSTORE`,
`CRATE_KEYSTORE_PASSWORD`, `CRATE_KEY_ALIAS`, `CRATE_KEY_PASSWORD`). Without them you get an unsigned APK.
**Back up the keystore file and its passwords**: an update signed with a different key won't install over the app.
GitHub Actions gets the same key from the repo secrets `CRATE_KEYSTORE_BASE64`, `CRATE_KEYSTORE_PASSWORD` and
`CRATE_KEY_PASSWORD`. Builds are 64-bit ARM only.

## The server

On the Mac Mini, this repo is checked out at `~/docker/crate`. The service is in the main
`~/docker/docker-compose.yml`, so it shares slskd's network and API key. `docker-compose.service.yml` has the block
to paste in.

```sh
cp server/.env.example .env   # in ~/docker/crate: token, ntfy topic, public URL
cd ~/docker && docker compose up -d --build crate
curl http://localhost:8689/health
```

Two folders matter:

- `/downloads` must be **the host folder slskd downloads into**.
- `/music` is your library.

Crate keeps an index of the library for the **In library** flags. Each album folder (`Artist/Album (Year)/`, with
or without `CD 01`/`CD 02` inside) matches on the MusicBrainz release-group ID in its tags, or else on its artist and
album name (from the tags and the folder names, ignoring case, accents, "The", dashes and bracketed editions or discs).
The first scan reads one file per album (about 2½ minutes for 1,500 albums on the LaCie). After that it rescans
nightly and only re-reads changed folders, and albums Crate files are added straight away. If the library folder is
missing or empty (the drive isn't mounted), the scan stops and keeps the index it has.

Every setting is an environment variable (`CRATE_…`); see `server/.env.example` and `server/crate_server/config.py`.
Scoring is in `server/crate_server/matching.py` (`score_folder`). It is pure code, covered by tests.

```sh
cd server
python -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest   # simulates peers that stay queued, stall, lack tracks or send corrupt files
```

### Backups

Soon after midnight the server writes a complete, checked copy of its database (requests, picks, phones, library
index) to `data/backups/crate-YYYY-MM-DD.db`, and keeps the newest seven. The Mac's nightly backup jobs copy that
folder with everything else in `data/`. The status card shows when the last copy was made. To go back to one:

```sh
cd ~/docker && docker compose stop crate
mv crate/data/crate.db crate/data/crate.before-restore.db && rm -f crate/data/crate.db-wal crate/data/crate.db-shm
cp crate/data/backups/crate-2026-12-27.db crate/data/crate.db
docker compose start crate
```

### Plex and Plexamp (optional)

With Plex set up, Crate asks Plex to scan each album's folder the moment it's filed, so it's in Plexamp within
seconds instead of at Plex's next scan. Albums in your library get a **Play in Plexamp** button in the app.

1. Get a Plex token: in Plex Web, open any album, choose ⋯ → **Get Info** → **View XML**, and copy the value of
   `X-Plex-Token` from the address bar.
2. Add to `~/docker/crate/.env`:

   ```sh
   CRATE_PLEX_URL=http://host.docker.internal:32400
   CRATE_PLEX_TOKEN=<the token>
   ```

3. `cd ~/docker && docker compose up -d crate`

Crate sees the library as `/music`; Plex sees it as `/Volumes/LaCie/Music` (`CRATE_PLEX_MUSIC_DIR`, if yours
differs). By default the button opens the album in Plex's web player. To open it in Plexamp, set
`CRATE_PLEXAMP_LINK` to a template built from a link Plexamp's own Share gives you. It takes `{machine}` (the
server), `{key}` (the album's rating key), `{guid}`, `{guid_id}` (the part after `plex://album/`) and `{guid_q}`
(the guid, URL-encoded).

**Now-playing widget:** with Plex set up, long-press the phone's home screen → Widgets → Crate → **Now playing**. It
shows what's playing on Plex with ⏮ ⏯ ⏭, and what Crate is downloading underneath. With Plex Pass, Settings →
Plex → **Turn on instant updates** makes it update the moment a track changes.

**Checked in Plex:** a few minutes after filing an album, Crate checks Plex shows it under the right artist, with
its cover and every track, and notifies you (with a link to the album in Plex) if not.

### Lidarr and tour dates (optional)

Both read keys that are already in `~/docker/.env` (for Lidarr and the Mac's tour alerts). Pass them to Crate in
`docker-compose.yml`, under the crate service's `environment:`, without copying the values anywhere:

```yaml
      - CRATE_LIDARR_API_KEY=${LIDARR_API_KEY}
      - CRATE_TICKETMASTER_API_KEY=${TICKETMASTER_API_KEY}
```

Crate reads Lidarr's albums every half hour (`CRATE_LIDARR_URL`, default `http://lidarr:8686`) and marks the ones
Lidarr is looking for. Artist pages show upcoming shows near the places in `CRATE_TOUR_PLACES`
(`name:lat:lon:miles;...`, default Silverstone, London and Birmingham, as the tour alerts use).

**Mac memory on the status card:** see [host/README.md](host/README.md).

### Away from home (Cloudflare)

This uses the same pattern as Reads and The Long Run.

1. **Tunnel:** in Cloudflare Zero Trust → Networks → Tunnels, open the existing tunnel and add a public hostname
   `crate.paulholmes.xyz` → `http://crate:8689`. cloudflared shares Docker's `docker_default` network with Crate.
2. **Access app:** Access → Applications → add a self-hosted app for `crate.paulholmes.xyz`. Copy its *Application
   Audience (AUD) tag*.
3. **Service token for the phone:** Access → Service Auth → create a service token. Then add a policy to the app with
   action **Service Auth** that allows that token. Enter its Client ID and Secret in the app's Settings, under
   "Away from home". Keep the secret out of git.
4. In `~/docker/crate/.env`, set `CRATE_PUBLIC_HOST`, `CRATE_ACCESS_TEAM_DOMAIN` (`<team>.cloudflareaccess.com`) and
   `CRATE_ACCESS_AUD`, then restart Crate.

The server checks the Access token itself as a second lock. Requests through the tunnel without a valid one are
refused, even with the API token, so if the Access app were ever removed Crate wouldn't go public. If
`CRATE_PUBLIC_HOST` is set without the Access settings, the server refuses to start. Requests on the home network
aren't checked.

### Requesting without the app

An ntfy action button that queues an album in one tap:

```
Actions: http, Get it, http://HOST:8689/add?artist=Hammock&album=Universalis&token=TOKEN, method=GET
```

### API

| Method | Path | |
|---|---|---|
| GET | `/search?q=…` | Albums from MusicBrainz. Optional: `field` (any, artist, album), `type` (e.g. `album,ep`), `year_from`, `year_to`, `studio_only`. Each result has `in_library` (`mbid`, `name` or null), `request_id` and `request_status` |
| POST | `/requests` | New request: `{artist, album}` or `{release_group_mbid}`. Returns the open request if there is one already |
| GET | `/add?artist=&album=&mbid=` | The same, as a link |
| GET | `/requests` | List with progress |
| GET | `/requests/{id}` | Detail: ranked sources, downloads, event log |
| POST | `/requests/{id}/retry` | Search again now |
| POST | `/requests/{id}/candidates/{cid}/pick` | Use this source |
| DELETE | `/requests/{id}` | Cancel |
| POST | `/devices` | Register a phone for push: `{endpoint, p256dh, auth, name}` (the app does this) |
| DELETE | `/devices?endpoint=…` | Unregister it |
| POST | `/notifications/test` | Push a test notification to every registered phone |
| GET | `/library/status` | Album count, last scan, progress while scanning |
| POST | `/library/scan` | Rescan now (in the background; only changed folders are re-read) |
| GET | `/status` | Soulseek, the drives, Plex, the Mac's memory (see `host/README.md`) and Crate's own: ok / warn / bad |
| GET | `/library/upgrades` | Albums only as MP3/AAC, and albums missing tracks, most played in Plex first |
| GET | `/library/unplayed` | Albums Crate filed over a month ago that you've never played in Plex |
| GET | `/library/duplicates` | Albums in the library more than once, the best copy first; `certain: false` when they only share a name |
| GET | `/artists/tours?name=` | Upcoming shows near you (Ticketmaster), soonest first |
| POST | `/library/upgrade` | `{path, want: flac\|complete}`: an upgrade request; the old copy goes to `.crate-replaced` |
| GET | `/artists?name=` | An artist's albums and EPs, marked In library / requested (or `{choose}` if ambiguous) |
| POST | `/artists/auto` | `{id, name, on}`: request this artist's new releases without asking, or stop |
| POST | `/artists/choose` | Which artist a name means, remembered |
| POST | `/requests/many` | Several requests at once (an artist page's Get the gaps) |
| POST | `/share` | `{text}`: the album a shared Spotify/Apple Music/Bandcamp/Deezer/Tidal/YouTube link is about |
| POST | `/picks` | A newsletter issue: `{week: "YYYY-MM-DD", title, picks: [{artist, album, mbid?, blurb?, score?, outlet?, review_url?, release_date?, type?}]}`. Sending the same date and title again replaces that issue (hidden picks stay hidden); missing MBIDs are looked up in the background |
| GET | `/albums/{id}` | An album page: a MusicBrainz release-group ID, or `deezer:…`, `itunes:…`, `discogs:…`. Tracks, type, date, label, editions, `in_library` and request status. Cached for 3 days |
| GET | `/albums?artist=&album=` | The same, by name: MusicBrainz first, then the catalogues. 404 when nobody has it |
| GET | `/picks?week=&title=` | An issue's picks (the newest by default; a date alone gives its first issue), with `issues` (`week`, `title`, `count`), cover URLs, `in_library` and request status. Hidden picks are left out |
| GET | `/picks/issues` | Just the issues, newest first |
| POST | `/picks/get?week=&title=` | Get all: requests every pick in the issue you don't have or haven't asked for |
| POST | `/picks/{id}/hide` | Not interested (`?hidden=false` undoes it). Hidden picks are never suggested again |
| GET | `/plex?artist=&album=` | `{enabled, url}`: the album's Plex/Plexamp link, or null if Plex isn't set up or doesn't have it |
| GET | `/nowplaying` | For the home-screen widget: what Plex is playing (covers inline as data: URLs) and what's downloading |
| POST | `/nowplaying/{player}/{command}` | `previous`, `next`, `play` or `pause` on a Plex player |
| POST | `/plex/webhook?key=…` | Plex's webhook (Plex Pass): playback wakes the widgets; new albums are checked |
| GET | `/plex/webhook` | Whether the webhook is on the Plex account, and when Plex last called |
| POST | `/plex/webhook/setup` | Add Crate's webhook to the Plex account, keeping the others |
| GET | `/watch` | The new-release check: last run, how many it found, progress while it runs |
| GET | `/summary` | What the Sunday summary would say now |
| POST | `/watch/run` | Check your artists for new releases now |

Send the token as `Authorization: Bearer <token>` or `?token=`.

### Soulseek settings that matter most

- **Forward slskd's listen port** (50300) on the router. Without it, a transfer fails whenever the other person
  hasn't opened theirs either.
- **Share a folder of music.** Many users block or deprioritise people who share nothing.
