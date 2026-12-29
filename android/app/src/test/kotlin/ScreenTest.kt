package io.github.nebezpechnoste.familymon

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.StateRestorationTester
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import java.time.LocalDate
import java.time.LocalDateTime
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(qualifiers = "w411dp-h4000dp")
class ScreenTest {
    @get:Rule
    val screen = createComposeRule()

    private val at = LocalDateTime.of(2027, 1, 11, 16, 5)
    private val presses = mutableListOf<Pair<String, Press>>()

    private fun show(vararg cards: Card, network: Network = Network.ALLOWED) = screen.setContent {
        FamilymonTheme { Home(cards.toList(), network, onPress = { id, p -> presses += id to p }) }
    }

    private fun card(laptop: Laptop = KID, state: State? = STATE) = Card(laptop, state, at)

    @Test
    fun `every question names the laptop, and no is no`() {
        show(card())
        for (name in listOf("School time", "Free time", "Break", "Bedtime")) {
            screen.onNodeWithText(name).performClick()
            screen.onNodeWithText("$name for Kid?").assertIsDisplayed()
            screen.onNodeWithText("Cancel").performClick()
        }
        screen.onNodeWithContentDescription("30 more minutes of games").performClick()
        screen.onNodeWithText("30 more minutes of games for Kid?").assertIsDisplayed()
        screen.onNodeWithText("You cannot take them back", substring = true).assertIsDisplayed()
        screen.onNodeWithText("Cancel").performClick()
        screen.onNodeWithText("Laptop open until…").performClick()
        screen.onNodeWithText("Kid: open until when today?").assertIsDisplayed()
        screen.onNodeWithText("It closes at 21:00 now.").assertIsDisplayed()
        screen.onNodeWithText("Cancel").performClick()
        assertTrue(presses.isEmpty())
    }

    @Test
    fun `school time and free time open a closed laptop, at night until a time`() {
        var state by mutableStateOf(STATE.copy(limits = Limits(openNow = false, staysClosed = CLOSED_TODAY)))
        screen.setContent {
            FamilymonTheme {
                Home(listOf(card(state = state)), Network.ALLOWED, onPress = { id, p -> presses += id to p })
            }
        }
        val opens = "This opens it"
        for (name in listOf("School time", "Free time")) {
            screen.onNodeWithText(name).performClick()
            screen.onNodeWithText("This opens it until the time you pick", substring = true).assertIsDisplayed()
            screen.onNodeWithText("Start").performClick()
            assertEquals(setOf("routine", "until"), presses.last().second.fields.keys)
        }
        screen.onNodeWithText("Free time").performClick()
        screen.onNodeWithText("For the rest of the day").performClick()
        screen.onNodeWithText("This opens it until midnight.", substring = true).assertIsDisplayed()
        screen.onNodeWithText("Cancel").performClick()
        for (name in listOf("Bedtime", "Break")) {
            screen.onNodeWithText(name).performClick()
            screen.onNodeWithText(opens, substring = true).assertDoesNotExist()
            screen.onNodeWithText("Cancel").performClick()
        }
        // After midnight the rest of the night is long, so an end is offered first there too.
        state = state.copy(limits = Limits(openNow = false, staysClosed = "hours"))
        screen.waitForIdle()
        screen.onNodeWithText("Free time").performClick()
        screen.onNodeWithText("From its normal opening time on it is open anyway", substring = true).assertIsDisplayed()
        screen.onNodeWithText("For the rest of the day").performClick()
        screen.onNodeWithText("for the rest of the night", substring = true).assertIsDisplayed()
        screen.onNodeWithText("Start").performClick()
        assertEquals(Press.Switch(FREE), presses.last().second)
    }

    @Test
    fun `an older familymon does not open the laptop, and the question says so`() {
        val old = STATE.copy(control = Control(enabled = true))
        show(card(state = old.copy(limits = Limits(openNow = false, staysClosed = CLOSED_TODAY))))
        screen.onNodeWithText("Free time").performClick()
        screen.onNodeWithText("too old for this", substring = true).assertIsDisplayed()
        screen.onNodeWithText("Start").performClick()
        assertEquals(Press.Switch(FREE), presses.single().second)
    }

    @Test
    fun `no routine adds total time, and the card says so`() {
        show(card(state = STATE.copy(limits = Limits(openNow = false, staysClosed = TIME_USED_UP))))
        screen.onNodeWithText("total time is used up", substring = true).assertIsDisplayed()
        screen.onNodeWithText("Free time").performClick()
        screen.onAllNodesWithText("total time is used up", substring = true).assertCountEquals(2)
        screen.onNodeWithText("This opens it", substring = true).assertDoesNotExist()
    }

