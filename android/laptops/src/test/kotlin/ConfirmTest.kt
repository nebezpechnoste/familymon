package io.github.nebezpechnoste.familymon

import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.isToggleable
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onLast
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import java.io.File
import java.time.LocalDateTime
import java.time.LocalTime
import kotlin.coroutines.Continuation
import kotlin.coroutines.resume
import kotlin.coroutines.suspendCoroutine
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** The host is asked before every press that changes something, and its no sends nothing. */
@RunWith(RobolectricTestRunner::class)
@Config(qualifiers = "w411dp-h4000dp")
class ConfirmTest {
    @get:Rule
    val screen = createComposeRule()

    private val kid = FakeDashboard()
    private val asked = mutableListOf<PressRequest>()
    private var answer: suspend () -> Boolean = { true }
    private var shown by mutableStateOf(true)
    private var clock = LocalDateTime.of(2027, 1, 11, 16, 20)

    private val model by lazy {
        val file = File.createTempFile("laptops", null).apply { delete(); deleteOnExit() }
        val store = testStore(file).apply { save(listOf(KID)) }
        AppModel(store, connect = { _, _ -> kid }, io = Dispatchers.Main, now = { clock })
    }

    private fun start() {
        screen.setContent {
            val cards by model.cards.collectAsState()
            MaterialTheme {
                if (shown) App(
                    model, cards, Network.ALLOWED, "", null, null,
                    confirm = { asked += it; answer() },
                    onAllow = {},
                )
            }
        }
        screen.waitUntil { model.cards.value?.size == 1 }
    }

    private fun laptop(state: State) {
        kid.state = Reply.Ok(state)
        model.refresh()
        screen.waitUntil { !model.refreshing && model.cards.value!!.single().run { this.state == state && !pressing } }
        screen.waitForIdle()
    }

    private fun tap(text: String) = screen.onAllNodesWithText(text).onLast().performClick()

    private fun tapSpoken(text: String) = screen.onNodeWithContentDescription(text).performClick()

    /** What is on the card, and the taps that lead to each kind of press. */
    private val task = Task("a", "Empty the dishwasher", CLAIMED)
    private val full = STATE.copy(
        games = Games(), youtube = YouTube(), todo = Todo(tasks = listOf(task), studyTasks = true),
    )
    private val home: Map<PressKind, Pair<State, () -> Unit>> = mapOf(
        PressKind.SCHOOL_TIME to (full to { tap("School time"); tap("Start") }),
        PressKind.FREE_TIME to (full to { tap("Free time"); tap("Start") }),
        PressKind.BREAK to (full to { tap("Break"); tap("Start") }),
        PressKind.BEDTIME to (full to { tap("Bedtime"); tap("Start") }),
        PressKind.BACK_TO_SCHEDULE to (full.copy(routine = Routine(FREE)) to { tap("Back to schedule") }),
        PressKind.END_BREAK to (full.copy(routine = Routine(BREAK)) to { tap("End the break") }),
        PressKind.MORE_GAMES to (full to { tapSpoken("30 more minutes of games"); tap("Give") }),
        PressKind.NO_GAMES to (full to { tap("No games today"); tap("No games") }),
        PressKind.GAMES_AGAIN to (full.copy(games = Games(off = true)) to { tap("Allow games again") }),
        PressKind.YOUTUBE_BLOCK to (full to { tap("Block YouTube") }),
        PressKind.YOUTUBE_ALLOW to (full.copy(youtube = YouTube(blocked = true)) to { tap("Allow YouTube") }),
        PressKind.YOUTUBE_AS_USUAL to (full.copy(youtube = YouTube(byHand = BLOCK)) to { tap("YouTube as usual") }),
        PressKind.OPEN_UNTIL to (full to { tap("Laptop open until…"); tap("Set") }),
        PressKind.APPROVE to (full to { tapSpoken("Approve: Empty the dishwasher") }),
        PressKind.SEND_BACK to (full to { tapSpoken("Send back: Empty the dishwasher") }),
    )
    private val study: Map<PressKind, () -> Unit> = mapOf(
        PressKind.ADD_TASKS to {
            screen.onNode(hasText("Week 3") and isToggleable()).performClick()
            kid.onPress = { Reply.Ok(Outcome("ok", preview = PREVIEW)) }
            tap("Next: 1 task")
            tap("Add")
        },
        PressKind.REMOVE_TASK to { tapSpoken("Remove: Finish Week 1"); tap("Remove") },
    )

