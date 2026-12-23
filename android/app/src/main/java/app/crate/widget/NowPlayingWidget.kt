package app.crate.widget

import android.content.Context
import android.net.Uri
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.util.Base64
import android.widget.Toast
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.ColorFilter
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.GlanceTheme
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.LocalContext
import androidx.glance.action.ActionParameters
import androidx.glance.action.actionParametersOf
import androidx.glance.action.actionStartActivity
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.appWidgetBackground
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.provideContent
import androidx.glance.appwidget.updateAll
import androidx.glance.background
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.Column
import androidx.glance.layout.ContentScale
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.layout.width
import androidx.glance.semantics.contentDescription
import androidx.glance.semantics.semantics
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import androidx.glance.unit.ColorProvider
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import app.crate.MainActivity
import app.crate.R
import app.crate.push.Push
import app.crate.data.Api
import app.crate.data.NowPlaying
import app.crate.data.Prefs
import kotlinx.coroutines.delay
import java.util.concurrent.TimeUnit

/** What the widget shows: what Plex is playing (or why it can't say), and what Crate is downloading. */
data class WidgetState(val data: NowPlaying? = null, val error: String? = null, val covers: Map<String, Bitmap> = emptyMap())

object WidgetData {
    suspend fun load(context: Context): WidgetState = try {
        // The widget shows a spinner until this returns, so never wait long: a later refresh will catch up.
        val d = kotlinx.coroutines.withTimeout(20_000) { Api(Prefs(context)).nowPlaying(artSize = 640) }
        WidgetState(d, covers = d.sessions.mapNotNull { s -> s.art?.let { decode(it) }?.let { s.id to it } }.toMap())
    } catch (e: kotlinx.coroutines.TimeoutCancellationException) {
        WidgetState(error = "Crate is slow to answer")
    } catch (e: Exception) {
        WidgetState(error = e.message ?: "Can't reach Crate")
    }

    /** "data:image/jpeg;base64,...." to a bitmap. */
    fun decode(dataUrl: String): Bitmap? = runCatching {
        val bytes = Base64.decode(dataUrl.substringAfter("base64,"), Base64.DEFAULT)
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
    }.getOrNull()

    /**
     * How soon to look again: often while music plays and the screen is on, rarely otherwise. When Plex's webhook
     * is live and pushes reach the phone, every change arrives as a push, so this is only a backstop.
     */
    fun nextRefreshSeconds(state: WidgetState, screenOn: Boolean, pushed: Boolean = false): Long = when {
        state.data?.sessions?.any { it.playing } != true -> 15 * 60
        pushed && state.data.live -> 10 * 60
        !screenOn -> 5 * 60
        else -> 30
    }
}

class NowPlayingWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val state = WidgetData.load(context)
        WidgetRefresh.schedule(context, state)
        provideContent { GlanceTheme { WidgetContent(state) } }
    }
}

class NowPlayingWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = NowPlayingWidget()
}

val PlayerKey = ActionParameters.Key<String>("player")
val CommandKey = ActionParameters.Key<String>("command")
val PathKey = ActionParameters.Key<String>("path")
val WantKey = ActionParameters.Key<String>("want")

/** "Get the FLAC" / "Get the rest" for what's playing. */
class UpgradeCommand : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        val path = parameters[PathKey] ?: return
        val want = parameters[WantKey] ?: return
        val said = try {
            val job = Api(Prefs(context)).upgrade(path, want)
            if (want == "flac") "Getting ${job.album} in FLAC" else "Getting the whole of ${job.album}"
        } catch (e: Exception) {
            e.message ?: "That didn't work"
        }
        Handler(Looper.getMainLooper()).post { Toast.makeText(context, said, Toast.LENGTH_SHORT).show() }
        NowPlayingWidget().update(context, glanceId)
    }
}

/** The widget's line for an upgrade: what it offers, or how the request is going. */
internal fun upgradeLine(u: app.crate.data.UpgradeOffer): String = when {
    u.requestId != null && u.want == "flac" -> "↑ FLAC on its way"
    u.requestId != null -> "↑ The rest is on its way"
    u.want == "flac" -> "↑ Get the FLAC"
    else -> "↑ Get the rest of this album"
}

