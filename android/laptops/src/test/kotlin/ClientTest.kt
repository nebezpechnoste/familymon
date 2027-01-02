package io.github.nebezpechnoste.familymon

import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.net.InetSocketAddress
import java.net.Proxy
import java.net.ProxySelector
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketAddress
import java.net.URI
import java.time.LocalDate
import java.time.LocalTime
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.async
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.SocketEffect
import okhttp3.Credentials
import okhttp3.HttpUrl
import okhttp3.Protocol
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/** The connection itself, against a real TLS server whose certificate names another host. */
@RunWith(RobolectricTestRunner::class)
class ClientTest {
    private val held = HeldCertificate.Builder().ecdsa256().commonName("familymon dashboard").build()
    private val pin = keyHash(held.certificate)
    private val server = MockWebServer()

    @Before
    fun start() {
        server.useHttps(HandshakeCertificates.Builder().heldCertificate(held).build().sslSocketFactory())
        server.protocols = listOf(Protocol.HTTP_1_1) // like the dashboard
        server.start()
    }

    @After
    fun stop() = server.close()

    private val base: HttpUrl get() = parseAddress("127.0.0.1:${server.port}")!!

    private fun client(pin: String = this.pin, at: HttpUrl = base) =
        LaptopClient(at, KID.copy(pin = pin, password = "pässword"))

    private fun answer(code: Int = 200, body: String = "{}") =
        server.enqueue(MockResponse.Builder().code(code).body(body).build())

    private fun away(line: AwayLine, key: String = pin) =
        LaptopClient(parseAddress("guard.example.org:8443")!!, KID.copy(pin = key), line)

    private fun toServer(closed: () -> Unit = {}): AwayStream {
        val socket = Socket(Proxy.NO_PROXY).apply { connect(InetSocketAddress(LOOPBACK, server.port), 2000) }
        return object : AwayStream {
            override val input = socket.getInputStream()
            override val output = socket.getOutputStream().buffered()
            override fun close() {
                socket.close()
                closed()
            }
        }
    }

    private suspend fun noLineThreads() = withTimeout(5000) {
        while (Thread.getAllStackTraces().keys.any { it.name.startsWith("familymon away ") }) delay(10)
    }

    @Test
    fun `the line carries pinned TLS and uses no proxy or home address`() = runBlocking {
        val original = ProxySelector.getDefault()
        val proxies = AtomicInteger()
        ProxySelector.setDefault(object : ProxySelector() {
            override fun select(uri: URI): List<Proxy> {
                proxies.incrementAndGet()
                return listOf(Proxy(Proxy.Type.HTTP, InetSocketAddress(LOOPBACK, 1)))
            }
            override fun connectFailed(uri: URI, address: SocketAddress, error: IOException) = Unit
        })
        try {
            val opens = mutableListOf<String>()
            val line = AwayLine { key -> opens += key; toServer() }
            answer(body = """{"outcome": "ok"}""")
            assertEquals(Reply.Ok(Outcome("ok")), away(line).press(Press.Games(15)))
            val request = server.takeRequest(2, TimeUnit.SECONDS)!!
            assertEquals("games=15", request.body?.utf8())
            assertEquals("https://guard.example.org:8443", request.headers["Origin"])
            assertEquals(Credentials.basic("parent", "secret"), request.headers["Authorization"])
            val wrong = "00".repeat(32)
            assertEquals(Reply.WrongKey, away(line, wrong).state())
            assertEquals(listOf(pin, wrong), opens)
            assertEquals(1, server.requestCount)
            assertEquals(0, proxies.get())
            noLineThreads()
        } finally {
            ProxySelector.setDefault(original)
        }
    }

    @Test
    fun `connections close after a hundred calls, including failures and lost answers`() = runBlocking {
        val closed = AtomicInteger()
        val client = away(AwayLine { toServer { closed.incrementAndGet() } })
        repeat(96) {
            answer(body = CONTRACT)
            assertTrue(client.state() is Reply.Ok)
        }
        assertEquals(Reply.NoAnswer(false), away(AwayLine { throw IOException() }).state())
        server.enqueue(MockResponse.Builder().code(303).addHeader("Location", "/api/day").build())
        answer(503)
        assertEquals(Reply.Refused(null), client.press(Press.Games(15)))
        assertEquals(97, server.requestCount)
        assertTrue(client.state() is Reply.Refused)
        server.enqueue(MockResponse.Builder().onResponseStart(SocketEffect.CloseSocket()).build())
        assertEquals(Reply.NoAnswer(true), client.press(Press.Games(15)))
        assertEquals(99, server.requestCount)
        noLineThreads()
        assertEquals(99, closed.get())
    }

