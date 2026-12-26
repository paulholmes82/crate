package app.crate.ui

import androidx.compose.animation.animateColorAsState
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ElevatedCard
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.ListItem
import androidx.compose.material3.ListItemDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.graphics.drawable.toBitmap
import androidx.palette.graphics.Palette
import app.crate.data.Api
import app.crate.data.sourceName
import app.crate.data.Candidate
import app.crate.data.Download
import app.crate.data.JobDetail
import app.crate.data.attempt
import coil.imageLoader
import coil.request.ImageRequest
import coil.request.SuccessResult
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.text.DateFormat
import java.util.Date

@Composable
fun DetailScreen(api: Api, id: Int, onMessage: (String) -> Unit, onBack: () -> Unit, modifier: Modifier = Modifier) {
    var job by remember { mutableStateOf<JobDetail?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var confirmCancel by remember { mutableStateOf(false) }
    var allEvents by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()

    suspend fun load() {
        attempt { api.request(id) }.onSuccess { job = it; error = null }.onFailure { error = it.message }
    }
    LaunchedEffect(id) { while (true) { load(); delay(4_000) } }

    fun act(done: String, block: suspend () -> Unit) = scope.launch {
        attempt { block() }.onSuccess { onMessage(done); load() }.onFailure { onMessage(it.message ?: "That didn't work") }
    }

    val j = job
    if (j == null) {
        Box(modifier.fillMaxSize()) {
            IconButton(onClick = onBack, modifier = Modifier.padding(4.dp)) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") }
            Box(Modifier.fillMaxSize().padding(top = 64.dp), contentAlignment = Alignment.TopCenter) {
                if (error != null) Text(error!!, color = MaterialTheme.colorScheme.error) else CircularProgressIndicator()
            }
        }
        return
    }

    if (confirmCancel) AlertDialog(
        onDismissRequest = { confirmCancel = false },
        title = { Text("Stop getting this?") },
        text = { Text("Downloads in progress for ${j.album} are cancelled. Anything already in your library stays.") },
        confirmButton = { TextButton(onClick = { confirmCancel = false; act("Cancelled") { api.cancel(id) } }) { Text("Stop") } },
        dismissButton = { TextButton(onClick = { confirmCancel = false }) { Text("Keep going") } },
    )

    val open = j.status !in setOf("imported", "cancelled")
    val canRetry = j.status in setOf("queued", "waiting_retry", "needs_attention", "failed", "cancelled")
    val canPick = j.status != "imported"
    val tint by animateColorAsState(coverColour(j.coverUrl) ?: MaterialTheme.colorScheme.surfaceContainerHigh,
        label = "cover tint")

    LazyColumn(modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 24.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)) {
        item {
            // The header draws behind the status bar, under its own back button (no top app bar),
            // so the colour from the cover runs to the top of the screen.
            Column(
                Modifier.fillMaxWidth()
                    .background(Brush.verticalGradient(listOf(tint.copy(alpha = 0.6f), Color.Transparent)))
                    .statusBarsPadding()
                    .padding(bottom = 4.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Box(Modifier.fillMaxWidth().padding(4.dp)) {
                    IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") }
                }
                Cover(j.coverUrl?.replace("front-250", "front-500"), 220.dp, corner = 16.dp)
                Spacer(Modifier.height(16.dp))
                Text(j.album, style = MaterialTheme.typography.headlineSmall, textAlign = TextAlign.Center,
                    modifier = Modifier.padding(horizontal = 24.dp))
                Text(j.artist, style = MaterialTheme.typography.titleMedium, textAlign = TextAlign.Center,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(horizontal = 24.dp))
                Spacer(Modifier.height(12.dp))
                StatusChip(j.status)
                if (j.status == "imported") PlayInPlexamp(api, j.artist, j.album, Modifier.padding(top = 8.dp))
            }
        }
        sourceNote(j.source)?.let { note ->
            item {
                Text(note, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth().padding(horizontal = 24.dp))
            }
        }
        val total = j.tracksTotal
        if (j.reason != null || (j.status == "downloading" && total != null)) item {
            Section {
                Column(Modifier.padding(16.dp)) {
                    j.reason?.let { Text(it, style = MaterialTheme.typography.bodyMedium) }
                    if (j.status == "downloading" && total != null && total > 0) {
                        if (j.reason != null) Spacer(Modifier.height(12.dp))
                        Text("${j.tracksDone} of $total tracks done, ${j.tracksDownloading} on the way",
                            style = MaterialTheme.typography.bodySmall)
                        Spacer(Modifier.height(6.dp))
                        LinearProgressIndicator(progress = { j.tracksDone / total.toFloat() }, modifier = Modifier.fillMaxWidth())
                    }
                }
            }
        }
        if (canRetry || open) item {
            Row(Modifier.padding(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (canRetry) Button(onClick = { act("Searching again") { api.retry(id) } }, modifier = Modifier.weight(1f)) {
                    Icon(Icons.Filled.Refresh, null, Modifier.padding(end = 8.dp)); Text("Search again")
                }
                if (open) OutlinedButton(onClick = { confirmCancel = true }, modifier = Modifier.weight(1f),
                    colors = ButtonDefaults.outlinedButtonColors(contentColor = MaterialTheme.colorScheme.error)) {
                    Text("Cancel request")
                }
            }
        }

        val active = j.downloads.filter { it.status == "active" }
        if (active.isNotEmpty()) item {
            Section("Downloading now") { active.forEach { DownloadRow(it) } }
        }

        if (j.candidates.isNotEmpty()) item {
            Section("Sources found",
                if (j.status == "needs_attention") "None of these was a clear match. Pick one if it looks right." else null) {
                j.candidates.take(12).forEachIndexed { i, c ->
                    if (i > 0) HorizontalDivider(Modifier.padding(horizontal = 16.dp))
                    CandidateRow(c, canPick) { act("Trying ${c.username}") { api.pick(id, c.id) } }
                }
            }
        }

        if (j.events.isNotEmpty()) item {
            val events = j.events.sortedByDescending { it.ts }
            Section("What happened") {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    (if (allEvents) events.take(200) else events.take(6)).forEach { e ->
                        Row {
                            Text(DateFormat.getTimeInstance(DateFormat.SHORT).format(Date((e.ts * 1000).toLong())),
                                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                                modifier = Modifier.width(64.dp))
                            Text(e.message, style = MaterialTheme.typography.bodySmall)
                        }
                    }
                    if (events.size > 6) TextButton(onClick = { allEvents = !allEvents }) {
                        Text(if (allEvents) "Show less" else "Show all ${events.size}")
                    }
                }
            }
        }
    }
}

/** A dominant colour from the cover art, for the header gradient. Null until loaded (or with no cover). */
@Composable
private fun coverColour(url: String?): Color? {
    val context = LocalContext.current
    var colour by remember(url) { mutableStateOf<Color?>(null) }
    LaunchedEffect(url) {
        if (url == null) return@LaunchedEffect
        val result = context.imageLoader.execute(ImageRequest.Builder(context).data(url).allowHardware(false).build())
        val bitmap = (result as? SuccessResult)?.drawable?.toBitmap() ?: return@LaunchedEffect
        val p = withContext(Dispatchers.Default) { Palette.from(bitmap).generate() }
        (p.vibrantSwatch ?: p.dominantSwatch)?.rgb?.let { colour = Color(it) }
    }
    return colour
}

@Composable
private fun Section(title: String? = null, subtitle: String? = null, content: @Composable () -> Unit) {
    Column(Modifier.padding(horizontal = 16.dp)) {
        if (title != null) {
            Text(title, style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.primary,
                modifier = Modifier.padding(start = 4.dp, bottom = 4.dp))
            subtitle?.let {
                Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(start = 4.dp, bottom = 8.dp))
            }
        }
        ElevatedCard(Modifier.fillMaxWidth()) { content() }
    }
}

