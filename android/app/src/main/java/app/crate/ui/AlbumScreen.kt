package app.crate.ui

import androidx.compose.foundation.clickable
import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.outlined.OpenInNew
import androidx.compose.material.icons.outlined.CloudOff
import androidx.compose.material.icons.outlined.ShoppingBag
import androidx.compose.material.icons.outlined.TravelExplore
import androidx.compose.material3.Button
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.crate.data.Album
import app.crate.data.AlbumDetail
import app.crate.data.AlbumTrack
import app.crate.data.Api
import app.crate.data.ApiException
import app.crate.data.Edition
import app.crate.data.sourceName
import app.crate.data.attempt
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale

/** 252000 -> "4:12"; 3723000 -> "1:02:03". */
internal fun duration(ms: Long?): String {
    if (ms == null || ms <= 0) return ""
    val s = ms / 1000
    return if (s >= 3600) "%d:%02d:%02d".format(s / 3600, s / 60 % 60, s % 60) else "%d:%02d".format(s / 60, s % 60)
}

/** "2017-08-25" -> "25 Aug 2017"; "2017" stays "2017". */
internal fun longDate(date: String?): String? = date?.let {
    runCatching { LocalDate.parse(it).format(DateTimeFormatter.ofPattern("d MMM yyyy", Locale.UK)) }.getOrDefault(it)
}

/**
 * An album's page: cover, what it is, its tracklist and other editions, and Get (or where it's at).
 * Opened from search results and picks, by catalogue [id] or else by [artist] and [title].
 */
