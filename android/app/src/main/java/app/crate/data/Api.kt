package app.crate.data

import android.content.Context
import android.net.Uri
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.util.concurrent.TimeUnit

// ---------------------------------------------------------------- models

@Serializable
data class Job(
    val id: Int,
    val artist: String,
    val album: String,
    val status: String,
    val reason: String? = null,
    @SerialName("tracks_total") val tracksTotal: Int? = null,
    @SerialName("tracks_done") val tracksDone: Int = 0,
    @SerialName("tracks_downloading") val tracksDownloading: Int = 0,
    @SerialName("cover_url") val coverUrl: String? = null,
    @SerialName("release_date") val releaseDate: String? = null,
    @SerialName("updated_at") val updatedAt: Double = 0.0,
    /** Where the tracklist came from when MusicBrainz didn't have it: deezer, itunes, discogs or soulseek. */
    val source: String? = null,
)

@Serializable
data class Breakdown(
    val matched: Int = 0, val tracks: Int = 0, val coverage: Double = 0.0,
    /** Judged without a tracklist (the folder alone): [agree] is how many other folders have as many tracks. */
    val loose: Boolean = false, val agree: Int = 0,
)

@Serializable
data class Candidate(
    val id: Int,
    val username: String,
    val directory: String,
    val score: Double,
    val fmt: String,
    val status: String,
    val reason: String? = null,
    @SerialName("file_count") val fileCount: Int = 0,
    val breakdown: Breakdown = Breakdown(),
)

@Serializable
data class Download(
    val id: Int,
    @SerialName("track_pos") val trackPos: Int,
    val username: String,
    val status: String,
    val state: String? = null,
    val bytes: Long = 0,
    val size: Long = 0,
    val reason: String? = null,
)

@Serializable
data class Event(val ts: Double, val message: String)

@Serializable
data class JobDetail(
    val id: Int,
    val artist: String,
    val album: String,
    val status: String,
    val reason: String? = null,
    @SerialName("tracks_total") val tracksTotal: Int? = null,
    @SerialName("tracks_done") val tracksDone: Int = 0,
    @SerialName("tracks_downloading") val tracksDownloading: Int = 0,
    @SerialName("cover_url") val coverUrl: String? = null,
    val source: String? = null,
    val candidates: List<Candidate> = emptyList(),
    val downloads: List<Download> = emptyList(),
    val events: List<Event> = emptyList(),
)

@Serializable
data class Album(
    val id: String,
    val title: String,
    val artist: String,
    val year: String? = null,
    val date: String? = null,
    val type: String? = null,
    @SerialName("cover_url") val coverUrl: String? = null,
    /** "mbid" or "name" when this album is already in your library (how it matched), else null. */
    @SerialName("in_library") val inLibrary: String? = null,
    /** The request for this album, if you've asked for it already. */
    @SerialName("request_id") val requestId: Int? = null,
    @SerialName("request_status") val requestStatus: String? = null,
    /** On artist pages: false for live albums, compilations, remixes and the like. */
    val studio: Boolean = true,
    /** Search results from Deezer or Apple Music, when MusicBrainz was busy or didn't know the album. */
    val source: String? = null,
    /** "has" or "wanted" when Lidarr already has this album or is looking for it. */
    val lidarr: String? = null,
)

/** An artist's page: their albums and EPs, newest first. With [choose] set, the name could be several artists. */
@Serializable
data class ArtistPage(
    val id: String? = null,
    val name: String = "",
    val disambiguation: String? = null,
    val country: String? = null,
    val albums: List<Album> = emptyList(),
    @SerialName("in_library") val inLibrary: Int = 0,
    val gaps: Int = 0,
    val choose: List<ArtistOption>? = null,
    /** Whether the server can look up tour dates (it has a Ticketmaster key). */
    val tours: Boolean = false,
    /** Whether their new albums are requested without asking; null when the server can't (older, or the check is off). */
    @SerialName("auto_get") val autoGet: Boolean? = null,
)

@Serializable
data class ArtistOption(val id: String, val name: String, val disambiguation: String? = null, val country: String? = null)

@Serializable
data class ArtistChoice(val name: String, val id: String, @SerialName("artist_name") val artistName: String)

