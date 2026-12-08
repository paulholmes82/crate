package app.crate.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

private val Amber = Color(0xFFE8A54B)

private val Scheme = darkColorScheme(
    primary = Amber,
    onPrimary = Color(0xFF2A1800),
    primaryContainer = Color(0xFF4A3214),
    onPrimaryContainer = Color(0xFFFFDDB3),
    secondary = Color(0xFFC9B8A6),
    background = Color(0xFF121212),
    surface = Color(0xFF121212),
    surfaceVariant = Color(0xFF2A2522),
    surfaceContainer = Color(0xFF1C1917),
    error = Color(0xFFFF8A80),
)

@Composable
fun CrateTheme(content: @Composable () -> Unit) = MaterialTheme(colorScheme = Scheme, content = content)

/** How each server status reads in the app, and the colour of its chip. */
data class StatusStyle(val label: String, val color: Color, val active: Boolean = false)

fun statusStyle(status: String): StatusStyle = when (status) {
    "queued" -> StatusStyle("Queued", Color(0xFF9E9E9E), active = true)
    "resolving" -> StatusStyle("Looking up", Color(0xFF64B5F6), active = true)
    "searching" -> StatusStyle("Searching Soulseek", Color(0xFF64B5F6), active = true)
    "downloading" -> StatusStyle("Downloading", Amber, active = true)
    "waiting_retry" -> StatusStyle("Will retry", Color(0xFFB39DDB))
    "needs_attention" -> StatusStyle("Needs you", Color(0xFFFF8A65))
    "imported" -> StatusStyle("In library", Color(0xFF81C784))
    "failed" -> StatusStyle("Not found", Color(0xFFE57373))
    "cancelled" -> StatusStyle("Cancelled", Color(0xFF757575))
    "not_released" -> StatusStyle("Not out yet", Color(0xFF4DD0E1))
    else -> StatusStyle(status, Color(0xFF9E9E9E))
}
