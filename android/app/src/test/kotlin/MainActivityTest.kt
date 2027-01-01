package io.github.nebezpechnoste.familymon

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createEmptyComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.test.core.app.ActivityScenario
import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment

/** What installed phones hang on, and that the parts are put together. */
@RunWith(RobolectricTestRunner::class)
class MainActivityTest {
    @get:Rule
    val screen = createEmptyComposeRule()

    @Test
    fun `it opens with its name, the laptops and its version`() {
        ActivityScenario.launch(MainActivity::class.java).use {
            for (text in listOf("familymon", "No laptop yet", "Version 0.1")) {
                screen.onNodeWithText(text).assertIsDisplayed()
            }
            screen.onNodeWithText("Check for updates").assertDoesNotExist() // this build has no address
        }
    }

    @Test
    fun `the laptops are in the file that they have always been in`() {
        File(RuntimeEnvironment.getApplication().noBackupFilesDir, "laptops").writeText("not to be read without its key")
        ActivityScenario.launch(MainActivity::class.java).use {
            screen.onNodeWithText("The saved laptops cannot be read any more", substring = true).assertIsDisplayed()
        }
    }

    @Test
    fun `the class has the name that the icons of installed phones start`() =
        assertEquals("io.github.nebezpechnoste.familymon.MainActivity", MainActivity::class.java.name)
}
