package app.crate

import okhttp3.mockwebserver.RecordedRequest
import okhttp3.mockwebserver.Dispatcher
import android.content.Intent
import android.net.Uri
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasAnyAncestor
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.core.app.ApplicationProvider
import app.crate.data.Api
import app.crate.data.Pick
import app.crate.data.PicksBadge
import app.crate.data.Prefs
import app.crate.ui.CrateTheme
import app.crate.ui.FROM_YOUR_ARTISTS
import app.crate.ui.PicksScreen
import app.crate.ui.issueHeader
import app.crate.ui.weekLabel
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.time.LocalDate
import java.util.concurrent.TimeUnit

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], qualifiers = "w411dp-h2400dp")
class PicksTest {
    @get:Rule
    val rule = createComposeRule()
    private val server = MockWebServer()

    @After
    fun stop() = server.shutdown()

    private val thisWeek = """{"weeks":["2026-12-06","2026-12-04","2026-11-27"],"issues":[{"week":"2026-12-06","title":"AOTY Picks"},
      {"week":"2026-12-04","title":"Music Picks"},{"week":"2026-11-27","title":"Music Picks"}],
      "week":"2026-12-04","title":"Music Picks","picks":[
      {"id":1,"artist":"Hammock","album":"A Moonrise Was the Second Coming","mbid":"rg-1","outlet":"A Closer Listen",
       "score":"Album of the Week","blurb":"Ambient post-rock.","review_url":"https://acloserlisten.com/x","in_library":"mbid"},
      {"id":2,"artist":"Theoxenia","album":"Two","request_id":9,"request_status":"downloading"},
      {"id":3,"artist":"Shane Butler","album":"Heavy Debt","mbid":"rg-3","blurb":"Psych-folk solo debut."}
    ]}"""

    @Test
    fun showsTheWeeksPicks_getsOne_andSwitchesWeeks() {
        server.enqueue(MockResponse().setBody(thisWeek))
        server.enqueue(MockResponse().setResponseCode(201).setBody(
            """{"id":12,"artist":"Shane Butler","album":"Heavy Debt","status":"queued"}"""))
        server.enqueue(MockResponse().setBody(
            """{"weeks":["2026-12-04","2026-11-27"],"issues":[{"week":"2026-12-04"},{"week":"2026-11-27"}],
               "week":"2026-11-27","picks":[{"id":7,"artist":"A","album":"Older"}]}"""))
        val prefs = Prefs(ApplicationProvider.getApplicationContext()).apply {
            serverUrl = server.url("/").toString(); token = "t"
        }
        var opened: Pick? = null
        rule.setContent { CrateTheme { PicksScreen(Api(prefs), null, onAlbum = { opened = it }, onMessage = {}) } }
        rule.waitUntil(5000) { rule.onAllNodes(hasTestTag("pick-3")).fetchSemanticsNodes().isNotEmpty() }

        fun inPick(id: Int, m: androidx.compose.ui.test.SemanticsMatcher) =
            rule.onNode(m and hasAnyAncestor(hasTestTag("pick-$id")), useUnmergedTree = true).assertIsDisplayed()
        rule.onNodeWithText("AOTY Picks · 6 Dec").assertIsDisplayed()
        rule.onNodeWithText("3 picks from Music Picks, 4 Dec").assertIsDisplayed()
        inPick(1, hasContentDescription("In library"))
        inPick(1, hasText("A Closer Listen · Album of the Week"))
        inPick(1, hasText("Review"))
        inPick(2, hasText("Downloading"))
        inPick(3, hasText("Psych-folk solo debut."))
        rule.onNode(hasText("Get")).performClick()
        rule.waitUntil(5000) { rule.onAllNodes(hasText("Queued")).fetchSemanticsNodes().isNotEmpty() }
        server.takeRequest(1, TimeUnit.SECONDS) // the list
        val get = server.takeRequest(1, TimeUnit.SECONDS)!!
        assertEquals("/requests", get.requestUrl!!.encodedPath)
        val sent = get.body.readUtf8()
        assertEquals(true, "\"release_group_mbid\":\"rg-3\"" in sent)
        assertEquals(true, "\"origin\":\"picks\"" in sent)  // so Plex labels it "Crate: Picks"

        rule.onNode(hasTestTag("pick-2")).performClick() // any pick opens its album page
        assertEquals(2, opened?.id)

        rule.onNodeWithText("27 Nov").performClick()
        rule.waitUntil(5000) { rule.onAllNodes(hasText("Older")).fetchSemanticsNodes().isNotEmpty() }
        val switched = server.takeRequest(1, TimeUnit.SECONDS)!!.requestUrl!!
        assertEquals("2026-11-27", switched.queryParameter("week"))
        assertEquals("Music Picks", switched.queryParameter("title"))
    }

