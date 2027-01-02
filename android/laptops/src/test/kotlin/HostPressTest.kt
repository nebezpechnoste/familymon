package io.github.nebezpechnoste.familymon

import androidx.lifecycle.viewModelScope
import java.io.File
import java.time.LocalDateTime
import java.time.LocalTime
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.cancel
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
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/** A press from a host's own screen: what it knows before, and what it hears afterwards. */
@OptIn(ExperimentalCoroutinesApi::class)
@RunWith(RobolectricTestRunner::class)
class HostPressTest {
    @get:Rule
    val folder = TemporaryFolder()

    private val main = StandardTestDispatcher()
    private val kid = FakeDashboard()
    private var clock = LocalDateTime.of(2027, 1, 11, 15, 20) // the parent is in another time zone
    private lateinit var model: AppModel
    private val laptops by lazy { Laptops(null, Network.ALLOWED, {}, model) }

    @Before
    fun before() = Dispatchers.setMain(main)

    @After
    fun after() = Dispatchers.resetMain()

    private fun test(body: suspend TestScope.() -> Unit) = runTest(main) {
        val store = testStore(File(folder.root, "laptops")).apply { save(listOf(KID)) }
        model = AppModel(store, connect = { _, _ -> kid }, io = main, now = { clock })
        runCurrent()
        laptop(STATE)
        body()
    }

    private val card get() = model.cards.value!!.single()

    /** The laptop says this now, and the app has heard it. */
    private fun TestScope.laptop(state: State) {
        kid.state = Reply.Ok(state)
        model.refresh()
        runCurrent()
    }

    private fun at(hour: Int, minute: Int = 0) = LocalDateTime.of(2027, 1, 11, hour, minute)

    private fun plan(press: LaptopPress) = laptops.plan(KID.pin, press)!!

    private fun TestScope.send(planned: PlannedPress): PressResult? {
        val result = async { laptops.send(planned) }
        runCurrent()
        return if (result.isCompleted) result.getCompleted() else null
    }

    private fun routine(name: String, end: String = "2027-01-11T17:00:00", pending: Boolean = false) =
        Routine(name, name, "2027-01-11T16:00:00", end, pending = pending)

    @Test
    fun `what the laptop says before a press`() {
        fun facts(limits: Limits?, routine: Routine? = null) =
            STATE.copy(limits = limits, routine = routine).facts()!!
        val closed = Limits(openNow = false)
        assertEquals("2027-01-11T16:20:05+01:00", "${facts(null).clock}")
        assertEquals(
            listOf(
                LaptopOpen.NOT_KNOWN to null, LaptopOpen.OPEN to at(21), LaptopOpen.OPEN to at(0).plusDays(1),
                LaptopOpen.OPEN to null, LaptopOpen.NOT_KNOWN to null, LaptopOpen.CLOSED to null,
                LaptopOpen.CLOSED_BY_HAND to null, LaptopOpen.CLOSED to null, LaptopOpen.TIME_USED_UP to null,
            ),
            listOf(
                facts(null), facts(Limits(openUntil = "21:00")), facts(Limits(openUntil = "24:00")),
                facts(Limits()), facts(closed), facts(closed.copy(staysClosed = "hours")),
                facts(closed, routine(BREAK)), facts(closed.copy(staysClosed = CLOSED_TODAY), routine(BEDTIME)),
                facts(closed.copy(staysClosed = TIME_USED_UP)),
            ).map { it.open to it.openUntil },
        )
        val night = Routine(FREE, end = "2027-01-12T00:00:00", restOfDay = true)
        assertEquals(
            ByHand(PressKind.BREAK, at(17), ByHand(PressKind.FREE_TIME, at(0).plusDays(1))),
            facts(null, routine(BREAK, pending = true).copy(then = night)).byHand,
        )
        assertEquals(ByHand(null, null), facts(null, Routine("something new")).byHand)
        assertNull("a laptop without a clock takes no press from here", STATE.copy(now = "").facts())
        val older = STATE.copy(control = Control(enabled = true), limits = closed, routine = routine(BEDTIME)).facts()!!
        assertEquals("it does not say whether its hours close it too", LaptopOpen.CLOSED to false, older.open to older.opensForSchool)
        assertTrue(facts(null).opensForSchool)
    }

    @Test
    fun `a laptop that takes no presses is not asked about`() = test {
        val planned = plan(LaptopPress.EndBreak)
        assertTrue(card.state!!.facts()!!.takesPresses)
        laptop(STATE.copy(control = Control(whyNot = "not from here")))
        assertNull(laptops.plan(KID.pin, LaptopPress.EndBreak))
        val facts = card.state!!.facts()!!
        assertEquals(false to "not from here", facts.takesPresses to facts.whyNot)
        kid.onPress = { Reply.Refused("not from here") }
        assertEquals("when it was planned before", PressResult.Refused("not from here"), send(planned))
    }