    @Test
    fun `cancelling opening interrupts it and closes a late stream`() = runBlocking {
        val started = CountDownLatch(1)
        val interrupted = CountDownLatch(1)
        val finish = CountDownLatch(1)
        val closed = AtomicInteger()
        val client = away(AwayLine {
            started.countDown()
            try {
                CountDownLatch(1).await()
            } catch (_: InterruptedException) {
                interrupted.countDown()
            }
            check(finish.await(5, TimeUnit.SECONDS))
            toServer { closed.incrementAndGet() }
        })
        val request = async { client.state() }
        try {
            withTimeout(5000) { while (started.count != 0L) delay(10) }
            request.cancelAndJoin()
            assertTrue(interrupted.await(2, TimeUnit.SECONDS))
        } finally {
            finish.countDown()
        }
        noLineThreads()
        assertEquals(1, closed.get())
        assertEquals(0, server.requestCount)
    }

    /** A line that reads and writes nothing until it is closed. */
    private class Stalled : AwayStream {
        val blocked = CountDownLatch(2)
        val closed = CountDownLatch(1)
        override val input = object : InputStream() {
            override fun read(): Int {
                blocked.countDown()
                closed.await()
                return -1
            }
        }
        override val output = object : OutputStream() {
            override fun write(b: Int) {
                blocked.countDown()
                closed.await()
                throw IOException()
            }
        }
        override fun close() = closed.countDown()
    }

    @Test
    fun `cancelling a line wakes both blocked copies and leaves a concurrent call alone`() = runBlocking {
        val stalled = Stalled()
        val opens = AtomicInteger()
        val client = away(AwayLine { if (opens.getAndIncrement() == 0) stalled else toServer() })
        val request = async { client.state() }
        withTimeout(5000) { while (stalled.blocked.count != 0L) delay(10) }
        answer(body = CONTRACT)
        assertTrue(client.state() is Reply.Ok)
        request.cancelAndJoin()
        assertTrue(stalled.closed.await(2, TimeUnit.SECONDS))
        noLineThreads()
        assertEquals(1, server.requestCount)
    }

    @Test
    fun `cancelling after a press leaves closes its line without retrying`() = runBlocking {
        val closed = AtomicInteger()
        val client = away(AwayLine { toServer { closed.incrementAndGet() } })
        server.enqueue(MockResponse.Builder().onResponseStart(SocketEffect.Stall).build())
        val request = async { client.press(Press.Games(15)) }
        withTimeout(5000) { while (server.requestCount == 0) delay(10) }
        request.cancelAndJoin()
        noLineThreads()
        assertEquals(1, closed.get())
        assertEquals(1, server.requestCount)
    }

