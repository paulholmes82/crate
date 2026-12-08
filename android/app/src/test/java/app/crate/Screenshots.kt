package app.crate

import android.graphics.Bitmap
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performScrollToNode
import androidx.compose.ui.test.hasScrollToNodeAction
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.test.core.app.ActivityScenario
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.performImeAction
import androidx.test.core.app.ApplicationProvider
import app.crate.data.Prefs
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

/**
 * Renders the main screens against a running Crate server, to look at the design without a phone.
 * Skipped unless run with -Pscreenshots=<server url> (token "demo").
 */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35], qualifiers = "w400dp-h860dp-xhdpi")
class Screenshots {
    private val server = System.getProperty("crate.screenshots.server")
    private val dir = System.getProperty("crate.screenshots.dir")?.let(::File)

    @Before
    fun configure() {
        assumeTrue("screenshots not requested", server != null)
        Prefs(ApplicationProvider.getApplicationContext()).apply { serverUrl = server!!; token = "demo" }
    }

    @get:Rule
    val rule = createEmptyComposeRule()
    private lateinit var scenario: ActivityScenario<MainActivity>

    private fun shot(name: String, settleMs: Long = 2500) {
        val end = System.currentTimeMillis() + settleMs
        while (System.currentTimeMillis() < end) { rule.mainClock.advanceTimeBy(100); Thread.sleep(100) }
        rule.waitForIdle()
        lateinit var bmp: Bitmap
        scenario.onActivity { activity ->
            val view = activity.window.decorView
            bmp = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
            view.draw(android.graphics.Canvas(bmp))
        }
        dir!!.mkdirs()
        File(dir, "$name.png").outputStream().use { bmp.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    private fun waitFor(text: String) = rule.waitUntil(20_000) {
        rule.onAllNodes(hasText(text, substring = true)).fetchSemanticsNodes().isNotEmpty()
    }

    @Test
    fun light() = walk("light")

    @Test
    @Config(qualifiers = "+night")
    fun dark() = walk("dark")

    private fun walk(theme: String) {
        scenario = ActivityScenario.launch(MainActivity::class.java) // after configure(): prefs are set
        waitFor("Example Artist")
        shot("$theme-1-requests")
        rule.onNodeWithText("Example Artist").performClick()
        waitFor("Needs you"); shot("$theme-2-detail")
        rule.onNodeWithContentDescription("Back").performClick()
        rule.onNode(hasText("Picks") and hasClickAction()).performClick()
        waitFor("AOTY Picks · 6 Dec")
        // The newest issue opens first: new releases from the artists in the library
        rule.waitUntil(20_000) { rule.onAllNodes(hasText("from your artists", substring = true)).fetchSemanticsNodes().isNotEmpty() }
        shot("$theme-2c-new-releases", 1500)
        rule.onNodeWithText("4 Dec").performClick()
        rule.waitUntil(20_000) { rule.onAllNodes(hasText("from Music Picks", substring = true)).fetchSemanticsNodes().isNotEmpty() }
        shot("$theme-2b-picks")
        rule.onNode(hasText("Find") and hasClickAction()).performClick()
        shot("$theme-3-find-empty", 500)
        rule.onNodeWithText("Artist or album").performTextInput("hammock")
        rule.onNodeWithText("Albums").performClick()
        rule.onNodeWithText("hammock").performImeAction()
        // A live MusicBrainz search: can be slow
        rule.waitUntil(60_000) { rule.onAllNodes(hasText("Out 11 Dec")).fetchSemanticsNodes().isNotEmpty() }
        shot("$theme-4-find-results")
        // Further down: albums already in the library (the demo server has a few)
        runCatching { rule.onNode(hasScrollToNodeAction()).performScrollToNode(hasText("Mysterium")) }
            .onSuccess {
                shot("$theme-4b-find-in-library", 500)
                // Its album page: tracklist and editions
                rule.onNode(hasText("Mysterium") and hasClickAction()).performClick()
                rule.waitUntil(30_000) { rule.onAllNodes(hasText("Tracks")).fetchSemanticsNodes().isNotEmpty() }
                shot("$theme-4c-album")
                rule.onNodeWithContentDescription("Back").performClick()
                waitFor("Mysterium")
            }
        rule.onNodeWithContentDescription("More options").performClick()
        shot("$theme-5-menu", 500)
        rule.onNodeWithText("Settings").performClick()
        shot("$theme-6-settings", 500)
        rule.onNode(hasText("Rescan now")).performScrollTo()
        shot("$theme-7-settings-library", 800)
    }
}
