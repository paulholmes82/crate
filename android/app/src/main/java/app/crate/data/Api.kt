package app.crate.data

import android.content.Context
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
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
)

@Serializable
data class Breakdown(val matched: Int = 0, val tracks: Int = 0, val coverage: Double = 0.0)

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
)

@Serializable
data class NewRequest(
    @SerialName("release_group_mbid") val releaseGroupMbid: String? = null,
    val artist: String = "",
    val album: String = "",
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

class ApiException(message: String) : IOException(message)

// ---------------------------------------------------------------- settings

class Prefs(context: Context) {
    private val p = context.getSharedPreferences("crate", Context.MODE_PRIVATE)
    var serverUrl: String
        get() = p.getString("server", "") ?: ""
        set(v) = p.edit().putString("server", v.trim().trimEnd('/')).apply()
    var token: String
        get() = p.getString("token", "") ?: ""
        set(v) = p.edit().putString("token", v.trim()).apply()
    val configured get() = serverUrl.isNotBlank()
}

// ---------------------------------------------------------------- client

class Api(private val prefs: Prefs) {
    private val http = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS) // album searches wait on MusicBrainz
        .build()
    private val json = Json { ignoreUnknownKeys = true; explicitNulls = false }
    private val jsonType = "application/json".toMediaType()

    private fun url(path: String, query: Map<String, String> = emptyMap()): okhttp3.HttpUrl {
        val base = prefs.serverUrl.toHttpUrlOrNull()
            ?: throw ApiException("Set your Crate server address in Settings")
        return base.newBuilder().apply {
            path.trim('/').split('/').forEach { addPathSegment(it) }
            query.forEach { (k, v) -> addQueryParameter(k, v) }
        }.build()
    }

    private suspend fun call(req: Request.Builder): String = withContext(Dispatchers.IO) {
        if (prefs.token.isNotBlank()) req.header("Authorization", "Bearer ${prefs.token}")
        try {
            http.newCall(req.build()).execute().use { r ->
                val body = r.body?.string().orEmpty()
                when {
                    r.isSuccessful -> body
                    r.code == 401 -> throw ApiException("The server refused the token. Check Settings.")
                    else -> throw ApiException(detail(body) ?: "Server error ${r.code}")
                }
            }
        } catch (e: ApiException) {
            throw e
        } catch (e: IOException) {
            throw ApiException("Can't reach the Crate server (${e.message ?: "no connection"})")
        }
    }

    private fun detail(body: String): String? = runCatching {
        json.parseToJsonElement(body).let { (it as kotlinx.serialization.json.JsonObject)["detail"] }
            ?.toString()?.trim('"')
    }.getOrNull()

    private suspend inline fun <reified T> get(path: String, query: Map<String, String> = emptyMap()): T =
        json.decodeFromString(call(Request.Builder().url(url(path, query))))

    private suspend inline fun <reified T> post(path: String, body: String = "{}"): T =
        json.decodeFromString(call(Request.Builder().url(url(path)).post(body.toRequestBody(jsonType))))

    suspend fun requests(): List<Job> = get("requests")
    suspend fun request(id: Int): JobDetail = get("requests/$id")
    suspend fun search(q: String, f: SearchFilters = SearchFilters()): List<Album> = get("search", buildMap {
        put("q", q)
        put("field", f.field)
        if (f.types.isNotEmpty()) put("type", f.types.joinToString(","))
        f.yearFrom?.let { put("year_from", it.toString()) }
        f.yearTo?.let { put("year_to", it.toString()) }
        if (f.studioOnly) put("studio_only", "true")
    })
    suspend fun create(album: Album): Job =
        post("requests", json.encodeToString(NewRequest(album.id.ifBlank { null }, album.artist, album.title)))
    suspend fun createByMbid(mbid: String): Job = post("requests", json.encodeToString(NewRequest(mbid)))
    suspend fun retry(id: Int): Job = post("requests/$id/retry")
    suspend fun pick(id: Int, candidate: Int): Job = post("requests/$id/candidates/$candidate/pick")
    suspend fun cancel(id: Int): Job =
        json.decodeFromString(call(Request.Builder().url(url("requests/$id")).delete()))
    /** The newest APK on the GitHub Releases page (no token needed: the repository is public). */
    suspend fun latestRelease(repo: String): AppRelease = withContext(Dispatchers.IO) {
        val req = Request.Builder().url("https://api.github.com/repos/$repo/releases/latest")
            .header("Accept", "application/vnd.github+json").build()
        try {
            http.newCall(req).execute().use { r ->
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