    /** Without what only asks the laptop something. */
    private val sent get() = kid.presses.filter { it.kind() != null }

    @Test
    fun `there is a tap for every kind`() =
        assertEquals(PressKind.entries.toSet(), home.keys + study.keys)

    @Test
    fun `a no sends nothing, a yes sends it once`() {
        start()
        for (yes in listOf(false, true)) {
            answer = { yes }
            for ((kind, how) in home) {
                laptop(how.first)
                how.second()
                check(kind, yes)
            }
            for ((kind, taps) in study) {
                laptop(full)
                tap("Add study tasks")
                taps()
                check(kind, yes)
                // After a yes the card says what comes of it; after a no everything is as it was.
                assertEquals(yes, model.screen == Screen.Home)
                model.home()
            }
        }
    }

    private fun check(kind: PressKind, yes: Boolean) {
        screen.waitForIdle()
        assertEquals("$asked", kind, asked.single().kind)
        assertEquals("Kid", asked.single().laptop)
        assertEquals(if (yes) listOf(kind) else emptyList(), sent.map { it.kind() })
        asked.clear()
        kid.presses.clear()
    }

    @Test
    fun `while the host asks, nothing is sent and other taps do nothing`() {
        start()
        laptop(full)
        val finger = CompletableDeferred<Boolean>()
        answer = { finger.await() }
        tapSpoken("Approve: Empty the dishwasher")
        tapSpoken("Approve: Empty the dishwasher")
        tap("Block YouTube")
        screen.waitForIdle()
        assertEquals(listOf(PressKind.APPROVE), asked.map { it.kind })
        assertTrue(sent.isEmpty())
        finger.complete(true)
        screen.waitForIdle()
        assertEquals(listOf<Press>(Press.Approve(task, full.date, on = true)), sent)
        tap("Block YouTube") // and the next one is asked again
        screen.waitForIdle()
        assertEquals(listOf(PressKind.APPROVE, PressKind.YOUTUBE_BLOCK), asked.map { it.kind })
    }

    @Test
    fun `a yes after the screen has gone sends nothing`() {
        start()
        laptop(full)
        val finger = CompletableDeferred<Boolean>()
        answer = { finger.await() }
        tap("Block YouTube")
        shown = false
        screen.waitForIdle()
        finger.complete(true)
        screen.waitForIdle()
        assertEquals(1, asked.size)
        assertTrue(sent.isEmpty())
    }

    @Test
    fun `nor does one from a prompt that cannot be cancelled`() {
        start()
        laptop(full)
        val fingers = mutableListOf<Continuation<Boolean>>()
        answer = { suspendCoroutine { fingers += it } }
        tap("Block YouTube")
        shown = false
        screen.waitForIdle()
        shown = true
        screen.waitForIdle()
        tap("Block YouTube")
        screen.waitForIdle()
        assertEquals(2, fingers.size) // the first is from the screen that has gone
        fingers[0].resume(true)
        screen.waitForIdle()
        assertTrue(sent.isEmpty())
        fingers[1].resume(true)
        screen.waitForIdle()
        assertEquals(listOf<Press>(Press.YouTubeToday(BLOCK)), sent)
    }

    @Test
    fun `a yes to adding tasks that the parent has left since adds nothing`() {
        start()
        laptop(full)
        val finger = CompletableDeferred<Boolean>()
        answer = { finger.await() }
        tap("Add study tasks")
        study.getValue(PressKind.ADD_TASKS)()
        screen.onNodeWithText("Kid: add this?").assertIsDisplayed()
        model.back()
        finger.complete(true)
        screen.waitForIdle()
        assertEquals(1, asked.size)
        assertTrue(sent.isEmpty())
    }

