package io.github.nebezpechnoste.familymon

import java.io.File
import java.io.IOException
import java.time.LocalDateTime
import java.time.LocalTime
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

@OptIn(ExperimentalCoroutinesApi::class)
@RunWith(RobolectricTestRunner::class)
class ModelTest {
    @get:Rule
    val folder = TemporaryFolder()

    private val main = StandardTestDispatcher()
    private val kid = FakeDashboard()
    private val sister = FakeDashboard()
    private val away = FakeDashboard()
    private val line = AwayLine { throw IOException() } // the fake dashboard stands in for TLS
    private var key: String? = "ef".repeat(32)
    private var keysRead = 0
    private var clock = LocalDateTime.of(2027, 1, 11, 16, 20)
    private val file by lazy { File(folder.root, "laptops") }
    private val store by lazy { testStore(file) }

    @Before
    fun before() = Dispatchers.setMain(main)

    @After
    fun after() = Dispatchers.resetMain()

    private fun TestScope.model(vararg laptops: Laptop = arrayOf(KID, SISTER)): AppModel {
        if (laptops.isNotEmpty()) store.save(laptops.toList())
        val model = AppModel(
            store,
            connect = { _, laptop -> if (laptop.id == SISTER.id) sister else kid },
            keyAt = { keysRead++; key },
            io = main,
            now = { clock },
            connectAway = { _, _, _ -> away },
        )
        runCurrent()
        return model
    }

    private fun AppModel.card(id: String = KID.id) = cards.value!!.first { it.laptop.id == id }

    private val AppModel.draft get() = (screen as Screen.Edit).draft

    private fun test(body: suspend TestScope.() -> Unit) = runTest(main, testBody = body)

    @Test
    fun `home first, then away for a minute, then home again`() = test {
        val model = model(KID)
        val ways = LaptopWays(away = line)
        val looks = mutableListOf<String>()
        kid.onState = { looks += "home" }
        away.onState = { looks += "away" }
        model.useWays(ways)
        kid.state = Reply.NoAnswer(false)
        backgroundScope.launch { model.poll() }
        runCurrent()
        assertEquals(listOf("home", "away"), looks)
        assertTrue(model.card().away)
        repeat(5) {
            clock = clock.plusSeconds(10)
            advanceTimeBy(10_000)
            runCurrent()
        }
        assertEquals(listOf("home") + List(6) { "away" }, looks)
        clock = clock.plusSeconds(10)
        advanceTimeBy(10_000)
        runCurrent()
        assertEquals(listOf("home", "away"), looks.takeLast(2))
        kid.state = Reply.Ok(STATE)
        model.useWays(LaptopWays(away = line))
        runCurrent()
        assertEquals("home", looks.last())
        assertEquals(7, looks.count { it == "away" })
        assertFalse(model.card().away)
    }

    @Test
    fun `a stranger at home gives way to the line, and is named only when the line is silent`() = test {
        val model = model(KID)
        kid.state = Reply.WrongKey
        model.refresh()
        runCurrent()
        assertEquals(Trouble.WRONG_KEY, model.card().trouble)
        model.useWays(LaptopWays(away = line))
        for (failure in listOf(Reply.NoAnswer(false), Reply.NoAnswer(true), Reply.WrongKey)) {
            away.state = failure
            model.refresh()
            runCurrent()
            assertEquals(Trouble.WRONG_KEY, model.card().trouble) // the way to pair again
        }
        assertEquals(3, away.reads)
        away.state = Reply.Ok(STATE)
        model.refresh()
        runCurrent()
        assertNull(model.card().trouble)
        assertTrue(model.card().away)
    }

    @Test
    fun `when the line ends, home is asked at once`() = test {
        val model = model(KID)
        model.useWays(LaptopWays(away = line))
        kid.state = Reply.NoAnswer(false)
        model.refresh()
        runCurrent()
        assertTrue(model.card().away)
        kid.state = Reply.Ok(STATE)
        model.refresh()
        runCurrent()
        assertEquals(1, kid.reads) // the line answers, so home waits for its minute
        away.state = Reply.NoAnswer(false)
        model.refresh()
        runCurrent()
        assertEquals(2, kid.reads)
        assertNull(model.card().trouble)
        assertFalse(model.card().away) // so the next press goes home
    }

