package io.github.nebezpechnoste.familymon.update

import androidx.compose.foundation.layout.Column
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

@RunWith(RobolectricTestRunner::class)
class UpdateBoxTest {
    @get:Rule
    val screen = createComposeRule()

    @Test
    fun `an update is offered, and a failed one says so`() {
        var update by mutableStateOf(UpdateState("1", enabled = true))
        var pressed = ""
        screen.setContent {
            MaterialTheme {
                Column {
                    UpdateBox(update, "this app", { pressed += "update " })
                    VersionLine(update, { pressed += "check " })
                }
            }
        }
        screen.onNodeWithText("Version 1").assertIsDisplayed()
        screen.onNodeWithText("Check for updates").performClick()
        update = update.copy(release = Release(2, "2", "a.apk"))
        screen.waitForIdle()
        screen.onNodeWithText("Version 2 of this app is ready").assertIsDisplayed()
        screen.onNodeWithText("allow this app to install apps", substring = true).assertIsDisplayed()
        screen.onNodeWithText("Update").performClick()
        assertEquals("check update ", pressed)
        update = update.copy(progress = 0.4f)
        screen.waitForIdle()
        screen.onNodeWithText("Update").assertDoesNotExist()
        update = update.copy(progress = null, note = UpdateNote.FAILED)
        screen.waitForIdle()
        screen.onNodeWithText("The update did not work", substring = true).assertIsDisplayed()
        update = UpdateState("1")
        screen.waitForIdle()
        screen.onNodeWithText("Check for updates").assertDoesNotExist() // a build of one's own
    }
}