/** An artist whose new albums are requested without asking. */
@Serializable
data class AutoArtist(val id: String, val name: String)

@Serializable
data class ManyRequests(val requests: List<NewRequest>)

@Serializable
data class ManyResult(val created: Int = 0, val existing: Int = 0)

/** What a shared link is about (POST /share). [id]: the album's catalogue id, when found. */
@Serializable
data class ShareResult(
    val found: Boolean = false,
    val artist: String = "",
    val album: String? = null,
    val track: String? = null,
    val source: String? = null,
    val id: String? = null,
)

@Serializable
data class SharedText(val text: String)

@Serializable
data class UpgradeOffer(
    val want: String,
    val path: String,
    @SerialName("request_id") val requestId: Int? = null,
    @SerialName("request_status") val requestStatus: String? = null,
)

/** GET /library/upgrades: albums only in a lossy format, and albums missing tracks, most played first. */
@Serializable
data class LibraryUpgrades(
    val lossy: List<UpgradeItem> = emptyList(),
    val incomplete: List<UpgradeItem> = emptyList(),
    /** Albums checked against MusicBrainz for missing tracks so far, and still to check. */
    val checked: Int = 0,
    @SerialName("to_check") val toCheck: Int = 0,
    /** Albums the library scan hasn't counted yet (straight after updating to 0.9). */
    val unread: Int = 0,
)

@Serializable
data class UpgradeItem(
    val path: String,
    val artist: String? = null,
    val album: String? = null,
    val year: String? = null,
    @SerialName("rg_mbid") val rgMbid: String? = null,
    val tracks: Int? = null,
    val fmt: String? = null,
    val plays: Int = 0,
    val expected: Int? = null,
    val missing: Int? = null,
    @SerialName("request_id") val requestId: Int? = null,
    @SerialName("request_status") val requestStatus: String? = null,
)

@Serializable
data class UpgradeAsk(val path: String, val want: String)

/** GET /library/unplayed: albums Crate filed over a month ago that you've never played in Plex. */
@Serializable
data class Unplayed(val albums: List<UnplayedAlbum> = emptyList(), val plex: Boolean = true)

@Serializable
data class UnplayedAlbum(
    @SerialName("request_id") val requestId: Int,
    val artist: String,
    val album: String,
    @SerialName("rg_mbid") val rgMbid: String? = null,
    val origin: String? = null,
    @SerialName("filed_at") val filedAt: Double,
)

/** GET /library/duplicates: albums in the library more than once, the best copy of each first. */
@Serializable
data class Duplicates(val albums: List<DuplicateAlbum> = emptyList())

@Serializable
data class DuplicateAlbum(
    val artist: String,
    val album: String,
    /** False when they only share a name, and could be different albums. */
    val certain: Boolean = true,
    val plays: Int = 0,
    val copies: List<AlbumCopy> = emptyList(),
)

@Serializable
data class AlbumCopy(val path: String, val folder: String, val tracks: Int? = null, val fmt: String? = null)

/** The issue a pick is in, as a request origin: the server labels the album in Plex with it. */
fun pickOrigin(title: String?): String = when (title) {
    "From your artists" -> "new release"
    "For you" -> "for you"
    else -> "picks"
}

/** What to say about an album Lidarr knows: null when it doesn't, or the album is already yours. */
fun lidarrNote(state: String?): String? = when (state) {
    "wanted" -> "Lidarr is looking for this too"
    "has" -> "Lidarr has this"
    else -> null
}

/** GET /artists/tours: upcoming shows near you, soonest first. */
@Serializable
data class Tours(val enabled: Boolean = false, val shows: List<TourShow> = emptyList())

@Serializable
data class TourShow(
    val date: String? = null,
    val time: String? = null,
    val name: String? = null,
    val venue: String? = null,
    val city: String? = null,
    val near: String? = null,
    val url: String? = null,
)