    @Test
    fun `another key on the line alone is no answer, whichever way was asked first`() = test {
        val model = model(KID)
        model.useWays(LaptopWays(away = line))
        kid.state = Reply.NoAnswer(false)
        model.refresh()
        runCurrent()
        assertTrue(model.card().away)
        away.state = Reply.WrongKey
        for (seconds in listOf(1L, 61L)) { // home is asked last, then first
            clock = clock.plusSeconds(seconds)
            model.refresh()
            runCurrent()
            assertEquals(Trouble.NO_ANSWER, model.card().trouble)
        }
    }

    @Test
    fun `an answer from home or a request that left home ends the search`() = test {
        val model = model(KID)
        model.useWays(LaptopWays(away = line))
        val answers = listOf(
            Reply.Ok(STATE), Reply.TooOld, Reply.Refused(null), Reply.TooManyTries,
            Reply.NoAnswer(true), Reply.WrongPassword,
        )
        for (reply in answers) {
            clock = clock.plusSeconds(61)
            kid.state = reply
            model.refresh()
            runCurrent()
        }
        assertEquals(answers.size, kid.reads)
        assertEquals(0, away.reads)
        assertEquals(Trouble.WRONG_PASSWORD, model.card().trouble)
        model.useWays(LaptopWays(home = false, away = line))
        model.refresh()
        runCurrent()
        assertEquals(0, away.reads) // a new way does not try the refused password again
    }

    @Test
    fun `away answers including a refused password end the search`() = test {
        val model = model(KID)
        model.useWays(LaptopWays(away = line))
        kid.state = Reply.NoAnswer(false)
        away.state = Reply.WrongPassword
        model.refresh()
        runCurrent()
        assertTrue(model.card().away)
        assertEquals(Trouble.WRONG_PASSWORD, model.card().trouble)
        model.refresh()
        runCurrent()
        assertEquals(1 to 1, kid.reads to away.reads)
    }

    @Test
    fun `a press never leaves on a second way even when a look does`() = test {
        val model = model(KID)
        model.useWays(LaptopWays(away = line))
        val press = Press.Games(15)
        kid.onPress = { Reply.NoAnswer(true) }
        kid.state = Reply.NoAnswer(false)
        model.press(KID.id, press)
        model.press(KID.id, press)
        runCurrent()
        assertEquals(listOf(press), kid.presses) // before any answer, home as usual
        assertTrue(away.presses.isEmpty())
        assertEquals(Notice.NotKnown, model.card().notice)
        assertTrue(model.card().away)

        away.onPress = { Reply.NoAnswer(false) }
        clock = clock.plusSeconds(61)
        kid.state = Reply.Ok(STATE)
        model.press(KID.id, press)
        runCurrent()
        assertEquals(listOf(press), kid.presses)
        assertEquals(listOf(press), away.presses)
        assertEquals(Notice.NothingHappened, model.card().notice)
        assertFalse(model.card().away) // the look after the press has moved back home
    }

    @Test
    fun `away only does not pair and cannot take a press until it answers`() = test {
        val model = model(KID)
        model.useWays(LaptopWays(home = false, away = line))
        model.add()
        model.change { it.copy(label = "Laptop", address = "guard.example.org") }
        model.next()
        runCurrent()
        assertEquals(DraftError.NO_ANSWER, model.draft.error)
        assertEquals(0, keysRead)
        assertEquals(0, away.reads)
        model.press(KID.id, Press.Games(15))
        runCurrent()
        assertEquals(0, kid.reads)
        assertEquals(1, away.reads)
        assertTrue(kid.presses.isEmpty())
        assertTrue(away.presses.isEmpty())
        assertTrue(model.card().away)
    }

    @Test
    fun `a missing pairing key at home does not open the away line`() = test {
        val model = model(KID)
        model.useWays(LaptopWays(away = line))
        key = null
        model.add()
        model.change { it.copy(label = "Laptop", address = "guard.example.org") }
        model.next()
        runCurrent()
        assertEquals(DraftError.NO_ANSWER, model.draft.error)
        assertEquals(1, keysRead)
        assertEquals(0, away.reads)
    }

    @Test
    fun `changed ways cancel an old look even while refreshing`() = test {
        val model = model(KID)
        var ended = 0
        kid.onState = {
            try {
                awaitCancellation()
            } finally {
                ended++
            }
        }
        val polling = backgroundScope.launch { model.poll() }
        model.refresh()
        runCurrent()
        assertEquals(1, kid.reads)
        model.useWays(LaptopWays(home = false, away = line))
        runCurrent()
        assertEquals(1, ended)
        assertTrue(model.card().away)
        assertFalse(model.refreshing)
        assertEquals(0, kid.presses.size)
        assertEquals(1, kid.reads)
        polling.cancel()
        runCurrent()
        val reads = away.reads
        advanceTimeBy(65_000)
        assertEquals(reads, away.reads)
    }

