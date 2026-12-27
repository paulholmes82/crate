package app.crate.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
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
import app.crate.data.AlbumCopy
import app.crate.data.Api
import app.crate.data.Duplicates
import app.crate.data.LibraryUpgrades
import app.crate.data.UnplayedAlbum
import app.crate.data.Unplayed
import app.crate.data.UpgradeItem
import app.crate.data.attempt
import kotlinx.coroutines.launch

/** "MP3 · 10 tracks · played 40 times", or for gaps "7 of 9 tracks · FLAC". */
internal fun upgradeDetail(a: UpgradeItem, gaps: Boolean): String = listOfNotNull(
    if (gaps) "${a.tracks} of ${a.expected} tracks" else a.fmt?.uppercase(),
    if (gaps) a.fmt?.uppercase() else a.tracks?.let { if (it == 1) "1 track" else "$it tracks" },
    when (a.plays) { 0 -> null; 1 -> "played once"; else -> "played ${a.plays} times" },
).joinToString(" · ")

private enum class Tab { Mp3, Gaps, Duplicates, Unplayed }

/** "FLAC · 14 tracks". */
internal fun copyDetail(c: AlbumCopy): String = listOfNotNull(c.fmt?.uppercase(),
    c.tracks?.let { if (it == 1) "1 track" else "$it tracks" }).joinToString(" · ")

/** "Fetched 3 months ago · from Picks". */
internal fun unplayedDetail(a: UnplayedAlbum): String = listOfNotNull(
    "Fetched ${ago(a.filedAt)}",
    when (a.origin) {
        "picks" -> "from Picks"; "new release" -> "a new release"; "for you" -> "from For you"
        "request" -> "you asked for it"; else -> null
    },
).joinToString(" · ")

internal fun checkingLine(u: LibraryUpgrades): String? = when {
    u.unread > 0 -> "The library scan is counting tracks: %,d albums to go.".format(u.unread)
    u.toCheck > 0 -> "Checked %,d albums against MusicBrainz so far; %,d to go (a few hundred a day).".format(u.checked, u.toCheck)
    else -> null
}

