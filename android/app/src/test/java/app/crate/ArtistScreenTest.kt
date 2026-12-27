package app.crate

import android.content.Intent
import android.net.Uri
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsOff
import androidx.compose.ui.test.assertIsOn
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.isToggleable
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.core.app.ApplicationProvider
import app.crate.data.Album
import app.crate.data.Api
import app.crate.data.Prefs
import app.crate.ui.ArtistScreen
import app.crate.ui.CrateTheme
import app.crate.ui.Show
import app.crate.ui.gaps
import app.crate.ui.shown
import app.crate.ui.summary
import app.crate.widget.artistIntent
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.util.concurrent.TimeUnit

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], qualifiers = "w411dp-h2400dp")
class ArtistScreenTest {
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

    private val page = """{"id":"hm","name":"Hammock","disambiguation":"US ambient duo","country":"US",
        "in_library":1,"gaps":1,"albums":[
        {"id":"rg-5","title":"Live at the Basilica","artist":"Hammock","year":"2019","type":"Album + Live","studio":false},
        {"id":"rg-3","title":"Mysterium","artist":"Hammock","year":"2017","type":"Album","studio":true,
         "request_id":4,"request_status":"downloading"},
        {"id":"rg-2","title":"Universalis","artist":"Hammock","year":"2017","type":"Album","studio":true,"in_library":"mbid"},
        {"id":"rg-4","title":"Silencia","artist":"Hammock","year":"2014","type":"EP","studio":true},
        {"id":"rg-1","title":"Raising Your Voice","artist":"Hammock","year":"2006","type":"Album","studio":true}]}"""

    @Test
    fun listsTheStudioAlbumsAndGetsTheGapsAfterAsking() {
        server.enqueue(MockResponse().setBody(page))
        server.enqueue(MockResponse().setResponseCode(201).setBody("""{"created":1,"existing":0}"""))
        server.enqueue(MockResponse().setBody(page))
        val said = mutableListOf<String>()
        rule.setContent { CrateTheme {
            ArtistScreen(api(), "Hammock", null, onAlbum = {}, onMessage = { said += it }, onBack = {})
        } }
        waitFor("Raising Your Voice")
        assertEquals("/artists", server.takeRequest(1, TimeUnit.SECONDS)!!.requestUrl!!.encodedPath)
        rule.onNodeWithText("US ambient duo · US").assertIsDisplayed()
        rule.onNodeWithText("You have 1 of 3 studio albums").assertIsDisplayed()
        assertTrue(rule.onAllNodes(hasText("Silencia")).fetchSemanticsNodes().isEmpty())  // EPs only with + EPs
        rule.onNodeWithText("+ EPs").performClick()
        waitFor("Silencia")
        rule.onNodeWithText("Albums").performClick()

        rule.onNodeWithText("Get the 1 you don't have").performClick()
        rule.onNodeWithText("Get 1 album?").assertIsDisplayed()
        rule.onNodeWithText("Get them").performClick()
        val req = server.takeRequest(1, TimeUnit.SECONDS)!!
        assertEquals("/requests/many", req.requestUrl!!.encodedPath)
        val body = req.body.readUtf8()
        assertTrue(body, "\"release_group_mbid\":\"rg-1\"" in body && "rg-3" !in body && "rg-2" !in body)
        rule.waitUntil(5000) { said.isNotEmpty() }
        assertEquals(listOf("Getting 1 album"), said)
    }

    @Test
    fun aNameThatCouldBeSeveralArtistsAsksWhichAndRemembers() {
        server.enqueue(MockResponse().setBody("""{"name":"Hammock","choose":[
            {"id":"hm","name":"Hammock","disambiguation":"US ambient duo","country":"US"},
            {"id":"se","name":"Hammock","disambiguation":"Swedish punk band","country":"SE"}]}"""))
        server.enqueue(MockResponse().setBody("""{"ok":true}"""))
        server.enqueue(MockResponse().setBody(page))
        rule.setContent { CrateTheme {
            ArtistScreen(api(), "Hammock", null, onAlbum = {}, onMessage = {}, onBack = {})
        } }
        waitFor("Which Hammock?")
        rule.onNodeWithText("Swedish punk band · SE").performClick()
        rule.waitUntil(5000) { server.requestCount >= 3 }  // the screen's work runs on the main thread: don't block it
        server.takeRequest(1, TimeUnit.SECONDS)
        val choose = server.takeRequest(1, TimeUnit.SECONDS)!!
        assertEquals("/artists/choose", choose.requestUrl!!.encodedPath)
        assertTrue("\"id\":\"se\"" in choose.body.readUtf8())
        assertEquals("se", server.takeRequest(1, TimeUnit.SECONDS)!!.requestUrl!!.queryParameter("id"))
    }