    @Test
    fun `a reply from an old way cannot stop reads on the new one`() = test {
        val model = model(KID)
        kid.state = Reply.WrongPassword
        kid.onState = { model.useWays(LaptopWays(home = false, away = line)) }
        backgroundScope.launch { model.poll() }
        runCurrent()
        assertEquals(1 to 1, kid.reads to away.reads)
        assertTrue(model.card().away)
        assertNull(model.card().trouble)
    }

    @Test
    fun `one laptop that is off leaves the other alone`() = test {
        val model = model()
        kid.state = Reply.NoAnswer(false)
        val polling = backgroundScope.launch { model.poll() }
        runCurrent()
        assertEquals(Trouble.NO_ANSWER, model.card().trouble)
        assertTrue(model.card(SISTER.id).fresh)
        advanceTimeBy(30_500)
        assertEquals(4, sister.reads)
        polling.cancel()
        advanceTimeBy(60_000)
        assertEquals(4, sister.reads) // nothing in the background
    }

    @Test
    fun `not reachable since the last answer, with the old state kept`() = test {
        val model = model(KID)
        model.refresh()
        runCurrent()
        val seen = clock
        clock = clock.plusMinutes(9)
        kid.state = Reply.NoAnswer(false)
        repeat(2) {
            model.refresh()
            runCurrent()
            clock = clock.plusMinutes(1)
        }
        assertEquals(seen, model.card().troubleSince)
        assertEquals(STATE, model.card().state)
        assertFalse(model.card().fresh)
        kid.state = Reply.Ok(STATE)
        model.refresh()
        runCurrent()
        assertTrue(model.card().fresh)
    }

    @Test
    fun `a wrong password is asked about once`() = test {
        val model = model(KID)
        kid.state = Reply.WrongPassword
        backgroundScope.launch { model.poll() }
        advanceTimeBy(65_000)
        model.refresh()
        runCurrent()
        assertEquals(1, kid.reads)
        // A new password starts it again, and an empty one keeps the old.
        kid.state = Reply.Ok(STATE)
        model.edit(KID.id)
        assertEquals("", model.draft.password)
        model.change { it.copy(password = "new") }
        model.next()
        runCurrent()
        assertTrue(model.card().fresh)
        assertEquals("new", store.load()!!.single().password)
        model.edit(KID.id)
        model.change { it.copy(label = "Kid 2") }
        model.next()
        runCurrent()
        assertEquals("new", store.load()!!.single().password)
        assertEquals("Kid 2", model.card().laptop.label)
    }

    @Test
    fun `the same password typed again is tried again`() = test {
        val model = model(KID)
        kid.state = Reply.WrongPassword
        model.refresh()
        runCurrent()
        kid.state = Reply.Ok(STATE)
        model.edit(KID.id)
        model.change { it.copy(password = KID.password) }
        model.next()
        runCurrent()
        assertTrue(model.card().fresh)
    }

    @Test
    fun `only a typed password that the laptop takes is told to the host`() = test {
        val model = model(KID)
        val accepted = mutableListOf<String>()
        backgroundScope.launch { model.accepted.collect { accepted += it } }
        fun change(how: (Draft) -> Draft) {
            model.edit(KID.id)
            model.change(how)
            model.next()
            runCurrent()
        }
        // An ordinary read, a new name, and a new address with the stored password.
        model.refresh()
        runCurrent()
        change { it.copy(label = "Kid 2") }
        change { it.copy(address = "192.0.2.13") }
        // Typed, but refused, or the laptop is off.
        for (reply in listOf(Reply.WrongPassword, Reply.NoAnswer(false), Reply.TooManyTries)) {
            kid.state = reply
            change { it.copy(password = "typed") }
        }
        kid.state = Reply.Ok(STATE)
        change { it.copy(label = "Kid") } // now with the one stored by the last try
        assertEquals(emptyList<String>(), accepted)
        change { it.copy(password = "typed") }
        assertEquals(listOf(KID.pin), accepted)
        // Pairing: the key is the one that was compared, here a new one.
        model.pairAgain(KID.id)
        model.next()
        runCurrent()
        model.next()
        for (reply in listOf(Reply.WrongPassword, Reply.Ok(STATE))) {
            assertEquals(1, accepted.size)
            kid.state = reply
            model.change { it.copy(password = "typed") }
            model.next()
            runCurrent()
        }
        assertEquals(listOf(KID.pin, key), accepted)
    }

