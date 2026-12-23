package app.crate.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.AutoAwesome
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.crate.data.Api
import app.crate.data.LibraryUpgrades
import app.crate.data.UpgradeItem
import kotlinx.coroutines.launch

/** "MP3 · 10 tracks · played 40 times", or for gaps "7 of 9 tracks · FLAC". */
internal fun upgradeDetail(a: UpgradeItem, gaps: Boolean): String = listOfNotNull(
    if (gaps) "${a.tracks} of ${a.expected} tracks" else a.fmt?.uppercase(),
    if (gaps) a.fmt?.uppercase() else a.tracks?.let { if (it == 1) "1 track" else "$it tracks" },
    when (a.plays) { 0 -> null; 1 -> "played once"; else -> "played ${a.plays} times" },
).joinToString(" · ")

internal fun checkingLine(u: LibraryUpgrades): String? = when {
    u.unread > 0 -> "The library scan is counting tracks: %,d albums to go.".format(u.unread)
    u.toCheck > 0 -> "Checked %,d albums against MusicBrainz so far; %,d to go (a few hundred a day).".format(u.checked, u.toCheck)
    else -> null
}

/**
 * Albums you only have as MP3, and albums missing tracks, most played in Plex first, each with a Get button. An
 * upgrade is an ordinary request; when it's filed, the old copy is moved to .crate-replaced in the library.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun UpgradesScreen(api: Api, onOpenRequest: (Int) -> Unit, onMessage: (String) -> Unit, modifier: Modifier = Modifier) {
    var data by remember { mutableStateOf<LibraryUpgrades?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var load by remember { mutableStateOf(0) }
    var gaps by remember { mutableStateOf(false) }
    val asked = remember { mutableStateMapOf<String, Int>() }
    val scope = rememberCoroutineScope()
    LaunchedEffect(load) {
        runCatching { api.upgrades() }.onSuccess { data = it; error = null }.onFailure { error = it.message }
    }
    val u = data
    when {
        u != null -> LazyColumn(modifier.fillMaxSize().testTag("upgrades"), contentPadding = PaddingValues(bottom = 24.dp)) {
            item {
                Column(Modifier.padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(selected = !gaps, onClick = { gaps = false }, label = { Text("Only as MP3 (${u.lossy.size})") })
                        FilterChip(selected = gaps, onClick = { gaps = true }, label = { Text("Missing tracks (${u.incomplete.size})") })
                    }
                    Text(if (gaps) "Albums with fewer tracks than any release of them on MusicBrainz. Get the rest " +
                        "fetches the whole album again, in FLAC if yours is FLAC."
                    else "Get the FLAC asks for a FLAC copy only. Albums you play most in Plex come first.",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text("When the new copy is filed, the old one is moved to .crate-replaced in the library, not deleted.",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    if (gaps) checkingLine(u)?.let {
                        Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
                    }
                }
            }
            val list = if (gaps) u.incomplete else u.lossy
            if (list.isEmpty()) item {
                Text(if (gaps) "Nothing missing tracks so far." else "Every album is lossless.", Modifier.padding(16.dp))
            }
            items(list, key = { it.path }) { a ->
                val request = asked[a.path] ?: a.requestId
                ListItem(
                    headlineContent = { Text(a.album.orEmpty(), maxLines = 1, overflow = TextOverflow.Ellipsis) },
                    supportingContent = {
                        Column {
                            Text(listOfNotNull(a.artist, a.year).joinToString(" · "), maxLines = 1, overflow = TextOverflow.Ellipsis)
                            Text(upgradeDetail(a, gaps), style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    },
                    trailingContent = {
                        if (request != null) OutlinedButton(onClick = { onOpenRequest(request) }) { Text("Requested") }
                        else FilledTonalButton(onClick = {
                            scope.launch {
                                runCatching { api.upgrade(a.path, if (gaps) "complete" else "flac") }
                                    .onSuccess { asked[a.path] = it.id; onMessage("Getting ${a.album}") }
                                    .onFailure { onMessage(it.message ?: "Couldn't ask for it") }
                            }
                        }) { Text(if (gaps) "Get the rest" else "Get FLAC") }
                    },
                )
            }
        }
        error != null -> Column(modifier.fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally) {
            EmptyState(Icons.Outlined.AutoAwesome, "Couldn't load upgrades", error.orEmpty())
            OutlinedButton(onClick = { load++ }) { Text("Try again") }
        }
        else -> Box(modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
    }
}
