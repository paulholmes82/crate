package app.crate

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
import app.crate.data.Prefs
import app.crate.ui.CrateTheme
import app.crate.ui.PicksScreen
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
        assertEquals(true, "\"release_group_mbid\":\"rg-3\"" in get.body.readUtf8())

        rule.onNode(hasTestTag("pick-2")).performClick() // any pick opens its album page
        assertEquals(2, opened?.id)

        rule.onNodeWithText("27 Nov").performClick()
        rule.waitUntil(5000) { rule.onAllNodes(hasText("Older")).fetchSemanticsNodes().isNotEmpty() }
        assertEquals("week=2026-11-27", server.takeRequest(1, TimeUnit.SECONDS)!!.requestUrl!!.encodedQuery)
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
    }
}
