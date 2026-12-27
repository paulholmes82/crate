package app.crate.ui

import android.content.Intent
import android.net.Uri
import app.crate.push.Push
import app.crate.push.Delivery
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.Lifecycle
import android.provider.Settings
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Visibility
import androidx.compose.material.icons.filled.VisibilityOff
import androidx.compose.material3.Button
import androidx.compose.material3.ElevatedCard
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import app.crate.BuildConfig
import app.crate.data.Api
import app.crate.data.AutoArtist
import app.crate.data.LibraryStatus
import app.crate.data.PlexWebhook
import app.crate.data.WatchStatus
import app.crate.data.Prefs
import app.crate.data.Route
import app.crate.data.attempt
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

@Composable
fun SettingsScreen(prefs: Prefs, api: Api, onSaved: () -> Unit, modifier: Modifier = Modifier,
                   onUpgrades: () -> Unit = {}) {
    var url by remember { mutableStateOf(prefs.serverUrl.ifBlank { "http://" }) }
    var token by remember { mutableStateOf(prefs.token) }
    var showToken by remember { mutableStateOf(false) }
    var remote by remember { mutableStateOf(prefs.remoteUrl) }
    var accessId by remember { mutableStateOf(prefs.accessId) }
    var accessSecret by remember { mutableStateOf(prefs.accessSecret) }
    var showSecret by remember { mutableStateOf(false) }
    var testing by remember { mutableStateOf(false) }
    var homeResult by remember { mutableStateOf<String?>(null) }
    var remoteResult by remember { mutableStateOf<String?>(null) }
    var update by remember { mutableStateOf<String?>(null) }
    var apkUrl by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    val context = LocalContext.current

    Column(modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp)) {
        if (prefs.serverUrl.isNotBlank()) StatusCard(api)
        SettingsCard("At home", "Where Crate runs on your Mac, for example http://192.168.1.10:8689, and the token from its .env file.") {
            OutlinedTextField(url, { url = it }, label = { Text("Server address") }, singleLine = true,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri), modifier = Modifier.fillMaxWidth())
            OutlinedTextField(token, { token = it }, label = { Text("Token") }, singleLine = true,
                visualTransformation = if (showToken) VisualTransformation.None else PasswordVisualTransformation(),
                trailingIcon = {
                    IconButton(onClick = { showToken = !showToken }) {
                        Icon(if (showToken) Icons.Filled.VisibilityOff else Icons.Filled.Visibility,
                            if (showToken) "Hide token" else "Show token")
                    }
                },
                modifier = Modifier.fillMaxWidth())
        }

        SettingsCard("Away from home",
            "Crate through Cloudflare, used when your home address can't be reached. The Client ID and Secret " +
                "are the Cloudflare Access service token for Crate.") {
            OutlinedTextField(remote, { remote = it }, label = { Text("Address") }, singleLine = true,
                placeholder = { Text("https://crate.paulholmes.xyz") },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri), modifier = Modifier.fillMaxWidth())
            OutlinedTextField(accessId, { accessId = it }, label = { Text("Client ID") }, singleLine = true,
                modifier = Modifier.fillMaxWidth())
            OutlinedTextField(accessSecret, { accessSecret = it }, label = { Text("Client Secret") }, singleLine = true,
                visualTransformation = if (showSecret) VisualTransformation.None else PasswordVisualTransformation(),
                trailingIcon = {
                    IconButton(onClick = { showSecret = !showSecret }) {
                        Icon(if (showSecret) Icons.Filled.VisibilityOff else Icons.Filled.Visibility,
                            if (showSecret) "Hide secret" else "Show secret")
                    }
                },
                modifier = Modifier.fillMaxWidth())
        }

        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(enabled = !testing, onClick = {
                prefs.serverUrl = if (url.trim() == "http://") "" else url
                prefs.token = token
                prefs.remoteUrl = remote; prefs.accessId = accessId; prefs.accessSecret = accessSecret
                accessId = prefs.accessId; accessSecret = prefs.accessSecret // shows any "CF-Access-…:" taken off
                testing = true; homeResult = null; remoteResult = null
                scope.launch {
                    homeResult = if (prefs.serverUrl.isBlank()) null else api.test(Route.Home) ?: "Connected"
                    remoteResult = if (prefs.remoteUrl.isBlank()) null else api.test(Route.Remote) ?: "Connected"
                    testing = false
                    if (homeResult == "Connected" || remoteResult == "Connected") onSaved()
                }
            }, modifier = Modifier.fillMaxWidth()) { Text(if (testing) "Testing…" else "Save and test") }
            homeResult?.let { Result("At home", it) }
            remoteResult?.let { Result("Away from home", it) }
            api.route?.let {
                Text("Now using ${it.label}", style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }

        NotificationsCard(api)

        LibraryCard(api, onUpgrades)
        PlexCard(api)

        NewReleasesCard(api)

        SettingsCard("App", "Crate ${BuildConfig.VERSION_NAME} (build ${BuildConfig.VERSION_CODE})") {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = {
                    update = "Checking…"
                    scope.launch {
                        update = try {
                            val r = api.latestRelease(BuildConfig.RELEASES_REPO)
                            apkUrl = r.apkUrl?.takeIf { r.build > BuildConfig.VERSION_CODE }
                            if (apkUrl != null) "Version ${r.versionName} (build ${r.build}) is available"
                            else "You have the latest version"
                        } catch (e: Exception) { e.message }
                    }
                }) { Text("Check for update") }
                apkUrl?.let { link ->
                    Button(onClick = { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(link))) }) { Text("Download") }
                }
            }
            update?.let { Text(it, style = MaterialTheme.typography.bodyMedium) }
        }
    }
}