    @Test
    fun saysWhenThereAreNoPicksYet() {
        server.enqueue(MockResponse().setBody("""{"weeks":[],"week":null,"picks":[]}"""))
        val prefs = Prefs(ApplicationProvider.getApplicationContext()).apply { serverUrl = server.url("/").toString() }
        rule.setContent { CrateTheme { PicksScreen(Api(prefs), null, onAlbum = {}, onMessage = {}) } }
        rule.waitUntil(5000) { rule.onAllNodes(hasText("No picks yet")).fetchSemanticsNodes().isNotEmpty() }
    }

    @Test
    fun weekLabelsAndTheNewsletterLink() {
        assertEquals("4 Dec", weekLabel("2026-12-04", LocalDate.of(2026, 12, 8)))
        assertEquals("4 Dec 2025", weekLabel("2025-12-04", LocalDate.of(2026, 12, 8)))
        assertEquals("garbage", weekLabel("garbage"))
        assertEquals(Incoming.Picks("2026-12-04"), parse(Intent(Intent.ACTION_VIEW, Uri.parse("crate://picks?week=2026-12-04"))))
        assertEquals(Incoming.Picks(null), parse(Intent(Intent.ACTION_VIEW, Uri.parse("crate://picks"))))
        assertEquals(Incoming.Picks("2026-12-08", "From your artists"),
            parse(Intent(Intent.ACTION_VIEW, Uri.parse("crate://picks?week=2026-12-08&title=From%20your%20artists"))))
        assertEquals("2 new releases from your artists, 8 Dec", issueHeader(2, FROM_YOUR_ARTISTS, "2026-12-08"))
        assertEquals("1 pick from AOTY Picks, 8 Dec", issueHeader(1, "AOTY Picks", "2026-12-08"))
    }

    private val fromArtists = """{"weeks":["2026-12-08"],"issues":[{"week":"2026-12-08","title":"From your artists","count":3},
      {"week":"2026-12-08","title":"Music Picks","count":5}],
      "week":"2026-12-08","title":"From your artists","picks":[
      {"id":21,"artist":"Hammock","album":"Undercurrents","mbid":"rg-u","type":"Album","release_date":"2027-02-01",
       "blurb":"New from Hammock: you have 6 of their albums."},
      {"id":22,"artist":"Shane Butler","album":"Heavy Debt","mbid":"rg-d","type":"EP"},
      {"id":23,"artist":"Grouper","album":"Owned","in_library":"mbid"}]}"""

    @Test
    fun getAll_andNotInterestedWithUndo() {
        server.enqueue(MockResponse().setBody(fromArtists))                       // the issue
        server.enqueue(MockResponse().setBody("""{"id":22,"hidden":true}"""))      // Not interested
        server.enqueue(MockResponse().setBody("""{"id":22,"hidden":false}"""))     // Undo
        server.enqueue(MockResponse().setBody(fromArtists))                       // reloaded
        server.enqueue(MockResponse().setBody("""{"requested":2,"ids":[30,31]}""")) // Get all
        server.enqueue(MockResponse().setBody(fromArtists))                       // reloaded
        val prefs = Prefs(ApplicationProvider.getApplicationContext()).apply {
            serverUrl = server.url("/").toString(); token = "t"
        }
        val seen = mutableListOf<String>()
        val messages = mutableListOf<String>()
        rule.setContent { CrateTheme {
            PicksScreen(Api(prefs), "2026-12-08", FROM_YOUR_ARTISTS, onAlbum = {}, onMessage = { messages.add(it) },
                onUndoable = { messages.add(it); true }, onSeen = { seen.add(it.key) })
        } }
        rule.waitUntil(5000) { rule.onAllNodes(hasTestTag("pick-22")).fetchSemanticsNodes().isNotEmpty() }
        val first = server.takeRequest(1, TimeUnit.SECONDS)!!.requestUrl!!
        assertEquals("From your artists", first.queryParameter("title"))
        assertEquals(listOf("2026-12-08|From your artists"), seen)
        rule.onNodeWithText("3 new releases from your artists, 8 Dec").assertIsDisplayed()
        rule.onNodeWithText("New from Hammock: you have 6 of their albums.").assertIsDisplayed()

        rule.onNode(hasText("Not interested") and hasAnyAncestor(hasTestTag("pick-22"))).performClick()
        rule.waitUntil(5000) { server.requestCount >= 4 }
        assertEquals("/picks/22/hide", server.takeRequest(1, TimeUnit.SECONDS)!!.requestUrl!!.encodedPath)
        val undone = server.takeRequest(1, TimeUnit.SECONDS)!!.requestUrl!!
        assertEquals("false", undone.queryParameter("hidden"))
        assertEquals("Won't suggest Heavy Debt again", messages.last())
        server.takeRequest(1, TimeUnit.SECONDS) // reload
        rule.waitUntil(5000) { rule.onAllNodes(hasTestTag("pick-22")).fetchSemanticsNodes().isNotEmpty() }

        rule.onNodeWithText("Get all 2").performClick()
        rule.waitUntil(5000) { messages.contains("Getting 2 albums") }
        val all = server.takeRequest(1, TimeUnit.SECONDS)!!.requestUrl!!
        assertEquals("/picks/get", all.encodedPath)
        assertEquals("From your artists", all.queryParameter("title"))
    }

