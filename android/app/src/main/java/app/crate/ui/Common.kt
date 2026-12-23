package app.crate.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Album
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import coil.compose.SubcomposeAsyncImage
import java.time.LocalDate
import java.time.format.DateTimeFormatter

@Composable
fun Cover(url: String?, size: Dp, modifier: Modifier = Modifier, corner: Dp = 8.dp) {
    val shape = RoundedCornerShape(corner)
    val placeholder = @Composable {
        Box(Modifier.size(size).clip(shape).background(MaterialTheme.colorScheme.surfaceContainerHighest),
            contentAlignment = Alignment.Center) {
            Icon(Icons.Outlined.Album, null, tint = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.size(size * 0.45f))
        }
    }
    if (url == null) placeholder() else SubcomposeAsyncImage(
        model = url, contentDescription = null, contentScale = ContentScale.Crop,
        modifier = modifier.size(size).clip(shape),
        loading = { placeholder() }, error = { placeholder() },
    )
}

@Composable
fun StatusChip(status: String) {
    val s = statusStyle(status)
    val (bg, fg) = MaterialTheme.colorScheme.tone(s.tone)
    Surface(color = bg, contentColor = fg, shape = RoundedCornerShape(8.dp)) {
        Text(s.label, style = MaterialTheme.typography.labelMedium,
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp))
    }
}

@Composable
fun EmptyState(icon: ImageVector, title: String, body: String, modifier: Modifier = Modifier) {
    Column(modifier.fillMaxWidth().padding(horizontal = 32.dp, vertical = 64.dp),
        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
        Icon(icon, null, tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(48.dp))
        Spacer(Modifier.height(16.dp))
        Text(title, style = MaterialTheme.typography.titleMedium, textAlign = TextAlign.Center)
        Spacer(Modifier.height(4.dp))
        Text(body, style = MaterialTheme.typography.bodyMedium, textAlign = TextAlign.Center,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

/** "Out 11 Dec" for a MusicBrainz date in the future, else null. */
fun upcoming(date: String?): String? {
    val d = runCatching { LocalDate.parse(date) }.getOrNull() ?: return null
    if (!d.isAfter(LocalDate.now())) return null
    val fmt = if (d.year == LocalDate.now().year) "d MMM" else "d MMM yyyy"
    return "Out " + d.format(DateTimeFormatter.ofPattern(fmt))
}

fun ago(ts: Double): String {
    val s = (System.currentTimeMillis() / 1000.0 - ts).toLong()
    return when {
        s < 60 -> "just now"
        s < 3600 -> "${s / 60} min ago"
        s < 86400 -> "${s / 3600} h ago"
        s < 60 * 86400 -> "${s / 86400} d ago"
        else -> "${s / (30 * 86400)} months ago"
    }
}

/** Saves a @Serializable value as JSON, so lists survive going to another screen and back. */
internal inline fun <reified T> jsonSaver(): androidx.compose.runtime.saveable.Saver<T?, String> =
    androidx.compose.runtime.saveable.Saver(
        save = { it?.let { v -> saverJson.encodeToString(kotlinx.serialization.serializer<T>(), v) } },
        restore = { runCatching { saverJson.decodeFromString(kotlinx.serialization.serializer<T>(), it) }.getOrNull() },
    )

@PublishedApi internal val saverJson = kotlinx.serialization.json.Json { ignoreUnknownKeys = true }
