package app.crate

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import androidx.activity.ComponentActivity
import app.crate.ui.PicksScreen
import androidx.compose.material.icons.outlined.AutoAwesome
import androidx.compose.material.icons.filled.AutoAwesome
import androidx.activity.compose.setContent
import app.crate.push.Push
import androidx.core.content.ContextCompat
import androidx.compose.ui.platform.LocalContext
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.compose.rememberLauncherForActivityResult
import android.os.Build
import android.content.pm.PackageManager
import android.Manifest
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Box
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.LibraryMusic
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.outlined.LibraryMusic
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LargeTopAppBar
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.platform.testTag
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.compose.foundation.layout.padding
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.repeatOnLifecycle
import androidx.navigation.NavHostController
import androidx.navigation.NavType
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import androidx.navigation.navArgument
import app.crate.data.Album
import app.crate.data.Api
import app.crate.data.Jobs
import app.crate.data.PicksBadge
import app.crate.data.Prefs
import app.crate.data.attempt
import app.crate.ui.CrateTheme
import app.crate.ui.AlbumScreen
import app.crate.ui.ArtistScreen
import app.crate.ui.UpgradesScreen
import app.crate.ui.DetailScreen
import app.crate.ui.RequestsScreen
import app.crate.ui.SearchScreen
import app.crate.ui.SettingsScreen
import kotlinx.coroutines.launch

/** Something an intent asked for: open a request, request an album, or search for shared text. */
sealed interface Incoming {
    data class Open(val id: Int) : Incoming
    data class Get(val mbid: String?, val artist: String, val album: String) : Incoming
    data class Search(val text: String) : Incoming
    data class Picks(val week: String?, val title: String? = null) : Incoming
    data class Artist(val name: String) : Incoming
    /** Settings → Library's lists: show is mp3, gaps or unplayed (the monthly never-played notification). */
    data class Library(val show: String?) : Incoming
    /** Shared from another app: the server reads the link; [fallback] is the text to search for if it can't. */
    data class Share(val text: String, val fallback: String) : Incoming
}

fun parse(intent: Intent?): Incoming? {
    intent ?: return null
    if (intent.action == Intent.ACTION_SEND) {
        val text = intent.getStringExtra(Intent.EXTRA_TEXT)?.trim().orEmpty()
        // Shared links usually carry the album in the text before the URL.
        val clean = text.replace(Regex("https?://\\S+"), "").replace(Regex("\\s+"), " ").trim()
        return when {
            Regex("https?://").containsMatchIn(text) -> Incoming.Share(text.take(2000), clean.take(120))
            clean.isNotEmpty() -> Incoming.Search(clean.take(120))
            else -> null
        }
    }
    val uri: Uri = intent.data ?: return null
    if (uri.scheme != "crate") return null
    return when (uri.host) {
        "request" -> uri.pathSegments.firstOrNull()?.toIntOrNull()?.let { Incoming.Open(it) }
        "get" -> Incoming.Get(uri.getQueryParameter("mbid"), uri.getQueryParameter("artist").orEmpty(),
            uri.getQueryParameter("album").orEmpty())
        "search" -> uri.getQueryParameter("q")?.let { Incoming.Search(it) }
        "picks" -> Incoming.Picks(uri.getQueryParameter("week"), uri.getQueryParameter("title"))
        "artist" -> uri.getQueryParameter("name")?.takeIf { it.isNotBlank() }?.let { Incoming.Artist(it) }
        "upgrades" -> Incoming.Library(uri.getQueryParameter("show"))
        else -> null
    }
}

class MainActivity : ComponentActivity() {
    private var incoming by mutableStateOf<Incoming?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (savedInstanceState == null) incoming = parse(intent)
        val prefs = Prefs(this)
        val api = Api(prefs)
        app.crate.widget.WidgetRefresh.now(this)  // opening the app also brings the widget up to date
        setContent { CrateTheme { App(prefs, api, incoming) { incoming = null } } }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        incoming = parse(intent)
    }
}