@Composable
fun AlbumScreen(api: Api, id: String?, artist: String?, title: String?, onOpenRequest: (Int) -> Unit,
                onMessage: (String) -> Unit, onBack: () -> Unit, modifier: Modifier = Modifier,
                onArtist: (String) -> Unit = {}) {
    var album by remember { mutableStateOf<AlbumDetail?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var notFound by remember { mutableStateOf(false) }
    var requested by remember { mutableStateOf<Int?>(null) }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()

    LaunchedEffect(id, artist, title) {
        val result = attempt {
            if (!id.isNullOrBlank()) api.album(id) else api.albumByName(artist.orEmpty(), title.orEmpty())
        }
        withContext(Dispatchers.Main) {
            result.onSuccess { album = it }.onFailure { e ->
                notFound = (e as? ApiException)?.code == 404
                error = e.message ?: "Couldn't load the album"
            }
        }
    }

    fun get(a: Album) {
        busy = true
        scope.launch {
            val result = attempt { api.create(a) }
            withContext(Dispatchers.Main) { // back on the UI thread before touching state
                result.onSuccess { requested = it.id; onMessage("Getting ${a.title}") }
                    .onFailure { onMessage(it.message ?: "Couldn't request it") }
                busy = false
            }
        }
    }

    Column(modifier.fillMaxSize()) {
        Box(Modifier.fillMaxWidth().statusBarsPadding().padding(4.dp)) {
            IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") }
        }
        val a = album
        when {
            a != null -> AlbumBody(api, a, requested, busy, onOpenRequest, onArtist,
                onGet = { get(Album(id = a.id, title = a.title, artist = a.artist)) })
            notFound -> Column(horizontalAlignment = Alignment.CenterHorizontally) {
                EmptyState(Icons.Outlined.TravelExplore, "No tracklist for this one",
                    (error ?: "") + "\n\nCrate can still look for folders on Soulseek, and you pick the right one.")
                val r = requested
                if (r != null) OutlinedButton(onClick = { onOpenRequest(r) }) { Text("Open request") }
                else if (!title.isNullOrBlank()) Button(enabled = !busy, onClick = {
                    get(Album(id = "", title = title, artist = artist.orEmpty()))
                }) { Text("Look on Soulseek") }
            }
            error != null -> EmptyState(Icons.Outlined.CloudOff, "Can't load the album", error!!)
            else -> LinearProgressIndicator(Modifier.fillMaxWidth().padding(16.dp))
        }
    }
}

@Composable
private fun AlbumBody(api: Api, a: AlbumDetail, justRequested: Int?, busy: Boolean, onOpenRequest: (Int) -> Unit,
                      onArtist: (String) -> Unit, onGet: () -> Unit) {
    val context = LocalContext.current
    val requestId = justRequested ?: a.requestId
    val status = if (justRequested != null) "queued" else a.requestStatus
    val owned = a.inLibrary != null || status == "imported"
    LazyColumn(Modifier.fillMaxSize().testTag("album-${a.id}"), contentPadding = PaddingValues(bottom = 24.dp)) {
        item {
            Column(Modifier.fillMaxWidth().padding(horizontal = 24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                Cover(a.coverUrl, 200.dp, corner = 16.dp)
                Spacer(Modifier.height(16.dp))
                Text(a.title, style = MaterialTheme.typography.headlineSmall, textAlign = TextAlign.Center)
                Text(a.artist, style = MaterialTheme.typography.titleMedium, textAlign = TextAlign.Center,
                    color = MaterialTheme.colorScheme.primary,
                    modifier = Modifier.clickable(onClickLabel = "More by ${a.artist}") { onArtist(a.artist) }
                        .padding(4.dp).testTag("album-artist"))
                val meta = listOfNotNull(a.type, longDate(a.date), a.label).joinToString(" · ")
                if (meta.isNotEmpty()) Text(meta, style = MaterialTheme.typography.bodyMedium, textAlign = TextAlign.Center,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 6.dp))
                upcoming(a.date)?.let {
                    Text(it, color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.labelLarge,
                        modifier = Modifier.padding(top = 4.dp))
                }
                if (!owned) LidarrNote(a.lidarr, Modifier.padding(top = 4.dp))
                Spacer(Modifier.height(16.dp))
                when {
                    owned -> InLibraryBadge(a.inLibrary != "name")
                    requestId != null -> Row(verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        status?.let { StatusChip(it) }
                        OutlinedButton(onClick = { onOpenRequest(requestId) }) { Text("Open request") }
                    }
                    else -> Button(onClick = onGet, enabled = !busy, modifier = Modifier.fillMaxWidth()) { Text("Get") }
                }
                if (owned) PlayInPlexamp(api, a.artist, a.title, Modifier.padding(top = 8.dp))
                TextButton(onClick = {
                    context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(app.crate.data.bandcampSearch(a.artist, a.title))))
                }) {
                    Icon(Icons.Outlined.ShoppingBag, null, Modifier.padding(end = 6.dp))
                    Text("Buy on Bandcamp")
                }
                if (owned && requestId != null) TextButton(onClick = { onOpenRequest(requestId) }) { Text("Open request") }
            }
        }
        if (a.source != "musicbrainz") item {
            Row(Modifier.fillMaxWidth().padding(start = 24.dp, end = 12.dp, top = 12.dp),
                verticalAlignment = Alignment.CenterVertically) {
                Text("Not on MusicBrainz yet. Tracklist from ${sourceName(a.source)}.",
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.weight(1f))
                a.link?.let { url ->
                    TextButton(onClick = { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url))) }) {
                        Icon(Icons.AutoMirrored.Outlined.OpenInNew, null, Modifier.padding(end = 6.dp))
                        Text(sourceName(a.source))
                    }
                }
            }
        }
        if (a.tracks.isNotEmpty()) {
            item {
                val n = a.tracks.size
                val total = a.lengthMs?.let { " · ${(it / 60000).coerceAtLeast(1)} min" } ?: ""
                SectionTitle("Tracks", "$n ${if (n == 1) "track" else "tracks"}$total")
            }
            val multiDisc = a.discs > 1
            a.tracks.forEachIndexed { i, t ->
                if (multiDisc && (i == 0 || a.tracks[i - 1].disc != t.disc)) item(key = "disc-${t.disc}") {
                    Text("Disc ${t.disc}", style = MaterialTheme.typography.labelLarge,
                        color = MaterialTheme.colorScheme.primary,
                        modifier = Modifier.padding(start = 24.dp, top = 12.dp, bottom = 4.dp))
                }
                item(key = "t-$i") { TrackRow(t) }
            }
        }
        if (a.editions.size > 1) {
            item { SectionTitle("Editions", "${a.editions.size} on MusicBrainz") }
            items(a.editions, key = { "e-${it.id}" }) { EditionRow(it) }
        }
    }
}

@Composable
private fun SectionTitle(title: String, subtitle: String) {
    Column(Modifier.padding(start = 24.dp, end = 24.dp, top = 24.dp, bottom = 4.dp)) {
        Text(title, style = MaterialTheme.typography.titleMedium)
        Text(subtitle, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
    HorizontalDivider(Modifier.padding(horizontal = 24.dp, vertical = 4.dp))
}

@Composable
private fun TrackRow(t: AlbumTrack) {
    Row(Modifier.fillMaxWidth().padding(horizontal = 24.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Text("${t.number}", style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.width(32.dp))
        Text(t.title, style = MaterialTheme.typography.bodyLarge, maxLines = 2, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.weight(1f))
        Text(duration(t.lengthMs), style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(start = 12.dp))
    }
}

@Composable
private fun EditionRow(e: Edition) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 24.dp, vertical = 8.dp)) {
        Text(listOfNotNull(e.format, e.date?.take(4), e.country).joinToString(" · ").ifEmpty { "Unknown format" },
            style = MaterialTheme.typography.bodyLarge)
        val more = listOfNotNull(e.label, e.disambiguation, if (e.tracks > 0) "${e.tracks} tracks" else null)
            .joinToString(" · ")
        if (more.isNotEmpty()) Text(more, style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}