/** "Tue 2 Mar 2027 · Venue, City" (the year only when it isn't this year). */
fun showLine(s: TourShow, thisYear: Int = java.time.LocalDate.now().year): String {
    val day = runCatching { java.time.LocalDate.parse(s.date) }.getOrNull()?.let { d ->
        val fmt = if (d.year == thisYear) "EEE d MMM" else "EEE d MMM yyyy"
        d.format(java.time.format.DateTimeFormatter.ofPattern(fmt, java.util.Locale.UK))
    } ?: s.date
    val place = listOfNotNull(s.venue, s.city).joinToString(", ")
    return listOfNotNull(day, place.ifBlank { null }).joinToString(" · ")
}

/** Bandcamp's album search, for buying from the artist. */
fun bandcampSearch(artist: String, album: String): String =
    "https://bandcamp.com/search?item_type=a&q=" + java.net.URLEncoder.encode("$artist $album".trim(), "UTF-8")

/** GET /status: each check is ok, warn, bad or unknown; held says why new downloads are waiting, if they are. */
@Serializable
data class ServerStatus(
    val level: String = "ok",
    val checks: List<StatusCheck> = emptyList(),
    val held: String? = null,
)

@Serializable
data class StatusCheck(val name: String, val level: String, val detail: String = "")

/** One of the weekly newsletter's recommendations. */
@Serializable
data class AlbumTrack(val disc: Int = 1, val number: Int = 0, val title: String = "",
                      @SerialName("length_ms") val lengthMs: Long? = null)

@Serializable
data class Edition(
    val id: String,
    val title: String? = null,
    val date: String? = null,
    val country: String? = null,
    val format: String? = null,
    val label: String? = null,
    val tracks: Int = 0,
    val disambiguation: String? = null,
)

/** The album page: tracklist and details, from MusicBrainz or (when it lacks the album) another catalogue. */
@Serializable
data class AlbumDetail(
    val id: String,
    /** musicbrainz, deezer, itunes or discogs */
    val source: String = "musicbrainz",
    val title: String,
    val artist: String,
    val type: String? = null,
    val date: String? = null,
    val label: String? = null,
    @SerialName("cover_url") val coverUrl: String? = null,
    /** The album on the catalogue's own site. */
    val link: String? = null,
    val tracks: List<AlbumTrack> = emptyList(),
    val discs: Int = 1,
    @SerialName("length_ms") val lengthMs: Long? = null,
    val editions: List<Edition> = emptyList(),
    @SerialName("in_library") val inLibrary: String? = null,
    @SerialName("request_id") val requestId: Int? = null,
    @SerialName("request_status") val requestStatus: String? = null,
    val lidarr: String? = null,
)

/** "Deezer" for "deezer", and so on. */
fun sourceName(source: String?): String = when (source) {
    null, "musicbrainz" -> "MusicBrainz"
    "deezer" -> "Deezer"
    "itunes" -> "Apple Music"
    "discogs" -> "Discogs"
    "soulseek" -> "Soulseek"
    else -> source.replaceFirstChar(Char::uppercase)
}

@Serializable
data class Pick(
    val id: Int,
    val artist: String,
    val album: String,
    val mbid: String? = null,
    val blurb: String? = null,
    val score: String? = null,
    val outlet: String? = null,
    @SerialName("review_url") val reviewUrl: String? = null,
    @SerialName("release_date") val releaseDate: String? = null,
    val type: String? = null,
    @SerialName("cover_url") val coverUrl: String? = null,
    /** For the album page: a MusicBrainz ID, or deezer:/itunes:/discogs: when MusicBrainz lacks it. */
    @SerialName("album_id") val albumId: String? = null,
    @SerialName("in_library") val inLibrary: String? = null,
    @SerialName("request_id") val requestId: Int? = null,
    @SerialName("request_status") val requestStatus: String? = null,
    val lidarr: String? = null,
)

@Serializable
data class PicksIssue(val week: String, val title: String = "Music Picks", val count: Int = 0) {
    /** Issues are a date plus a name: two can share a date. */
    val key get() = "$week|$title"
}

@Serializable
data class GetAllResult(val requested: Int = 0, val ids: List<Int> = emptyList())