/** Where a shared link goes: the album's page, a search for the track, or a search for the shared words. */
internal fun shareDestination(r: app.crate.data.ShareResult?, fallback: String): String? = when {
    r != null && r.found && !r.album.isNullOrBlank() -> Routes.album(r.id, r.artist, r.album)
    r != null && r.found && !r.track.isNullOrBlank() -> Routes.search("${r.artist} ${r.track}")
    fallback.isNotBlank() -> Routes.search(fallback)
    else -> null
}

internal object Routes {
    const val REQUESTS = "requests"
    const val SEARCH = "search?q={q}"
    const val DETAIL = "request/{id}"
    const val SETTINGS = "settings"
    const val PICKS = "picks?week={week}&title={title}"
    const val ALBUM = "album?id={id}&artist={artist}&title={title}"
    const val ARTIST = "artist?name={name}&id={id}"
    const val UPGRADES = "upgrades?show={show}"
    fun upgrades(show: String? = null) = if (show.isNullOrBlank()) "upgrades" else "upgrades?show=${Uri.encode(show)}"
    fun artist(name: String, id: String? = null) =
        "artist?name=${Uri.encode(name)}" + (if (id != null) "&id=${Uri.encode(id)}" else "")
    fun album(id: String?, artist: String, title: String) =
        "album?id=${Uri.encode(id.orEmpty())}&artist=${Uri.encode(artist)}&title=${Uri.encode(title)}"
    fun picks(week: String? = null, title: String? = null) = when {
        week == null -> "picks"
        title == null -> "picks?week=${Uri.encode(week)}"
        else -> "picks?week=${Uri.encode(week)}&title=${Uri.encode(title)}"
    }
    fun search(q: String? = null) = if (q == null) "search" else "search?q=${Uri.encode(q)}"
    fun detail(id: Int) = "request/$id"
    val TABS = setOf(REQUESTS, PICKS, SEARCH)
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun App(prefs: Prefs, api: Api, incoming: Incoming?, consumed: () -> Unit) {
    val nav = rememberNavController()
    val snackbar = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    val say: (String) -> Unit = { msg -> scope.launch { snackbar.showSnackbar(msg) } }
    val entry by nav.currentBackStackEntryAsState()
    val route = entry?.destination?.route
    // NavHost sets up its graph during the first composition; navigating before that throws.
    val navReady = entry != null
    val jobs = remember { Jobs(api) }
    val picksBadge = remember { PicksBadge(api, prefs) }
    val lifecycle = LocalLifecycleOwner.current.lifecycle

    // Notifications: once the server is set up, ask to post them (Android 13+), then register with the ntfy app.
    val activity = LocalContext.current as ComponentActivity
    var serverSet by remember { mutableStateOf(prefs.configured) }
    val askToNotify = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) {
        Push.start(activity)
    }
    LaunchedEffect(serverSet) {
        if (!serverSet) return@LaunchedEffect
        if (Build.VERSION.SDK_INT >= 33 && ContextCompat.checkSelfPermission(activity,
                Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            askToNotify.launch(Manifest.permission.POST_NOTIFICATIONS)
        } else Push.start(activity)
    }

    // Keep the request list (and the tab badge) fresh while the app is on screen.
    LaunchedEffect(lifecycle) { lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) { jobs.poll() } }
    LaunchedEffect(lifecycle) { lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) { picksBadge.poll() } }

    LaunchedEffect(incoming, navReady) {
        if (!navReady) return@LaunchedEffect
        when (val i = incoming) {
            is Incoming.Open -> nav.navigate(Routes.detail(i.id))
            is Incoming.Search -> nav.navigate(Routes.search(i.text)) { launchSingleTop = true }
            is Incoming.Picks -> nav.navigate(Routes.picks(i.week, i.title)) { popUpTo(Routes.REQUESTS) }
            is Incoming.Artist -> nav.navigate(Routes.artist(i.name)) { launchSingleTop = true }
            is Incoming.Library -> nav.navigate(Routes.upgrades(i.show)) { launchSingleTop = true }
            is Incoming.Get -> attempt {
                if (i.mbid != null) api.createByMbid(i.mbid)
                else api.create(Album(id = "", title = i.album, artist = i.artist))
            }.onSuccess { job ->
                say("Getting ${job.album}")
                nav.navigate(Routes.detail(job.id))
            }.onFailure { say(it.message ?: "Couldn't request it") }
            is Incoming.Share -> {
                say("Looking up the link…")
                val r = attempt { api.share(i.text) }.getOrNull()
                when (val to = shareDestination(r, i.fallback)) {
                    null -> say("Couldn't tell what that link is")
                    else -> nav.navigate(to) { launchSingleTop = true }
                }
            }
            null -> Unit
        }
        if (incoming != null) consumed()
    }
    LaunchedEffect(navReady) { if (navReady && !prefs.configured) nav.navigate(Routes.SETTINGS) }

    val collapsing = TopAppBarDefaults.exitUntilCollapsedScrollBehavior()
    var menu by remember { mutableStateOf(false) }
    val overflow: @Composable () -> Unit = {
        Box {
            IconButton(onClick = { menu = true }) { Icon(Icons.Filled.MoreVert, "More options") }
            DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                DropdownMenuItem(text = { Text("Settings") }, leadingIcon = { Icon(Icons.Outlined.Settings, null) },
                    onClick = { menu = false; nav.navigate(Routes.SETTINGS) { launchSingleTop = true } })
            }
        }
    }
    val back: @Composable () -> Unit = {
        IconButton(onClick = { nav.popBackStack() }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") }
    }

    Scaffold(
        modifier = if (route == Routes.REQUESTS) Modifier.nestedScroll(collapsing.nestedScrollConnection) else Modifier,
        topBar = {
            when (route) {
                Routes.REQUESTS -> LargeTopAppBar(title = { Text("Requests") }, actions = { overflow() },
                    scrollBehavior = collapsing)
                Routes.SEARCH -> TopAppBar(title = { Text("Find music") }, actions = { overflow() })
                Routes.PICKS -> TopAppBar(title = { Text("Picks") }, actions = { overflow() })
                Routes.SETTINGS -> TopAppBar(title = { Text("Settings") }, navigationIcon = back)
                Routes.UPGRADES -> TopAppBar(title = { Text("Your library") }, navigationIcon = back)
                else -> {}
            }
        },
        bottomBar = { if (route == null || route in Routes.TABS) BottomBar(nav, route, jobs.needsYou, picksBadge.unseen) },
        snackbarHost = { SnackbarHost(snackbar) },
    ) { pad ->
        val content = if (route == Routes.DETAIL || route == Routes.ALBUM || route == Routes.ARTIST) Modifier.padding(bottom = pad.calculateBottomPadding()) else Modifier.padding(pad)
        NavHost(nav, startDestination = Routes.REQUESTS, modifier = content) {
            composable(Routes.REQUESTS) {
                RequestsScreen(jobs, onOpen = { nav.navigate(Routes.detail(it)) },
                    onFind = { nav.navigate(Routes.search()) { popUpTo(Routes.REQUESTS); launchSingleTop = true } },
                    onSettings = { nav.navigate(Routes.SETTINGS) }, modifier = Modifier.testTag("screen-requests"))
            }
            composable(Routes.SEARCH, arguments = listOf(navArgument("q") { type = NavType.StringType; nullable = true })) {
                SearchScreen(api, it.arguments?.getString("q"),
                    onAlbum = { a -> nav.navigate(Routes.album(a.id, a.artist, a.title)) },
                    onMessage = { msg -> say(msg); scope.launch { jobs.refresh() } },
                    modifier = Modifier.testTag("screen-find"))
            }
            composable(Routes.PICKS, arguments = listOf("week", "title").map { name ->
                navArgument(name) { type = NavType.StringType; nullable = true }
            }) {
                PicksScreen(api, it.arguments?.getString("week"), it.arguments?.getString("title"),
                    onAlbum = { p -> nav.navigate(Routes.album(p.albumId, p.artist, p.album)) },
                    onMessage = { msg -> say(msg); scope.launch { jobs.refresh() } },
                    onUndoable = { msg ->
                        snackbar.showSnackbar(msg, "Undo", duration = SnackbarDuration.Short) == SnackbarResult.ActionPerformed
                    },
                    onSeen = { issue -> picksBadge.seen(listOf(issue.key)) },
                    modifier = Modifier.testTag("screen-picks"))
            }
            composable(Routes.DETAIL, arguments = listOf(navArgument("id") { type = NavType.IntType })) {
                DetailScreen(api, it.arguments!!.getInt("id"), onMessage = { msg -> say(msg); scope.launch { jobs.refresh() } },
                    onBack = { nav.popBackStack() }, modifier = Modifier.testTag("screen-detail"))
            }
            composable(Routes.ALBUM, arguments = listOf("id", "artist", "title").map { name ->
                navArgument(name) { type = NavType.StringType; nullable = true }
            }) {
                val args = it.arguments
                AlbumScreen(api, args?.getString("id")?.ifBlank { null }, args?.getString("artist"),
                    args?.getString("title"), onOpenRequest = { id -> nav.navigate(Routes.detail(id)) },
                    onArtist = { name -> nav.navigate(Routes.artist(name)) },
                    onMessage = { msg -> say(msg); scope.launch { jobs.refresh() } },
                    onBack = { nav.popBackStack() }, modifier = Modifier.testTag("screen-album"))
            }
            composable(Routes.ARTIST, arguments = listOf("name", "id").map { name ->
                navArgument(name) { type = NavType.StringType; nullable = true }
            }) {
                val args = it.arguments
                ArtistScreen(api, args?.getString("name"), args?.getString("id")?.ifBlank { null },
                    onAlbum = { a -> nav.navigate(Routes.album(a.id, a.artist, a.title)) },
                    onMessage = { msg -> say(msg); scope.launch { jobs.refresh() } },
                    onBack = { nav.popBackStack() }, modifier = Modifier.testTag("screen-artist"))
            }
            composable(Routes.UPGRADES, arguments = listOf(navArgument("show") { type = NavType.StringType; nullable = true })) {
                UpgradesScreen(api, onOpenRequest = { id -> nav.navigate(Routes.detail(id)) },
                    onMessage = { msg -> say(msg); scope.launch { jobs.refresh() } }, modifier = Modifier.testTag("screen-upgrades"),
                    show = it.arguments?.getString("show"))
            }
            composable(Routes.SETTINGS) {
                SettingsScreen(prefs, api, onUpgrades = { nav.navigate(Routes.upgrades()) }, onSaved = {
                    say("Connected to Crate"); scope.launch { jobs.refresh() }
                    if (serverSet) Push.start(activity) else serverSet = true // tell the (new) server where to push
                },
                    modifier = Modifier.testTag("screen-settings"))
            }
        }
    }
}

