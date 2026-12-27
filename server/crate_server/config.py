"""Settings, read from environment variables prefixed CRATE_ (or a .env file)."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CRATE_", env_file=".env", extra="ignore")

    # slskd
    slskd_url: str = "http://slskd:5030"
    slskd_api_key: str = ""
    # slskd's downloads folder, as mounted inside THIS container
    slskd_download_dir: str = "/downloads"

    # Your music library: finished albums go to <library>/<Artist>/<Album (Year)>/
    import_dir: str = "/music"
    # How often to rescan the library for "In library" flags (it also notices Crate's own imports at once)
    library_scan_hours: float = 24

    db_path: str = "/data/crate.db"
    # The Mac's memory and swap, written every minute by host/crate-host-stats.sh (see host/README.md). New
    # downloads wait while swap is at swap_critical_gb or more (the OrbStack watchdog's level) or memory pressure
    # is critical.
    host_stats_path: str = "/data/host-stats.json"
    # 0.10: put each album Crate files in a "From Crate" collection in Plex, labelled with where it came from
    plex_shelf: bool = True
    # 0.11: synced lyrics (.lrc) from LRCLIB for each album Crate files
    lyrics: bool = True
    # 0.11: Lidarr, so albums it already has or is after are marked (and not fetched twice). The API key is in
    # Lidarr's Settings → General.
    lidarr_url: str = "http://lidarr:8686"
    lidarr_api_key: str = ""
    # 0.11: tour dates on artist pages, from Ticketmaster's Discovery API (a free key), near these places:
    # "name:lat:lon:radius_miles", separated by semicolons
    ticketmaster_api_key: str = ""
    tour_places: str = "Silverstone:52.0870:-1.0169:30;London:51.5074:-0.1278:20;Birmingham:52.4862:-1.8904:20"
    swap_warn_gb: float = 4
    swap_critical_gb: float = 5
    port: int = 8689

    # Protects the API. Send as "Authorization: Bearer <token>" or ?token=<token>
    api_token: str = ""
    # Away from home through a Cloudflare tunnel + Access app (leave all three empty for home only).
    # Requests through the tunnel must carry a valid Access token for this app's audience.
    public_host: str = ""          # e.g. crate.paulholmes.xyz
    access_team_domain: str = ""   # e.g. your-team.cloudflareaccess.com
    access_aud: str = ""           # the Access app's Application Audience (AUD) tag

    # ntfy (leave ntfy_url empty to disable)
    ntfy_url: str = ""
    ntfy_topic: str = "crate"
    ntfy_token: str = ""

    # MusicBrainz asks for a contact (email or URL) in the User-Agent
    musicbrainz_url: str = "https://musicbrainz.org/ws/2"
    contact: str = "https://github.com/paulholmes82/crate"

    # Albums MusicBrainz doesn't have yet are looked up on Deezer and Apple Music (no setup), and on Discogs with a
    # free personal token (discogs.com/settings/developers). They're re-checked on MusicBrainz every few days.
    discogs_token: str = ""
    itunes_country: str = "GB"
    mb_recheck_days: float = 3

    # New releases from your artists: once a week, albums and EPs by artists in your library, from six weeks ago
    # to six months ahead, go into Picks as "From your artists". watch_types can add "single".
    watch_enabled: bool = True
    watch_every_days: float = 7
    watch_types: str = "album,ep"

    # One notification on Sunday at 6 pm: what arrived, what needs you and new picks
    weekly_summary: bool = True

    # Plex (optional): scan each album as soon as it's filed, and offer "Play in Plexamp". Make a token for Crate
    # yourself (see the README). plex_music_dir is the library folder as Plex sees it (Crate sees it as import_dir).
    # plexamp_link: the link the app opens, with {machine}, {key}, {guid}, {guid_id} or {guid_q}; empty = Plex web.
    plex_url: str = ""             # e.g. http://host.docker.internal:32400
    plex_token: str = ""
    plex_music_dir: str = "/Volumes/LaCie/Music"
    plexamp_link: str = ""
    # Where Plex should send its webhook (instant widget updates, Plex Pass). Empty: http://localhost:<port>, which
    # works when Plex runs on the same Mac as Crate's container.
    plex_webhook_url: str = ""

    # Optional AcoustID fingerprint check (needs fpcalc; free key from acoustid.org)
    acoustid_key: str = ""

    # Accepted formats, best first. Anything else is ignored.
    formats: str = "flac,mp3"
    min_mp3_bitrate: int = 256

    search_timeout_s: int = 45
    # Give up on a source if nothing has started arriving after this long
    queue_timeout_min: float = 10
    # Give up on a source if a started download makes no progress for this long
    stall_timeout_min: float = 3
    # Sources to try per round before scheduling a retry
    max_sources_per_round: int = 6
    # Below this match score, ask you to pick instead of downloading automatically
    auto_accept_score: float = 0.70
    # Hours to wait before each new round of searching (then give up)
    retry_schedule_hours: str = "1,6,24,72,168"
    # Allowed track length difference (seconds) vs MusicBrainz
    duration_tolerance_s: float = 7
    poll_interval_s: float = 5

    @property
    def format_prefs(self) -> list[str]:
        return [f.strip().lower().lstrip(".") for f in self.formats.split(",") if f.strip()]

    @property
    def retry_hours(self) -> list[float]:
        return [float(h) for h in self.retry_schedule_hours.split(",") if h.strip()]