@Serializable
data class WatchStatus(
    val enabled: Boolean = true,
    val running: Boolean = false,
    val artists: Int = 0,
    val checked: Int = 0,
    val found: Int = 0,
    val error: String? = null,
    @SerialName("last_run_at") val lastRunAt: Double? = null,
    @SerialName("last_found") val lastFound: Int = 0,
    /** Artists on auto-get. */
    @SerialName("auto_artists") val autoArtists: List<AutoArtist> = emptyList(),
)

@Serializable
data class PicksWeek(
    val weeks: List<String> = emptyList(),
    val issues: List<PicksIssue> = emptyList(),
    val week: String? = null,
    val title: String? = null,
    val picks: List<Pick> = emptyList(),
)

@Serializable
data class NowPlaying(
    val enabled: Boolean = false,
    val error: String? = null,
    val sessions: List<PlexSession> = emptyList(),
    val downloading: List<Downloading> = emptyList(),
    /** Plex's webhook has been heard from lately: a push arrives on every playback change. */
    val live: Boolean = false,
)

@Serializable
data class PlexSession(
    val id: String,
    val title: String,
    val artist: String = "",
    val album: String = "",
    @SerialName("duration_ms") val durationMs: Long = 0,
    @SerialName("offset_ms") val offsetMs: Long = 0,
    val state: String = "playing",
    val player: String = "",
    @SerialName("player_id") val playerId: String,
    /** The cover as a data: URL (so the widget needs no Plex token), or null. */
    val art: String? = null,
    /** The library has this album only as MP3 ("flac") or missing tracks ("complete"). */
    val upgrade: UpgradeOffer? = null,
) {
    val playing: Boolean get() = state == "playing" || state == "buffering"
}

@Serializable
data class Downloading(
    val id: Int,
    val artist: String,
    val album: String,
    @SerialName("tracks_done") val tracksDone: Int = 0,
    @SerialName("tracks_total") val tracksTotal: Int? = null,
)

@Serializable
data class PlexLink(val enabled: Boolean = false, val url: String? = null)

@Serializable
data class LibraryStatus(
    val albums: Int = 0,
    @SerialName("last_scan_at") val lastScanAt: Double? = null,
    val scanning: Boolean = false,
    val scanned: Int = 0,
    @SerialName("to_scan") val toScan: Int = 0,
    val error: String? = null,
)

@Serializable
data class NewDevice(val endpoint: String, val p256dh: String? = null, val auth: String? = null, val name: String? = null,
    /** What this app understands beyond notifications: "nowplaying" wakes the widget when Plex's playback changes. */
    val features: List<String> = emptyList())

/** Whether Plex calls Crate's webhook on playback (Plex Pass), which makes the widget update instantly. */
@Serializable
data class PlexWebhook(
    val enabled: Boolean = false,
    /** null: plex.tv couldn't be asked */
    val registered: Boolean? = null,
    @SerialName("last_event_at") val lastEventAt: Double? = null,
)

@Serializable
data class WebhookSetup(val ok: Boolean = false, val result: String = "")

@Serializable
data class DeviceResult(val id: Int = 0, val devices: Int = 0)

@Serializable
data class TestResult(val devices: Int = 0, val delivered: Int = 0)

@Serializable
data class NewRequest(
    @SerialName("release_group_mbid") val releaseGroupMbid: String? = null,
    val artist: String = "",
    val album: String = "",
    /** Where it came from, for the label on Plex's From Crate shelf: picks, new release or for you. */
    val origin: String? = null,
)

@Serializable
data class ReleaseAsset(val name: String, @SerialName("browser_download_url") val url: String)

@Serializable
data class GithubRelease(
    @SerialName("tag_name") val tag: String,
    val name: String? = null,
    val assets: List<ReleaseAsset> = emptyList(),
)

/** A published build: tags look like app-v0.1.0-12, where 12 is the build number. */
data class AppRelease(val versionName: String, val build: Int, val apkUrl: String?)

/** What the Find screen narrows a search by. Empty types means every type. */
data class SearchFilters(
    val types: Set<String> = emptySet(), // album, ep, single
    val field: String = "any",           // any, artist, album
    val yearFrom: Int? = null,
    val yearTo: Int? = null,
    val studioOnly: Boolean = false,
) {
    val active get() = this != SearchFilters()
}

/** [code] is the server's HTTP status when it answered (404: no such thing). */
class ApiException(message: String, val code: Int? = null) : IOException(message)

