package app.crate.push

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import app.crate.MainActivity
import app.crate.R
import app.crate.data.Job
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

/** What the server pushes (and what the fallback check makes up from request statuses). */
@Serializable
data class PushEvent(
    val v: Int = 1,
    val kind: String,
    val title: String,
    val body: String = "",
    val id: Int? = null,
    val artist: String? = null,
    val album: String? = null,
    val date: String? = null,
    /** For "Needs you": the best source, which "Use best source" picks. */
    val candidate: Int? = null,
    /** Where tapping it goes, e.g. crate://picks?week=2026-12-08&title=From%20your%20artists */
    val url: String? = null,
) {
    companion object {
        private val json = Json { ignoreUnknownKeys = true; explicitNulls = false }
        fun parse(bytes: ByteArray): PushEvent? = runCatching { json.decodeFromString<PushEvent>(bytes.decodeToString()) }.getOrNull()
    }
}

/** One channel per kind of news, so each can be muted on its own in Android's settings. */
enum class Channel(val id: String, val label: String, val description: String, val importance: Int) {
    InLibrary("in_library", "In library", "An album you asked for is in your library", NotificationManager.IMPORTANCE_DEFAULT),
    NeedsYou("needs_you", "Needs you", "Crate needs you to pick a source", NotificationManager.IMPORTANCE_HIGH),
    Waiting("waiting", "Waiting", "Not out yet, or still looking", NotificationManager.IMPORTANCE_LOW),
    GaveUp("gave_up", "Gave up", "Crate couldn't find an album", NotificationManager.IMPORTANCE_DEFAULT),
    Downloading("downloading", "Started downloading", "A download has started (quiet)", NotificationManager.IMPORTANCE_MIN),
    NewPicks("new_picks", "New picks", "New albums from the artists in your library", NotificationManager.IMPORTANCE_DEFAULT),
    PlexCheck("plex_check", "Check in Plex", "Plex filed an album oddly (wrong artist, missing tracks or cover)",
        NotificationManager.IMPORTANCE_DEFAULT),
    Library("library", "Never played", "Once a month: albums Crate fetched that you haven't played",
        NotificationManager.IMPORTANCE_LOW),
    Weekly("weekly", "Your week", "On Sundays: what arrived, what needs you and new picks",
        NotificationManager.IMPORTANCE_DEFAULT),
    Other("other", "Other", "Tests and anything else", NotificationManager.IMPORTANCE_DEFAULT);

    companion object {
        fun of(kind: String) = when (kind) {
            "imported" -> InLibrary
            "needs_attention" -> NeedsYou
            "not_released", "retrying" -> Waiting
            "failed" -> GaveUp
            "downloading" -> Downloading
            "new_picks" -> NewPicks
            "plex_check" -> PlexCheck
            "unplayed" -> Library
            "weekly" -> Weekly
            else -> Other
        }
    }
}

object Notify {
    const val ACTION_USE_BEST = "app.crate.USE_BEST_SOURCE"
    const val EXTRA_ID = "id"
    const val EXTRA_CANDIDATE = "candidate"
    private const val GROUP = "crate"

    fun ensureChannels(context: Context) {
        if (Build.VERSION.SDK_INT < 26) return
        val nm = context.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannels(Channel.entries.map {
            NotificationChannel(it.id, it.label, it.importance).apply { description = it.description }
        })
    }

    fun allowed(context: Context) = NotificationManagerCompat.from(context).areNotificationsEnabled() &&
        (Build.VERSION.SDK_INT < 33 || ContextCompat.checkSelfPermission(
            context, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED)

    /** One notification per album (its request id), so news about the same album replaces the last. */
    fun notificationId(e: PushEvent) = e.id ?: (Int.MAX_VALUE - Channel.of(e.kind).ordinal)

    /** Where tapping a notification goes: its own crate:// link (nothing else), its request, or the list. */
    fun link(id: Int?, url: String? = null): String = when {
        url != null && url.startsWith("crate://") -> url
        id != null -> "crate://request/$id"
        else -> "crate://requests"
    }

    fun open(context: Context, id: Int?, url: String? = null): PendingIntent {
        val intent = if (url != null && url.startsWith("https://")) {
            // e.g. the album in Plex, for a Check in Plex notification
            Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        } else Intent(context, MainActivity::class.java).apply {
            action = Intent.ACTION_VIEW
            data = Uri.parse(link(id, url))
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        return PendingIntent.getActivity(context, id ?: (url?.hashCode() ?: 0), intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
    }

    fun show(context: Context, e: PushEvent) {
        if (!allowed(context)) return
        ensureChannels(context)
        val ch = Channel.of(e.kind)
        val b = NotificationCompat.Builder(context, ch.id)
            .setSmallIcon(R.drawable.ic_stat_crate)
            .setContentTitle(e.title)
            .setContentText(e.body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(e.body))
            .setContentIntent(open(context, e.id, e.url))
            .setAutoCancel(true)
            .setGroup(GROUP)
            .setPriority(when (ch) {
                Channel.NeedsYou -> NotificationCompat.PRIORITY_HIGH
                Channel.Waiting -> NotificationCompat.PRIORITY_LOW
                Channel.Downloading -> NotificationCompat.PRIORITY_MIN
                else -> NotificationCompat.PRIORITY_DEFAULT
            })
            .setCategory(if (ch == Channel.NeedsYou) NotificationCompat.CATEGORY_REMINDER else NotificationCompat.CATEGORY_STATUS)
        if (ch == Channel.NeedsYou && e.id != null) {
            b.addAction(0, "Open", open(context, e.id))
            if (e.candidate != null) {
                val use = Intent(context, ActionReceiver::class.java).setAction(ACTION_USE_BEST)
                    .putExtra(EXTRA_ID, e.id).putExtra(EXTRA_CANDIDATE, e.candidate)
                b.addAction(0, "Use best source", PendingIntent.getBroadcast(context, e.id, use,
                    PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE))
            }
        }
        @Suppress("MissingPermission") // checked in allowed()
        NotificationManagerCompat.from(context).notify(notificationId(e), b.build())
    }
}

/**
 * For the fallback check (no UnifiedPush): what changed since last time, as the events the server would have pushed.
 * The first look at a list records it without notifying about everything already there.
 */
fun changes(seen: Map<Int, String>, jobs: List<Job>, firstLook: Boolean): List<PushEvent> {
    if (firstLook) return emptyList()
    return jobs.mapNotNull { j ->
        val before = seen[j.id]
        if (before == j.status) return@mapNotNull null
        val name = "${j.artist} – ${j.album}"
        fun e(kind: String, title: String, body: String = j.reason.orEmpty()) =
            PushEvent(kind = kind, title = title, body = body, id = j.id, artist = j.artist, album = j.album,
                date = j.releaseDate)
        when (j.status) {
            "imported" -> e("imported", "Got it: $name", "In your library.")
            "needs_attention" -> e("needs_attention", "Needs a hand: $name")
            "failed" -> e("failed", "Couldn't get $name")
            "not_released" -> if (before == null) e("not_released", "Noted: $name") else null
            "waiting_retry" -> if (before != null && before !in setOf("waiting_retry", "not_released"))
                e("retrying", "Still looking: $name") else null
            "downloading" -> if (before in setOf(null, "queued", "resolving", "searching", "not_released"))
                e("downloading", "Downloading: $name", "") else null
            else -> null
        }
    }
}