/** How notifications reach this phone, with a test and a way into Android's per-channel settings. */
@Composable
private fun NotificationsCard(api: Api) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var result by remember { mutableStateOf<String?>(null) }
    var testing by remember { mutableStateOf(false) }
    // Re-read when the screen comes back (say, after changing Android's notification settings).
    var refresh by remember { mutableStateOf(0) }
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    LaunchedEffect(lifecycle) { lifecycle.repeatOnLifecycle(Lifecycle.State.RESUMED) { refresh++ } }
    val (delivery, problem) = remember(refresh, result) { Push.delivery(context) to Prefs(context).pushProblem }
    val body = when (delivery) {
        Delivery.Instant -> "Instant, through the ntfy app."
        Delivery.Checking -> "Checking for news every 15 minutes."
        Delivery.Off -> "Off. Allow Crate's notifications in Android's settings."
    }
    SettingsCard("Notifications", body) {
        if (delivery != Delivery.Instant && problem.isNotBlank()) {
            Text(problem, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Text("Each kind (In library, Needs you, Waiting, Gave up, Started downloading, New picks, Your week) can be turned on or off " +
            "on its own in Android's settings.",
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(enabled = !testing, onClick = {
                testing = true; result = null
                scope.launch {
                    result = try {
                        val r = api.testNotification()
                        when {
                            r.devices == 0 -> "Crate has no phone to push to yet. " +
                                if (delivery == Delivery.Checking) "Updates arrive within 15 minutes instead." else ""
                            r.delivered == 0 -> "Crate couldn't reach the ntfy server for this phone."
                            else -> "Sent. It should arrive in a few seconds."
                        }
                    } catch (e: Exception) { e.message }
                    testing = false
                }
            }) { Text(if (testing) "Sending…" else "Send a test") }
            OutlinedButton(onClick = {
                context.startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                    .putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName))
            }) { Text("Settings") }
        }
        result?.let { Text(it, style = MaterialTheme.typography.bodyMedium) }
    }
}