// ---------------------------------------------------------------- settings

class Prefs(context: Context) {
    private val p = context.getSharedPreferences("crate", Context.MODE_PRIVATE)
    private fun str(key: String) = p.getString(key, "") ?: ""
    private fun put(key: String, v: String) = p.edit().putString(key, v.trim()).apply()

    /** On the home network, e.g. http://192.168.1.10:8689 */
    var serverUrl: String
        get() = str("server")
        set(v) = put("server", v.trim().trimEnd('/'))
    var token: String
        get() = str("token")
        set(v) = put("token", v)

    /** Away from home, through Cloudflare, e.g. https://crate.example.xyz */
    var remoteUrl: String
        get() = str("remote").let(::cloudflareAddress)
        set(v) = put("remote", cloudflareAddress(v))
    /** Cloudflare Access service token. Pasting "CF-Access-Client-Id: abc" works as well as "abc". */
    var accessId: String
        get() = str("access_id")
        set(v) = put("access_id", stripHeaderName(v))
    var accessSecret: String
        get() = str("access_secret")
        set(v) = put("access_secret", stripHeaderName(v))

    // ---- notifications (see push/)
    /** This phone's UnifiedPush endpoint and Web Push keys, from the ntfy app. Blank: none. */
    var pushEndpoint: String
        get() = str("push_endpoint")
        set(v) = put("push_endpoint", v)
    var pushP256dh: String
        get() = str("push_p256dh")
        set(v) = put("push_p256dh", v)
    var pushAuth: String
        get() = str("push_auth")
        set(v) = put("push_auth", v)
    /** The endpoint the server last accepted (re-sent when it differs, or on every launch to be safe). */
    var pushSentTo: String
        get() = str("push_sent")
        set(v) = put("push_sent", v)
    /** Why instant notifications aren't working, if they aren't. */
    var pushProblem: String
        get() = str("push_problem")
        set(v) = put("push_problem", v)
    /** The fallback check's last view of each request's status, as "id=status,id=status". Null: hasn't looked yet. */
    var seenStatuses: Map<Int, String>?
        get() = if (!p.contains("seen_statuses")) null else str("seen_statuses").split(',').mapNotNull {
            val (k, v) = it.split('=', limit = 2).takeIf { p -> p.size == 2 } ?: return@mapNotNull null
            k.toIntOrNull()?.let { id -> id to v }
        }.toMap()
        set(v) = if (v == null) p.edit().remove("seen_statuses").apply()
            else put("seen_statuses", v.entries.joinToString(",") { "${it.key}=${it.value}" })

    /** Picks issues already looked at (their keys), for the Picks tab's badge. Null until the first check. */
    var seenIssues: Set<String>?
        get() = if (p.contains("seen_issues")) str("seen_issues").split('\n').filter { it.isNotBlank() }.toSet() else null
        set(v) = if (v == null) p.edit().remove("seen_issues").apply()
            else p.edit().putString("seen_issues", v.joinToString("\n")).apply()

    val configured get() = serverUrl.isNotBlank() || remoteUrl.isNotBlank()
    val hasRemote get() = remoteUrl.isNotBlank()
}

/** Cloudflare only serves Crate over https: "crate.example.xyz" and "http://crate.example.xyz" both mean https. */
internal fun cloudflareAddress(raw: String): String {
    val v = raw.trim().trimEnd('/')
    return when {
        v.isBlank() -> ""
        v.startsWith("https://", ignoreCase = true) -> v
        // Kept as typed: a local address (only ever used for testing)
        v.startsWith("http://", ignoreCase = true) &&
            Regex("""^http://(localhost|\d+\.\d+\.\d+\.\d+|\[[0-9a-f:]+\])(:\d+)?(/.*)?$""",
                RegexOption.IGNORE_CASE).matches(v) -> v
        v.startsWith("http://", ignoreCase = true) -> "https://" + v.substring(7)
        else -> "https://$v"
    }
}

internal fun stripHeaderName(raw: String) =
    raw.trim().replace(Regex("^CF-Access-Client-(Id|Secret)\\s*:\\s*", RegexOption.IGNORE_CASE), "").trim()