/**
 * The library's lists: albums only as MP3 and albums missing tracks (most played in Plex first, each with a Get
 * button), albums in the library twice, and ones never played. An upgrade is an ordinary request; when it's filed,
 * the old copy is moved to .crate-replaced in the library.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun UpgradesScreen(api: Api, onOpenRequest: (Int) -> Unit, onMessage: (String) -> Unit, modifier: Modifier = Modifier,
                   show: String? = null) {
    var data by remember { mutableStateOf<LibraryUpgrades?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var load by remember { mutableStateOf(0) }
    var tab by remember { mutableStateOf(when (show) { "gaps" -> Tab.Gaps; "unplayed" -> Tab.Unplayed; "duplicates" -> Tab.Duplicates; else -> Tab.Mp3 }) }
    val gaps = tab == Tab.Gaps
    var unplayed by remember { mutableStateOf<Unplayed?>(null) }
    LaunchedEffect(tab == Tab.Unplayed, load) {
        if (tab == Tab.Unplayed) attempt { api.unplayed() }.onSuccess { unplayed = it }
            .onFailure { onMessage(it.message ?: "Couldn't load the never-played list") }
    }
    var duplicates by remember { mutableStateOf<Duplicates?>(null) }
    var duplicatesError by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(tab == Tab.Duplicates, load) {
        if (tab == Tab.Duplicates) attempt { api.duplicates() }.onSuccess { duplicates = it; duplicatesError = null }
            .onFailure { duplicatesError = it.message ?: "Couldn't load the duplicates" }
    }
    val asked = remember { mutableStateMapOf<String, Int>() }
    val scope = rememberCoroutineScope()
    LaunchedEffect(load) {
        attempt { api.upgrades() }.onSuccess { data = it; error = null }.onFailure { error = it.message }
    }
    val u = data
    when {
        u != null -> LazyColumn(modifier.fillMaxSize().testTag("upgrades"), contentPadding = PaddingValues(bottom = 24.dp)) {
            item {
                Column(Modifier.padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(selected = tab == Tab.Mp3, onClick = { tab = Tab.Mp3 }, label = { Text("Only as MP3 (${u.lossy.size})") })
                        FilterChip(selected = gaps, onClick = { tab = Tab.Gaps }, label = { Text("Missing tracks (${u.incomplete.size})") })
                        FilterChip(selected = tab == Tab.Duplicates, onClick = { tab = Tab.Duplicates },
                            label = { Text(duplicates?.let { "In twice (${it.albums.size})" } ?: "In twice") })
                        FilterChip(selected = tab == Tab.Unplayed, onClick = { tab = Tab.Unplayed },
                            label = { Text(unplayed?.let { "Never played (${it.albums.size})" } ?: "Never played") })
                    }
                    if (tab == Tab.Duplicates) Text("Albums in your library more than once, with the best copy first. " +
                        "Crate never deletes anything: these are the folders to look at on the music drive.",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    else if (tab == Tab.Unplayed) Text("Albums Crate fetched over a month ago that you haven't played in " +
                        "Plex since, oldest first, to help you prune. Crate never deletes anything.",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    else Text(if (gaps) "Albums with fewer tracks than any release of them on MusicBrainz. Get the rest " +
                        "fetches the whole album again, in FLAC if yours is FLAC."
                    else "Get the FLAC asks for a FLAC copy only. Albums you play most in Plex come first.",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    if (tab == Tab.Mp3 || gaps) Text("When the new copy is filed, the old one is moved to .crate-replaced in the library, not deleted.",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    if (gaps) checkingLine(u)?.let {
                        Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
                    }
                }
            }
            if (tab == Tab.Duplicates) {
                val d = duplicates
                when {
                    d == null && duplicatesError != null -> item { Text(duplicatesError.orEmpty(), Modifier.padding(16.dp),
                        color = MaterialTheme.colorScheme.error) }
                    d == null -> item { Box(Modifier.fillMaxWidth().padding(24.dp), contentAlignment = Alignment.Center) { CircularProgressIndicator() } }
                    d.albums.isEmpty() -> item { Text("Nothing is in your library twice.", Modifier.padding(16.dp)) }
                    else -> items(d.albums, key = { "d${it.copies.firstOrNull()?.path}" }) { a ->
                        ListItem(
                            headlineContent = { Text(a.album, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                            supportingContent = {
                                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                    Text(a.artist, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                    if (!a.certain) Text("Same name, but could be different albums",
                                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
                                    a.copies.forEach { c ->
                                        Text("${c.folder}\n${copyDetail(c)}", style = MaterialTheme.typography.bodySmall,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    }
                                }
                            },
                        )
                    }
                }
                return@LazyColumn
            }
            if (tab == Tab.Unplayed) {
                val un = unplayed
                when {
                    un == null -> item { Box(Modifier.fillMaxWidth().padding(24.dp), contentAlignment = Alignment.Center) { CircularProgressIndicator() } }
                    !un.plex -> item { Text("Needs Plex: set CRATE_PLEX_TOKEN on the server.", Modifier.padding(16.dp)) }
                    un.albums.isEmpty() -> item { Text("You've played everything Crate fetched. Nice.", Modifier.padding(16.dp)) }
                    else -> items(un.albums, key = { "u${it.requestId}" }) { a ->
                        ListItem(
                            headlineContent = { Text(a.album, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                            supportingContent = {
                                Column {
                                    Text(a.artist, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                    Text(unplayedDetail(a), style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                            },
                            trailingContent = { OutlinedButton(onClick = { onOpenRequest(a.requestId) }) { Text("Request") } },
                        )
                    }
                }
                return@LazyColumn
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
                                attempt { api.upgrade(a.path, if (gaps) "complete" else "flac") }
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
