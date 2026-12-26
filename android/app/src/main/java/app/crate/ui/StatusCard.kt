package app.crate.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.ElevatedCard
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import app.crate.data.Api
import app.crate.data.ServerStatus
import app.crate.data.StatusCheck
import app.crate.data.attempt
import kotlinx.coroutines.delay

/** "All working", or the problems: "Soulseek isn't working", "2 things need a look". */
internal fun statusHeadline(s: ServerStatus): String {
    val bad = s.checks.filter { it.level == "bad" }
    val warn = s.checks.filter { it.level == "warn" }
    return when {
        bad.size == 1 -> "${bad[0].name}: needs attention"
        bad.size > 1 -> "${bad.size} things need attention"
        warn.size == 1 -> "${warn[0].name}: worth a look"
        warn.size > 1 -> "${warn.size} things are worth a look"
        else -> "Everything's working"
    }
}

@Composable
private fun levelColor(level: String): Color = when (level) {
    "ok" -> Color(0xFF2E7D32)
    "warn" -> Color(0xFFF9A825)
    "bad" -> MaterialTheme.colorScheme.error
    else -> MaterialTheme.colorScheme.outline
}

private fun levelWord(level: String) = when (level) {
    "ok" -> "Working"; "warn" -> "Worth a look"; "bad" -> "Not working"; else -> "Unknown"
}

/**
 * The status card at the top of Settings: Soulseek, the drives, Plex, the Mac's memory and Crate's own, each with a
 * coloured dot. Refreshes every 30 seconds while Settings is open.
 */
@Composable
fun StatusCard(api: Api) {
    var st by remember { mutableStateOf<ServerStatus?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var tick by remember { mutableStateOf(0) }
    LaunchedEffect(tick) {
        while (true) {
            attempt { api.status() }.onSuccess { st = it; error = null }.onFailure { error = it.message }
            delay(30_000)
        }
    }
    ElevatedCard(Modifier.fillMaxWidth().testTag("status-card")) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text("Status", style = MaterialTheme.typography.titleMedium)
            val s = st
            when {
                s == null -> Text(error ?: "Checking…", style = MaterialTheme.typography.bodyMedium,
                    color = if (error != null) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant)
                else -> {
                    Text(statusHeadline(s), style = MaterialTheme.typography.bodyMedium,
                        color = if (s.level == "bad") MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant)
                    s.held?.let {
                        Text("New downloads are waiting: $it. Downloads already running carry on.",
                            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                    }
                    s.checks.forEach { CheckRow(it) }
                }
            }
            if (error != null && st != null) Text("Couldn't refresh: $error", style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.error)
            TextButton(onClick = { tick++ }, contentPadding = androidx.compose.foundation.layout.PaddingValues(0.dp)) {
                Text("Check again")
            }
        }
    }
}

@Composable
private fun CheckRow(c: StatusCheck) {
    Row(verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Box(Modifier.padding(top = 6.dp).size(10.dp).background(levelColor(c.level), CircleShape)
            .semantics { contentDescription = levelWord(c.level) })
        Column {
            Text(c.name, style = MaterialTheme.typography.bodyMedium)
            Text(c.detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}
