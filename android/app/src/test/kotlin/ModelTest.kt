package io.github.nebezpechnoste.familymon

import java.io.File
import java.time.LocalDateTime
import java.time.LocalTime
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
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
    private var key: String? = "ef".repeat(32)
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
            keyAt = { key },
            io = main,
            now = { clock },
        )
        runCurrent()
        return model
    }

    private fun AppModel.card(id: String = KID.id) = cards.value!!.first { it.laptop.id == id }

    private val AppModel.draft get() = (screen as Screen.Edit).draft

    private fun test(body: suspend TestScope.() -> Unit) = runTest(main, testBody = body)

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
        assertEquals("ab", childText("a\u202E\nb "))
        assertEquals(201, childText("x".repeat(999)).length)
        assertEquals(mapOf("until" to "00:00"), Press.OpenUntil(LocalTime.MIDNIGHT).fields)
        assertFalse("secret" in "$KID ${Card(KID)} ${Draft(password = "secret")}")
    }
}
