package app.crate

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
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

    private fun onRequests() = rule.onNodeWithText("Crate").assertIsDisplayed() // the Requests title
    private fun onSettings() = rule.onNodeWithText("Server address").assertIsDisplayed()

    @Test
    fun firstLaunchOpensSettingsThenRequestsTabWorks() {
        onSettings()
        tab("Requests").performClick()
        onRequests()
    }

    @Test
    fun everyTabCanBeReachedFromEveryOther() {
        val tabs = listOf("Requests", "Find", "Settings")
        val check = mapOf(
            "Requests" to ::onRequests,
            "Find" to { rule.onNodeWithText("Find music").assertIsDisplayed() },
            "Settings" to ::onSettings,
        )
        for (from in tabs) for (to in tabs) {
            tab(from).performClick(); check.getValue(from)()
            tab(to).performClick(); check.getValue(to)()
        }
    }
}
