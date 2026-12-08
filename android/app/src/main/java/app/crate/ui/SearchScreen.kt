package app.crate.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Clear
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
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
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.crate.data.Album
import app.crate.data.Api
import kotlinx.coroutines.launch

@Composable
fun SearchScreen(api: Api, initialQuery: String?, onRequested: (Int) -> Unit, onMessage: (String) -> Unit) {
    var query by rememberSaveable { mutableStateOf(initialQuery.orEmpty()) }
    var results by remember { mutableStateOf<List<Album>?>(null) }
    var loading by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val requested = remember { mutableStateMapOf<String, Int>() } // album id -> request id
    val scope = rememberCoroutineScope()
    val keyboard = LocalSoftwareKeyboardController.current

    fun run() {
        val q = query.trim()
        if (q.isEmpty()) return
        keyboard?.hide()
        scope.launch {
            loading = true; error = null
            try {
                results = api.search(q)
            } catch (e: Exception) {
                error = e.message
            }
            loading = false
        }
    }
    LaunchedEffect(initialQuery) {
        if (!initialQuery.isNullOrBlank()) { query = initialQuery; run() }
    }

    Column(Modifier.fillMaxSize()) {
        OutlinedTextField(
            value = query, onValueChange = { query = it },
            modifier = Modifier.fillMaxWidth().padding(16.dp),
            placeholder = { Text("Artist, album, or both (add a year to narrow it)") },
            leadingIcon = { Icon(Icons.Filled.Search, null) },
            trailingIcon = {
                if (query.isNotEmpty()) IconButton(onClick = { query = ""; results = null }) {
                    Icon(Icons.Filled.Clear, "Clear")
                }
            },
            singleLine = true,
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
            keyboardActions = KeyboardActions(onSearch = { run() }),
        )
        when {
            loading -> Box(Modifier.fillMaxWidth().padding(32.dp), contentAlignment = Alignment.Center) {
                CircularProgressIndicator()
            }
            error != null -> Text(error!!, color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(16.dp))
            results?.isEmpty() == true -> Text("MusicBrainz has nothing matching that.",
                color = MaterialTheme.colorScheme.secondary, modifier = Modifier.padding(16.dp))
        }
        LazyColumn(contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)) {
            items(results.orEmpty(), key = { it.id }) { album ->
                AlbumRow(album, requested[album.id], onOpen = onRequested) {
                    scope.launch {
                        try {
                            val job = api.create(album)
                            requested[album.id] = job.id
                            onMessage("Getting ${album.title}")
                        } catch (e: Exception) {
                            onMessage(e.message ?: "Couldn't request it")
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun AlbumRow(album: Album, requestId: Int?, onOpen: (Int) -> Unit, onGet: () -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Cover(album.coverUrl, 56.dp)
        Spacer(Modifier.width(12.dp))
        Column(Modifier.weight(1f)) {
            Text(album.title, style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Text(listOfNotNull(album.artist, album.year, album.type).joinToString(" · "),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.secondary,
                maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        Spacer(Modifier.width(8.dp))
        if (requestId != null) IconButton(onClick = { onOpen(requestId) }) {
            Icon(Icons.Filled.Check, "Requested, open it", tint = MaterialTheme.colorScheme.primary)
        }
        else FilledTonalButton(onClick = onGet) { Text("Get") }
    }
}
