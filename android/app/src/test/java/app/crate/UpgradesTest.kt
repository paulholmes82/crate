package app.crate

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.glance.appwidget.testing.unit.runGlanceAppWidgetUnitTest
import androidx.glance.testing.unit.hasText as glanceHasText
import androidx.test.core.app.ApplicationProvider
import app.crate.data.Api
import app.crate.data.LibraryUpgrades
import app.crate.data.NowPlaying
import app.crate.data.PlexSession
import app.crate.data.Prefs
import app.crate.data.UpgradeItem
import app.crate.data.UpgradeOffer
import app.crate.ui.CrateTheme
import app.crate.ui.UpgradesScreen
import app.crate.ui.checkingLine
import app.crate.ui.upgradeDetail
import app.crate.widget.WidgetContent
import app.crate.widget.WidgetState
import app.crate.widget.upgradeLine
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
class UpgradesTest {
    @get:Rule
    val rule = createComposeRule()
    private val server = MockWebServer()

    @After
    fun stop() = server.shutdown()

    private fun api() = Api(Prefs(ApplicationProvider.getApplicationContext()).apply {
        serverUrl = server.url("/").toString(); token = "t"
    })

    @Test
    fun listsMp3sAndGapsAndAsksForTheRightUpgrade() {
        server.enqueue(MockResponse().setBody("""{"checked":300,"to_check":1200,"unread":0,
            "lossy":[{"path":"/music/Hammock/Universalis (2017)","artist":"Hammock","album":"Universalis","year":"2017",
                      "tracks":10,"fmt":"mp3","plays":40}],
            "incomplete":[{"path":"/music/Hammock/Mysterium (2017)","artist":"Hammock","album":"Mysterium","year":"2017",
                           "tracks":7,"fmt":"flac","plays":0,"expected":9,"missing":2}]}"""))
        server.enqueue(MockResponse().setResponseCode(201).setBody("""{"id":31,"artist":"Hammock","album":"Mysterium","status":"queued"}"""))
        rule.setContent { CrateTheme { UpgradesScreen(api(), onOpenRequest = {}, onMessage = {}) } }
        rule.waitUntil(5000) { rule.onAllNodes(hasText("Universalis")).fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithText("MP3 · 10 tracks · played 40 times").assertIsDisplayed()
        rule.onNodeWithText("Missing tracks (1)").performClick()
        rule.waitUntil(5000) { rule.onAllNodes(hasText("Mysterium")).fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithText("7 of 9 tracks · FLAC").assertIsDisplayed()
        rule.onNodeWithText("Checked 300 albums against MusicBrainz so far; 1,200 to go (a few hundred a day).").assertIsDisplayed()
        rule.onNodeWithText("Get the rest").performClick()
        rule.waitUntil(5000) { rule.onAllNodes(hasText("Requested")).fetchSemanticsNodes().isNotEmpty() }
        server.takeRequest(1, TimeUnit.SECONDS)
        val ask = server.takeRequest(1, TimeUnit.SECONDS)!!
        assertEquals("/library/upgrade", ask.requestUrl!!.encodedPath)
        val body = ask.body.readUtf8()
        assertTrue(body, "\"want\":\"complete\"" in body && "Mysterium (2017)" in body)
    }

    @Test
    fun theNeverPlayedTabListsWhatYouHaventPlayed() {
        val old = System.currentTimeMillis() / 1000.0 - 70 * 86400
        server.dispatcher = object : okhttp3.mockwebserver.Dispatcher() {  // both lists load at once
            override fun dispatch(request: okhttp3.mockwebserver.RecordedRequest) = when (request.requestUrl!!.encodedPath) {
                "/library/unplayed" -> MockResponse().setBody("""{"plex":true,"albums":[{"request_id":9,"artist":"Hammock",
                    "album":"Mysterium","origin":"picks","filed_at":$old}]}""")
                else -> MockResponse().setBody("""{"lossy":[],"incomplete":[],"checked":0,"to_check":0,"unread":0}""")
            }
        }
        var opened: Int? = null
        rule.setContent { CrateTheme { UpgradesScreen(api(), onOpenRequest = { opened = it }, onMessage = {}, show = "unplayed") } }
        rule.waitUntil(5000) { rule.onAllNodes(hasText("Mysterium")).fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithText("Never played (1)").assertIsDisplayed()
        rule.onNodeWithText("Fetched 2 months ago · from Picks").assertIsDisplayed()
        rule.onNodeWithText("Request").performClick()
        assertEquals(9, opened)
    }

    @Test
    fun theLinesTheyShow() {
        assertEquals("FLAC · 1 track · played once", upgradeDetail(UpgradeItem("p", tracks = 1, fmt = "flac", plays = 1), false))
        assertEquals("The library scan is counting tracks: 1,540 albums to go.", checkingLine(LibraryUpgrades(unread = 1540)))
        assertEquals(null, checkingLine(LibraryUpgrades(checked = 10)))
        assertEquals("↑ Get the FLAC", upgradeLine(UpgradeOffer("flac", "p")))
        assertEquals("↑ FLAC on its way", upgradeLine(UpgradeOffer("flac", "p", requestId = 3)))
        assertEquals("↑ Get the rest of this album", upgradeLine(UpgradeOffer("complete", "p")))
        assertEquals("new release", app.crate.data.pickOrigin("From your artists"))
        assertEquals("picks", app.crate.data.pickOrigin("Music Picks"))
        assertEquals("https://bandcamp.com/search?item_type=a&q=Hammock+Mysterium",
            app.crate.data.bandcampSearch("Hammock", "Mysterium"))
    }

    @Test
    fun theWidgetOffersTheFlacForWhatsPlaying() = runGlanceAppWidgetUnitTest {
        setContext(ApplicationProvider.getApplicationContext())
        provideComposable {
            WidgetContent(WidgetState(NowPlaying(enabled = true, sessions = listOf(PlexSession(id = "1", title = "Surely",
                artist = "Calum Builder", album = "Surely", playerId = "m21", upgrade = UpgradeOffer("flac", "/music/x"))))))
        }
        onNode(glanceHasText("↑ Get the FLAC")).assertExists()
    }

    @Test
    fun theInTwiceTabListsEveryCopyAndSaysWhenItIsOnlyAMaybe() {
        server.dispatcher = object : okhttp3.mockwebserver.Dispatcher() {
            override fun dispatch(request: okhttp3.mockwebserver.RecordedRequest) = when (request.requestUrl!!.encodedPath) {
                "/library/duplicates" -> MockResponse().setBody("""{"albums":[
                    {"artist":"Hammock","album":"Mysterium","certain":true,"plays":9,"copies":[
                      {"path":"/music/a","folder":"Hammock/Mysterium (Deluxe)","album":"Mysterium","tracks":14,"fmt":"flac"},
                      {"path":"/music/b","folder":"Hammock/Mysterium (2017)","album":"Mysterium","tracks":11,"fmt":"mp3"}]},
                    {"artist":"Peter Gabriel","album":"Peter Gabriel","certain":false,"copies":[
                      {"path":"/music/c","folder":"Peter Gabriel/Car","tracks":9,"fmt":"flac"},
                      {"path":"/music/d","folder":"Peter Gabriel/Scratch","tracks":1,"fmt":"flac"}]}]}""")
                else -> MockResponse().setBody("""{"lossy":[],"incomplete":[],"checked":0,"to_check":0,"unread":0}""")
            }
        }
        rule.setContent { CrateTheme { UpgradesScreen(api(), onOpenRequest = {}, onMessage = {}, show = "duplicates") } }
        rule.waitUntil(5000) { rule.onAllNodes(hasText("In twice (2)")).fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithText("Hammock/Mysterium (Deluxe)\nFLAC · 14 tracks").assertIsDisplayed()
        rule.onNodeWithText("Hammock/Mysterium (2017)\nMP3 · 11 tracks").assertIsDisplayed()
        rule.onNodeWithText("Same name, but could be different albums").assertIsDisplayed()
        rule.onNodeWithText("Peter Gabriel/Scratch\nFLAC · 1 track").assertIsDisplayed()
    }
}
