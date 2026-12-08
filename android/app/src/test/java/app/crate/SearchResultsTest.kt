package app.crate

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performClick
import androidx.test.core.app.ApplicationProvider
import app.crate.data.Album
import app.crate.data.Api
import app.crate.data.Prefs
import app.crate.ui.CrateTheme
import app.crate.ui.SearchScreen
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** Search results say what's already in the library and what's already been requested. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], qualifiers = "w411dp-h1600dp")
class SearchResultsTest {
    @get:Rule
    val rule = createComposeRule()
    private val server = MockWebServer()

    @After
    fun stop() = server.shutdown()

    @Test
    fun marksLibraryAlbumsAndRequests() {
        server.enqueue(MockResponse().setHeader("Content-Type", "application/json").setBody("""[
          {"id":"rg-have","title":"Have It","artist":"Hammock","year":"2026","in_library":"mbid"},
          {"id":"rg-name","title":"Have It Too","artist":"Hammock","in_library":"name"},
          {"id":"rg-asked","title":"Asked For","artist":"Hammock","request_id":7,"request_status":"downloading"},
          {"id":"rg-new","title":"Brand New","artist":"Hammock"}
        ]"""))
        val prefs = Prefs(ApplicationProvider.getApplicationContext()).apply {
            serverUrl = server.url("/").toString(); token = "t"
        }
        var opened: Album? = null
        rule.setContent {
            CrateTheme { SearchScreen(Api(prefs), "hammock", onAlbum = { opened = it }, onMessage = {}) }
        }
        rule.waitUntil(5000) { rule.onAllNodes(hasTestTag("result-rg-new")).fetchSemanticsNodes().isNotEmpty() }

        fun row(id: String, vararg inside: androidx.compose.ui.test.SemanticsMatcher) = inside.forEach {
            rule.onNode(it and androidx.compose.ui.test.hasAnyAncestor(hasTestTag("result-$id")), useUnmergedTree = true)
                .assertIsDisplayed()
        }
        row("rg-have", hasContentDescription("In library"))
        row("rg-name", hasContentDescription("In library (matched by name)"))
        row("rg-asked", hasText("Downloading"), hasContentDescription("Requested"))
        row("rg-new", hasText("Get"))
        rule.onAllNodes(hasText("Get")).fetchSemanticsNodes().let { assertEquals(1, it.size) }

        rule.onNodeWithTag("result-rg-asked").performClick() // any result opens its album page
        assertEquals("rg-asked", opened?.id)
        assertEquals("/search", server.takeRequest().requestUrl!!.encodedPath)
        assertEquals(1, server.requestCount) // opening with a query searches once, not twice
    }
}