    @Test
    fun `a time is one of the laptop's day`() = test {
        fun sent(until: LocalDateTime) =
            listOf(LaptopPress.SchoolTime(until), LaptopPress.Break(until)).map { laptops.plan(KID.pin, it)?.press?.until }
        fun both(time: LocalTime?) = listOf(time, time)
        assertEquals(both(LocalTime.of(17, 20)), sent(at(17, 20).plusSeconds(5)))
        assertEquals("the latest end there is", both(LocalTime.of(23, 59)), sent(at(0).plusDays(1)))
        assertEquals(both(LocalTime.of(23, 59)), sent(at(23, 59)))
        for (no in listOf(at(0), at(16), at(16, 20), at(0, 1).plusDays(1), at(17).minusDays(1))) {
            assertEquals("$no", both(null), sent(no))
        }
        laptop(STATE.copy(now = "2027-01-11T23:59:20+01:00"))
        assertEquals("nothing is left of the day", both(null), sent(at(0).plusDays(1)))
        laptop(STATE.copy(now = ""))
        assertEquals(both(null), sent(at(17)))
    }

    @Test
    fun `only a laptop that answers has something to say yes to`() = test {
        assertNull(laptops.plan(SISTER.pin, LaptopPress.EndBreak))
        clock = clock.plusSeconds(26)
        assertNull(laptops.plan(KID.pin, LaptopPress.EndBreak))
        laptop(STATE)
        plan(LaptopPress.EndBreak)
        kid.state = Reply.NoAnswer(false)
        model.refresh()
        runCurrent()
        assertNull(laptops.plan(KID.pin, LaptopPress.EndBreak))
    }

    @Test
    fun `the question is the one that the card would ask`() = test {
        val end = at(17)
        fun asked() = listOf(
            LaptopPress.SchoolTime(end), LaptopPress.Break(end), LaptopPress.EndBreak, LaptopPress.BackToSchedule,
        ).map { plan(it).request }
        fun requests(breakGives: Boolean) = listOf(
            PressRequest("Kid", PressKind.SCHOOL_TIME, true), PressRequest("Kid", PressKind.BREAK, breakGives),
            PressRequest("Kid", PressKind.END_BREAK, true), PressRequest("Kid", PressKind.BACK_TO_SCHEDULE, true),
        )
        assertEquals(requests(breakGives = false), asked())
        laptop(STATE.copy(routine = routine(BREAK)))
        assertEquals(requests(breakGives = true), asked())
        laptop(STATE)
        kid.onPress = { Reply.NoAnswer(sent = true) }
        send(plan(LaptopPress.Break(end)))
        assertEquals("nobody knows what the last one did", requests(breakGives = true), asked())
        assertTrue(kid.presses.size == 1)
    }

    @Test
    fun `every outcome is told apart, and the card says the same`() = test {
        val press = Press.Switch(BREAK, LocalTime.of(17, 0))
        val cases = listOf(
            Triple(Reply.Ok(Outcome("ok")), PressResult.Done, Notice.Done(press)),
            Triple(Reply.Ok(Outcome("refused", "why")), PressResult.Refused("why"), Notice.Refused("why")),
            Triple(Reply.Ok(Outcome("timeout")), PressResult.NothingHappened, Notice.NothingHappened),
            Triple(Reply.Ok(Outcome("pending", id = "a")), PressResult.StillWorking, Notice.StillWorking(press, "a")),
            Triple(Reply.Ok(Outcome("something new")), PressResult.NotKnown, Notice.NotKnown),
            Triple(Reply.Refused("not from here"), PressResult.Refused("not from here"), Notice.Refused("not from here")),
            Triple(Reply.NoAnswer(sent = true), PressResult.NotKnown, Notice.NotKnown),
            Triple(Reply.NoAnswer(sent = false), PressResult.NothingHappened, Notice.NothingHappened),
            Triple(Reply.WrongKey, PressResult.NothingHappened, Notice.NothingHappened),
        )
        for ((reply, result, notice) in cases) {
            laptop(STATE)
            kid.presses.clear()
            kid.onPress = { reply }
            assertEquals(result, send(plan(LaptopPress.Break(at(17)))))
            assertEquals(notice, card.notice)
            assertFalse(card.pressing)
            assertEquals(listOf<Press>(press), kid.presses)
        }
    }

