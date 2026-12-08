package app.crate.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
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
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.crate.data.Api
import app.crate.data.Candidate
import app.crate.data.Download
import app.crate.data.JobDetail
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.text.DateFormat
import java.util.Date

@Composable
fun DetailScreen(api: Api, id: Int, onMessage: (String) -> Unit) {
    var job by remember { mutableStateOf<JobDetail?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var confirmCancel by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()

    suspend fun load() {
        try { job = api.request(id); error = null } catch (e: Exception) { error = e.message }
    }
    LaunchedEffect(id) { while (true) { load(); delay(4_000) } }

    fun act(done: String, block: suspend () -> Unit) = scope.launch {
        try { block(); onMessage(done); load() } catch (e: Exception) { onMessage(e.message ?: "That didn't work") }
    }

    val j = job
    if (j == null) {
        Column(Modifier.fillMaxSize().padding(32.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            if (error != null) Text(error!!, color = MaterialTheme.colorScheme.error) else CircularProgressIndicator()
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

    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        item {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Cover(j.coverUrl, 112.dp)
                Spacer(Modifier.width(16.dp))
                Column {
                    Text(j.album, style = MaterialTheme.typography.titleLarge)
                    Text(j.artist, style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.secondary)
                    Spacer(Modifier.height(6.dp))
                    StatusChip(j.status)
                }
            }
        }
        j.reason?.let { item { Text(it, style = MaterialTheme.typography.bodyMedium) } }
        val total = j.tracksTotal
        if (total != null && total > 0 && j.status == "downloading") item {
            Column {
                Text("${j.tracksDone} of $total tracks done, ${j.tracksDownloading} on the way",
                    style = MaterialTheme.typography.bodySmall)
                Spacer(Modifier.height(4.dp))
                LinearProgressIndicator(progress = { j.tracksDone / total.toFloat() }, modifier = Modifier.fillMaxWidth())
            }
        }
        item {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (canRetry) Button(onClick = { act("Searching again") { api.retry(id) } }) { Text("Search again now") }
                if (open) OutlinedButton(onClick = { confirmCancel = true }) { Text("Cancel") }
            }
        }

        val active = j.downloads.filter { it.status == "active" }
        if (active.isNotEmpty()) {
            item { Section("Downloading") }
            items(active, key = { "d${it.id}" }) { DownloadRow(it) }
        }

        if (j.candidates.isNotEmpty()) {
            item {
                Section("Sources found")
                if (j.status == "needs_attention") Text("None of these was a clear match. Pick one if it looks right.",
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.secondary)
            }
            items(j.candidates.take(12), key = { "c${it.id}" }) { c ->
                CandidateCard(c, canPick = open && j.status != "downloading" || j.status == "needs_attention") {
                    act("Trying ${c.username}") { api.pick(id, c.id) }
                }
            }
        }

        if (j.events.isNotEmpty()) {
            item { Section("What happened") }
            items(j.events.sortedByDescending { it.ts }.take(60), key = { "e${it.ts}${it.message.hashCode()}" }) { e ->
                Row {
                    Text(DateFormat.getTimeInstance(DateFormat.SHORT).format(Date((e.ts * 1000).toLong())),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.secondary,
                        modifier = Modifier.width(64.dp))
                    Text(e.message, style = MaterialTheme.typography.bodySmall)
                }
            }
        }
    }
}

@Composable
private fun Section(title: String) {
    Column {
        HorizontalDivider()
        Spacer(Modifier.height(8.dp))
        Text(title, style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold)
    }
}

@Composable
private fun DownloadRow(d: Download) {
    Column {
        Text("Track ${d.trackPos} from ${d.username}" + (d.state?.let { " · $it" } ?: ""),
            style = MaterialTheme.typography.bodySmall)
        if (d.size > 0) LinearProgressIndicator(progress = { (d.bytes.toFloat() / d.size).coerceIn(0f, 1f) },
            modifier = Modifier.fillMaxWidth().padding(top = 2.dp))
    }
}

@Composable
private fun CandidateCard(c: Candidate, canPick: Boolean, onPick: () -> Unit) {
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(c.directory.split('\\', '/').lastOrNull { it.isNotBlank() } ?: c.directory,
                        style = MaterialTheme.typography.bodyMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    Text("${c.username} · ${c.fmt.uppercase()} · ${c.breakdown.matched}/${c.breakdown.tracks} tracks · " +
                        "match ${(c.score * 100).toInt()}%",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.secondary)
                    if (c.status != "pending") Text(c.status + (c.reason?.let { ": $it" } ?: ""),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.secondary)
                }
                if (canPick && c.status in setOf("pending", "failed")) TextButton(onClick = onPick) { Text("Use this") }
            }
        }
    }
}
