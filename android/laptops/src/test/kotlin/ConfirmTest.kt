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
import androidx.compose.ui.test.performTextInput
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
        screen.waitForIdle()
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

    /** Changes nothing on the laptop, only here. */
    private fun rename() {
        model.home()
        screen.waitForIdle()
        tap("Change")
        model.change { it.copy(label = "Sister") }
        tap("Save")
    }

    /** Without what only asks the laptop something. */
    private val sent get() = kid.presses.filter { it.kind() != null }

    @Test
    fun `a task in your own words is stricter and taking it off can give more`() {
        start()
        val todo = Todo(taskButtons = true)
        laptop(STATE.copy(todo = todo))
        tap("Add a task")
        val day = STATE.date
        val title = "Empty the dishwasher"
        val tried = Press.TaskTry(day, title, "monday", day)
        val preview = TaskPreview("3f9c2a1b5d7e8064", title, day, day, day, listOf("monday"), true)
        screen.onNodeWithText("What needs doing?").performTextInput(title)
        tap("Choose days")
        tap("Mon")
        kid.onPress = { Reply.Ok(Outcome("ok", taskPreview = preview)) }
        tap("Preview")
        screen.onNodeWithText("It counts today.").assertIsDisplayed()
        screen.onNodeWithText("When it counts, the laptop stays in school time until you approve it.").assertIsDisplayed()
        assertTrue(asked.isEmpty())
        assertEquals(listOf<Press>(tried), kid.presses)
        answer = { false }
        tap("Add")
        assertEquals(listOf(PressRequest("Kid", PressKind.ADD_TASKS, false)), asked)
        assertTrue(sent.isEmpty())
        answer = { true }
        tap("Add")
        screen.waitForIdle()
        assertEquals(listOf<Press>(Press.TaskAdd(tried, preview)), sent)

        laptop(STATE.copy(todo = todo.copy(tasks = listOf(task.copy(id = preview.id, removable = true)))))
        tapSpoken("Take off: $title")
        screen.onNodeWithText("Earlier days keep this task.", substring = true).assertIsDisplayed()
        tap("Cancel")
        assertEquals(2, asked.size)
        answer = { false }
        tapSpoken("Take off: $title")
        tap("Take off")
        assertEquals(PressRequest("Kid", PressKind.REMOVE_TASK, true), asked.last())
        assertEquals(1, sent.size)
        answer = { true }
        tapSpoken("Take off: $title")
        tap("Take off")
        screen.waitForIdle()
        assertEquals(Press.TaskRemove(preview.id, title, day), sent.last())
        assertEquals(2, sent.size)
    }

    @Test
    fun `there is a tap for every kind`() =
        assertEquals(PressKind.entries.toSet(), home.keys + study.keys + PressKind.CHANGE_LAPTOP)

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

    @Test
    fun `a new name or address asks first, and a password typed again does not`() {
        start()
        laptop(STATE)
        fun save(how: (Draft) -> Draft) {
            model.edit(KID.id)
            model.change(how)
            screen.waitForIdle()
            tap("Save")
            screen.waitForIdle()
        }
        val card = model.cards.value!!.single()
        answer = { false }
        rename()
        screen.waitForIdle()
        save { it.copy(address = "192.0.2.99") }
        assertEquals(List(2) { PressRequest("Kid", PressKind.CHANGE_LAPTOP, mayGiveMore = true) }, asked)
        assertEquals("the recording of this laptop stays in sight", card, model.cards.value!!.single())
        assertTrue("what was typed is still there", model.screen is Screen.Edit)
        save { it.copy(address = "") } // wrong anyway
        save { it.copy(password = "typed") } // the way back after a new finger, so it must not need one
        save { it }
        assertEquals(2, asked.size)
        val finger = CompletableDeferred<Boolean>()
        answer = { finger.await() }
        save { it.copy(label = "Kid 2") }
        model.change { it.copy(label = "Sister") }
        finger.complete(true)
        screen.waitForIdle()
        assertEquals("only what was asked about", "Kid", model.cards.value!!.single().laptop.label)
        answer = { true }
        rename()
        screen.waitForIdle()
        assertEquals("Sister", model.cards.value!!.single().laptop.label)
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

    private fun startBreak() {
        tap("Break")
        tap("Start")
        screen.waitForIdle()
    }

    private fun breakAsked(more: Boolean) {
        startBreak()
        assertEquals(listOf(PressRequest("Kid", PressKind.BREAK, more)), asked)
        asked.clear()
    }

    @Test
    fun `an old state is not sure`() {
        start()
        answer = { false }
        fun case(more: Boolean, meanwhile: () -> Unit) {
            laptop(full)
            tap("Break")
            meanwhile()
            screen.waitForIdle()
            tap("Start")
            screen.waitForIdle()
            assertEquals(listOf(PressRequest("Kid", PressKind.BREAK, more)), asked)
            asked.clear()
        }
        case(more = false) { clock = clock.plusSeconds(12) }
        // Nobody has read since, as when the parent comes back to the app.
        case(more = true) { clock = clock.plusSeconds(26) }
        case(more = true) { clock = clock.minusMinutes(5) }
        // The laptop has stopped to answer while the question was open.
        case(more = true) {
            kid.state = Reply.NoAnswer(false)
            model.refresh()
            screen.waitUntil { model.cards.value!!.single().trouble == Trouble.NO_ANSWER }
        }
    }

    /** It may still begin, and the next one would take its place. */
    @Test
    fun `while nobody knows what the last press did, a break may give more`() {
        start()
        for (reply in listOf(Reply.Ok(Outcome("pending", id = "a")), Reply.NoAnswer(sent = true))) {
            laptop(full)
            kid.onPress = { reply }
            breakAsked(more = false)
            model.forgetNotice(KID.id) // whoever takes the note away knows no more
            breakAsked(more = true)
            kid.onPress = { Reply.Ok(Outcome("refused", error = "no")) }
            breakAsked(more = true)
            kid.onPress = { Reply.Ok(Outcome("ok")) }
            breakAsked(more = true)
            breakAsked(more = false)
        }
        kid.onPress = { Reply.Ok(Outcome("pending", id = "a")) }
        breakAsked(more = false)
        laptop(full.copy(lastRequest = LastRequest(id = "a", ok = true)))
        kid.onPress = { Reply.Ok(Outcome("ok")) }
        breakAsked(more = false)
    }

    @Test
    fun `nor does anybody after the laptop's address or password was typed again`() {
        start()
        laptop(full)
        kid.onPress = { Reply.NoAnswer(sent = true) }
        breakAsked(more = false)
        model.edit(KID.id)
        model.change { it.copy(password = "secret") }
        model.next()
        laptop(full)
        breakAsked(more = true)
    }

    @Test
    fun `a press that has come to mean more during the question is asked again`() {
        start()
        for (last in listOf(false, true)) {
            laptop(full)
            val answers = ArrayDeque(listOf(CompletableDeferred<Boolean>(), CompletableDeferred()))
            val (first, second) = answers.toList()
            answer = { answers.removeFirst().await() }
            startBreak()
            laptop(full.copy(routine = Routine(BEDTIME))) // by the other parent
            first.complete(true)
            screen.waitForIdle()
            assertEquals(listOf(false, true), asked.map { it.mayGiveMore })
            assertTrue(sent.isEmpty())
            second.complete(last)
            screen.waitForIdle()
            assertEquals(2, asked.size)
            assertEquals(if (last) listOf(PressKind.BREAK) else emptyList(), sent.map { it.kind() })
            asked.clear()
        }
    }

    @Test
    fun `what may give more`() {
        val closed = STATE.copy(limits = Limits(openNow = false, staysClosed = "hours"))
        val later = LocalTime.of(22, 0)
        val cases = listOf(
            // It opens a laptop that is closed, and that it is open is never quite sure.
            Triple(Press.Switch(SCHOOL), STATE, true),
            Triple(Press.Switch(SCHOOL, later), STATE, true),
            Triple(Press.Switch(SCHOOL), closed, true),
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
        for ((press, state, more) in cases) assertEquals("$press", more, press.mayGiveMore(state))
        // Whatever is switched on may be the stricter one, and not known is not sure.
        for (name in listOf(BREAK, BEDTIME)) {
            assertTrue(name, Press.Switch(name).mayGiveMore(STATE.copy(routine = Routine(BEDTIME))))
            assertTrue(name, Press.Switch(name).mayGiveMore(null))
        }
    }
}
