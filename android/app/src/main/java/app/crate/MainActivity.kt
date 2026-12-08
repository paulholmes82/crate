package app.crate

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.LibraryMusic
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.navigation.NavHostController
import androidx.navigation.NavType
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import androidx.navigation.navArgument
import app.crate.data.Api
import app.crate.data.Prefs
import app.crate.ui.CrateTheme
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
}

fun parse(intent: Intent?): Incoming? {
    intent ?: return null
    if (intent.action == Intent.ACTION_SEND) {
        val text = intent.getStringExtra(Intent.EXTRA_TEXT)?.trim().orEmpty()
        // Shared links usually carry the album in the text before the URL.
        val clean = text.replace(Regex("https?://\\S+"), "").replace(Regex("\\s+"), " ").trim()
        return if (clean.isNotEmpty()) Incoming.Search(clean.take(120)) else null
    }
    val uri: Uri = intent.data ?: return null
    if (uri.scheme != "crate") return null
    return when (uri.host) {
        "request" -> uri.pathSegments.firstOrNull()?.toIntOrNull()?.let { Incoming.Open(it) }
        "get" -> Incoming.Get(uri.getQueryParameter("mbid"), uri.getQueryParameter("artist").orEmpty(),
            uri.getQueryParameter("album").orEmpty())
        "search" -> uri.getQueryParameter("q")?.let { Incoming.Search(it) }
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
        setContent { CrateTheme { App(prefs, api, incoming) { incoming = null } } }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        incoming = parse(intent)
    }
}

private object Routes {
    const val REQUESTS = "requests"
    const val SEARCH = "search?q={q}"
    const val DETAIL = "request/{id}"
    const val SETTINGS = "settings"
    fun search(q: String? = null) = if (q == null) "search" else "search?q=${Uri.encode(q)}"
    fun detail(id: Int) = "request/$id"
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

    LaunchedEffect(incoming, navReady) {
        if (!navReady) return@LaunchedEffect
        when (val i = incoming) {
            is Incoming.Open -> nav.navigate(Routes.detail(i.id))
            is Incoming.Search -> nav.navigate(Routes.search(i.text)) { launchSingleTop = true }
            is Incoming.Get -> try {
                val job = if (i.mbid != null) api.createByMbid(i.mbid)
                else api.create(app.crate.data.Album(id = "", title = i.album, artist = i.artist))
                say("Getting ${job.album}")
                nav.navigate(Routes.detail(job.id))
            } catch (e: Exception) {
                say(e.message ?: "Couldn't request it")
            }
            null -> Unit
        }
        if (incoming != null) consumed()
    }
    LaunchedEffect(navReady) { if (navReady && !prefs.configured) nav.navigate(Routes.SETTINGS) }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(when (route) {
                    Routes.SEARCH -> "Find music"
                    Routes.DETAIL -> "Request"
                    Routes.SETTINGS -> "Settings"
                    else -> "Crate"
                }) },
                navigationIcon = {
                    if (route == Routes.DETAIL) IconButton(onClick = { nav.popBackStack() }) {
                        Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back")
                    }
                },
            )
        },
        bottomBar = { BottomBar(nav, route) },
        snackbarHost = { SnackbarHost(snackbar) },
    ) { pad ->
        NavHost(nav, startDestination = Routes.REQUESTS, modifier = Modifier.padding(pad)) {
            composable(Routes.REQUESTS) {
                RequestsScreen(api, onOpen = { nav.navigate(Routes.detail(it)) }, onSettings = { nav.navigate(Routes.SETTINGS) })
            }
            composable(Routes.SEARCH, arguments = listOf(navArgument("q") { type = NavType.StringType; nullable = true })) {
                SearchScreen(api, it.arguments?.getString("q"), onRequested = { id -> nav.navigate(Routes.detail(id)) }, onMessage = say)
            }
            composable(Routes.DETAIL, arguments = listOf(navArgument("id") { type = NavType.IntType })) {
                DetailScreen(api, it.arguments!!.getInt("id"), onMessage = say)
            }
            composable(Routes.SETTINGS) {
                SettingsScreen(prefs, api, onSaved = { say("Connected to Crate") })
            }
        }
    }
}

@Composable
private fun BottomBar(nav: NavHostController, route: String?) {
    NavigationBar {
        listOf(
            Triple(Routes.REQUESTS, "Requests", Icons.Filled.LibraryMusic),
            Triple(Routes.SEARCH, "Find", Icons.Filled.Search),
            Triple(Routes.SETTINGS, "Settings", Icons.Filled.Settings),
        ).forEach { (r, label, icon) ->
            NavigationBarItem(
                selected = route == r,
                onClick = {
                    // Requests is the home tab: go back to it. The other tabs sit directly on top of it.
                    // (No saveState/restoreState: restoring the home tab's saved state brought back
                    // whatever tab had been on top of it, e.g. Settings after first launch.)
                    if (r == Routes.REQUESTS) {
                        if (!nav.popBackStack(Routes.REQUESTS, inclusive = false)) nav.navigate(Routes.REQUESTS)
                    } else if (route != r) {
                        nav.navigate(if (r == Routes.SEARCH) Routes.search() else r) {
                            popUpTo(Routes.REQUESTS)
                            launchSingleTop = true
                        }
                    }
                },
                icon = { Icon(icon, null) },
                label = { Text(label) },
            )
        }
    }
}