    @Test
    fun `by day free time keeps the closing time unless its end is later`() {
        // Any end that can be picked is later than this one.
        show(card(state = STATE.copy(limits = Limits(openUntil = "00:01"))))
        val longer = "past its closing time at 00:01"
        screen.onNodeWithText("Free time").performClick()
        screen.onNodeWithText(longer, substring = true).assertDoesNotExist()
        screen.onNodeWithText("Until a time").performClick()
        screen.onNodeWithText(longer, substring = true).assertIsDisplayed()
        screen.onNodeWithText("For the rest of the day").performClick()
        screen.onNodeWithText("Start").performClick()
        assertEquals(Press.Switch(FREE), presses.single().second)
    }

    @Test
    fun `a yes goes to that laptop only`() {
        show(card(), card(SISTER))
        screen.onAllNodesWithText("Bedtime")[1].performClick()
        screen.onNodeWithText("Bedtime for Sister?").assertIsDisplayed()
        screen.onNodeWithText("Start").performClick()
        screen.onAllNodesWithText("Laptop open until…")[0].performClick()
        screen.onNodeWithText("Set").performClick()
        assertEquals(SISTER.id to Press.Switch(BEDTIME), presses[0])
        assertEquals(KID.id, presses[1].first)
        assertEquals(mapOf("until" to "21:30"), presses[1].second.fields)
    }

    @Test
    fun `a chosen end goes along`() {
        show(card())
        screen.onNodeWithText("Break").performClick()
        screen.onNodeWithText("For 30 minutes").assertIsDisplayed()
        screen.onNodeWithText("Until a time").performClick()
        screen.onNodeWithText("Start").performClick()
        assertEquals(setOf("routine", "until"), presses.single().second.fields.keys)
    }

    @Test
    fun `a laptop that is off is never shown as fine`() {
        show(card().copy(trouble = Trouble.NO_ANSWER, troubleSince = at))
        screen.onNodeWithText("Not reachable since 16:05").assertIsDisplayed()
        screen.onNodeWithText("as of 16:05").assertIsDisplayed()
        screen.onNodeWithText("On schedule").assertIsDisplayed() // the last known state
        screen.onNodeWithText("Break").assertDoesNotExist()
    }

    @Test
    fun `without the permission it says so and asks no laptop`() {
        show(card(), network = Network.DENIED)
        screen.onNodeWithText("This app may not use your home network", substring = true).assertIsDisplayed()
        screen.onNodeWithText("Open the settings").assertIsEnabled()
        screen.onNodeWithText("Not reachable", substring = true).assertDoesNotExist()
        screen.onNodeWithText("Break").assertIsNotEnabled()
        screen.onNodeWithText("Timeline").assertIsNotEnabled()
    }

    @Test
    fun `buttons rest while a press runs`() {
        show(card().copy(pressing = true), card(SISTER))
        for (name in listOf("School time", "Bedtime", "Laptop open until…")) {
            screen.onAllNodesWithText(name)[0].assertIsNotEnabled()
            screen.onAllNodesWithText(name)[1].assertIsEnabled()
        }
        screen.onNodeWithText("Sending to the laptop…").assertIsDisplayed()
    }

    @Test
    fun `no buttons where the laptop allows none`() {
        show(card(state = STATE.copy(control = Control(false, "Use another device."))))
        screen.onNodeWithText("Use another device.").assertIsDisplayed()
        screen.onNodeWithText("Bedtime").assertDoesNotExist()
    }

    @Test
    fun `game time stops at the daily limit and is absent without a budget`() {
        var state by mutableStateOf(STATE.copy(extra = Extra(gamesMinutesGiven = 90)))
        screen.setContent { FamilymonTheme { Home(listOf(card(state = state)), Network.ALLOWED) } }
        screen.onNodeWithContentDescription("30 more minutes of games").assertIsEnabled()
        screen.onNodeWithContentDescription("60 more minutes of games").assertIsNotEnabled()
        screen.onNodeWithText("25 min of 1 h 30 min").assertIsDisplayed()
        state = STATE.copy(limits = Limits(openUntil = "24:00"))
        screen.waitForIdle()
        screen.onNodeWithContentDescription("30 more minutes of games").assertDoesNotExist()
        screen.onNodeWithText("midnight").assertIsDisplayed()
        state = STATE.copy(limits = null)
        screen.waitForIdle()
        screen.onNodeWithText("not known right now", substring = true).assertIsDisplayed()
    }

