package io.github.nebezpechnoste.familymon

import android.app.Application
import androidx.activity.ComponentActivity
import androidx.compose.material3.Text
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.junit4.v2.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.lifecycle.Lifecycle
import java.io.File
import kotlinx.coroutines.Dispatchers
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

/** The tab as a host gets it. */
@RunWith(RobolectricTestRunner::class)
@Config(qualifiers = "w411dp-h2000dp")
class LaptopsTabTest {
    @get:Rule
    val screen = createAndroidComposeRule<ComponentActivity>()

    private val file = File.createTempFile("laptops", null).apply { delete(); deleteOnExit() }
    private val kid = FakeDashboard()
    private val model by lazy {
        AppModel(testStore(file).apply { save(listOf(KID)) }, connect = { _, _ -> kid }, io = Dispatchers.Main)
    }

    private fun allow() = shadowOf(RuntimeEnvironment.getApplication() as Application)
        .grantPermissions("android.permission.ACCESS_LOCAL_NETWORK")

    private fun pause(millis: Long) {
        screen.mainClock.advanceTimeBy(millis)
        screen.waitForIdle()
    }

    @Test
    fun `it starts empty, with the host's title, top and foot`() {
        screen.setContent { LaptopsTab(file, "Laptops", { Text("above") }, { Text("below") }, { true }) }
        for (text in listOf("Laptops", "above", "No laptop yet", "below")) {
            screen.onNodeWithText(text).assertIsDisplayed()
        }
        screen.onNodeWithText("Add a laptop").performClick()
        screen.onNodeWithText("Allow access").assertIsEnabled() // the home network is asked about here
        screen.runOnUiThread { screen.activity.onBackPressedDispatcher.onBackPressed() }
        screen.onNodeWithText("No laptop yet").assertIsDisplayed()
    }

    @Test
    fun `the laptops are read only while the tab is on the screen`() {
        allow()
        var shown by mutableStateOf(true)
        screen.setContent { if (shown) LaptopsTab(model, "", null, null, { true }) }
        fun show(on: Boolean) {
            shown = on
            screen.waitForIdle()
        }
        screen.waitUntil { kid.reads == 1 }
        pause(10_500)
        assertEquals(2, kid.reads)
        screen.onNodeWithText("Kid").assertIsDisplayed()
        show(false)
        pause(60_000)
        assertEquals(2, kid.reads)
        show(true)
        assertEquals(3, kid.reads)
        screen.activityRule.scenario.moveToState(Lifecycle.State.CREATED)
        screen.mainClock.advanceTimeBy(60_000)
        assertEquals(3, kid.reads)
    }

    @Test
    fun `the host hears of an accepted password, but not after the tab has gone`() {
        allow()
        var shown by mutableStateOf(true)
        val keys = mutableListOf<String>()
        screen.setContent { if (shown) LaptopsTab(model, "", null, null, { true }, { keys += it }) }
        screen.waitUntil { kid.reads == 1 }
        fun type() {
            model.edit(KID.id)
            model.change { it.copy(password = "typed") }
            model.next()
            screen.waitForIdle()
        }
        type()
        assertEquals(listOf(KID.pin), keys)
        shown = false
        screen.waitForIdle()
        type()
        shown = true
        screen.waitForIdle()
        assertEquals(4, kid.reads)
        assertEquals(listOf(KID.pin), keys)
    }

    @Test
    fun `without the permission no laptop is asked`() {
        screen.setContent { LaptopsTab(model, "", null, null, { true }) }
        screen.waitUntil { model.cards.value?.size == 1 }
        pause(30_000)
        screen.onNodeWithText("Allow access").assertIsDisplayed()
        assertEquals(0, kid.reads)
        assertTrue(kid.presses.isEmpty())
    }
}
