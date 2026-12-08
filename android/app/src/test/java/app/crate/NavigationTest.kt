package app.crate

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** Runs the real app on the JVM (Robolectric), with no server configured, as on first launch. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class NavigationTest {
    @get:Rule
    val rule = createAndroidComposeRule<MainActivity>()

    private fun tab(name: String) = rule.onNode(hasText(name) and hasClickAction())
    private fun on(screen: String) = rule.onNodeWithTag("screen-$screen").assertIsDisplayed()
    private fun back() = rule.onNodeWithContentDescription("Back").performClick()
    private fun openSettings() {
        rule.onNodeWithContentDescription("More options").performClick()
        rule.onNodeWithText("Settings").performClick()
    }

    @Test
    fun firstLaunchOpensSettingsAndBackGoesToRequests() {
        on("settings")
        rule.onNodeWithText("Requests").assertDoesNotExist() // no bottom bar on Settings
        back()
        on("requests")
        tab("Find").performClick(); on("find")
        tab("Requests").performClick(); on("requests") // the 0.1.0 bug: this used to show Settings
        tab("Picks").performClick(); on("picks")
        tab("Find").performClick(); on("find")
        tab("Picks").performClick(); on("picks")
        tab("Requests").performClick(); on("requests")
    }

    @Test
    fun tabsAndTheSettingsMenuWorkFromEverywhere() {
        back(); on("requests")
        repeat(2) {
            for ((from, screen) in listOf("Requests" to "requests", "Picks" to "picks", "Find" to "find")) {
                tab(from).performClick(); on(screen)
                openSettings(); on("settings")
                back(); on(screen)
            }
        }
        tab("Find").performClick(); tab("Find").performClick(); on("find") // tapping the current tab is harmless
        tab("Requests").performClick(); on("requests")
    }

    @Test
    fun findShowsItsFilters() {
        back(); tab("Find").performClick()
        listOf("Albums", "EPs", "Singles", "Studio only", "Search in", "Year").forEach {
            rule.onNodeWithText(it).assertIsDisplayed()
        }
    }
}