    @Test
    fun `too many tries are waited out`() = test {
        val model = model(KID)
        kid.state = Reply.TooManyTries
        repeat(3) {
            model.refresh()
            runCurrent()
        }
        assertEquals(1, kid.reads)
        clock = clock.plusSeconds(61)
        model.refresh()
        runCurrent()
        assertEquals(2, kid.reads)
    }

    @Test
    fun `a press is sent once and then the state is read again`() = test {
        val model = model()
        val answer = CompletableDeferred<Reply<Outcome>>()
        kid.onPress = { answer.await() }
        model.press(KID.id, Press.Games(30))
        model.press(KID.id, Press.Games(30))
        runCurrent()
        assertTrue(model.card().pressing)
        assertFalse(model.card(SISTER.id).pressing)
        assertEquals(Press.Games(30), model.card().press)
        answer.complete(Reply.Ok(Outcome("ok")))
        runCurrent()
        assertEquals(listOf<Press>(Press.Games(30)), kid.presses)
        assertEquals(1, kid.reads)
        assertEquals(Notice.Done(Press.Games(30)), model.card().notice)
        assertFalse(model.card().pressing)
        assertTrue(sister.presses.isEmpty())
        advanceTimeBy(20_000)
        assertNull(model.card().notice)
    }

    @Test
    fun `every outcome of a press is told apart`() = test {
        val model = model(KID)
        val cases = listOf(
            Reply.Ok(Outcome("refused", "why")) to Notice.Refused("why"),
            Reply.Ok(Outcome("timeout")) to Notice.NothingHappened,
            Reply.Ok(Outcome("pending", id = "a")) to Notice.StillWorking(Press.Switch(FREE), "a"),
            Reply.Ok(Outcome("something new")) to Notice.NotKnown,
            Reply.Refused("not from here") to Notice.Refused("not from here"),
            Reply.NoAnswer(sent = true) to Notice.NotKnown,
            Reply.NoAnswer(sent = false) to Notice.NothingHappened,
            Reply.WrongKey to Notice.NothingHappened,
        )
        for ((reply, notice) in cases) {
            kid.onPress = { reply }
            model.press(KID.id, Press.Switch(FREE))
            advanceTimeBy(100)
            assertEquals(notice, model.card().notice)
            assertFalse(model.card().pressing)
        }
        assertEquals(cases.size, kid.presses.size)
    }

    @Test
    fun `a pending press waits for the answer with its own id`() = test {
        val model = model(KID)
        val press = Press.Switch(BREAK)
        fun last(id: String, ok: Boolean, error: String? = null) {
            kid.state = Reply.Ok(STATE.copy(lastRequest = LastRequest(id, ok, error)))
        }
        kid.onPress = { Reply.Ok(Outcome("pending", id = "mine")) }
        for ((ok, notice) in listOf(true to Notice.Done(press), false to Notice.Refused("why"))) {
            last("older", ok = true)
            model.press(KID.id, press)
            runCurrent()
            model.refresh()
            runCurrent()
            assertEquals(Notice.StillWorking(press, "mine"), model.card().notice)
            last("mine", ok, "why".takeUnless { ok })
            model.refresh()
            runCurrent()
            assertEquals(notice, model.card().notice)
        }
    }

    @Test
    fun `a wrong password on a press stops the reading as well`() = test {
        val model = model(KID)
        kid.onPress = { Reply.WrongPassword }
        model.press(KID.id, Press.Switch(FREE))
        runCurrent()
        assertEquals(Trouble.WRONG_PASSWORD, model.card().trouble)
        assertEquals(0, kid.reads)
    }

    private val AppModel.study get() = screen as Screen.Study