    @Test
    fun `an old state is not sure`() {
        start()
        fun schoolTime(more: Boolean, meanwhile: () -> Unit) {
            laptop(full)
            tap("School time")
            meanwhile()
            screen.waitForIdle()
            tap("Start")
            screen.waitForIdle()
            assertEquals(PressRequest("Kid", PressKind.SCHOOL_TIME, more), asked.single())
            asked.clear()
        }
        schoolTime(more = false) { clock = clock.plusSeconds(12) }
        // Nobody has read since, as when the parent comes back to the app.
        schoolTime(more = true) { clock = clock.plusSeconds(26) }
        schoolTime(more = true) { clock = clock.minusMinutes(5) }
        // The laptop has stopped to answer while the question was open.
        schoolTime(more = true) {
            kid.state = Reply.NoAnswer(false)
            model.refresh()
            screen.waitUntil { model.cards.value!!.single().trouble == Trouble.NO_ANSWER }
        }
    }

    @Test
    fun `school time shortly before the laptop closes may open it again`() {
        fun more(until: String?, at: String) = Press.Switch(SCHOOL).mayGiveMore(
            STATE.copy(limits = Limits(openUntil = until)), LocalDateTime.parse("2027-01-11T$at"),
        )
        assertEquals(false, more("21:00", "20:58:59"))
        for (at in listOf("20:59:00", "21:00:30", "23:00:00")) assertEquals(at, true, more("21:00", at))
        for (midnight in listOf("24:00", "00:00")) {
            assertEquals(midnight, false, more(midnight, "21:00:00"))
            assertEquals(midnight, true, more(midnight, "23:59:30"))
        }
        assertEquals(true, more(null, "12:00:00"))
    }

    @Test
    fun `what may give more`() {
        val closed = STATE.copy(limits = Limits(openNow = false, staysClosed = "hours"))
        val later = LocalTime.of(22, 0)
        val cases = listOf(
            Triple(Press.Switch(SCHOOL), STATE, false),
            Triple(Press.Switch(SCHOOL, later), STATE, true),
            Triple(Press.Switch(SCHOOL), closed, true),
            Triple(Press.Switch(SCHOOL), STATE.copy(limits = null), true),
            Triple(Press.Switch(FREE), STATE, true),
            Triple(Press.Switch(BREAK, later), STATE, false),
            Triple(Press.Switch(BEDTIME), closed, false),
            Triple(Press.Switch(SCHEDULE), STATE.copy(routine = Routine(FREE)), true),
            Triple(Press.Switch(END_BREAK), STATE.copy(routine = Routine(BREAK)), true),
            Triple(Press.Games(15), STATE, true),
            Triple(Press.GamesToday(on = false), STATE, false),
            Triple(Press.GamesToday(on = true), STATE, true),
            Triple(Press.YouTubeToday(BLOCK), STATE, false),
            Triple(Press.YouTubeToday(ALLOW), STATE, true),
            Triple(Press.YouTubeToday(USUAL), STATE, true),
            Triple(Press.OpenUntil(later), STATE, true),
            Triple(Press.Approve(task, STATE.date, on = true), STATE, true),
            Triple(Press.Approve(task, STATE.date, on = false), STATE, false),
            Triple(Press.StudyRemove(STUDY.onList.single(), STATE.date), STATE, true),
        )
        for ((press, state, more) in cases) assertEquals("$press", more, press.mayGiveMore(state, clock))
        // Whatever is switched on may be the stricter one, and not known is not sure.
        for (name in listOf(SCHOOL, BREAK, BEDTIME)) {
            assertTrue(name, Press.Switch(name).mayGiveMore(STATE.copy(routine = Routine(BEDTIME)), clock))
            assertTrue(name, Press.Switch(name).mayGiveMore(null, clock))
        }
    }
}
