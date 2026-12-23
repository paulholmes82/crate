package app.crate

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onAllNodesWithContentDescription
import androidx.test.core.app.ApplicationProvider
import app.crate.data.Api
import app.crate.data.Prefs
import app.crate.data.ServerStatus
import app.crate.data.StatusCheck
import app.crate.ui.CrateTheme
import app.crate.ui.StatusCard
import app.crate.ui.statusHeadline
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class StatusCardTest {
    @get:Rule
    val rule = createComposeRule()
    private val server = MockWebServer()

    @After
    fun stop() = server.shutdown()

    @Test
    fun showsEachCheckAndWhyDownloadsAreWaiting() {
        server.enqueue(MockResponse().setBody("""{"level":"bad","held":"the Mac is short of memory (swap 5.9 GB, pressure normal)",
            "checks":[{"name":"Soulseek","level":"ok","detail":"Connected"},
                      {"name":"Music drive","level":"ok","detail":"2.8 TB free"},
                      {"name":"Mac memory","level":"bad","detail":"pressure normal, swap 5.9 GB · biggest: VTDecoderXPCServ 4.1 GB"},
                      {"name":"Plex","level":"unknown","detail":"Not set up"}]}"""))
        val api = Api(Prefs(ApplicationProvider.getApplicationContext()).apply { serverUrl = server.url("/").toString(); token = "t" })
        rule.setContent { CrateTheme { StatusCard(api) } }
        rule.waitUntil(5000) { rule.onAllNodes(hasText("Mac memory: needs attention")).fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithText("2.8 TB free").assertIsDisplayed()
        rule.onNodeWithText("New downloads are waiting: the Mac is short of memory (swap 5.9 GB, pressure normal). " +
            "Downloads already running carry on.").assertIsDisplayed()
        assertEquals(2, rule.onAllNodesWithContentDescription("Working").fetchSemanticsNodes().size)
        assertEquals(1, rule.onAllNodesWithContentDescription("Not working").fetchSemanticsNodes().size)
    }

    @Test
    fun headlines() {
        fun s(vararg levels: String) = ServerStatus(checks = levels.mapIndexed { i, l -> StatusCheck("C$i", l) })
        assertEquals("Everything's working", statusHeadline(s("ok", "unknown")))
        assertEquals("C1: worth a look", statusHeadline(s("ok", "warn")))
        assertEquals("2 things need attention", statusHeadline(s("bad", "warn", "bad")))
    }
}
