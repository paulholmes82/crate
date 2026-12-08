package app.crate.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.crate.data.Api
import app.crate.data.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

private enum class Filter(val label: String, val test: (Job) -> Boolean) {
    All("All", { true }),
    Active("Active", { statusStyle(it.status).active || it.status == "needs_attention" }),
    Waiting("Waiting", { it.status in setOf("waiting_retry", "not_released", "failed") }),
    Done("Done", { it.status == "imported" }),
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun RequestsScreen(api: Api, onOpen: (Int) -> Unit, onSettings: () -> Unit) {
    var jobs by remember { mutableStateOf<List<Job>?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var refreshing by remember { mutableStateOf(false) }
    var filter by remember { mutableStateOf(Filter.All) }
    val scope = rememberCoroutineScope()

    suspend fun load() {
        try {
            jobs = api.requests().filter { it.status != "cancelled" }
            error = null
        } catch (e: Exception) {
            error = e.message
        }
    }
    LaunchedEffect(Unit) {
        while (true) {
            load(); delay(5_000)
        }
    }

    PullToRefreshBox(
        isRefreshing = refreshing,
        onRefresh = { scope.launch { refreshing = true; load(); refreshing = false } },
        modifier = Modifier.fillMaxSize(),
    ) {
        LazyColumn(Modifier.fillMaxSize(), contentPadding = androidx.compose.foundation.layout.PaddingValues(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)) {
            item {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Filter.entries.forEach { f ->
                        FilterChip(selected = filter == f, onClick = { filter = f }, label = { Text(f.label) })
                    }
                }
            }
            error?.let { msg ->
                item {
                    Column {
                        Text(msg, color = MaterialTheme.colorScheme.error)
                        TextButton(onClick = onSettings) { Text("Open settings") }
                    }
                }
            }
            val shown = jobs?.filter(filter.test)
            if (shown != null && shown.isEmpty() && error == null) item {
                Box(Modifier.fillMaxWidth().padding(top = 64.dp), contentAlignment = Alignment.Center) {
                    Text("Nothing here yet. Search for an album to get it.",
                        textAlign = TextAlign.Center, color = MaterialTheme.colorScheme.secondary)
                }
            }
            items(shown.orEmpty(), key = { it.id }) { JobRow(it) { onOpen(it.id) } }
        }
    }
}

@Composable
private fun JobRow(job: Job, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick), verticalAlignment = Alignment.CenterVertically) {
        Cover(job.coverUrl, 64.dp)
        Spacer(Modifier.width(12.dp))
        Column(Modifier.weight(1f)) {
            Text(job.album, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(job.artist, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.secondary,
                maxLines = 1, overflow = TextOverflow.Ellipsis)
            Spacer(Modifier.height(4.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                StatusChip(job.status)
                val total = job.tracksTotal
                if (total != null && job.status == "downloading") {
                    Spacer(Modifier.width(8.dp))
                    Text("${job.tracksDone}/$total tracks", style = MaterialTheme.typography.labelMedium)
                }
            }
            val total = job.tracksTotal
            if (job.status == "downloading" && total != null && total > 0) {
                Spacer(Modifier.height(6.dp))
                LinearProgressIndicator(progress = { job.tracksDone / total.toFloat() }, modifier = Modifier.fillMaxWidth())
            }
            job.reason?.takeIf { job.status != "imported" }?.let {
                Spacer(Modifier.height(2.dp))
                Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.secondary,
                    maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
        }
    }
}