private class Answer(val code: Int, val body: String, val location: String, val contentType: String) {
    /**
     * Cloudflare Access answers a refused service token with a redirect to its login page, the login page
     * itself, or (when the only policy is Service Auth) an HTML 403. Crate's own answers are JSON.
     */
    val isAccessLogin get() = (code in 300..399 && "cloudflareaccess.com" in location) ||
        ((code in 200..299 || code == 403) && contentType.startsWith("text/html"))
}

/** Which address the app is talking to. */
enum class Route(val label: String) { Home("home Wi-Fi"), Remote("Cloudflare") }

// ---------------------------------------------------------------- client

class Api(private val prefs: Prefs) {
    // The home address gets a short connect timeout: away from home it simply doesn't answer,
    // and we want to fall back to Cloudflare quickly.
    private val homeHttp = OkHttpClient.Builder()
        .connectTimeout(3, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS) // album searches wait on MusicBrainz
        .build()
    // Through Cloudflare, a refused service token shows up as a redirect to the Access login page:
    // don't follow it, so we can say what's wrong.
    private val remoteHttp = homeHttp.newBuilder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .followRedirects(false).followSslRedirects(false)
        .build()
    private val json = Json { ignoreUnknownKeys = true; explicitNulls = false }
    private val jsonType = "application/json".toMediaType()

    /** The route that last worked. Observable, for Settings. */
    var route by mutableStateOf<Route?>(null)
        private set
    /** When home last failed to connect. Home is tried first again a minute later (say, after Crate restarts). */
    private var homeFailedAt = 0L
    internal var clock: () -> Long = System::currentTimeMillis

    private fun base(r: Route) = when (r) {
        Route.Home -> prefs.serverUrl
        Route.Remote -> prefs.remoteUrl
    }.toHttpUrlOrNull()

    private fun routes(only: Route?): List<Route> {
        val all = Route.entries.filter { base(it) != null && (only == null || it == only) }
        if (all.isEmpty()) throw ApiException("Set your Crate server address in Settings")
        val homeDown = clock() - homeFailedAt < 60_000
        return all.sortedBy { if (it == Route.Home && !homeDown) 0 else if (it == Route.Home) 2 else 1 }
    }

    private fun url(r: Route, path: String, query: Map<String, String>): HttpUrl =
        base(r)!!.newBuilder().apply {
            path.trim('/').split('/').forEach { addEncodedPathSegment(it) }
            query.forEach { (k, v) -> addQueryParameter(k, v) }
        }.build()

    /**
     * Sends the request on the last route that worked, and on the other one if that can't connect.
     * Only connection failures fall through: an answer from the server (even an error) is final.
     * [route] is Compose state, so it's set here, on the caller's thread (the main one, for screens), never from
     * the network thread: a write from there while a screen recomposes can break Compose.
     */
    private suspend fun call(method: String, path: String, query: Map<String, String> = emptyMap(),
                             body: String? = null, only: Route? = null): String {
        val (used, result) = withContext(Dispatchers.IO) { send(method, path, query, body, only) }
        if (used != null || only == null) route = used
        return result.getOrThrow()
    }

