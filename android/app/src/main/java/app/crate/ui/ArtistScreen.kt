package app.crate.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.outlined.PersonSearch
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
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
import androidx.compose.ui.semantics.Role
import androidx.compose.foundation.selection.toggleable
import androidx.compose.material3.Switch
import androidx.compose.ui.unit.dp
import app.crate.data.Album
import app.crate.data.Api
import app.crate.data.ArtistOption
import app.crate.data.ArtistPage
import app.crate.data.attempt
import kotlinx.coroutines.launch

/** Which of an artist's releases to list. */
enum class Show(val label: String) { Albums("Albums"), AlbumsAndEps("+ EPs"), Everything("Everything") }

internal fun shown(albums: List<Album>, show: Show): List<Album> = albums.filter { a ->
    val primary = a.type?.substringBefore(" + ")
    when (show) {
        Show.Albums -> a.studio && primary == "Album"
        Show.AlbumsAndEps -> a.studio && (primary == "Album" || primary == "EP")
        Show.Everything -> true
    }
}

/** The ones Get the gaps asks for: not in the library and not asked for already. */
internal fun gaps(albums: List<Album>, requested: Set<String> = emptySet()): List<Album> =
    albums.filter { it.inLibrary == null && it.requestId == null && it.id !in requested && upcoming(it.date) == null }