    @Test
    fun `opening and TLS share one twelve second deadline`() = runBlocking {
        val stalled = Stalled()
        val interrupted = CountDownLatch(1)
        val started = System.nanoTime()
        val hanging = async {
            away(AwayLine {
                try {
                    CountDownLatch(1).await()
                    throw IOException()
                } catch (_: InterruptedException) {
                    interrupted.countDown()
                    throw IOException()
                }
            }).state()
        }
        val handshaking = async { away(AwayLine { Thread.sleep(7000); stalled }).state() }
        withTimeout(16_000) {
            assertEquals(Reply.NoAnswer(false), hanging.await())
            assertEquals(Reply.NoAnswer(false), handshaking.await())
        }
        assertTrue(TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started) >= 11_500)
        assertEquals(0L, stalled.blocked.count)
        assertEquals(0L, stalled.closed.count)
        assertEquals(0L, interrupted.count)
        noLineThreads()
    }

    @Test
    fun `the right key is enough, whatever name the certificate has`() = runBlocking {
        answer(body = CONTRACT)
        val state = (client().state() as Reply.Ok).value
        assertEquals("break", state.routine?.active)
        assertEquals("free", state.routine?.then?.active)
        assertEquals(true, state.routine?.pending)
        assertEquals("2027-01-11T16:20:05+01:00", "${state.clock()}")
        assertEquals(1500.0, state.limits?.gamesLeftSeconds)
        assertNull(state.limits?.timeLeftSeconds)
        assertNull(state.block.subject)
        assertEquals(30, state.extra.gamesMinutesGiven)
        assertEquals(YouTube(byHand = "allow"), state.youtube)
        val dishes = Task("3f9c", "Empty the dishwasher", CLAIMED, every = listOf("monday", "tuesday"))
        assertEquals(Todo(tasks = listOf(dishes)), state.todo)
        assertEquals(LastRequest("9f1c", ok = true), state.lastRequest)
        assertEquals(0, state.captureProblems["capture_tamper"])
        assertEquals("Maths", state.conflicts.single().subject)
        assertEquals(Programs(listOf(Program("sonic"))), state.programs)
        val asked = server.takeRequest()
        assertEquals("/api/state", asked.target)
        assertEquals(Credentials.basic("parent", "pässword", Charsets.UTF_8), asked.headers["Authorization"])
    }

    @Test
    fun `another key gets no request and no password`() = runBlocking {
        answer()
        answer()
        val wrong = client(pin = "00".repeat(32))
        assertEquals(Reply.WrongKey, wrong.state())
        assertEquals(Reply.WrongKey, wrong.press(Press.Games(15)))
        assertNull(server.takeRequest(300, TimeUnit.MILLISECONDS))
    }

    @Test
    fun `reading the key for pairing sends nothing`() = runBlocking {
        answer()
        assertEquals(pin, readKey(base))
        assertNull(server.takeRequest(300, TimeUnit.MILLISECONDS))
        assertEquals(24, phoneCode(pin).length)
    }

    @Test
    fun `no key where nobody listens`() = runBlocking {
        val port = ServerSocket(0).use { it.localPort }
        assertNull(readKey(parseAddress("127.0.0.1:$port")!!))
        assertEquals(Reply.NoAnswer(sent = false), client(at = parseAddress("127.0.0.1:$port")!!).state())
    }

    @Test
    fun `answers that are not a state`() = runBlocking {
        answer(401)
        assertEquals(Reply.WrongPassword, client().state())
        answer(429)
        assertEquals(Reply.TooManyTries, client().state())
        answer(404)
        assertEquals(Reply.TooOld, client().state())
        answer(body = "<html>")
        assertEquals(Reply.Refused(null), client().state())
        answer(503, """{"detail": "this install takes no routine requests"}""")
        assertEquals(
            Reply.Refused("this install takes no routine requests"),
            client().press(Press.Switch(FREE)),
        )
        answer(422, """{"detail": [{"msg": "x"}]}""")
        assertEquals(Reply.Refused(null), client().press(Press.Switch(FREE)))
    }

    @Test
    fun `a redirect is not followed`() = runBlocking {
        server.enqueue(MockResponse.Builder().code(303).addHeader("Location", "/api/day").build())
        answer()
        assertEquals(Reply.Refused(null), client().press(Press.Switch(FREE)))
        assertEquals(1, server.requestCount)
    }

    @Test
    fun `a server asking for an immediate retry gets one press on either way`() = runBlocking {
        for (client in listOf(client(), away(AwayLine { toServer() }))) {
            val before = server.requestCount
            server.enqueue(MockResponse.Builder().code(503).addHeader("Retry-After", "0").build())
            assertEquals(Reply.Refused(null), client.press(Press.Games(15)))
            assertEquals(before + 1, server.requestCount)
        }
        noLineThreads()
    }

    @Test
    fun `a press is a form with an origin`() = runBlocking {
        answer(body = """{"id": "9f1c", "outcome": "refused", "error": "no"}""")
        val got = client().press(Press.Switch(BREAK, LocalTime.of(17, 5)))
        assertEquals(Reply.Ok(Outcome("refused", "no", "9f1c")), got)
        val asked = server.takeRequest()
        assertEquals("POST", asked.method)
        assertEquals("/routine", asked.target)
        assertEquals("https://" + asked.headers["Host"], asked.headers["Origin"])
        assertEquals("application/json", asked.headers["Accept"])
        assertEquals("routine=break&until=17%3A05", asked.body?.utf8())
        answer()
        client().press(Press.Games(30))
        assertEquals("games=30", server.takeRequest().body?.utf8())
        answer()
        client().press(Press.Approve(Task("3f9c", "Tidy up"), "2027-01-11", on = true))
        val approved = server.takeRequest()
        assertEquals("/todo", approved.target)
        assertEquals("todo=approve&task=3f9c&day=2027-01-11", approved.body?.utf8())
    }

    @Test
    fun `what there is to choose from`() = runBlocking {
        answer(body = STUDY_CONTRACT)
        val list = (client().study() as Reply.Ok).value
        assertEquals("/api/study", server.takeRequest().target)
        assertEquals("2027-01-04T18:05:00+01:00", list.at)
        assertEquals(0, list.missing)
        val theme = StudyTheme("Ratio and proportion", 0, 14, 0, whyNot = "already on the list")
        assertEquals(StudyWeek("Week 3", "maths", 10, 28, 8, "week:ratio", themes = listOf(theme)), list.weeks.single())
        assertEquals(StudyTask("ab12", "Finish Week 3", 10, 28, 8), list.onList.single())
        answer(404)
        assertEquals(Reply.TooOld, client().study())
    }

    @Test
    fun `the four presses for study tasks`() = runBlocking {
        fun sent() = server.takeRequest().let { it.target to it.body?.utf8() }
        answer()
        client().press(Press.StudyLook)
        assertEquals("/study" to "study=look", sent())
        answer(
            body = """{"id": "9f1c", "outcome": "ok", "error": null, "preview": {"tasks": [
                {"title": "Finish Week 3", "themes": 2, "total": 28, "left": 18, "right": 8}],
                "counts_from": "2027-01-04", "opens": true, "min_right": 60, "missing": 0,
                "blocked": false, "enforced": true}}"""
        )
        val tried = Press.StudyTry("2027-01-04", "2027-01-04T18:05:00+01:00", listOf("week:ratio", "theme:sets"), true)
        val preview = (client().press(tried) as Reply.Ok).value.preview!!
        assertEquals(PREVIEW.copy(countsFrom = "2027-01-04"), preview)
        val fields = "day=2027-01-04&list=2027-01-04T18%3A05%3A00%2B01%3A00&picks=week%3Aratio%2Ctheme%3Asets"
        assertEquals("/study" to "study=try&$fields&opens=1", sent())
        answer()
        client().press(Press.StudyAdd(tried.copy(opens = false), preview))
        assertEquals("/study" to "study=add&$fields&opens=0&counts_from=2027-01-04", sent())
        answer()
        client().press(Press.StudyRemove(StudyTask("ab12"), "2027-01-04"))
        assertEquals("/study" to "study=remove&day=2027-01-04&task=ab12", sent())
    }

    @Test
    fun `a press whose answer is lost is sent once and reported as not known`() = runBlocking {
        repeat(2) {
            server.enqueue(
                MockResponse.Builder().onResponseStart(SocketEffect.CloseSocket()).build()
            )
        }
        assertEquals(Reply.NoAnswer(sent = true), client().press(Press.Games(60)))
        assertEquals(1, server.requestCount)
    }

    @Test
    fun `the task preview supplies the id for adding, even when the answer is lost`() = runBlocking {
        val id = "3f9c2a1b5d7e8064"
        val day = "2027-01-11"
        val tomorrow = "2027-01-12"
        val title = "Empty the dishwasher"
        val tried = Press.TaskTry(day, title, "", day)
        answer(body = """{"id":"$id","outcome":"ok","task_preview":{
            "id":"$id","title":"$title","start":"$day","holds_from":"$tomorrow",
            "first_count":"$tomorrow","every":null,"enforced":true}}""")
        val preview = (client().press(tried) as Reply.Ok).value.taskPreview!!
        assertEquals(TaskPreview(id, title, day, tomorrow, tomorrow, null, true), preview)
        val fields = "day=$day&title=Empty+the+dishwasher&every=&start=$day"
        val request = server.takeRequest()
        assertEquals("/tasks", request.target)
        assertEquals("do=try&$fields", request.body?.utf8())
        assertEquals("https://" + request.headers["Host"], request.headers["Origin"])

        server.enqueue(MockResponse.Builder().onResponseStart(SocketEffect.CloseSocket()).build())
        assertEquals(Reply.NoAnswer(sent = true), client().press(Press.TaskAdd(tried, preview)))
        assertEquals("do=add&$fields&task=$id&counts_from=$tomorrow&enforced=1", server.takeRequest().body?.utf8())
        assertEquals(2, server.requestCount)
        answer()
        client().press(Press.TaskRemove(id, title, day))
        assertEquals("do=remove&day=$day&task=$id", server.takeRequest().body?.utf8())
    }

    @Test
    fun `a slow answer is waited for`() = runBlocking {
        server.enqueue(
            MockResponse.Builder().body("""{"outcome": "ok"}""").headersDelay(12, TimeUnit.SECONDS).build()
        )
        assertEquals(Reply.Ok(Outcome("ok")), client().press(Press.Switch(SCHOOL)))
    }

    @Test
    fun `a day with nulls and unknown fields`() = runBlocking {
        answer(
            body = """{"date": "2027-01-11", "new": 1, "total_captures": 3, "blocks": [
                {"start": "2027-01-11T09:00:00", "end": "2027-01-11T10:00:00", "duration_seconds": 3600.0,
                 "category": "games", "also": ["music"], "wm_class": null, "title": null,
                 "skipped_reason": null, "personal_time": true, "count": 60}],
                "school_break": null, "routines": []}"""
        )
        val day = (client().day(LocalDate.of(2027, 1, 11)) as Reply.Ok).value
        assertTrue(day.blocks.single().personalTime)
        assertNull(day.blocks.single().app)
        assertEquals("/api/day?day=2027-01-11", server.takeRequest().target)
    }

    private companion object {
        /** The answer of GET /api/study as agreed, with a field from the future. */
        const val STUDY_CONTRACT = """{"state": "ready", "at": "2027-01-04T18:05:00+01:00", "fault": null,
  "missing": 0, "tomorrow": 1, "weeks": [{"week": 3, "subject": "maths", "title": "Week 3",
    "closed": 10, "total": 28, "right": 8, "pick": "week:ratio", "why_not": null,
    "themes": [{"id": "ratio", "title": "Ratio and proportion", "closed": 0, "total": 14, "right": 0,
      "pick": null, "why_not": "already on the list"}]}],
  "on_list": [{"id": "ab12", "title": "Finish Week 3", "closed": 10, "total": 28, "right": 8}]}"""

        /** The example of docs/reference/dashboard-api.md, with a field from the future. */
        const val CONTRACT = """{
  "api": 1, "tomorrow": {"x": 1},
  "now": "2027-01-11T16:20:05+01:00", "date": "2027-01-11",
  "routine": {"active": "break", "label": "Break", "start": "2027-01-11T16:23:00",
    "end": "2027-01-11T16:53:00", "rest_of_day": false, "pending": true,
    "then": {"active": "free", "label": "Free time", "end": "2027-01-12T00:00:00", "rest_of_day": true}},
  "block": {"up": false, "subject": null, "until": null},
  "limits": {"at": "2027-01-11T16:20:01", "games_left_seconds": 1500, "games_limit_seconds": 5400,
    "time_left_seconds": null, "open_now": true, "open_until": "21:00"},
  "extra": {"games_minutes_given": 30, "games_minutes_max": 120, "open_until": null},
  "youtube": {"by_hand": "allow", "blocked": false},
  "todo": {"holds": false, "error": null, "tasks": [{"id": "3f9c", "title": "Empty the dishwasher",
    "state": "claimed", "counts": true, "every": ["monday", "tuesday"]}]},
  "control": {"enabled": true, "why_not": null, "break_minutes": 30},
  "last_request": {"id": "9f1c", "action": "extra", "ok": true, "error": null, "at": "2027-01-11T16:20:04"},
  "heartbeat": {"status": "ok", "session": "active", "age_seconds": 12.0,
    "last_capture_at": "2027-01-11T16:19:53", "checked_at": "2027-01-11T16:20:00"},
  "capture_problems": {"capture_failed": 0, "capture_tamper": 0},
  "seconds_per_category": {"homework": 5400.0, "games": 3900.0},
  "conflicts": [{"start": "2027-01-11T10:05:00", "end": "2027-01-11T10:12:00",
    "duration_seconds": 420.0, "category": "video", "subject": "Maths"}],
  "programs": {"open": [{"name": "sonic", "file": "/home/kid/sonic", "seconds_today": 720,
    "asked_at": "2027-01-11T15:02:00"}], "more": 0},
  "school_break": null}"""
    }
}