    /** The route that answered (null if none did), and the answer or what went wrong. */
    private fun send(method: String, path: String, query: Map<String, String>, body: String?,
                     only: Route?): Pair<Route?, Result<String>> {
        var failure: IOException? = null
        for (r in routes(only)) {
            val req = Request.Builder().url(url(r, path, query))
                .method(method, body?.toRequestBody(jsonType))
            if (prefs.token.isNotBlank()) req.header("Authorization", "Bearer ${prefs.token}")
            if (r == Route.Remote && prefs.accessId.isNotBlank()) {
                req.header("CF-Access-Client-Id", prefs.accessId)
                req.header("CF-Access-Client-Secret", prefs.accessSecret)
            }
            val a = try {
                (if (r == Route.Home) homeHttp else remoteHttp).newCall(req.build()).execute().use { resp ->
                    Answer(resp.code, resp.body?.string().orEmpty(), resp.header("Location").orEmpty(),
                        resp.header("Content-Type").orEmpty())
                }
            } catch (e: IOException) {
                failure = e
                if (r == Route.Home) homeFailedAt = clock()
                continue
            }
            if (r == Route.Remote && a.code in 300..399 && !a.isAccessLogin) {
                // Not Crate answering (Crate never redirects): treat it like a failed connection.
                failure = IOException("Cloudflare redirected to ${a.location.ifBlank { "somewhere else" }}")
                continue
            }
            if (r == Route.Home) homeFailedAt = 0
            return r to when {
                r == Route.Remote && a.isAccessLogin -> Result.failure(ApiException(
                    "Cloudflare didn't accept the service token. Check the Client ID and Secret in Settings."))
                a.code in 200..299 -> Result.success(a.body)
                a.code == 401 -> Result.failure(ApiException("The server refused the token. Check Settings."))
                else -> Result.failure(ApiException(detail(a.body) ?: "Server error ${a.code}", a.code))
            }
        }
        return null to Result.failure(ApiException(
            if (prefs.hasRemote) "Can't reach Crate at home or through Cloudflare (${failure?.message ?: "no connection"})"
            else "Can't reach the Crate server (${failure?.message ?: "no connection"})"))
    }

    private fun detail(body: String): String? = runCatching {
        // A string when Crate wrote it; FastAPI's own (422) is a list, which isn't for reading.
        (json.parseToJsonElement(body).jsonObject["detail"] as? JsonPrimitive)?.contentOrNull
    }.getOrNull()

    private suspend inline fun <reified T> get(path: String, query: Map<String, String> = emptyMap()): T =
        json.decodeFromString(call("GET", path, query))

    private suspend inline fun <reified T> post(path: String, body: String = "{}"): T =
        json.decodeFromString(call("POST", path, body = body))

    suspend fun requests(): List<Job> = get("requests")