    @Test
    fun `lost task answers are read from the list without sending them again`() = test {
        val todo = Todo(taskButtons = true)
        val state = STATE.copy(todo = todo)
        kid.state = Reply.Ok(state.copy(todo = Todo())) // old laptop
        val model = model(KID)
        model.addTask(KID.id)
        assertEquals(Screen.Home, model.screen)
        kid.state = Reply.Ok(state)
        model.refresh()
        runCurrent()
        model.addTask(KID.id)
        val title = "Empty the dishwasher"
        val tomorrow = "2027-01-12"
        val preview = TaskPreview("3f9c2a1b5d7e8064", title, tomorrow, tomorrow, tomorrow, null, true)
        kid.onPress = { Reply.Refused("Try another date.") }
        model.previewTask(title, "", tomorrow)
        runCurrent()
        assertEquals(Notice.Refused("Try another date."), (model.screen as Screen.AddTask).refused)
        kid.onPress = { Reply.Ok(Outcome("ok", taskPreview = preview)) }
        model.previewTask(title, "", tomorrow)
        runCurrent()
        val offer = (model.screen as Screen.AddTask).offer!!
        model.back() // "Change": the refusal from before is over
        assertEquals(Screen.AddTask(KID.id, STATE.date), model.screen)
        // The day changes while the form is open.
        kid.state = Reply.Ok(state.copy(date = tomorrow))
        model.refresh()
        runCurrent()
        model.previewTask(title, "", tomorrow)
        runCurrent()
        assertEquals(tomorrow, (model.screen as Screen.AddTask).offer!!.tried.day)
        model.back()
        kid.state = Reply.Ok(state)
        model.refresh()
        runCurrent()
        model.previewTask(title, "", tomorrow)
        runCurrent()
        kid.onPress = { Reply.NoAnswer(sent = true) }
        model.pressTask(KID.id, offer)
        model.pressTask(KID.id, offer)
        runCurrent()
        assertEquals(Notice.NotKnown, model.card().notice)
        val task = Task(preview.id, title, removable = true)
        kid.state = Reply.Ok(state.copy(todo = todo.copy(otherTasks = listOf(task))))
        model.refresh()
        runCurrent()
        assertEquals(Notice.Done(offer), model.card().notice)
        val remove = Press.TaskRemove(task.id, title, STATE.date)
        model.press(KID.id, remove)
        runCurrent()
        assertEquals(Notice.NotKnown, model.card().notice)
        kid.state = Reply.Ok(state)
        model.refresh()
        runCurrent()
        assertEquals(Notice.Done(remove), model.card().notice)
        assertEquals(listOf(offer, remove), kid.presses.filter { it.kind() != null })
    }

    private fun AppModel.addStudy() = (screen as? Screen.Study)?.let { at -> at.offer?.let { pressStudy(at.id, it) } }

    private fun AppModel.removeStudy(task: StudyTask) = pressStudy(study.id, Press.StudyRemove(task, study.day))

    /** The screen of the study tasks, with a list to choose from. */
    private fun TestScope.studying(vararg laptops: Laptop = arrayOf(KID)): AppModel {
        val model = model(*laptops)
        model.refresh()
        runCurrent()
        model.study(KID.id)
        runCurrent()
        return model
    }

    @Test
    fun `the study app is asked once, and the list is read until it is there`() = test {
        val model = model()
        model.study(KID.id)
        assertEquals(Screen.Home, model.screen) // the day of the laptop is not known yet
        kid.study = Reply.Ok(StudyList("asking"))
        model.refresh()
        runCurrent()
        model.study(KID.id)
        advanceTimeBy(5_000)
        assertTrue(model.study.looking)
        model.look()
        model.preview()
        kid.study = Reply.Ok(STUDY)
        advanceTimeBy(1_500)
        assertFalse(model.study.looking)
        assertEquals(STUDY, model.study.list)
        val reads = kid.studies
        advanceTimeBy(60_000)
        assertEquals(reads, kid.studies)
        assertEquals(listOf<Press>(Press.StudyLook), kid.presses)
        assertEquals(0, sister.studies)
    }

    @Test
    fun `an answer that never comes is waited for a minute, and not after Back`() = test {
        kid.study = Reply.Ok(StudyList("asking", onList = STUDY.onList))
        val model = studying()
        advanceTimeBy(59_000)
        assertTrue(model.study.looking)
        advanceTimeBy(2_000)
        assertFalse(model.study.looking)
        val reads = kid.studies
        advanceTimeBy(20_000)
        assertEquals(reads, kid.studies)
        model.look()
        advanceTimeBy(3_000)
        model.back()
        val more = kid.studies
        advanceTimeBy(20_000)
        assertEquals(more, kid.studies)
        assertEquals(Screen.Home, model.screen)
        assertEquals(listOf<Press>(Press.StudyLook, Press.StudyLook), kid.presses)
    }

