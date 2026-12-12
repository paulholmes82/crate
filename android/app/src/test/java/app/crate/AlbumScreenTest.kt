package app.crate

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.core.app.ApplicationProvider
import app.crate.data.Api
import app.crate.data.Prefs
import app.crate.ui.AlbumScreen
import app.crate.ui.CrateTheme
import app.crate.ui.duration
import app.crate.ui.longDate
import app.crate.ui.sourceNote
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.util.concurrent.TimeUnit

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], qualifiers = "w411dp-h2400dp")
class AlbumScreenTest {
    @get:Rule
    val rule = createComposeRule()
    private val server = MockWebServer()

    @After
    fun stop() = server.shutdown()

    private fun api() = Api(Prefs(ApplicationProvider.getApplicationContext()).apply {
        serverUrl = server.url("/").toString(); token = "t"
    })

    private fun waitFor(text: String) =
        rule.waitUntil(5000) { rule.onAllNodes(hasText(text)).fetchSemanticsNodes().isNotEmpty() }

    @Test
    fun showsTheTracklistAndEditions_andGetRequestsIt() {
        server.enqueue(MockResponse().setBody("""{"id":"rg-moon","source":"musicbrainz","title":"Mysterium",
            "artist":"Hammock","type":"Album","date":"2017-08-25","label":"Hammock Music","discs":2,"length_ms":1200000,
            "tracks":[{"disc":1,"number":1,"title":"Now and Forever","length_ms":252000},
                      {"disc":1,"number":2,"title":"Things of Beauty Burn","length_ms":300000},
                      {"disc":2,"number":1,"title":"Remnants","length_ms":648000}],
            "editions":[{"id":"r1","format":"2×CD","date":"2017-08-25","country":"XW","label":"Hammock Music","tracks":3},
                        {"id":"r2","format":"2×12\" Vinyl","date":"2017-09-01","country":"US","tracks":3}]}"""))
        server.enqueue(MockResponse().setBody("""{"id":12,"artist":"Hammock","album":"Mysterium","status":"queued"}"""))
        var opened: Int? = null
        rule.setContent { CrateTheme {
            AlbumScreen(api(), "rg-moon", null, null, onOpenRequest = { opened = it }, onMessage = {}, onBack = {})
        } }
        waitFor("Now and Forever")
        rule.onNodeWithText("Album · 25 Aug 2017 · Hammock Music").assertIsDisplayed()
        rule.onNodeWithText("3 tracks · 20 min").assertIsDisplayed()
        rule.onNodeWithText("Disc 2").assertIsDisplayed()
        rule.onNodeWithText("10:48").assertIsDisplayed()
        rule.onNodeWithText("2×12\" Vinyl · 2017 · US").assertIsDisplayed()
        assertEquals("/albums/rg-moon", server.takeRequest(1, TimeUnit.SECONDS)!!.requestUrl!!.encodedPath)

        rule.onNodeWithText("Get").performClick()
        waitFor("Open request")
        val req = server.takeRequest(1, TimeUnit.SECONDS)!!
        assertEquals("/requests", req.requestUrl!!.encodedPath)
        assertTrue("\"release_group_mbid\":\"rg-moon\"" in req.body.readUtf8())
        rule.onNodeWithText("Open request").performClick()
        assertEquals(12, opened)
    }

    @Test
    fun anAlbumInTheLibraryOffersPlexamp_onlyWhenPlexHasIt() {
        val album = """{"id":"rg-have","source":"musicbrainz","title":"Alliance","artist":"GLOK","in_library":"mbid",
            "tracks":[{"disc":1,"number":1,"title":"One"}]}"""
        server.dispatcher = object : okhttp3.mockwebserver.Dispatcher() {
            override fun dispatch(request: okhttp3.mockwebserver.RecordedRequest) = when (request.requestUrl!!.encodedPath) {
                "/albums/rg-have" -> MockResponse().setBody(album)
                "/plex" -> MockResponse().setBody("""{"enabled":true,"url":"https://plex.example/album/12"}""")
                else -> MockResponse().setResponseCode(404)
            }
        }
        rule.setContent { CrateTheme {
            AlbumScreen(api(), "rg-have", null, null, onOpenRequest = {}, onMessage = {}, onBack = {})
        } }
        waitFor("Play in Plexamp")
        val plex = generateSequence { server.takeRequest(1, TimeUnit.SECONDS) }
            .first { it.requestUrl!!.encodedPath == "/plex" }.requestUrl!!
        assertEquals("GLOK", plex.queryParameter("artist"))
        assertEquals("Alliance", plex.queryParameter("album"))
    }