    @Test
    fun `a pending press that is ready at the next look is told as it ended`() = test {
        kid.onPress = {
            kid.state = Reply.Ok(STATE.copy(lastRequest = LastRequest("a", false, "why")))
            Reply.Ok(Outcome("pending", id = "a"))
        }
        assertEquals(PressResult.Refused("why"), send(plan(LaptopPress.EndBreak)))
    }

    @Test
    fun `one yes sends it once, also when the screen that waits is gone`() = test {
        val answer = CompletableDeferred<Reply<Outcome>>()
        kid.onPress = { answer.await() }
        val planned = plan(LaptopPress.SchoolTime(at(17, 20)))
        val screen = launch { laptops.send(planned) }
        runCurrent()
        assertTrue(card.pressing)
        model.press(KID.id, Press.Switch(FREE)) // a tap on the card meanwhile
        assertEquals("nor does another press of the host go out", PressResult.NothingHappened, send(plan(LaptopPress.EndBreak)))
        screen.cancel() // the phone is turned
        assertNull(send(planned))
        answer.complete(Reply.Ok(Outcome("ok")))
        assertEquals(PressResult.Done, send(planned))
        assertEquals(listOf<Press>(Press.Switch(SCHOOL, LocalTime.of(17, 20))), kid.presses)
        advanceTimeBy(20_000)
        assertNull(card.notice)
        assertEquals(PressResult.Done, send(planned))
        assertEquals(1, kid.presses.size)
    }

    @Test
    fun `it is read first, and a laptop that does not answer gets nothing`() = test {
        for (reply in listOf(Reply.NoAnswer(sent = true), Reply.WrongPassword, Reply.WrongKey)) {
            laptop(STATE)
            val planned = plan(LaptopPress.Break(at(17)))
            kid.state = reply
            assertEquals(PressResult.NothingHappened, send(planned))
            assertEquals(Notice.NothingHappened, card.notice)
            assertFalse(card.pressing || card.undecided)
            kid.state = Reply.Ok(STATE)
            model.edit(KID.id) // after a refused password it is asked again only with one typed anew
            model.change { it.copy(password = "typed") }
            model.next()
            runCurrent()
        }
        assertTrue(kid.presses.isEmpty())
    }

    /** What the other parent or the time has done between the question and the yes. */
    @Test
    fun `what would give more than the yes was for is not sent`() = test {
        val bedtime = STATE.copy(routine = routine(BEDTIME, "2027-01-12T00:00:00"))
        val short = STATE.copy(routine = routine(BREAK))
        val long = STATE.copy(routine = routine(BREAK, "2027-01-11T20:00:00"))
        val closed = STATE.copy(limits = Limits(openNow = false, staysClosed = CLOSED_TODAY))
        val school = LaptopPress.SchoolTime(at(22))
        val cases = listOf(
            Triple(LaptopPress.Break(at(17)), STATE, long),
            Triple(LaptopPress.Break(at(17)), STATE, bedtime),
            Triple(LaptopPress.Break(at(18)), short, long),
            Triple(LaptopPress.EndBreak, short, long),
            Triple(LaptopPress.EndBreak, short, STATE),
            Triple(LaptopPress.BackToSchedule, STATE.copy(routine = routine(SCHOOL)), bedtime),
            Triple(school, STATE, bedtime),
            Triple(school, STATE, closed),
            Triple(school, STATE, STATE.copy(limits = Limits(openUntil = "19:00"))),
            Triple(school, STATE, STATE.copy(limits = null)),
            // The end is over, or the day, and the same time tomorrow was never meant.
            Triple(LaptopPress.Break(at(17)), STATE, STATE.copy(now = "2027-01-11T17:00:10+01:00")),
            Triple(school, STATE, STATE.copy(now = "2027-01-12T00:00:10+01:00", date = "2027-01-12")),
        )
        for ((press, seen, now) in cases) {
            laptop(seen)
            val planned = plan(press)
            kid.state = Reply.Ok(now)
            assertEquals("$press, $now", PressResult.Changed, send(planned))
            assertEquals("the card has the new state", now, card.state)
            assertFalse(card.pressing)
            assertNull(card.notice)
            assertEquals("the same yes never sends it", PressResult.Changed, send(planned))
        }
        assertTrue(kid.presses.isEmpty())
    }