/** "1,540 albums, scanned 2 h ago", with Rescan. Polls while a scan runs. */
@Composable
private fun LibraryCard(api: Api, onUpgrades: () -> Unit) {
    var st by remember { mutableStateOf<LibraryStatus?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var tick by remember { mutableStateOf(0) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(tick) {
        while (true) {
            attempt { st = api.libraryStatus(); error = null }.onFailure { error = it.message }
            if (st?.scanning != true) break
            delay(2000)
        }
    }
    val s = st
    val body = when {
        s == null -> error ?: "Checking…"
        s.scanning && s.toScan > 0 -> "Scanning: ${s.scanned} of ${s.toScan} folders read"
        s.scanning -> "Scanning…"
        s.lastScanAt == null -> "Not scanned yet"
        else -> "%,d albums, scanned %s".format(s.albums, ago(s.lastScanAt))
    }
    SettingsCard("Library", body) {
        Text("Search marks albums you already have. Albums Crate files are added straight away; " +
            "the rest of the library is rescanned every night.",
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        s?.error?.let { Text(it, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.error) }
        OutlinedButton(enabled = s != null && !s.scanning, onClick = {
            scope.launch {
                attempt { st = api.rescanLibrary(); tick++ }.onFailure { error = it.message }
            }
        }) { Text("Rescan now") }
        OutlinedButton(onClick = onUpgrades) { Text("MP3s, gaps, duplicates, never played") }
    }
}

/** Instant widget updates: whether Plex calls Crate on playback, with a button to set it up. */
@Composable
private fun PlexCard(api: Api) {
    var st by remember { mutableStateOf<PlexWebhook?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var tick by remember { mutableStateOf(0) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(tick) {
        attempt { st = api.plexWebhook(); error = null }.onFailure { error = it.message }
    }
    val s = st
    if (s != null && !s.enabled) return  // Plex isn't set up: nothing to show
    SettingsCard("Plex", plexWebhookLine(s, error)) {
        Text("With Plex Pass, Plex tells Crate the moment a track changes, so the Now playing widget updates " +
            "straight away instead of checking every 30 seconds, and imports are checked as soon as Plex adds them.",
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        if (s?.registered == false) {
            OutlinedButton(enabled = !busy, onClick = {
                busy = true
                scope.launch {
                    attempt { api.setUpPlexWebhook(); tick++ }.onFailure { error = it.message }
                    busy = false
                }
            }) { Text(if (busy) "Setting up…" else "Turn on instant updates") }
        }
    }
}

internal fun plexWebhookLine(s: PlexWebhook?, error: String? = null): String = when {
    s == null || error != null -> error ?: "Checking…"
    s.registered == null -> "Can't reach plex.tv to check instant updates"
    s.registered != true -> "Instant updates are off: the widget checks every 30 seconds while music plays"
    s.lastEventAt != null -> "Instant updates are on: Plex last called ${ago(s.lastEventAt)}"
    else -> "Instant updates are on (waiting for Plex: play something)"
}

/** "Checked 2 days ago: 3 new", with Check now. Polls while a check runs. */
@Composable
private fun NewReleasesCard(api: Api) {
    var st by remember { mutableStateOf<WatchStatus?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var tick by remember { mutableStateOf(0) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(tick) {
        while (true) {
            attempt { st = api.watchStatus(); error = null }.onFailure { error = it.message }
            if (st?.running != true) break
            delay(3000)
        }
    }
    val s = st
    SettingsCard("New releases", newReleasesLine(s, error)) {
        Text("Once a week Crate looks up every artist in your library on MusicBrainz. Albums and EPs out in the " +
            "last six weeks or due in the next six months go into Picks as From your artists.",
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        if (s?.enabled == true) Text(autoGetLine(s.autoArtists), style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
        s?.error?.let { Text(it, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.error) }
        OutlinedButton(enabled = s != null && s.enabled && !s.running, onClick = {
            scope.launch {
                attempt { st = api.checkNewReleases(); tick++ }.onFailure { error = it.message }
            }
        }) { Text("Check now") }
    }
}

/** Whose new releases are requested without asking, or how to choose some. */
internal fun autoGetLine(artists: List<AutoArtist>): String =
    if (artists.isEmpty()) "To have an artist's new releases requested for you, open their page and turn on Get new releases."
    else "Requested without asking: " + artists.joinToString(", ") { it.name } + "."

internal fun newReleasesLine(s: WatchStatus?, error: String? = null): String = when {
    s == null -> error ?: "Checking…"
    !s.enabled -> "Off on the server (CRATE_WATCH_ENABLED)"
    s.running && s.artists > 0 -> "Checking: ${s.checked} of ${s.artists} artists, ${s.found} new so far"
    s.running -> "Checking…"
    s.lastRunAt == null -> "Not checked yet"
    else -> "Checked ${ago(s.lastRunAt)}: " + if (s.lastFound == 0) "nothing new" else "${s.lastFound} new"
}

@Composable
private fun Result(where: String, message: String) {
    val ok = message == "Connected"
    Text("$where: $message", style = MaterialTheme.typography.bodyMedium,
        color = if (ok) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error)
}

@Composable
private fun SettingsCard(title: String, body: String, content: @Composable () -> Unit) {
    ElevatedCard(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(title, style = MaterialTheme.typography.titleMedium)
            Text(body, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            content()
        }
    }
}