    @Test
    fun `games can be switched off and on again`() {
        var state by mutableStateOf(STATE)
        val presses = mutableListOf<Press>()
        screen.setContent {
            FamilymonTheme { Home(listOf(card(state = state)), Network.ALLOWED, onPress = { _, p -> presses += p }) }
        }
        screen.onNodeWithText("No games today").assertDoesNotExist() // an older laptop
        state = STATE.copy(games = Games())
        screen.waitForIdle()
        screen.onNodeWithText("No games today").performClick()
        screen.onNodeWithText("No more games today for Kid?").assertIsDisplayed()
        assertTrue(presses.isEmpty())
        screen.onNodeWithText("No games").performClick()
        // A day without a limit: nothing to add to, but games can be switched off.
        state = STATE.copy(games = Games(), limits = Limits(gamesLimited = true))
        screen.waitForIdle()
        screen.onNodeWithText("No games today").assertExists()
        screen.onNodeWithText("+15 min").assertDoesNotExist()
        state = STATE.copy(games = Games(), limits = Limits())
        screen.waitForIdle()
        screen.onNodeWithText("No games today").assertDoesNotExist()
        state = STATE.copy(games = Games(off = true, from = "2027-01-11T16:07:00"))
        screen.waitForIdle()
        screen.onNodeWithText("No games today, from 16:07").assertIsDisplayed()
        screen.onNodeWithText("Not in force", substring = true).assertDoesNotExist()
        state = state.copy(games = Games(off = true, from = "2027-01-11T16:07:00", failing = true))
        screen.waitForIdle()
        screen.onNodeWithText("Not in force", substring = true).assertExists()
        screen.onNodeWithContentDescription("30 more minutes of games").assertDoesNotExist()
        screen.onNodeWithText("Allow games again").performClick()
        assertEquals(listOf<Press>(Press.GamesToday(false), Press.GamesToday(true)), presses)
        assertEquals(mapOf("games" to "off"), presses[0].fields)
    }

    @Test
    fun `one YouTube button does the opposite of what holds and then ends it`() {
        var state by mutableStateOf(STATE)
        val presses = mutableListOf<Press>()
        val labels = listOf("Block YouTube", "Allow YouTube", "YouTube as usual")
        screen.setContent {
            FamilymonTheme { Home(listOf(card(state = state)), Network.ALLOWED, onPress = { _, p -> presses += p }) }
        }
        labels.forEach { screen.onNodeWithText(it).assertDoesNotExist() } // an older laptop
        fun press(now: YouTube, label: String, said: String?) {
            state = STATE.copy(youtube = now)
            screen.waitForIdle()
            said?.let { screen.onNodeWithText(it, substring = true).assertExists() }
            labels.filter { it != label }.forEach { screen.onNodeWithText(it).assertDoesNotExist() }
            screen.onNodeWithText(label).performScrollTo().performClick()
        }
        val off = "No YouTube today, blocked by hand"
        val on = "YouTube allowed today, also in school time"
        press(YouTube(), "Block YouTube", null)
        press(YouTube(blocked = true), "Allow YouTube", null) // by the rules, in a lesson
        press(YouTube(byHand = "block", blocked = true), "YouTube as usual", off)
        press(YouTube(byHand = "allow"), "YouTube as usual", on)
        press(YouTube(byHand = "block", failing = true), "YouTube as usual", "Not in force")
        assertEquals(
            listOf("block", "allow", "usual", "usual", "usual").map { mapOf("youtube" to it) },
            presses.map { it.fields },
        )
        assertEquals(setOf("youtube"), presses.map { it.path }.toSet())
    }

    private fun assertRowsAreFull() {
        val all = screen.onAllNodes(hasClickAction()).fetchSemanticsNodes().map { it.boundsInRoot }
            .filter { it.top > screen.onNodeWithText("School time").fetchSemanticsNode().boundsInRoot.top - 1 }
        val rows = all.groupBy { it.top }.values
        assertTrue("${rows.size} rows", rows.size >= 5)
        assertEquals(1, rows.map { row -> row.minOf { it.left } }.toSet().size)
        assertEquals(1, rows.map { row -> row.maxOf { it.right } }.toSet().size)
        for (row in rows) for ((a, b) in row.sortedBy { it.left }.zipWithNext()) assertTrue(a.right < b.left)
    }

    private val full = STATE.copy(games = Games(), youtube = YouTube(), routine = Routine(active = "free"))

    @Test
    fun `buttons leave no space at the end of a row`() {
        show(card(state = full))
        assertRowsAreFull()
    }

    @Test
    @Config(qualifiers = "w320dp-h4000dp", fontScale = 1.5f)
    fun `nor on a small phone with large text`() {
        show(card(state = full))
        assertRowsAreFull()
    }