    @Test
    fun `what has nothing to do with the yes does not stop it`() = test {
        val limits = STATE.limits!!
        val notice = STATE.copy(routine = routine(BREAK, pending = true), limits = limits.copy(openUntil = "16:22"))
        val locked = STATE.copy(routine = routine(BREAK), limits = Limits(openNow = false))
        val later = STATE.copy(now = "2027-01-11T16:20:40+01:00", block = Block(up = true), secondsPerCategory = emptyMap())
        val cases = listOf(
            Triple(LaptopPress.Break(at(17)), STATE, later.copy(limits = null)),
            Triple(LaptopPress.SchoolTime(at(17)), STATE, later.copy(limits = limits.copy(gamesLeftSeconds = 60.0))),
            Triple(LaptopPress.EndBreak, notice, locked),
        )
        for ((press, seen, now) in cases) {
            laptop(seen)
            val planned = plan(press)
            kid.state = Reply.Ok(now)
            assertEquals("$press", PressResult.Done, send(planned))
        }
        assertEquals(cases.size, kid.presses.size)
    }

    @Test
    fun `a press that was not sent leaves the card waiting for the one before`() = test {
        kid.onPress = { Reply.Ok(Outcome("pending", id = "a")) }
        assertEquals(PressResult.StillWorking, send(plan(LaptopPress.Break(at(17)))))
        val waiting = card
        val planned = plan(LaptopPress.BackToSchedule)
        kid.state = Reply.Ok(STATE.copy(routine = routine(BEDTIME)))
        assertEquals(PressResult.Changed, send(planned))
        assertEquals(waiting.notice to waiting.press, card.notice to card.press)
        laptop(STATE.copy(lastRequest = LastRequest("a", ok = true)))
        assertEquals(Notice.Done(waiting.press!!), card.notice)
        assertFalse(card.undecided)
    }

    @Test
    fun `a laptop that misses one look does not make the card forget the press before`() = test {
        for (open in listOf(Reply.Ok(Outcome("pending", id = "a")), Reply.NoAnswer(sent = true))) {
            laptop(STATE)
            kid.onPress = { open }
            send(plan(LaptopPress.Break(at(17))))
            val waiting = card
            val planned = plan(LaptopPress.BackToSchedule)
            kid.state = Reply.NoAnswer(sent = false)
            assertEquals(PressResult.NothingHappened, send(planned))
            assertEquals(waiting.notice to waiting.press, card.notice to card.press)
            assertTrue(card.undecided && !card.pressing)
        }
        kid.onPress = { Reply.Ok(Outcome("pending", id = "b")) }
        laptop(STATE)
        send(plan(LaptopPress.Break(at(17))))
        laptop(STATE.copy(lastRequest = LastRequest("b", ok = true)))
        assertEquals(Notice.Done(card.press!!), card.notice)
        assertFalse(card.undecided)
    }

    @Test
    fun `what the look before says of an earlier press counts already`() = test {
        fun TestScope.pending() {
            laptop(STATE)
            kid.onPress = { Reply.Ok(Outcome("pending", id = "a")) }
            model.press(KID.id, Press.Switch(BEDTIME))
            runCurrent()
            assertTrue(card.undecided)
            kid.state = Reply.Ok(STATE.copy(lastRequest = LastRequest("a", false, "why")))
        }
        val before = plan(LaptopPress.Break(at(17)))
        pending()
        kid.onPress = { Reply.Ok(Outcome("refused", "no")) }
        assertEquals("nothing is open any more", PressResult.Refused("no"), send(before))
        assertFalse(card.undecided)
        pending()
        val after = plan(LaptopPress.Break(at(17)))
        kid.onPress = { Reply.Ok(Outcome("refused", "no")) }
        assertEquals(PressResult.Refused("no"), send(after))
        assertFalse(card.undecided)
    }

    @Test
    fun `the same press twice is two`() = test {
        kid.onPress = { Reply.NoAnswer(sent = true) }
        model.press(KID.id, Press.Switch(BEDTIME))
        runCurrent()
        val planned = plan(LaptopPress.SchoolTime(at(22)))
        model.press(KID.id, Press.Switch(BEDTIME))
        runCurrent()
        assertEquals(PressResult.Changed, send(planned))
        val again = plan(LaptopPress.SchoolTime(at(22)))
        kid.onPress = { Reply.Ok(Outcome("refused", "no")) }
        model.press(KID.id, Press.Switch(FREE)) // it changes nothing of what the yes was for
        runCurrent()
        assertTrue(card.undecided)
        kid.onPress = { Reply.Ok(Outcome("ok")) }
        assertEquals(PressResult.Done, send(again))
    }

