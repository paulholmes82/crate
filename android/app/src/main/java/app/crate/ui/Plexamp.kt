package app.crate.ui

import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.widget.Toast
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import androidx.compose.foundation.layout.padding
import app.crate.data.Api
import app.crate.data.attempt

/** "Play in Plexamp" for an album in the library. Shows nothing unless Crate's server has Plex set up and Plex
 *  has the album (a just-filed album appears once Plex's scan finishes, usually within seconds). */
@Composable
fun PlayInPlexamp(api: Api, artist: String, album: String, modifier: Modifier = Modifier) {
    val context = LocalContext.current
    var url by remember(artist, album) { mutableStateOf<String?>(null) }
    LaunchedEffect(artist, album) {
        url = attempt { api.plexLink(artist, album) }.getOrNull()
    }
    val link = url ?: return
    FilledTonalButton(modifier = modifier.testTag("play-in-plexamp"), onClick = {
        try {
            context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(link)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        } catch (e: ActivityNotFoundException) {
            Toast.makeText(context, "Nothing on this phone can open Plex links", Toast.LENGTH_SHORT).show()
        }
    }) {
        Icon(Icons.Filled.PlayArrow, null, Modifier.padding(end = 8.dp))
        Text("Play in Plexamp")
    }
}
