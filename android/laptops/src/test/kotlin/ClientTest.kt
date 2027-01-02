package io.github.nebezpechnoste.familymon

import java.net.ServerSocket
import java.time.LocalDate
import java.time.LocalTime
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.runBlocking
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
    private val held = HeldCertificate.Builder().ecdsa256().commonName("familymon dashboard")
        .addSubjectAlternativeName("somewhere.else").build()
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
  "school_break": null}"""
    }
}
