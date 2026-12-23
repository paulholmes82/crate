package app.crate.widget

import android.content.Context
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
import androidx.glance.action.ActionParameters
import androidx.glance.action.actionParametersOf
import androidx.glance.action.actionStartActivity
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
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import app.crate.MainActivity
import app.crate.data.Api
import app.crate.data.NowPlaying
import app.crate.data.Prefs
import kotlinx.coroutines.delay
import java.util.concurrent.TimeUnit

/** What the widget shows: what Plex is playing (or why it can't say), and what Crate is downloading. */
data class WidgetState(val data: NowPlaying? = null, val error: String? = null, val covers: Map<String, Bitmap> = emptyMap())

object WidgetData {
    suspend fun load(context: Context): WidgetState = try {
        val d = Api(Prefs(context)).nowPlaying()
        WidgetState(d, covers = d.sessions.mapNotNull { s -> s.art?.let { decode(it) }?.let { s.id to it } }.toMap())
    } catch (e: Exception) {
        WidgetState(error = e.message ?: "Can't reach Crate")
    }

    /** "data:image/jpeg;base64,...." to a bitmap. */
    fun decode(dataUrl: String): Bitmap? = runCatching {
        val bytes = Base64.decode(dataUrl.substringAfter("base64,"), Base64.DEFAULT)
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
    }.getOrNull()

    /** How soon to look again: often while music plays and the screen is on, rarely otherwise. */
    fun nextRefreshSeconds(state: WidgetState, screenOn: Boolean): Long = when {
        state.data?.sessions?.any { it.playing } != true -> 15 * 60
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
                .setInitialDelay(WidgetData.nextRefreshSeconds(state, screenOn), TimeUnit.SECONDS).build()
            runCatching { WorkManager.getInstance(context).enqueueUniqueWork(NAME, ExistingWorkPolicy.REPLACE, req) }
        }
    }
}

@Composable
fun WidgetContent(state: WidgetState) {
    val c = GlanceTheme.colors
    Column(
        GlanceModifier.fillMaxSize().appWidgetBackground().background(c.widgetBackground).cornerRadius(20.dp)
            .padding(12.dp)
    ) {
        val d = state.data
        val first = d?.sessions?.firstOrNull()
        when {
            d == null -> Message(state.error ?: "Can't reach Crate", "Tap to try again", refresh = true)
            !d.enabled -> Message("Plex isn't set up on Crate's server", "Add the Plex token to Crate's settings")
            first == null -> Message(d.error ?: "Nothing playing on Plex", "Tap to refresh", refresh = true)
            else -> {
                Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    val cover = state.covers[first.id]
                    Box(GlanceModifier.size(64.dp).cornerRadius(10.dp).background(c.secondaryContainer),
                        contentAlignment = Alignment.Center) {
                        if (cover != null) Image(ImageProvider(cover), contentDescription = "Cover of ${first.album}",
                            contentScale = ContentScale.Crop, modifier = GlanceModifier.fillMaxSize())
                    }
                    Spacer(GlanceModifier.width(12.dp))
                    Column(GlanceModifier.defaultWeight().clickable(actionStartActivity<MainActivity>())) {
                        Text(first.title, maxLines = 1,
                            style = TextStyle(color = c.onSurface, fontSize = 15.sp, fontWeight = FontWeight.Medium))
                        Text(first.artist, maxLines = 1, style = TextStyle(color = c.onSurface, fontSize = 13.sp))
                        Text(listOf(first.album, "on ${first.player}").filter { it.isNotBlank() }.joinToString(" · "),
                            maxLines = 1, style = TextStyle(color = c.onSurfaceVariant, fontSize = 12.sp))
                    }
                }
                Spacer(GlanceModifier.height(8.dp))
                Row(GlanceModifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally,
                    verticalAlignment = Alignment.CenterVertically) {
                    Control(android.R.drawable.ic_media_previous, "Previous track", first.playerId, "previous")
                    Spacer(GlanceModifier.width(24.dp))
                    if (first.playing) Control(android.R.drawable.ic_media_pause, "Pause", first.playerId, "pause")
                    else Control(android.R.drawable.ic_media_play, "Play", first.playerId, "play")
                    Spacer(GlanceModifier.width(24.dp))
                    Control(android.R.drawable.ic_media_next, "Next track", first.playerId, "next")
                }
            }
        }
        d?.downloading?.take(2)?.forEach { j ->
            val total = j.tracksTotal
            Text("↓ ${j.artist} – ${j.album}" + (if (total != null) "  ${j.tracksDone}/$total" else ""), maxLines = 1,
                style = TextStyle(color = c.onSurfaceVariant, fontSize = 12.sp),
                modifier = GlanceModifier.padding(top = 4.dp).clickable(actionStartActivity<MainActivity>()))
        }
    }
}

@Composable
private fun Message(title: String, hint: String, refresh: Boolean = false) {
    val c = GlanceTheme.colors
    Column(GlanceModifier.fillMaxWidth().clickable(if (refresh) actionRunCallback<RefreshNow>()
                                                    else actionStartActivity<MainActivity>())) {
        Text(title, maxLines = 2, style = TextStyle(color = c.onSurface, fontSize = 14.sp, fontWeight = FontWeight.Medium))
        Text(hint, maxLines = 1, style = TextStyle(color = c.onSurfaceVariant, fontSize = 12.sp))
    }
}

@Composable
private fun Control(icon: Int, label: String, player: String, command: String) {
    Box(GlanceModifier.size(44.dp).cornerRadius(22.dp).background(GlanceTheme.colors.secondaryContainer)
            .semantics { contentDescription = label }
            .clickable(actionRunCallback<PlayerCommand>(actionParametersOf(PlayerKey to player, CommandKey to command))),
        contentAlignment = Alignment.Center) {
        Image(ImageProvider(icon), contentDescription = null, modifier = GlanceModifier.size(24.dp),
            colorFilter = ColorFilter.tint(GlanceTheme.colors.onSecondaryContainer))
    }
}
