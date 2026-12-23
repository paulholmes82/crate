package app.crate.ui

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.OpenInNew
import androidx.compose.material.icons.outlined.AutoAwesome
import androidx.compose.material.icons.outlined.CloudOff
import androidx.compose.material.icons.outlined.ShoppingBag
import androidx.compose.material3.IconButton
import androidx.compose.material3.ElevatedCard
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.crate.data.Album
import app.crate.data.Api
import app.crate.data.Pick
import app.crate.data.PicksIssue
import app.crate.data.PicksWeek
import kotlinx.coroutines.launch
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale

/** "2026-12-04" -> "4 Dec" (or "4 Dec 2025" for another year). */
internal fun weekLabel(week: String, today: LocalDate = LocalDate.now()): String = runCatching {
    val d = LocalDate.parse(week)
    d.format(DateTimeFormatter.ofPattern(if (d.year == today.year) "d MMM" else "d MMM yyyy", Locale.UK))
}.getOrDefault(week)

const val FROM_YOUR_ARTISTS = "From your artists"

/** "4 Dec" for the weekly newsletter, "AOTY Picks · 6 Dec" for any other. */
internal fun issueLabel(i: PicksIssue) =
    if (i.title == "Music Picks") weekLabel(i.week) else "${i.title} · ${weekLabel(i.week)}"

/** "3 picks from Music Picks, 4 Dec", or "2 new releases from your artists, 8 Dec". */
internal fun issueHeader(count: Int, title: String?, week: String?): String {
    val date = weekLabel(week.orEmpty())
    return if (title == FROM_YOUR_ARTISTS) "$count new ${if (count == 1) "release" else "releases"} from your artists, $date"
    else "$count ${if (count == 1) "pick" else "picks"} from ${title ?: "Music Picks"}, $date"
}

/** A pick you could still Get: not in the library, not asked for. */
private fun gettable(p: Pick, requested: Map<Int, Int>) =
    p.inLibrary == null && p.requestId == null && p.id !in requested

/**
 * Picks, newest issue first: the newsletters, and new releases from the artists in your library. Each pick has Get
 * (or where it's at) and Not interested; an issue has Get all.
 */