/**
 * An artist's albums and EPs, newest first, with what you have and what's requested marked, and Get the gaps.
 * Opened from an album page or the now-playing widget, by [name] (or MusicBrainz [id]).
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ArtistScreen(api: Api, name: String?, id: String?, onAlbum: (Album) -> Unit, onMessage: (String) -> Unit,
                 onBack: () -> Unit, modifier: Modifier = Modifier) {
    var page by remember { mutableStateOf<ArtistPage?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var load by remember { mutableStateOf(0) }
    var pickedId by remember { mutableStateOf(id) }
    var show by remember { mutableStateOf(Show.Albums) }
    var confirm by remember { mutableStateOf<List<Album>?>(null) }
    var busy by remember { mutableStateOf(false) }
    var autoGet by remember(page) { mutableStateOf(page?.autoGet) }
    val requested = remember { mutableStateMapOf<String, Int>() }  // album id -> request, made on this page
    val scope = rememberCoroutineScope()

    LaunchedEffect(name, pickedId, load) {
        error = null
        attempt { api.artist(name, pickedId) }
            .onSuccess { page = it }.onFailure { error = it.message ?: "Couldn't load the artist" }
    }
    var shows by remember { mutableStateOf<List<app.crate.data.TourShow>>(emptyList()) }
    val loaded = page
    LaunchedEffect(loaded?.id, loaded?.tours) {
        if (loaded?.tours == true && loaded.name.isNotBlank()) {
            shows = attempt { api.tours(loaded.name).shows }.getOrDefault(emptyList())  // nice to have: quiet on failure
        }
    }
    val context = androidx.compose.ui.platform.LocalContext.current

    fun getOne(a: Album) = scope.launch {
        attempt { api.create(a) }.onSuccess { requested[a.id] = it.id; onMessage("Getting ${a.title}") }
            .onFailure { onMessage(it.message ?: "Couldn't request it") }
    }

    fun setAuto(p: ArtistPage, on: Boolean) = scope.launch {
        autoGet = on  // straight away; put back if the server says no
        attempt { api.setAutoGet(p.id.orEmpty(), p.name, on) }
            .onSuccess { onMessage(if (on) "Crate will get new albums by ${p.name}" else "New albums by ${p.name} will go to Picks") }
            .onFailure { autoGet = !on; onMessage(it.message ?: "Couldn't change it") }
    }

    Column(modifier.fillMaxSize()) {
        Box(Modifier.fillMaxWidth().statusBarsPadding().padding(4.dp)) {
            IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") }
        }
        val p = page
        when {
            p?.choose != null -> Chooser(p.name.ifBlank { name.orEmpty() }, p.choose) { option ->
                scope.launch {
                    attempt { api.chooseArtist(name.orEmpty(), option) }
                    page = null
                    pickedId = option.id
                }
            }
            p != null -> {
                val list = shown(p.albums, show)
                val missing = gaps(list, requested.keys)
                LazyColumn(Modifier.fillMaxSize().testTag("artist-${p.id}"), contentPadding = PaddingValues(bottom = 24.dp)) {
                    item {
                        Column(Modifier.fillMaxWidth().padding(horizontal = 24.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text(p.name, style = MaterialTheme.typography.headlineMedium)
                            listOfNotNull(p.disambiguation, p.country).joinToString(" · ").ifBlank { null }?.let {
                                Text(it, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                            Text(summary(p.albums), style = MaterialTheme.typography.bodyMedium)
                            autoGet?.let { on ->
                                Row(Modifier.fillMaxWidth().toggleable(on, role = Role.Switch) { setAuto(p, it) }
                                    .padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                                    Column(Modifier.weight(1f).padding(end = 16.dp)) {
                                        Text("Get new releases", style = MaterialTheme.typography.bodyLarge)
                                        Text(if (on) "New albums and EPs are requested for you, once a week"
                                            else "Request new albums and EPs without asking",
                                            style = MaterialTheme.typography.bodySmall,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    }
                                    Switch(checked = on, onCheckedChange = null)
                                }
                            }
                            if (shows.isNotEmpty()) {
                                Text("Playing near you", style = MaterialTheme.typography.titleSmall,
                                    modifier = Modifier.padding(top = 8.dp))
                                shows.take(5).forEach { s ->
                                    Text(app.crate.data.showLine(s), style = MaterialTheme.typography.bodyMedium,
                                        color = MaterialTheme.colorScheme.primary,
                                        modifier = Modifier.testTag("show").clickable(enabled = s.url != null,
                                            onClickLabel = "Tickets") {
                                            context.startActivity(android.content.Intent(android.content.Intent.ACTION_VIEW,
                                                android.net.Uri.parse(s.url)))
                                        })
                                }
                                if (shows.size > 5) Text("and ${shows.size - 5} more",
                                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                            Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                Show.entries.forEach { s ->
                                    FilterChip(selected = show == s, onClick = { show = s }, label = { Text(s.label) })
                                }
                            }
                            if (missing.isNotEmpty()) Button(enabled = !busy, onClick = { confirm = missing },
                                modifier = Modifier.fillMaxWidth().padding(top = 4.dp)) {
                                Text(if (missing.size == 1) "Get the 1 you don't have" else "Get the ${missing.size} you don't have")
                            }
                        }
                    }
                    if (list.isEmpty()) item {
                        Text("Nothing here: try ${if (show == Show.Everything) "another artist" else "Everything"}.",
                            Modifier.padding(24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    items(list, key = { it.id }) { a ->
                        AlbumItem(a, requested[a.id], onOpen = { onAlbum(a) }, onGet = { getOne(a) })
                    }
                }
            }
            error != null -> Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
                EmptyState(Icons.Outlined.PersonSearch, "Couldn't load ${name ?: "the artist"}", error.orEmpty())
                OutlinedButton(onClick = { load++ }) { Text("Try again") }
            }
            else -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
        }
    }

    confirm?.let { list ->
        AlertDialog(onDismissRequest = { confirm = null },
            title = { Text("Get ${list.size} ${if (list.size == 1) "album" else "albums"}?") },
            text = { Text(list.take(8).joinToString("\n") { "${it.title}${it.year?.let { y -> " ($y)" } ?: ""}" } +
                if (list.size > 8) "\n… and ${list.size - 8} more" else "") },
            confirmButton = { TextButton(onClick = {
                confirm = null
                busy = true
                scope.launch {
                    attempt { api.createMany(list) }
                        .onSuccess { r ->
                            list.forEach { requested[it.id] = -1 }
                            onMessage(if (r.created == 1) "Getting 1 album" else "Getting ${r.created} albums")
                            load++
                        }
                        .onFailure { onMessage(it.message ?: "Couldn't request them") }
                    busy = false
                }
            }) { Text("Get them") } },
            dismissButton = { TextButton(onClick = { confirm = null }) { Text("Cancel") } })
    }
}

internal fun summary(albums: List<Album>): String {
    val studio = albums.filter { it.studio && it.type?.substringBefore(" + ") == "Album" }
    val have = studio.count { it.inLibrary != null || it.requestStatus == "imported" }
    return when {
        studio.isEmpty() -> "${albums.size} releases on MusicBrainz"
        have == studio.size -> "You have all ${studio.size} studio albums"
        else -> "You have $have of ${studio.size} studio albums"
    }
}

@Composable
private fun Chooser(name: String, options: List<ArtistOption>, onPick: (ArtistOption) -> Unit) {
    LazyColumn(Modifier.fillMaxSize().testTag("artist-chooser")) {
        item {
            Text("Which $name?", style = MaterialTheme.typography.headlineSmall, modifier = Modifier.padding(24.dp, 8.dp))
            if (options.isEmpty()) Text("MusicBrainz doesn't know an artist called $name.",
                Modifier.padding(horizontal = 24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        items(options, key = { it.id }) { o ->
            ListItem(modifier = Modifier.clickable { onPick(o) },
                headlineContent = { Text(o.name) },
                supportingContent = { Text(listOfNotNull(o.disambiguation, o.country).joinToString(" · ").ifBlank { "No details on MusicBrainz" }) })
        }
    }
}