    @Test
    fun notInterestedWithoutUndo_dropsThePick() {
        server.enqueue(MockResponse().setBody(fromArtists))
        server.enqueue(MockResponse().setBody("""{"id":21,"hidden":true}"""))
        val prefs = Prefs(ApplicationProvider.getApplicationContext()).apply { serverUrl = server.url("/").toString() }
        rule.setContent { CrateTheme {
            PicksScreen(Api(prefs), null, onAlbum = {}, onMessage = {}, onUndoable = { false })
        } }
        rule.waitUntil(5000) { rule.onAllNodes(hasTestTag("pick-21")).fetchSemanticsNodes().isNotEmpty() }
        rule.onNode(hasText("Not interested") and hasAnyAncestor(hasTestTag("pick-21"))).performClick()
        rule.waitUntil(5000) { rule.onAllNodes(hasTestTag("pick-21")).fetchSemanticsNodes().isEmpty() }
        assertEquals(2, server.requestCount)
    }

    @Test
    fun theBadgeCountsIssuesYouHaventOpened() = kotlinx.coroutines.runBlocking {
        val prefs = Prefs(ApplicationProvider.getApplicationContext()).apply {
            serverUrl = server.url("/").toString(); seenIssues = null
        }
        server.enqueue(MockResponse().setBody("""[{"week":"2026-12-04","title":"Music Picks","count":5}]"""))
        server.enqueue(MockResponse().setBody("""[{"week":"2026-12-08","title":"From your artists","count":2},
            {"week":"2026-12-08","title":"Empty","count":0},{"week":"2026-12-04","title":"Music Picks","count":5}]"""))
        val badge = PicksBadge(Api(prefs), prefs)
        badge.refresh()
        assertEquals(0, badge.unseen) // what's there on first run doesn't count
        badge.refresh()
        assertEquals(1, badge.unseen) // a new issue does (an all-hidden one doesn't)
        badge.seen(listOf("2026-12-08|From your artists"))
        assertEquals(0, badge.unseen)
        assertEquals(setOf("2026-12-04|Music Picks", "2026-12-08|From your artists"), prefs.seenIssues)
    }

    @Test
    fun hidingTwoPicksAtOnceHidesBoth() {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val path = request.requestUrl!!.encodedPath
                return if (path == "/picks") MockResponse().setBody("""{"issues":[{"week":"2026-12-04"}],"week":"2026-12-04",
                    "title":"Music Picks","picks":[{"id":1,"artist":"A","album":"One"},{"id":2,"artist":"B","album":"Two"},
                    {"id":3,"artist":"C","album":"Three"}]}""")
                else MockResponse().setBody("{}").setHeadersDelay(if (path == "/picks/1/hide") 1 else 2, TimeUnit.SECONDS)
            }
        }
        val prefs = Prefs(ApplicationProvider.getApplicationContext()).apply {
            serverUrl = server.url("/").toString(); token = "t"
        }
        rule.setContent { CrateTheme { PicksScreen(Api(prefs), null, onAlbum = {}, onMessage = {}) } }
        fun there(id: Int) = rule.onAllNodes(hasTestTag("pick-$id")).fetchSemanticsNodes().isNotEmpty()
        rule.waitUntil(5000) { there(1) }
        for (id in 1..2) rule.onNode(hasText("Not interested") and hasAnyAncestor(hasTestTag("pick-$id")),
            useUnmergedTree = true).performClick()
        rule.waitUntil(8000) { !there(2) }
        assertEquals(false, there(1))
        assertEquals(true, there(3))
    }
}