    @Test
    fun whatEachFilterShowsAndWhatCountsAsAGap() {
        val a = { id: String, type: String, studio: Boolean -> Album(id, id, "X", type = type, studio = studio) }
        val all = listOf(a("lp", "Album", true), a("ep", "EP", true), a("live", "Album + Live", false), a("single", "Single", true))
        assertEquals(listOf("lp"), shown(all, Show.Albums).map { it.id })
        assertEquals(listOf("lp", "ep"), shown(all, Show.AlbumsAndEps).map { it.id })
        assertEquals(4, shown(all, Show.Everything).size)
        val owned = Album("o", "o", "X", type = "Album", inLibrary = "name")
        val asked = Album("q", "q", "X", type = "Album", requestId = 3)
        val coming = Album("c", "c", "X", type = "Album", date = "2099-01-01")
        assertEquals(listOf("lp"), gaps(listOf(a("lp", "Album", true), owned, asked, coming)).map { it.id })
        assertEquals(emptyList<String>(), gaps(listOf(a("lp", "Album", true)), requested = setOf("lp")).map { it.id })
        assertEquals("You have all 1 studio albums", summary(listOf(owned)))
    }

    @Test
    fun theWidgetAndLinksOpenTheArtistPage() {
        val intent = artistIntent(ApplicationProvider.getApplicationContext(), "GLOK & Timothy Clerkin")
        assertEquals("crate://artist?name=GLOK%20%26%20Timothy%20Clerkin", intent.dataString)
        assertEquals(Incoming.Artist("GLOK & Timothy Clerkin"), parse(intent))
        assertEquals(null, parse(Intent(Intent.ACTION_VIEW, Uri.parse("crate://artist?name="))))
    }

    @Test
    fun showsTourDatesAndWhatLidarrIsAfter() {
        server.enqueue(MockResponse().setBody("""{"id":"hm","name":"Hammock","tours":true,"albums":[
            {"id":"rg-1","title":"Raising Your Voice","artist":"Hammock","year":"2006","type":"Album","studio":true,
             "lidarr":"wanted"}]}"""))
        server.enqueue(MockResponse().setBody("""{"enabled":true,"shows":[
            {"date":"2099-03-02","name":"Hammock","venue":"Union Chapel","city":"London","near":"London","url":"https://tm/1"}]}"""))
        rule.setContent { CrateTheme {
            ArtistScreen(api(), "Hammock", null, onAlbum = {}, onMessage = {}, onBack = {})
        } }
        waitFor("Playing near you")
        rule.onNodeWithText("Mon 2 Mar 2099 · Union Chapel, London").assertIsDisplayed()
        rule.onNodeWithText("Lidarr is looking for this too").assertIsDisplayed()
        server.takeRequest(1, TimeUnit.SECONDS)
        assertEquals("Hammock", server.takeRequest(1, TimeUnit.SECONDS)!!.requestUrl!!.queryParameter("name"))
    }

    @Test
    fun tourLinesAndLidarrWording() {
        val s = app.crate.data.TourShow(date = "2027-01-10", venue = "O2 Institute", city = "Birmingham")
        assertEquals("Sun 10 Jan · O2 Institute, Birmingham", app.crate.data.showLine(s, thisYear = 2027))
        assertEquals("Sun 10 Jan 2027 · O2 Institute, Birmingham", app.crate.data.showLine(s, thisYear = 2026))
        assertEquals("Lidarr has this", app.crate.data.lidarrNote("has"))
        assertEquals(null, app.crate.data.lidarrNote(null))
    }

    @Test
    fun getNewReleasesIsASwitchThatGoesBackIfTheServerRefuses() {
        server.enqueue(MockResponse().setBody("""{"id":"hm","name":"Hammock","albums":[],"auto_get":false}"""))
        server.enqueue(MockResponse().setBody("""{"id":"hm","on":true}"""))
        server.enqueue(MockResponse().setResponseCode(500).setBody("""{"detail":"Broken"}"""))
        val said = mutableListOf<String>()
        rule.setContent { CrateTheme {
            ArtistScreen(api(), "Hammock", null, onAlbum = {}, onMessage = { said += it }, onBack = {})
        } }
        waitFor("Get new releases")
        rule.onNode(isToggleable()).assertIsOff().performClick()
        rule.waitUntil(5000) { said.size == 1 }
        rule.onNode(isToggleable()).assertIsOn()
        server.takeRequest(1, TimeUnit.SECONDS)
        val sent = server.takeRequest(1, TimeUnit.SECONDS)!!
        assertEquals("/artists/auto", sent.requestUrl!!.encodedPath)
        assertEquals("""{"id":"hm","name":"Hammock","on":true}""", sent.body.readUtf8())
        rule.onNode(isToggleable()).performClick()
        rule.waitUntil(5000) { said.size == 2 }
        rule.onNode(isToggleable()).assertIsOn()
        assertEquals(listOf("Crate will get new albums by Hammock", "Broken"), said)
    }

    @Test
    fun anOlderServerShowsNoSwitch() {
        server.enqueue(MockResponse().setBody(page))
        rule.setContent { CrateTheme {
            ArtistScreen(api(), "Hammock", null, onAlbum = {}, onMessage = {}, onBack = {})
        } }
        waitFor("Raising Your Voice")
        assertTrue(rule.onAllNodes(isToggleable()).fetchSemanticsNodes().isEmpty())
        assertEquals("Requested without asking: Hammock, Low.",
            app.crate.ui.autoGetLine(listOf(app.crate.data.AutoArtist("a", "Hammock"), app.crate.data.AutoArtist("b", "Low"))))
    }
}