    /** Checks one address with the saved settings: null if it works, else what's wrong. */
    suspend fun test(r: Route): String? =
        try { call("GET", "requests", only = r); null } catch (e: ApiException) { e.message }
    suspend fun request(id: Int): JobDetail = get("requests/$id")
    suspend fun search(q: String, f: SearchFilters = SearchFilters()): List<Album> = get("search", buildMap {
        put("q", q)
        put("field", f.field)
        if (f.types.isNotEmpty()) put("type", f.types.joinToString(","))
        f.yearFrom?.let { put("year_from", it.toString()) }
        f.yearTo?.let { put("year_to", it.toString()) }
        if (f.studioOnly) put("studio_only", "true")
    })
    suspend fun create(album: Album, origin: String? = null): Job =
        post("requests", json.encodeToString(NewRequest(album.id.ifBlank { null }, album.artist, album.title, origin)))
    suspend fun duplicates(): Duplicates = get("library/duplicates")
    suspend fun unplayed(): Unplayed = get("library/unplayed")
    suspend fun createByMbid(mbid: String): Job = post("requests", json.encodeToString(NewRequest(mbid)))
    suspend fun status(): ServerStatus = get("status")
    suspend fun upgrades(): LibraryUpgrades = get("library/upgrades")
    suspend fun upgrade(path: String, want: String): Job = post("library/upgrade", json.encodeToString(UpgradeAsk(path, want)))
    suspend fun share(text: String): ShareResult = post("share", json.encodeToString(SharedText(text)))
    suspend fun createMany(albums: List<Album>): ManyResult = post("requests/many", json.encodeToString(
        ManyRequests(albums.map { NewRequest(it.id.ifBlank { null }, it.artist, it.title) })))
    suspend fun artist(name: String?, id: String? = null): ArtistPage = get("artists", buildMap {
        if (!id.isNullOrBlank()) put("id", id) else put("name", name.orEmpty())
    })
    suspend fun tours(name: String): Tours = get("artists/tours", mapOf("name" to name))
    suspend fun chooseArtist(name: String, option: ArtistOption) {
        post<kotlinx.serialization.json.JsonObject>("artists/choose", json.encodeToString(ArtistChoice(name, option.id, option.name)))
    }
    /** Auto-get: request this artist's new albums and EPs without asking, or stop. */
    suspend fun setAutoGet(id: String, name: String, on: Boolean) {
        post<kotlinx.serialization.json.JsonObject>("artists/auto",
            json.encodeToString(kotlinx.serialization.json.buildJsonObject {
                put("id", JsonPrimitive(id)); put("name", JsonPrimitive(name)); put("on", JsonPrimitive(on))
            }))
    }
    suspend fun retry(id: Int): Job = post("requests/$id/retry")
    suspend fun pick(id: Int, candidate: Int): Job = post("requests/$id/candidates/$candidate/pick")
    suspend fun registerDevice(d: NewDevice): DeviceResult = post("devices", json.encodeToString(d))
    suspend fun unregisterDevice(endpoint: String) { call("DELETE", "devices", mapOf("endpoint" to endpoint)) }
    suspend fun testNotification(): TestResult = post("notifications/test")
    suspend fun picks(week: String? = null, title: String? = null): PicksWeek = get("picks", buildMap {
        week?.let { put("week", it) }
        title?.let { put("title", it) }
    })
    suspend fun pickIssues(): List<PicksIssue> = get("picks/issues")
    /** Requests every pick in an issue you don't have and haven't asked for. */
    suspend fun getIssue(week: String, title: String): GetAllResult =
        json.decodeFromString(call("POST", "picks/get", mapOf("week" to week, "title" to title), body = "{}"))
    /** "Not interested" (or, with hidden = false, undo it). */
    suspend fun hidePick(id: Int, hidden: Boolean = true) {
        call("POST", "picks/$id/hide", mapOf("hidden" to hidden.toString()), body = "{}")
    }
    suspend fun watchStatus(): WatchStatus = get("watch")
    suspend fun plexWebhook(): PlexWebhook = get("plex/webhook")
    suspend fun setUpPlexWebhook(): WebhookSetup = post("plex/webhook/setup")
    suspend fun checkNewReleases(): WatchStatus = post("watch/run")
    suspend fun libraryStatus(): LibraryStatus = get("library/status")
    /** For the home-screen widget: what Plex is playing, and what Crate is downloading. */
    suspend fun nowPlaying(artSize: Int = 240): NowPlaying = get("nowplaying", mapOf("art" to artSize.toString()))
    /** previous, next, play or pause on a Plex player. */
    suspend fun playerCommand(playerId: String, command: String) {
        call("POST", "nowplaying/${Uri.encode(playerId)}/$command", body = "{}")
    }
    /** The album's link in Plex/Plexamp, or null if Plex isn't set up on the server or doesn't have it. */
    suspend fun plexLink(artist: String, album: String): String? =
        get<PlexLink>("plex", mapOf("artist" to artist, "album" to album)).url
    suspend fun album(id: String): AlbumDetail = get("albums/${Uri.encode(id, ":")}")  // deezer:123
    suspend fun albumByName(artist: String, album: String): AlbumDetail =
        get("albums", mapOf("artist" to artist, "album" to album))
    suspend fun rescanLibrary(): LibraryStatus = post("library/scan")
    suspend fun cancel(id: Int): Job =
        json.decodeFromString(call("DELETE", "requests/$id"))
    /** The newest APK on the GitHub Releases page (no token needed: the repository is public). */
    suspend fun latestRelease(repo: String): AppRelease = withContext(Dispatchers.IO) {
        val req = Request.Builder().url("https://api.github.com/repos/$repo/releases/latest")
            .header("Accept", "application/vnd.github+json").build()
        try {
            homeHttp.newCall(req).execute().use { r -> // homeHttp follows redirects
                if (!r.isSuccessful) throw ApiException("No release found (GitHub said ${r.code})")
                val rel = json.decodeFromString<GithubRelease>(r.body?.string().orEmpty())
                val m = Regex("""v(.+)-(\d+)$""").find(rel.tag)
                AppRelease(m?.groupValues?.get(1) ?: rel.tag, m?.groupValues?.get(2)?.toInt() ?: 0,
                    rel.assets.firstOrNull { it.name.endsWith(".apk") }?.url)
            }
        } catch (e: ApiException) {
            throw e
        } catch (e: IOException) {
            throw ApiException("Can't reach GitHub (${e.message ?: "no connection"})")
        }
    }
}