    @Test
    fun `a laptop that begins late is read later, and a refusal still shows the old list`() = test {
        kid.onPress = { Reply.Ok(Outcome("pending", id = "a")) }
        val model = studying()
        assertEquals(0, kid.studies)
        advanceTimeBy(2_100)
        assertEquals(READY, model.study.list?.state)
        kid.onPress = { Reply.Ok(Outcome("refused", "why")) }
        kid.study = Reply.Ok(STUDY.copy(state = "old"))
        model.look()
        advanceTimeBy(10_000)
        assertEquals(Notice.Refused("why"), model.study.refused)
        assertEquals("old", model.study.list?.state)
        assertEquals(2, kid.studies)
        assertFalse(model.study.looking)
    }

    @Test
    fun `trouble on the way to the study tasks`() = test {
        val cases = listOf(
            Reply.NoAnswer(sent = false) to Trouble.NO_ANSWER,
            Reply.TooOld to Trouble.TOO_OLD,
            Reply.WrongKey to Trouble.WRONG_KEY,
            Reply.WrongPassword to Trouble.WRONG_PASSWORD,
        )
        val model = studying()
        model.tick("week:ratio")
        for ((reply, trouble) in cases) {
            val reads = kid.studies
            kid.onPress = { reply }
            model.look()
            advanceTimeBy(5_000)
            assertEquals(trouble, model.study.trouble)
            assertFalse(model.study.looking)
            assertEquals(reads, kid.studies)
        }
        assertEquals(Trouble.WRONG_PASSWORD, model.card().trouble) // so the card asks no more either
        assertEquals(setOf("week:ratio"), model.study.ticked)
        kid.onPress = { Reply.Ok(Outcome("ok")) }
        kid.study = Reply.NoAnswer(sent = true)
        model.look()
        advanceTimeBy(5_000)
        assertEquals(Trouble.NO_ANSWER, model.study.trouble)
    }

    @Test
    fun `tick, look at the preview and add, each sent once`() = test {
        val model = studying(KID, SISTER)
        model.preview() // nothing is ticked
        model.tick("theme:sets")
        model.tick("week:ratio")
        model.opens(false)
        val answer = CompletableDeferred<Reply<Outcome>>()
        kid.onPress = { answer.await() }
        model.preview()
        model.preview()
        runCurrent()
        assertTrue(model.study.trying)
        model.tick("theme:sets") // too late: the preview is about what was ticked
        answer.complete(Reply.Ok(Outcome("ok", preview = PREVIEW)))
        runCurrent()
        val tried = Press.StudyTry("2027-01-11", STUDY.at!!, listOf("theme:sets", "week:ratio"), opens = false)
        assertEquals(Press.StudyAdd(tried, PREVIEW), model.study.offer)
        model.back()
        assertNull(model.study.offer)
        assertEquals(setOf("theme:sets", "week:ratio"), model.study.ticked)
        model.preview()
        runCurrent()
        kid.onPress = { Reply.Ok(Outcome("ok")) }
        model.addStudy()
        model.addStudy()
        assertEquals(Screen.Home, model.screen)
        assertTrue(model.card().pressing)
        runCurrent()
        assertEquals(Notice.Done(Press.StudyAdd(tried, PREVIEW)), model.card().notice)
        assertEquals(listOf(Press.StudyLook, tried, tried, Press.StudyAdd(tried, PREVIEW)), kid.presses)
        assertTrue(sister.presses.isEmpty())
    }

    @Test
    fun `a preview that does not come adds nothing`() = test {
        val model = studying()
        model.tick("theme:ratio")
        val cases = listOf(
            Reply.Ok(Outcome("refused", "why")) to null,
            Reply.Ok(Outcome("ok")) to Trouble.ODD_ANSWER,
            Reply.Ok(Outcome("pending", id = "a")) to Trouble.NO_ANSWER,
            Reply.NoAnswer(sent = true) to Trouble.NO_ANSWER,
        )
        for ((reply, trouble) in cases) {
            kid.onPress = { reply }
            model.preview()
            advanceTimeBy(30_000)
            assertEquals(trouble, model.study.trouble)
            assertEquals(Notice.Refused("why").takeIf { trouble == null }, model.study.refused)
            assertNull(model.study.offer)
            assertFalse(model.study.busy)
            model.addStudy()
        }
        assertEquals(1 + cases.size, kid.presses.size)
    }

