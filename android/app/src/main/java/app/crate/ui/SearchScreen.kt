package app.crate.ui

import androidx.compose.foundation.clickable
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.Alignment
import androidx.compose.material3.Surface
import androidx.compose.material.icons.filled.LibraryMusic
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ArrowDropDown
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Clear
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.outlined.ManageSearch
import androidx.compose.material.icons.outlined.SearchOff
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.DockedSearchBar
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.ListItem
import androidx.compose.material3.ListItemDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SearchBarDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.listSaver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.crate.data.Album
import app.crate.data.Api
import app.crate.data.SearchFilters
import app.crate.data.attempt
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch

private val FiltersSaver = listSaver<SearchFilters, Any?>(
    save = { listOf(it.types.joinToString(","), it.field, it.yearFrom, it.yearTo, it.studioOnly) },
    restore = {
        SearchFilters((it[0] as String).split(",").filter(String::isNotEmpty).toSet(), it[1] as String,
            it[2] as Int?, it[3] as Int?, it[4] as Boolean)
    },
)

private val TYPES = listOf("album" to "Albums", "ep" to "EPs", "single" to "Singles")
private val FIELDS = listOf("any" to "Anywhere", "artist" to "Artist name", "album" to "Album title")

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SearchScreen(api: Api, initialQuery: String?, onAlbum: (Album) -> Unit,
                 onMessage: (String) -> Unit,
                 modifier: Modifier = Modifier) {
    var query by rememberSaveable { mutableStateOf(initialQuery.orEmpty()) }
    var filters by rememberSaveable(stateSaver = FiltersSaver) { mutableStateOf(SearchFilters()) }
    // Kept when you open an album and come back, so the list (and where you'd scrolled to) is still there
    var results by rememberSaveable(stateSaver = jsonSaver<List<Album>>()) { mutableStateOf<List<Album>?>(null) }
    var loading by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var yearDialog by remember { mutableStateOf(false) }
    var fieldMenu by remember { mutableStateOf(false) }
    val requested = remember { mutableStateMapOf<String, Int>() } // album id -> request made on this screen
    val scope = rememberCoroutineScope()
    val focus = LocalFocusManager.current
    var running by remember { mutableStateOf<Job?>(null) }

    fun run() {
        val q = query.trim()
        if (q.length < 2) return
        focus.clearFocus()
        running?.cancel()
        running = scope.launch {
            loading = true; error = null
            attempt { api.search(q, filters) }.onSuccess { results = it }.onFailure { error = it.message }
            loading = false
        }
    }
    LaunchedEffect(initialQuery) {
        if (!initialQuery.isNullOrBlank() && (results == null || query != initialQuery)) { query = initialQuery; run() }
    }
    // Re-run when the filters change, not when the screen first appears (the line above has that covered).
    var lastFilters by remember { mutableStateOf(filters) }
    LaunchedEffect(filters) {
        if (filters != lastFilters) {
            lastFilters = filters
            if (results != null || loading) run()
        }
    }

    Column(modifier.fillMaxSize()) {
        DockedSearchBar(
            inputField = {
                SearchBarDefaults.InputField(
                    query = query, onQueryChange = { query = it }, onSearch = { run() },
                    expanded = false, onExpandedChange = {},
                    placeholder = { Text("Artist or album") },
                    leadingIcon = { Icon(Icons.Filled.Search, null) },
                    trailingIcon = {
                        if (query.isNotEmpty()) IconButton(onClick = {
                            running?.cancel(); loading = false
                            query = ""; results = null; error = null
                        }) {
                            Icon(Icons.Filled.Clear, "Clear")
                        }
                    },
                )
            },
            expanded = false, onExpandedChange = {},
            modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp),
        ) {}

        Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            TYPES.forEach { (key, label) ->
                FilterChip(selected = key in filters.types, label = { Text(label) },
                    onClick = { filters = filters.copy(types = filters.types.toggle(key)) })
            }
            FilterChip(selected = filters.studioOnly, label = { Text("Studio only") },
                onClick = { filters = filters.copy(studioOnly = !filters.studioOnly) })
            Box {
                FilterChip(selected = filters.field != "any", onClick = { fieldMenu = true },
                    label = { Text(if (filters.field == "any") "Search in" else FIELDS.first { it.first == filters.field }.second) },
                    trailingIcon = { Icon(Icons.Filled.ArrowDropDown, null, Modifier.size(FilterChipDefaults.IconSize)) })
                DropdownMenu(expanded = fieldMenu, onDismissRequest = { fieldMenu = false }) {
                    FIELDS.forEach { (key, label) ->
                        DropdownMenuItem(text = { Text(label) }, onClick = { filters = filters.copy(field = key); fieldMenu = false },
                            leadingIcon = { if (filters.field == key) Icon(Icons.Filled.Check, null) })
                    }
                }
            }
            FilterChip(selected = filters.yearFrom != null || filters.yearTo != null, onClick = { yearDialog = true },
                label = { Text(yearLabel(filters)) },
                trailingIcon = { Icon(Icons.Filled.ArrowDropDown, null, Modifier.size(FilterChipDefaults.IconSize)) })
            if (filters.active) AssistChip(onClick = { filters = SearchFilters() }, label = { Text("Clear") })
        }

        if (loading) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = 8.dp))
        val list = results
        when {
            error != null -> EmptyState(Icons.Outlined.SearchOff, "Search didn't work", error!!)
            list == null && !loading -> EmptyState(Icons.Outlined.ManageSearch, "Find music",
                "Search MusicBrainz for any album, EP or single, then tap Get. Add a year to narrow it, like \"hammock 2026\".")
            list != null && list.isEmpty() && !loading -> EmptyState(Icons.Outlined.SearchOff, "No matches",
                if (filters.active) "Try clearing some filters." else "MusicBrainz has nothing matching that.")
        }
        LazyColumn(contentPadding = PaddingValues(bottom = 16.dp)) {
            items(list.orEmpty(), key = { it.id }) { album ->
                AlbumItem(album, requested[album.id], { onAlbum(album) }) {
                    scope.launch {
                        attempt { api.create(album) }
                            .onSuccess { requested[album.id] = it.id; onMessage("Getting ${album.title}") }
                            .onFailure { onMessage(it.message ?: "Couldn't request it") }
                    }
                }
            }
        }
    }

    if (yearDialog) YearDialog(filters.yearFrom, filters.yearTo, onDismiss = { yearDialog = false }) { from, to ->
        filters = filters.copy(yearFrom = from, yearTo = to); yearDialog = false
    }
}