@Composable
private fun DownloadRow(d: Download) {
    Column(Modifier.padding(horizontal = 16.dp, vertical = 10.dp)) {
        Text("Track ${d.trackPos} from ${d.username}" + (d.state?.let { " · $it" } ?: ""),
            style = MaterialTheme.typography.bodySmall)
        if (d.size > 0) LinearProgressIndicator(progress = { (d.bytes.toFloat() / d.size).coerceIn(0f, 1f) },
            modifier = Modifier.fillMaxWidth().padding(top = 4.dp))
    }
}

@Composable
private fun CandidateRow(c: Candidate, canPick: Boolean, onPick: () -> Unit) {
    ListItem(
        colors = ListItemDefaults.colors(containerColor = Color.Transparent),
        headlineContent = {
            Text(c.directory.split('\\', '/').lastOrNull { it.isNotBlank() } ?: c.directory,
                maxLines = 2, overflow = TextOverflow.Ellipsis)
        },
        supportingContent = {
            Column {
                val b = c.breakdown
                Text(if (b.loose) "${c.username} · ${c.fmt.uppercase()} · ${b.tracks} tracks" +
                        (if (b.agree > 0) " · ${b.agree} other${if (b.agree == 1) "" else "s"} with the same" else "")
                     else "${c.username} · ${c.fmt.uppercase()} · ${b.matched}/${b.tracks} tracks · " +
                        "${(c.score * 100).toInt()}% match")
                if (c.status != "pending") Text(c.status.replaceFirstChar(Char::uppercase) + (c.reason?.let { ": $it" } ?: ""),
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        },
        trailingContent = {
            if (canPick && c.status in setOf("pending", "failed")) TextButton(onClick = onPick) { Text("Use this") }
        },
    )
}

/** Why this request's tracklist isn't MusicBrainz's, if it isn't. */
internal fun sourceNote(source: String?): String? = when (source) {
    null, "musicbrainz" -> null
    "soulseek" -> "Not on MusicBrainz or any catalogue, so there's no tracklist to check folders against. " +
        "Pick the one that looks right; its own track names are kept. Crate checks MusicBrainz again every few days."
    else -> "Not on MusicBrainz yet: the tracklist is from ${sourceName(source)}. " +
        "Crate checks MusicBrainz again every few days."
}