    @Test
    fun `a laptop typed anew during the look gets nothing, and its card knows of nothing`() = test {
        kid.onPress = { Reply.Ok(Outcome("pending", id = "a")) }
        for (password in listOf("typed", "secret")) {
            model.edit(KID.id)
            model.change { it.copy(password = "secret") }
            model.next()
            runCurrent()
            val look = CompletableDeferred<Unit>()
            kid.onState = { look.await() }
            val planned = plan(LaptopPress.Break(at(17)))
            assertNull(send(planned))
            assertTrue(card.pressing)
            model.edit(KID.id)
            model.change { it.copy(password = password) }
            model.next()
            kid.onState = {}
            look.complete(Unit)
            runCurrent()
            assertEquals(PressResult.NothingHappened, send(planned))
            assertEquals(Card(card.laptop, card.state, card.readAt), card)
        }
        assertTrue(kid.presses.isEmpty())
    }

    @Test
    fun `a look from before the laptop was typed anew is not taken for the next one`() = test {
        val look = CompletableDeferred<Unit>()
        kid.onState = { look.await() }
        val old = plan(LaptopPress.Break(at(17)))
        assertNull(send(old))
        // Paired again: that reads past the look which hangs.
        model.edit(KID.id)
        model.change { it.copy(password = "secret") }
        kid.onState = {}
        model.next()
        runCurrent()
        val new = LaptopPress.SchoolTime(at(18))
        val planned = card.copy(state = STATE, readAt = clock).plan(new, clock)!!
        assertNull(send(planned))
        look.complete(Unit)
        runCurrent()
        assertEquals(PressResult.NothingHappened to PressResult.Done, send(old) to send(planned))
        assertEquals(listOf<Press>(Press.Switch(SCHOOL, LocalTime.of(18, 0))), kid.presses)
    }

    @Test
    fun `another name during the look does not leave the card busy`() = test {
        val look = CompletableDeferred<Unit>()
        kid.onState = { look.await() }
        val planned = plan(LaptopPress.Break(at(17)))
        assertNull(send(planned))
        model.edit(KID.id)
        model.change { it.copy(label = "Other") }
        model.next()
        kid.onState = {}
        look.complete(Unit)
        runCurrent()
        assertEquals(PressResult.NothingHappened, send(planned))
        assertFalse(card.pressing)
    }

    @Test
    fun `a good notice goes, also when it came while nothing was sent`() = test {
        kid.onPress = { Reply.Ok(Outcome("pending", id = "a")) }
        send(plan(LaptopPress.Break(at(17))))
        val planned = plan(LaptopPress.BackToSchedule)
        kid.state = Reply.Ok(STATE.copy(routine = routine(BEDTIME), lastRequest = LastRequest("a", ok = true)))
        assertEquals(PressResult.Changed, send(planned))
        assertTrue(card.notice!!.good)
        advanceTimeBy(20_000)
        assertNull(card.notice)
    }

    @Test
    fun `a good notice goes, also when the laptop was ready only at the next look`() = test {
        kid.onPress = {
            kid.state = Reply.Ok(STATE.copy(lastRequest = LastRequest("a", ok = true)))
            Reply.Ok(Outcome("pending", id = "a"))
        }
        assertEquals(PressResult.Done, send(plan(LaptopPress.EndBreak)))
        assertTrue(card.notice!!.good)
        advanceTimeBy(20_000)
        assertNull(card.notice)
    }

    @Test
    fun `a press from the card of which nobody knows stops the one that was planned before`() = test {
        val planned = plan(LaptopPress.SchoolTime(at(22)))
        kid.onPress = { Reply.Ok(Outcome("pending", id = "a")) }
        model.press(KID.id, Press.Switch(BEDTIME))
        runCurrent()
        assertEquals("the laptop would do the bedtime first", PressResult.Changed, send(planned))
        assertEquals(Notice.StillWorking(Press.Switch(BEDTIME), "a"), card.notice)
        kid.onPress = { Reply.Ok(Outcome("ok")) }
        assertEquals("a yes from after it covers it", PressResult.Done, send(plan(LaptopPress.SchoolTime(at(22)))))
        assertEquals(2, kid.presses.size)
    }

    @Test
    fun `when the app is closed meanwhile, it says only what is sure`() = test {
        val planned = plan(LaptopPress.Break(at(17)))
        kid.onPress = { awaitCancellation() }
        assertNull(send(planned))
        model.viewModelScope.cancel()
        assertEquals(PressResult.NotKnown, send(planned))
        assertEquals(1, kid.presses.size)
    }

    @Test
    fun `closed before it was sent, nothing happened`() = test {
        val planned = plan(LaptopPress.Break(at(17)))
        kid.onState = { awaitCancellation() }
        assertNull(send(planned))
        model.viewModelScope.cancel()
        assertEquals(PressResult.NothingHappened, send(planned))
        assertTrue(kid.presses.isEmpty())
    }
}