    @Test
    fun noPlexampButtonWhenTheServerHasNoPlex() {
        server.dispatcher = object : okhttp3.mockwebserver.Dispatcher() {
            override fun dispatch(request: okhttp3.mockwebserver.RecordedRequest) = when (request.requestUrl!!.encodedPath) {
                "/albums/rg-have" -> MockResponse().setBody("""{"id":"rg-have","source":"musicbrainz","title":"Alliance",
                    "artist":"GLOK","in_library":"mbid","tracks":[{"disc":1,"number":1,"title":"One"}]}""")
                "/plex" -> MockResponse().setBody("""{"enabled":false,"url":null}""")
                else -> MockResponse().setResponseCode(404)
            }
        }
        rule.setContent { CrateTheme {
            AlbumScreen(api(), "rg-have", null, null, onOpenRequest = {}, onMessage = {}, onBack = {})
        } }
        waitFor("One")
        rule.waitUntil(5000) { server.requestCount >= 2 }
        rule.waitForIdle()
        assertTrue(rule.onAllNodes(hasText("Play in Plexamp")).fetchSemanticsNodes().isEmpty())
    }

    @Test
    fun anAlbumFromAnotherCatalogueSaysSo() {
        server.enqueue(MockResponse().setBody("""{"id":"deezer:7","source":"deezer","title":"Kool Faith",
            "artist":"TAGABOW","link":"https://www.deezer.com/album/7","tracks":[{"number":1,"title":"rodman"}],
            "request_id":3,"request_status":"not_released"}"""))
        rule.setContent { CrateTheme {
            AlbumScreen(api(), "deezer:7", null, null, onOpenRequest = {}, onMessage = {}, onBack = {})
        } }
        waitFor("rodman")
        rule.onNodeWithText("Not on MusicBrainz yet. Tracklist from Deezer.").assertIsDisplayed()
        rule.onNodeWithText("Not out yet").assertIsDisplayed()
        rule.onNodeWithText("Open request").assertIsDisplayed()
        assertEquals("/albums/deezer:7", server.takeRequest(1, TimeUnit.SECONDS)!!.requestUrl!!.encodedPath)
    }

    @Test
    fun notInAnyCatalogue_offersSoulseek() {
        server.enqueue(MockResponse().setResponseCode(404)
            .setBody("""{"detail":"Not on MusicBrainz, Deezer or Apple Music. Crate can still look on Soulseek."}"""))
        server.enqueue(MockResponse().setBody("""{"id":4,"artist":"Theoxenia","album":"Two","status":"queued"}"""))
        rule.setContent { CrateTheme {
            AlbumScreen(api(), null, "Theoxenia", "Two", onOpenRequest = {}, onMessage = {}, onBack = {})
        } }
        waitFor("No tracklist for this one")
        val lookup = server.takeRequest(1, TimeUnit.SECONDS)!!
        assertEquals("/albums", lookup.requestUrl!!.encodedPath)
        assertEquals("Theoxenia", lookup.requestUrl!!.queryParameter("artist"))
        rule.onNodeWithText("Look on Soulseek").performClick()
        waitFor("Open request")
        assertTrue("\"album\":\"Two\"" in server.takeRequest(1, TimeUnit.SECONDS)!!.body.readUtf8())
    }

    @Test
    fun formatting() {
        assertEquals("4:12", duration(252_000))
        assertEquals("1:02:03", duration(3_723_000))
        assertEquals("", duration(null))
        assertEquals("25 Aug 2017", longDate("2017-08-25"))
        assertEquals("2017", longDate("2017"))
        assertNull(sourceNote(null))
        assertTrue(sourceNote("itunes")!!.contains("Apple Music"))
    }
}
