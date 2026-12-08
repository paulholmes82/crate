package app.crate.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.CloudOff
import androidx.compose.material.icons.outlined.LibraryMusic
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.ListItem
import androidx.compose.material3.ListItemDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.crate.data.Job
import app.crate.data.Jobs
import kotlinx.coroutines.launch

private enum class Filter(val label: String) { All("All"), Active("In progress"), Waiting("Waiting"), Done("In library") }

/** Sections in the order they're shown, each with the statuses it holds. */
private val SECTIONS = listOf(
    "Needs you" to setOf("needs_attention"),
    "In progress" to setOf("queued", "resolving", "searching", "downloading"),
    "Waiting" to setOf("waiting_retry", "not_released"),
    "In library" to setOf("imported"),
    "Not found" to setOf("failed"),
)

private fun Filter.keeps(j: Job) = when (this) {
    Filter.All -> true
    Filter.Active -> j.status in SECTIONS[0].second + SECTIONS[1].second
    Filter.Waiting -> j.status in SECTIONS[2].second + SECTIONS[4].second
    Filter.Done -> j.status == "imported"
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun RequestsScreen(jobs: Jobs, onOpen: (Int) -> Unit, onFind: () -> Unit, onSettings: () -> Unit,
                   modifier: Modifier = Modifier) {
    var filter by rememberSaveable { mutableStateOf(Filter.All) }
    var refreshing by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val shown = jobs.list?.filter(filter::keeps)

    PullToRefreshBox(
        isRefreshing = refreshing,
        onRefresh = { scope.launch { refreshing = true; jobs.refresh(); refreshing = false } },
        modifier = modifier.fillMaxSize(),
    ) {
        LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 16.dp)) {
            item {
                Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 4.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Filter.entries.forEach { f ->
                        FilterChip(selected = filter == f, onClick = { filter = f }, label = { Text(f.label) })
                    }
                }
            }
            val err = jobs.error
            if (err != null && jobs.list == null) item {
                Column(Modifier.fillMaxWidth()) {
                    EmptyState(Icons.Outlined.CloudOff, "Can't reach Crate", err)
                    OutlinedButton(onClick = onSettings, modifier = Modifier.padding(horizontal = 32.dp).fillMaxWidth()) {
                        Text("Check settings")
                    }
                }
            } else if (shown != null && shown.isEmpty()) item {
                Column(Modifier.fillMaxWidth()) {
                    EmptyState(Icons.Outlined.LibraryMusic,
                        if (filter == Filter.All) "Nothing requested yet" else "Nothing here",
                        if (filter == Filter.All) "Find an album and tap Get. It'll show up here while Crate fetches it."
                        else "Requests show up here as their status changes.")
                    if (filter == Filter.All) OutlinedButton(onClick = onFind,
                        modifier = Modifier.padding(horizontal = 32.dp).fillMaxWidth()) { Text("Find music") }
                }
            }
            for ((title, statuses) in SECTIONS) {
                val group = shown.orEmpty().filter { it.status in statuses }
                    .sortedByDescending { it.updatedAt }
                if (group.isEmpty()) continue
                item(key = "h-$title") {
                    Text(title, style = MaterialTheme.typography.titleSmall,
                        color = MaterialTheme.colorScheme.primary,
                        modifier = Modifier.padding(start = 16.dp, end = 16.dp, top = 16.dp, bottom = 4.dp))
                }
                items(group, key = { it.id }) { JobItem(it) { onOpen(it.id) } }
            }
        }
    }
}

@Composable
private fun JobItem(job: Job, onClick: () -> Unit) {
    val total = job.tracksTotal
    ListItem(
        modifier = Modifier.clickable(onClick = onClick),
        colors = ListItemDefaults.colors(containerColor = MaterialTheme.colorScheme.surface),
        leadingContent = { Cover(job.coverUrl, 64.dp) },
        headlineContent = { Text(job.album, maxLines = 1, overflow = TextOverflow.Ellipsis) },
        supportingContent = {
            Column {
                Text(job.artist, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Spacer(Modifier.height(6.dp))
                StatusChip(job.status)
                val line = when {
                    job.status == "downloading" && total != null -> "${job.tracksDone} of $total tracks"
                    job.status == "imported" -> "Added ${ago(job.updatedAt)}"
                    else -> job.reason
                }
                if (line != null) Text(line, maxLines = 2, overflow = TextOverflow.Ellipsis,
                    style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(top = 4.dp))
                if (job.status == "downloading" && total != null && total > 0) {
                    Spacer(Modifier.height(6.dp))
                    LinearProgressIndicator(progress = { job.tracksDone / total.toFloat() },
                        modifier = Modifier.fillMaxWidth())
                }
            }
        },
    )
}