/** ⏮ ⏯ ⏭: sent to Crate's server, which passes it to Plex. Then the widget refreshes. */
class PlayerCommand : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        val player = parameters[PlayerKey] ?: return
        val command = parameters[CommandKey] ?: return
        try {
            Api(Prefs(context)).playerCommand(player, command)
            delay(800) // give the player a moment to move on
        } catch (e: Exception) {
            Handler(Looper.getMainLooper()).post {
                Toast.makeText(context, e.message ?: "That didn't work", Toast.LENGTH_SHORT).show()
            }
        }
        NowPlayingWidget().update(context, glanceId)
    }
}

class RefreshNow : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        NowPlayingWidget().update(context, glanceId)
    }
}

/** After the app is updated, nothing would redraw the widget until something else asked: ask now. */
class AppUpdatedReceiver : android.content.BroadcastReceiver() {
    override fun onReceive(context: Context, intent: android.content.Intent) {
        if (intent.action == android.content.Intent.ACTION_MY_PACKAGE_REPLACED) WidgetRefresh.now(context)
    }
}

/** Refreshes the widget again after a while; the chain stops by itself when no widget is on the home screen. */
class WidgetRefresh(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        NowPlayingWidget().updateAll(applicationContext)
        return Result.success()
    }

    companion object {
        private const val NAME = "now-playing-widget"
        fun schedule(context: Context, state: WidgetState) {
            val screenOn = context.getSystemService(PowerManager::class.java)?.isInteractive ?: true
            val req = OneTimeWorkRequestBuilder<WidgetRefresh>()
                .setInitialDelay(WidgetData.nextRefreshSeconds(state, screenOn, Push.instant(context)),
                    TimeUnit.SECONDS).build()
            runCatching { WorkManager.getInstance(context).enqueueUniqueWork(NAME, ExistingWorkPolicy.REPLACE, req) }
        }

        /** Redraw now (a push said Plex's playback changed). Replaces the pending timed refresh. */
        fun now(context: Context) {
            val req = OneTimeWorkRequestBuilder<WidgetRefresh>().build()
            runCatching {
                WorkManager.getInstance(context.applicationContext).enqueueUniqueWork(NAME, ExistingWorkPolicy.REPLACE, req)
            }
        }
    }
}

@Composable
fun WidgetContent(state: WidgetState) {
    val d = state.data
    val first = d?.sessions?.firstOrNull()
    val cover = first?.let { state.covers[it.id] }
    when {
        d == null -> Plain(state) { Message(state.error ?: "Can't reach Crate", "Tap to try again", refresh = true) }
        !d.enabled -> Plain(state) { Message("Plex isn't set up on Crate's server", "Add the Plex token to Crate's settings") }
        first == null -> Plain(state) { Message(d.error ?: "Nothing playing on Plex", "Tap to refresh", refresh = true) }
        cover != null -> FullBleed(first, cover, d)
        else -> Plain(state) { Playing(first, d, onCover = false) }
    }
}

/** The cover fills the whole widget, faded to dark at the bottom, with white text and glass buttons over it. */
@Composable
private fun FullBleed(first: app.crate.data.PlexSession, cover: Bitmap, d: NowPlaying) {
    Box(GlanceModifier.fillMaxSize().appWidgetBackground().cornerRadius(24.dp).background(Color.Black)) {
        Image(ImageProvider(cover), contentDescription = "Cover of ${first.album}",
            contentScale = ContentScale.Crop, modifier = GlanceModifier.fillMaxSize())
        Image(ImageProvider(R.drawable.widget_scrim), contentDescription = null,
            contentScale = ContentScale.FillBounds, modifier = GlanceModifier.fillMaxSize())
        Column(GlanceModifier.fillMaxSize().padding(horizontal = 16.dp, vertical = 12.dp),
            verticalAlignment = Alignment.Bottom) {
            Playing(first, d, onCover = true)
        }
    }
}

/** No cover (or a message to show): the theme's own colours, like the rest of the app. */
@Composable
private fun Plain(state: WidgetState, content: @Composable () -> Unit) {
    Column(GlanceModifier.fillMaxSize().appWidgetBackground().background(GlanceTheme.colors.widgetBackground)
        .cornerRadius(24.dp).padding(16.dp), verticalAlignment = Alignment.CenterVertically) {
        content()
        if (state.data?.sessions.isNullOrEmpty()) Downloads(state.data, onCover = false)
    }
}

/** Tapping what's playing opens that artist's page in Crate ("More by this artist"). */
internal fun artistIntent(context: Context, artist: String): Intent =
    Intent(context, MainActivity::class.java).setAction(Intent.ACTION_VIEW)
        .setData(Uri.parse("crate://artist?name=${Uri.encode(artist)}"))
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)