    @Test
    fun `removing is one press, and only when no other is on its way`() = test {
        val model = studying()
        val answer = CompletableDeferred<Reply<Outcome>>()
        val task = STUDY.onList.single()
        kid.onPress = { answer.await() }
        model.press(KID.id, Press.Games(15))
        model.removeStudy(task)
        assertTrue(model.screen is Screen.Study)
        answer.complete(Reply.Ok(Outcome("ok")))
        runCurrent()
        model.removeStudy(task)
        runCurrent()
        assertEquals(Screen.Home, model.screen)
        assertEquals(Press.StudyRemove(task, "2027-01-11"), kid.presses.last())
        assertEquals(3, kid.presses.size)
    }

    @Test
    fun `a new list keeps only the ticks it still has`() = test {
        val model = studying()
        model.tick("week:ratio")
        model.tick("theme:sets")
        kid.study = Reply.Ok(STUDY.copy(weeks = STUDY.weeks.drop(2)))
        model.look()
        runCurrent()
        assertEquals(setOf("theme:sets"), model.study.ticked)
    }

    @Test
    fun `a week takes the place of its themes, and ten are the most`() {
        assertEquals(setOf("theme:sets", "week:ratio"), STUDY.tick(setOf("theme:sets", "theme:ratio"), "week:ratio"))
        assertEquals(setOf("theme:sets"), STUDY.tick(setOf("theme:sets", "week:ratio"), "week:ratio"))
        val ten = List(MOST_PICKS - 1) { "theme:$it" }.toSet() + "theme:ratio"
        assertEquals(ten, STUDY.tick(ten, "theme:sets"))
        assertEquals(MOST_PICKS, STUDY.tick(ten, "week:ratio").size) // it takes the place of one
    }

    @Test
    fun `pairing shows the code before it asks for the password`() = test {
        val model = model(*emptyArray())
        model.add()
        model.next()
        assertEquals(DraftError.NO_LABEL, model.draft.error)
        model.change { it.copy(label = " Kid ", address = "http://192.0.2.10") }
        model.next()
        assertEquals(DraftError.BAD_ADDRESS, model.draft.error)
        model.change { it.copy(address = "192.0.2.10") }
        model.next()
        runCurrent()
        assertEquals(Step.CODE, model.draft.step)
        assertEquals("EFEF EFEF EFEF EFEF EFEF", phoneCode(model.draft.pin!!))
        assertEquals(0, kid.reads)
        model.next()
        assertEquals(Step.LOGIN, model.draft.step)
        model.next()
        assertEquals(DraftError.NO_LOGIN, model.draft.error)
        model.change { it.copy(user = "parent", password = "wrong") }
        kid.state = Reply.WrongPassword
        model.next()
        runCurrent()
        assertEquals(DraftError.WRONG_PASSWORD, model.draft.error)
        assertFalse(file.exists())
        kid.state = Reply.Ok(STATE)
        model.next()
        runCurrent()
        assertEquals(Screen.Home, model.screen)
        val saved = store.load()!!.single()
        assertEquals("Kid", saved.label)
        assertEquals(key, saved.pin)
        assertTrue(model.cards.value!!.single().fresh)
    }

    @Test
    fun `the same laptop is not added twice, and nobody there is said`() = test {
        val model = model(KID)
        model.add()
        model.change { it.copy(label = "Other", address = "192.0.2.12") }
        key = KID.pin
        model.next()
        runCurrent()
        assertEquals(DraftError.ALREADY_PAIRED, model.draft.error)
        key = null
        model.next()
        runCurrent()
        assertEquals(DraftError.NO_ANSWER, model.draft.error)
    }

    @Test
    fun `pairing again replaces the key and asks for the password`() = test {
        val model = model(KID)
        model.pairAgain(KID.id)
        assertEquals("", model.draft.password)
        model.next()
        runCurrent()
        model.next()
        model.next()
        assertEquals(DraftError.NO_LOGIN, model.draft.error)
        model.change { it.copy(password = "secret") }
        model.next()
        runCurrent()
        assertEquals(key, store.load()!!.single().pin)
        assertEquals(KID.id, store.load()!!.single().id)
    }

    @Test
    fun `a removed laptop is gone from the file`() = test {
        val model = model()
        model.forget(KID.id)
        runCurrent()
        assertEquals(listOf(SISTER), store.load())
        assertEquals(1, model.cards.value!!.size)
    }

    @Test
    fun `the file is encrypted, and a lost key is said`() = test {
        val model = model()
        assertFalse(model.lost)
        assertFalse("secret" in file.readBytes().decodeToString())
        val other = AppModel(testStore(file), io = main)
        runCurrent()
        assertTrue(other.lost)
        assertEquals(emptyList<Card>(), other.cards.value)
        assertNotNull(store.load())
    }