    @Test
    fun `an update is offered, and a failed one says so`() {
        var update by mutableStateOf(UpdateState("1", enabled = true))
        var pressed = ""
        screen.setContent {
            FamilymonTheme {
                Home(listOf(card()), Network.ALLOWED, update = update,
                    onUpdate = { pressed += "update " }, onCheck = { pressed += "check " })
            }
        }
        screen.onNodeWithText("Version 1").assertIsDisplayed()
        screen.onNodeWithText("Check for updates").performClick()
        update = update.copy(release = Release(2, "2", "a.apk"))
        screen.waitForIdle()
        screen.onNodeWithText("Version 2 of this app is ready").assertIsDisplayed()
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

    @Test
    fun `extra time is named only where it is what closes the laptop`() {
        var state by mutableStateOf(STATE.copy(extra = Extra(openUntil = "24:00"), limits = Limits(openUntil = "24:00")))
        screen.setContent { FamilymonTheme { Home(listOf(card(state = state)), Network.ALLOWED) } }
        screen.onNodeWithText("midnight (extra time)").assertIsDisplayed()
        // The notice of a break: the laptop closes when the break starts.
        state = state.copy(limits = Limits(openUntil = "16:23"), block = Block(true, null, "23:59"))
        screen.waitForIdle()
        screen.onNodeWithText("16:23").assertIsDisplayed()
        screen.onNodeWithText("extra time", substring = true).assertDoesNotExist()
        screen.onNodeWithText("School block is up until 23:59").assertIsDisplayed()
    }

    @Test
    fun `a break shows what comes after it and how to end it`() {
        val free = Routine("free", "Free time", end = "2027-01-12T00:00:00", restOfDay = true)
        val pause = Routine(
            "break", "Break", "2027-01-11T16:23:00", "2027-01-11T16:53:00", pending = true, then = free,
        )
        show(card(state = STATE.copy(routine = pause)))
        screen.onNodeWithText("Break: locks at 16:23, until 16:53").assertIsDisplayed()
        screen.onNodeWithText("Then on with Free time for the rest of the day.").assertIsDisplayed()
        screen.onNodeWithText("Back to schedule").assertDoesNotExist()
        screen.onNodeWithText("End the break").performClick()
        assertEquals(KID.id to Press.Switch(END_BREAK), presses.single())
    }

    @Test
    fun `recording trouble is said in words`() {
        show(card(state = STATE.copy(heartbeat = Heartbeat("dead", "active", 600.0))))
        screen.onNodeWithText("✕ Not recording. Last record 10 min ago.").assertIsDisplayed()
    }

    @Test
    fun `an open question survives turning the phone`() {
        val turning = StateRestorationTester(screen)
        turning.setContent { FamilymonTheme { Home(listOf(card()), Network.ALLOWED) } }
        screen.onNodeWithText("Bedtime").performClick()
        turning.emulateSavedInstanceStateRestore()
        screen.onNodeWithText("Bedtime for Kid?").assertIsDisplayed()
    }

    @Test
    fun `the timeline shows titles as text and hides personal time`() {
        val day = Day(
            "2027-01-11",
            listOf(
                TimeBlock(
                    "2027-01-11T10:05:00", "2027-01-11T10:12:00", 420.0, "video", listOf("music"),
                    "google-chrome", "https://example.org/x", conflictSubject = "Maths",
                ),
                TimeBlock(
                    "2027-01-11T20:00:00", "2027-01-11T20:40:00", 2400.0, "messaging",
                    app = "leaked", title = "leaked", personalTime = true,
                ),
                TimeBlock("2027-01-11T21:00:00", "2027-01-11T21:01:00", 60.0, "gardening_new"),
            ),
            mapOf("video" to 420.0),
        )
        var asked: LocalDate? = null
        screen.setContent {
            FamilymonTheme {
                Timeline(
                    Screen.Timeline(KID.id, LocalDate.of(2027, 1, 11), day, loading = false),
                    card(), {}, { asked = it },
                )
            }
        }
        screen.onNode(hasText("10:05–10:12") and hasText("https://example.org/x")).performScrollTo()
        screen.onNodeWithText("⚠ during Maths", substring = true).assertIsDisplayed()
        screen.onNodeWithText("leaked", substring = true).assertDoesNotExist()
        screen.onNodeWithText("gardening new", substring = true).assertIsDisplayed()
        screen.onNodeWithText("Next day").assertIsNotEnabled()
        screen.onNodeWithText("Previous day").performClick()
        assertEquals(LocalDate.of(2027, 1, 10), asked)
    }

    @Test
    fun `the code is shown for comparing before the password is asked for`() {
        screen.setContent {
            FamilymonTheme { Edit(Draft(label = "Kid", pin = KID.pin, step = Step.CODE), Network.ALLOWED) }
        }
        screen.onNodeWithText("ABAB ABAB ABAB ABAB ABAB").assertIsDisplayed()
        screen.onNodeWithText("Password of the dashboard").assertDoesNotExist()
        screen.onNodeWithText("The codes are the same").assertIsEnabled()
    }

    @Test
    fun `adding needs the permission first`() {
        screen.setContent { FamilymonTheme { Edit(Draft(), Network.ASK) } }
        screen.onNodeWithText("Allow access").assertIsEnabled()
        screen.onNodeWithText("Connect").assertIsNotEnabled()
    }
}