private val White = ColorProvider(Color.White)
private val WhiteSoft = ColorProvider(Color(0xCCFFFFFF))

@Composable
private fun Playing(first: app.crate.data.PlexSession, d: NowPlaying, onCover: Boolean) {
    val c = GlanceTheme.colors
    Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Column(GlanceModifier.defaultWeight().clickable(actionStartActivity(artistIntent(LocalContext.current, first.artist)))) {
            Text(first.title, maxLines = 1, style = TextStyle(color = if (onCover) White else c.onSurface,
                fontSize = 17.sp, fontWeight = FontWeight.Bold))
            Text(first.artist, maxLines = 1, style = TextStyle(color = if (onCover) White else c.onSurface,
                fontSize = 14.sp, fontWeight = FontWeight.Medium))
            Text(listOf(first.album, "on ${first.player}").filter { it.isNotBlank() }.joinToString(" · "),
                maxLines = 1, style = TextStyle(color = if (onCover) WhiteSoft else c.onSurfaceVariant, fontSize = 12.sp))
        }
        Spacer(GlanceModifier.width(8.dp))
        Control(R.drawable.widget_previous, "Previous track", first.playerId, "previous", onCover, small = true)
        Spacer(GlanceModifier.width(6.dp))
        if (first.playing) Control(R.drawable.widget_pause, "Pause", first.playerId, "pause", onCover)
        else Control(R.drawable.widget_play, "Play", first.playerId, "play", onCover)
        Spacer(GlanceModifier.width(6.dp))
        Control(R.drawable.widget_next, "Next track", first.playerId, "next", onCover, small = true)
    }
    first.upgrade?.let { u ->
        val action = if (u.requestId == null)
            actionRunCallback<UpgradeCommand>(actionParametersOf(PathKey to u.path, WantKey to u.want))
        else actionStartActivity<MainActivity>()
        Text(upgradeLine(u), maxLines = 1, modifier = GlanceModifier.padding(top = 6.dp).clickable(action),
            style = TextStyle(color = if (onCover) White else GlanceTheme.colors.primary, fontSize = 12.sp,
                fontWeight = FontWeight.Bold))
    }
    Downloads(d, onCover)
}

@Composable
private fun Downloads(d: NowPlaying?, onCover: Boolean) {
    d?.downloading?.take(2)?.forEach { j ->
        val total = j.tracksTotal
        Text("↓ ${j.artist} – ${j.album}" + (if (total != null) "  ${j.tracksDone}/$total" else ""), maxLines = 1,
            style = TextStyle(color = if (onCover) WhiteSoft else GlanceTheme.colors.onSurfaceVariant, fontSize = 11.sp),
            modifier = GlanceModifier.padding(top = 6.dp).clickable(actionStartActivity<MainActivity>()))
    }
}

@Composable
private fun Message(title: String, hint: String, refresh: Boolean = false) {
    val c = GlanceTheme.colors
    Column(GlanceModifier.fillMaxWidth().clickable(if (refresh) actionRunCallback<RefreshNow>()
                                                    else actionStartActivity<MainActivity>())) {
        Text(title, maxLines = 2, style = TextStyle(color = c.onSurface, fontSize = 15.sp, fontWeight = FontWeight.Medium))
        Text(hint, maxLines = 1, style = TextStyle(color = c.onSurfaceVariant, fontSize = 12.sp))
    }
}

/** A round button: frosted glass over the cover, the theme's container colour otherwise. Play/pause is bigger. */
@Composable
private fun Control(icon: Int, label: String, player: String, command: String, onCover: Boolean, small: Boolean = false) {
    val size = if (small) 40.dp else 48.dp
    val c = GlanceTheme.colors
    Box(GlanceModifier.size(size).cornerRadius(size / 2)
            .background(if (onCover) ColorProvider(Color(if (small) 0x33FFFFFF else 0xF2FFFFFF)) else c.secondaryContainer)
            .semantics { contentDescription = label }
            .clickable(actionRunCallback<PlayerCommand>(actionParametersOf(PlayerKey to player, CommandKey to command))),
        contentAlignment = Alignment.Center) {
        Image(ImageProvider(icon), contentDescription = null, modifier = GlanceModifier.size(if (small) 22.dp else 26.dp),
            colorFilter = ColorFilter.tint(when {
                !onCover -> c.onSecondaryContainer
                small -> White
                else -> ColorProvider(Color.Black)   // the big white play/pause button gets a dark icon
            }))
    }
}