@Composable
fun PicksScreen(api: Api, initialWeek: String?, initialTitle: String? = null, onAlbum: (Pick) -> Unit,
                onMessage: (String) -> Unit,
                modifier: Modifier = Modifier,
                /** Shows a message with Undo; true if Undo was tapped. */
                onUndoable: suspend (String) -> Boolean = { onMessage(it); false },
                onSeen: (PicksIssue) -> Unit = {}) {
    var week by rememberSaveable { mutableStateOf(initialWeek) }
    var title by rememberSaveable { mutableStateOf(initialTitle) }
    var reload by remember { mutableStateOf(0) }
    var data by rememberSaveable(stateSaver = jsonSaver<PicksWeek>()) { mutableStateOf<PicksWeek?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var loading by remember { mutableStateOf(true) }
    var gettingAll by remember { mutableStateOf(false) }
    val requested = remember { mutableStateMapOf<Int, Int>() } // pick id -> request made here
    val scope = rememberCoroutineScope()

    LaunchedEffect(week, title, reload) {
        loading = true
        try {
            val d = api.picks(week, title)
            data = d; error = null
            if (d.week != null && d.title != null) onSeen(PicksIssue(d.week, d.title))
        } catch (e: Exception) { error = e.message }
        loading = false
    }

    Column(modifier.fillMaxSize()) {
        val d = data
        if (d != null && d.issues.size > 1) {
            Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                d.issues.forEach { issue ->
                    FilterChip(selected = issue.week == d.week && issue.title == d.title,
                        onClick = { week = issue.week; title = issue.title },
                        label = { Text(issueLabel(issue)) })
                }
            }
        }
        if (loading) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = 8.dp))
        when {
            error != null && d == null -> EmptyState(Icons.Outlined.CloudOff, "Can't load picks", error!!)
            d != null && d.picks.isEmpty() && !loading -> EmptyState(Icons.Outlined.AutoAwesome, "No picks yet",
                "Your weekly music newsletter adds its picks here every Friday morning, " +
                    "and new albums from the artists in your library appear here as they're announced.")
        }
        if (d != null && d.picks.isNotEmpty()) {
            LazyColumn(contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                item {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(issueHeader(d.picks.size, d.title, d.week), Modifier.weight(1f),
                            style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        val left = d.picks.count { gettable(it, requested) }
                        if (left > 1 && d.week != null && d.title != null) {
                            TextButton(enabled = !gettingAll, onClick = {
                                gettingAll = true
                                scope.launch {
                                    try {
                                        val r = api.getIssue(d.week, d.title)
                                        onMessage(if (r.requested == 1) "Getting 1 album" else "Getting ${r.requested} albums")
                                        reload++
                                    } catch (e: Exception) {
                                        onMessage(e.message ?: "Couldn't request them")
                                    }
                                    gettingAll = false
                                }
                            }) { Text("Get all $left") }
                        }
                    }
                }
                items(d.picks, key = { it.id }) { pick ->
                    PickCard(pick, requested[pick.id], { onAlbum(pick) }, onHide = {
                        scope.launch {
                            try {
                                api.hidePick(pick.id)
                                data = d.copy(picks = d.picks.filter { it.id != pick.id })
                                if (onUndoable("Won't suggest ${pick.album} again")) {
                                    api.hidePick(pick.id, hidden = false)
                                    reload++
                                }
                            } catch (e: Exception) {
                                onMessage(e.message ?: "Couldn't hide it")
                            }
                        }
                    }) {
                        scope.launch {
                            try {
                                val job = api.create(Album(id = pick.mbid.orEmpty(), title = pick.album, artist = pick.artist),
                                    origin = app.crate.data.pickOrigin(d.title))
                                requested[pick.id] = job.id
                                onMessage("Getting ${pick.album}")
                            } catch (e: Exception) {
                                onMessage(e.message ?: "Couldn't request it")
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun PickCard(pick: Pick, justRequested: Int?, onOpen: () -> Unit, onHide: () -> Unit, onGet: () -> Unit) {
    val context = LocalContext.current
    val requestId = justRequested ?: pick.requestId
    val status = if (justRequested != null) "queued" else pick.requestStatus
    val owned = pick.inLibrary != null || status == "imported"
    ElevatedCard(Modifier.fillMaxWidth().testTag("pick-${pick.id}").clickable(onClickLabel = "Album details") { onOpen() }) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Row(horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                Cover(pick.coverUrl, 88.dp)
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    Text(pick.album, style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    Text(pick.artist, style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    val meta = listOfNotNull(pick.type, pick.releaseDate?.take(4)).joinToString(" · ")
                    if (meta.isNotEmpty()) Text(meta, style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                    upcoming(pick.releaseDate)?.let {
                        Text(it, color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.labelMedium)
                    }
                    val critic = listOfNotNull(pick.outlet, pick.score).joinToString(" · ")
                    if (critic.isNotEmpty()) Text(critic, style = MaterialTheme.typography.labelLarge,
                        color = MaterialTheme.colorScheme.tertiary, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    if (!owned) LidarrNote(pick.lidarr)
                }
            }
            pick.blurb?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodyMedium) }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                pick.reviewUrl?.let { url ->
                    TextButton(onClick = { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url))) }) {
                        Icon(Icons.AutoMirrored.Outlined.OpenInNew, null, Modifier.padding(end = 6.dp))
                        Text("Review")
                    }
                }
                IconButton(onClick = {
                    context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(app.crate.data.bandcampSearch(pick.artist, pick.album))))
                }) { Icon(Icons.Outlined.ShoppingBag, "Buy on Bandcamp") }
                Spacer(Modifier.weight(1f))
                when {
                    owned -> InLibraryBadge(pick.inLibrary != "name")
                    status != null -> StatusChip(status)
                    else -> {
                        TextButton(onClick = onHide) { Text("Not interested") }
                        FilledTonalButton(onClick = onGet) { Text("Get") }
                    }
                }
            }
        }
    }
}