    @Test
    fun `a laptop with a newer api is not shown as fine`() = test {
        val model = model(KID)
        kid.state = Reply.Ok(STATE.copy(api = API_VERSION + 1))
        model.refresh()
        runCurrent()
        assertEquals(Trouble.TOO_NEW, model.card().trouble)
        assertNull(model.card().state)
    }

    @Test
    fun `a to-do list that is missing, broken or from the future`() {
        fun todo(text: String) = json.decodeFromString<State>(text).todo
        assertNull(todo("{}"))
        assertNull(todo("""{"todo": null}"""))
        assertEquals(
            Todo(holds = true, error = "why"),
            todo("""{"todo": {"holds": true, "error": "why", "tasks": []}}"""),
        )
        assertEquals(
            listOf(
                Task("a", "Tidy up", "postponed"),
                Task("b", "Buy bananas", counts = false, every = listOf("monday")),
            ),
            todo(
                """{"todo": {"holds": false, "error": null, "new": 1, "tasks": [
                {"id": "a", "title": "Tidy up", "state": "postponed", "counts": true, "every": null},
                {"id": "b", "title": "Buy bananas", "state": null, "counts": false, "every": ["monday"]}]}}"""
            )?.tasks,
        )
    }

    @Test
    fun `study tasks of an older, a newer and a waiting laptop`() {
        fun todo(text: String) = json.decodeFromString<Todo>(text)
        assertFalse(todo("""{"tasks": []}""").studyTasks)
        assertTrue(todo("""{"study_tasks": true}""").studyTasks)
        fun study(text: String) = todo("""{"tasks": [{"id": "a", "study": $text}]}""").tasks.single().study
        assertNull(study("null"))
        assertEquals(Progress(), study("""{"closed": null, "total": null, "right": null, "finished": false}"""))
        assertEquals(
            Progress(10, 28, 8),
            study(
                """{"closed": 10, "total": 28, "right": 8, "first": 7, "min_right": 60, "opens": true,
                "finished": false, "enough": false, "at": "2027-01-11T14:05:00", "fault": null,
                "themes": ["ratio"], "next": null}"""
            ),
        )
        assertEquals(StudyList("never"), json.decodeFromString<StudyList>("""{"state": "never", "at": null}"""))
    }

    @Test
    fun `a task that comes back counts from tomorrow only if it is on that list`() {
        val monday = "2027-01-11"
        assertTrue(Task().staysAfter(monday)) // a task that comes once stays until it is approved
        assertTrue(Task(every = listOf("monday", "tuesday")).staysAfter(monday))
        assertFalse(Task(every = listOf("monday")).staysAfter(monday))
        assertTrue(Task(every = listOf("monday")).staysAfter("2027-01-10"))
        assertFalse(Task(every = listOf("monday")).staysAfter("no date"))
    }

    @Test
    fun `addresses`() {
        fun at(text: String) = parseAddress(text)?.authority()
        assertEquals("192.0.2.10", at(" 192.0.2.10 "))
        assertEquals("192.0.2.10", at("https://192.0.2.10:443/d/2027-01-11"))
        assertEquals("kid-laptop.local:8443", at("kid-laptop.local:8443"))
        assertEquals("[2001:db8::1]:8443", at("[2001:db8::1]:8443"))
        for (bad in listOf("", "http://192.0.2.10", "a b", "user@192.0.2.10", "ftp://x", "1.2.3.4:99999")) {
            assertNull(bad, at(bad))
        }
    }

    @Test
    fun `text helpers`() {
        assertEquals("16:23", clock("2027-01-11T16:23:00"))
        assertEquals("16:23", clock("2027-01-11T16:23:00.123456"))
        assertEquals("", clock("soon"))
        assertEquals("16:23", seen("2027-01-11T16:23:00+01:00", "2027-01-11"))
        assertTrue(seen("2027-01-08T16:23:00+01:00", "2027-01-11").run { contains("8") && endsWith(", 16:23") })
        assertEquals("", seen("", "2027-01-11"))
        assertEquals("ab", childText("a\u202E\nb "))
        assertEquals(201, childText("x".repeat(999)).length)
        assertEquals(mapOf("until" to "00:00"), Press.OpenUntil(LocalTime.MIDNIGHT).fields)
        assertFalse("secret" in "$KID ${Card(KID)} ${Draft(password = "secret")}")
    }
}