@Composable
private fun BottomBar(nav: NavHostController, route: String?, needsYou: Int, newPicks: Int = 0) {
    NavigationBar {
        NavigationBarItem(
            selected = route == Routes.REQUESTS,
            onClick = { if (!nav.popBackStack(Routes.REQUESTS, inclusive = false)) nav.navigate(Routes.REQUESTS) },
            icon = {
                BadgedBox(badge = { if (needsYou > 0) Badge { Text("$needsYou") } }) {
                    Icon(if (route == Routes.REQUESTS) Icons.Filled.LibraryMusic else Icons.Outlined.LibraryMusic, null)
                }
            },
            label = { Text("Requests") },
        )
        NavigationBarItem(
            selected = route == Routes.PICKS,
            onClick = { if (route != Routes.PICKS) nav.navigate(Routes.picks()) { popUpTo(Routes.REQUESTS); launchSingleTop = true } },
            icon = {
                BadgedBox(badge = { if (newPicks > 0) Badge { Text("$newPicks") } }) {
                    Icon(if (route == Routes.PICKS) Icons.Filled.AutoAwesome else Icons.Outlined.AutoAwesome, null)
                }
            },
            label = { Text("Picks") },
        )
        NavigationBarItem(
            selected = route == Routes.SEARCH,
            onClick = {
                // The other tab sits directly on top of Requests. No saveState/restoreState: restoring
                // Requests' saved state used to bring back whatever had been on top of it (0.1.0 bug).
                if (route != Routes.SEARCH) nav.navigate(Routes.search()) { popUpTo(Routes.REQUESTS); launchSingleTop = true }
            },
            icon = { Icon(Icons.Filled.Search, null) },
            label = { Text("Find") },
        )
    }
}
