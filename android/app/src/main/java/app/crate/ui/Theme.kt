package app.crate.ui

import android.os.Build
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext

// Fallback for Android 11 and older: an amber Material 3 scheme (seed #E8A54B).
private val LightScheme = lightColorScheme(
    primary = Color(0xFF825500), onPrimary = Color.White,
    primaryContainer = Color(0xFFFFDDB3), onPrimaryContainer = Color(0xFF291800),
    secondary = Color(0xFF6F5B40), onSecondary = Color.White,
    secondaryContainer = Color(0xFFFBDEBC), onSecondaryContainer = Color(0xFF271904),
    tertiary = Color(0xFF51643F), onTertiary = Color.White,
    tertiaryContainer = Color(0xFFD4EABB), onTertiaryContainer = Color(0xFF102004),
    background = Color(0xFFFFF8F4), onBackground = Color(0xFF1F1B16),
    surface = Color(0xFFFFF8F4), onSurface = Color(0xFF1F1B16),
    surfaceVariant = Color(0xFFF0E0CF), onSurfaceVariant = Color(0xFF4F4539),
    surfaceContainerLowest = Color.White, surfaceContainerLow = Color(0xFFFCF2EA),
    surfaceContainer = Color(0xFFF6ECE4), surfaceContainerHigh = Color(0xFFF0E7DE),
    surfaceContainerHighest = Color(0xFFEAE1D9),
    outline = Color(0xFF817567), outlineVariant = Color(0xFFD3C4B4),
)

private val DarkScheme = darkColorScheme(
    primary = Color(0xFFFFB951), onPrimary = Color(0xFF452B00),
    primaryContainer = Color(0xFF633F00), onPrimaryContainer = Color(0xFFFFDDB3),
    secondary = Color(0xFFDDC2A1), onSecondary = Color(0xFF3E2D16),
    secondaryContainer = Color(0xFF56442A), onSecondaryContainer = Color(0xFFFBDEBC),
    tertiary = Color(0xFFB8CEA1), onTertiary = Color(0xFF243515),
    tertiaryContainer = Color(0xFF3A4C2A), onTertiaryContainer = Color(0xFFD4EABB),
    background = Color(0xFF19120C), onBackground = Color(0xFFEAE1D9),
    surface = Color(0xFF19120C), onSurface = Color(0xFFEAE1D9),
    surfaceVariant = Color(0xFF4F4539), onSurfaceVariant = Color(0xFFD3C4B4),
    surfaceContainerLowest = Color(0xFF130D07), surfaceContainerLow = Color(0xFF211A13),
    surfaceContainer = Color(0xFF261E17), surfaceContainerHigh = Color(0xFF302921),
    surfaceContainerHighest = Color(0xFF3B332B),
    outline = Color(0xFF9C8F80), outlineVariant = Color(0xFF4F4539),
)

/** Material You: colours from the wallpaper on Android 12+, light or dark with the system. */
@Composable
fun CrateTheme(content: @Composable () -> Unit) {
    val dark = isSystemInDarkTheme()
    val context = LocalContext.current
    val scheme = when {
        Build.VERSION.SDK_INT >= Build.VERSION_CODES.S ->
            if (dark) dynamicDarkColorScheme(context) else dynamicLightColorScheme(context)
        dark -> DarkScheme
        else -> LightScheme
    }
    MaterialTheme(colorScheme = scheme, content = content)
}

/** Groups of statuses, each drawn with one of the theme's container colours. */
enum class Tone { Active, Attention, Waiting, Done, Ended }

data class StatusStyle(val label: String, val tone: Tone) {
    val active get() = tone == Tone.Active
}

fun statusStyle(status: String): StatusStyle = when (status) {
    "queued" -> StatusStyle("Queued", Tone.Active)
    "resolving" -> StatusStyle("Looking up", Tone.Active)
    "searching" -> StatusStyle("Searching Soulseek", Tone.Active)
    "downloading" -> StatusStyle("Downloading", Tone.Active)
    "waiting_retry" -> StatusStyle("Will retry", Tone.Waiting)
    "not_released" -> StatusStyle("Not out yet", Tone.Waiting)
    "needs_attention" -> StatusStyle("Needs you", Tone.Attention)
    "imported" -> StatusStyle("In library", Tone.Done)
    "failed" -> StatusStyle("Not found", Tone.Ended)
    "cancelled" -> StatusStyle("Cancelled", Tone.Ended)
    else -> StatusStyle(status, Tone.Ended)
}

/** (container, content) colours for a tone. */
fun ColorScheme.tone(t: Tone): Pair<Color, Color> = when (t) {
    Tone.Active -> primaryContainer to onPrimaryContainer
    Tone.Attention -> errorContainer to onErrorContainer
    Tone.Waiting -> secondaryContainer to onSecondaryContainer
    Tone.Done -> tertiaryContainer to onTertiaryContainer
    Tone.Ended -> surfaceContainerHighest to onSurfaceVariant
}
