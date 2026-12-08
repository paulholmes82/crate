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

/** "4 Dec" for the weekly newsletter, "AOTY Picks · 6 Dec" for any other. */
internal fun issueLabel(i: PicksIssue) =
    if (i.title == "Music Picks") weekLabel(i.week) else "${i.title} · ${weekLabel(i.week)}"

/** The weekly newsletter's picks, newest week first, each with Get (or where it's at). */
@Composable
fun PicksScreen(api: Api, initialWeek: String?, onAlbum: (Pick) -> Unit,
                onMessage: (String) -> Unit,
                modifier: Modifier = Modifier) {
    var week by rememberSaveable { mutableStateOf(initialWeek) }
    var data by rememberSaveable(stateSaver = jsonSaver<PicksWeek>()) { mutableStateOf<PicksWeek?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var loading by remember { mutableStateOf(true) }
    val requested = remember { mutableStateMapOf<Int, Int>() } // pick id -> request made here
    val scope = rememberCoroutineScope()

    LaunchedEffect(week) {
        loading = true
        try { data = api.picks(week); error = null } catch (e: Exception) { error = e.message }
        loading = false
    }

    Column(modifier.fillMaxSize()) {
        val d = data
        if (d != null && d.issues.size > 1) {
            Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                d.issues.forEach { issue ->
                    FilterChip(selected = issue.week == d.week, onClick = { week = issue.week },
                        label = { Text(issueLabel(issue)) })
                }
            }
        }
        if (loading) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = 8.dp))
        when {
            error != null && d == null -> EmptyState(Icons.Outlined.CloudOff, "Can't load picks", error!!)
            d != null && d.picks.isEmpty() && !loading -> EmptyState(Icons.Outlined.AutoAwesome, "No picks yet",
                "Your weekly music newsletter adds its picks here every Friday morning.")
        }
        if (d != null && d.picks.isNotEmpty()) {
            LazyColumn(contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                item {
                    Text("${d.picks.size} ${if (d.picks.size == 1) "pick" else "picks"} from " +
                        "${d.title ?: "Music Picks"}, ${weekLabel(d.week.orEmpty())}",
                        style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                items(d.picks, key = { it.id }) { pick ->
                    PickCard(pick, requested[pick.id], { onAlbum(pick) }) {
                        scope.launch {
                            try {
                                val job = api.create(Album(id = pick.mbid.orEmpty(), title = pick.album, artist = pick.artist))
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
private fun PickCard(pick: Pick, justRequested: Int?, onOpen: () -> Unit, onGet: () -> Unit) {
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
                Spacer(Modifier.weight(1f))
                when {
                    owned -> InLibraryBadge(pick.inLibrary != "name")
                    status != null -> StatusChip(status)
                    else -> FilledTonalButton(onClick = onGet) { Text("Get") }
                }
            }
        }
    }
}