private fun Set<String>.toggle(k: String) = if (k in this) this - k else this + k

private fun yearLabel(f: SearchFilters) = when {
    f.yearFrom != null && f.yearFrom == f.yearTo -> "${f.yearFrom}"
    f.yearFrom != null && f.yearTo != null -> "${f.yearFrom}–${f.yearTo}"
    f.yearFrom != null -> "Since ${f.yearFrom}"
    f.yearTo != null -> "Up to ${f.yearTo}"
    else -> "Year"
}

@Composable
private fun YearDialog(from: Int?, to: Int?, onDismiss: () -> Unit, onApply: (Int?, Int?) -> Unit) {
    var a by remember { mutableStateOf(from?.toString().orEmpty()) }
    var b by remember { mutableStateOf(to?.toString().orEmpty()) }
    fun year(s: String) = s.trim().toIntOrNull()?.takeIf { it in 1900..2100 }
    val valid = (a.isBlank() || year(a) != null) && (b.isBlank() || year(b) != null)
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Release year") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("Leave one empty for an open range. The same year in both means just that year.",
                    style = MaterialTheme.typography.bodySmall)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(a, { a = it.take(4) }, label = { Text("From") }, singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), modifier = Modifier.weight(1f))
                    OutlinedTextField(b, { b = it.take(4) }, label = { Text("To") }, singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), modifier = Modifier.weight(1f))
                }
            }
        },
        confirmButton = { TextButton(enabled = valid, onClick = {
            val x = year(a); val y = year(b)
            if (x != null && y != null && x > y) onApply(y, x) else onApply(x, y)
        }) { Text("Apply") } },
        dismissButton = { TextButton(onClick = { onApply(null, null) }) { Text("Any year") } },
    )
}

@Composable
internal fun AlbumItem(album: Album, justRequested: Int?, onOpen: () -> Unit, onGet: () -> Unit) {
    val requestId = justRequested ?: album.requestId
    val status = if (justRequested != null) "queued" else album.requestStatus
    val owned = album.inLibrary != null || status == "imported" // filed by Crate counts, even before a rescan
    ListItem(
        modifier = Modifier.testTag("result-${album.id}").clickable(onClickLabel = "Album details") { onOpen() },
        colors = ListItemDefaults.colors(containerColor = MaterialTheme.colorScheme.surface),
        leadingContent = { Cover(album.coverUrl, 56.dp) },
        headlineContent = { Text(album.title, maxLines = 2, overflow = TextOverflow.Ellipsis) },
        supportingContent = {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(listOfNotNull(album.artist, album.year, album.type,
                    album.source?.let { "from ${app.crate.data.sourceName(it)}" }).joinToString(" · "),
                    maxLines = 1, overflow = TextOverflow.Ellipsis)
                upcoming(album.date)?.let {
                    Text(it, color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.labelMedium)
                }
                // An album you have that was also requested through Crate shows as in the library, not as a request.
                if (status != null && !(owned && status == "imported")) StatusChip(status)
                if (!owned) LidarrNote(album.lidarr)
            }
        },
        trailingContent = {
            when {
                owned -> InLibraryBadge(album.inLibrary != "name")
                requestId != null -> Icon(Icons.Filled.Check, "Requested", tint = MaterialTheme.colorScheme.primary)
                else -> FilledTonalButton(onClick = onGet) { Text("Get") }
            }
        },
    )
}

/** "Lidarr is looking for this too", in small print, when Lidarr knows the album. */
@Composable
internal fun LidarrNote(state: String?, modifier: Modifier = Modifier) {
    app.crate.data.lidarrNote(state)?.let {
        Text(it, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.tertiary, modifier = modifier)
    }
}

@Composable
internal fun InLibraryBadge(exact: Boolean) {
    val (bg, fg) = MaterialTheme.colorScheme.tone(Tone.Done)
    Surface(color = bg, contentColor = fg, shape = RoundedCornerShape(8.dp),
        modifier = Modifier.semantics {
            contentDescription = if (exact) "In library" else "In library (matched by name)"
        }) {
        Row(Modifier.padding(horizontal = 8.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            Icon(Icons.Filled.LibraryMusic, null, Modifier.size(16.dp))
            Text("In library", style = MaterialTheme.typography.labelMedium)
        }
    }
}
