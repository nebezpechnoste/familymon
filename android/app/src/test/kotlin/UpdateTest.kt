package io.github.nebezpechnoste.familymon

import android.os.Looper
import java.io.ByteArrayOutputStream
import java.io.OutputStream
import kotlinx.coroutines.awaitCancellation
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import okhttp3.OkHttpClient
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import okio.Buffer
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf

/** Looking for a release and fetching it, against a server that redirects as GitHub does. */
@RunWith(RobolectricTestRunner::class)
class UpdateTest {
    private val held = HeldCertificate.Builder().addSubjectAlternativeName("localhost").build()
    private val trust = HandshakeCertificates.Builder()
        .heldCertificate(held).addTrustedCertificate(held.certificate).build()
    private val server = MockWebServer()
    private var clock = 0L

    private class FakeInstaller(var answer: Boolean = true) : Installer {
        var got = ByteArrayOutputStream()
        var questionLost = false

        override suspend fun install(asking: () -> Unit, write: suspend (OutputStream) -> Unit): Boolean {
            got = ByteArrayOutputStream()
            write(got)
            if (questionLost) {
                asking()
                awaitCancellation()
            }
            return answer
        }
    }

    private val phone = FakeInstaller()

    @Before
    fun start() {
        server.useHttps(trust.sslSocketFactory())
        server.start()
    }

    @After
    fun stop() = server.close()

    private fun model(url: String = "${server.url("/releases/latest/download/familymon.json")}") = UpdateModel(
        Updates(url, OkHttpClient.Builder().sslSocketFactory(trust.sslSocketFactory(), trust.trustManager).build()),
        phone,
        installed = 7,
        clock = { clock },
    )

    private fun answer(body: String, code: Int = 200) =
        server.enqueue(MockResponse.Builder().code(code).body(body).build())

    private fun redirect() = server.enqueue(
        MockResponse.Builder().code(302).addHeader("Location", server.url("/elsewhere")).build()
    )

    private fun release(code: Int) =
        """{"version_code": $code, "version_name": "2027.01.11", "apk": "familymon-$code.apk", "new": 1}"""

    private fun UpdateModel.until(done: (UpdateState) -> Boolean) {
        val end = System.nanoTime() + 10_000_000_000
        while (!done(state) && System.nanoTime() < end) {
            shadowOf(Looper.getMainLooper()).idle()
            Thread.sleep(5)
        }
        assertTrue("$state", done(state))
    }

    @Test
    fun `a newer release is found, fetched and handed over whole`() {
        val apk = ByteArray(300_000) { it.toByte() }
        redirect()
        answer(release(8))
        answer(release(8))
        redirect()
        server.enqueue(MockResponse.Builder().body(Buffer().write(apk)).build())
        val model = model()
        model.check()
        model.until { it.release?.versionCode == 8 }
        assertNull(model.state.note)
        model.install()
        model.until { it.progress == null }
        assertNull(model.state.note)
        assertArrayEquals(apk, phone.got.toByteArray())
        assertEquals("/releases/latest/download/familymon.json", server.takeRequest().target)
        server.takeRequest()
        server.takeRequest()
        assertEquals("/releases/latest/download/familymon-8.apk", server.takeRequest().target)
    }

    @Test
    fun `the same or an older one is no update`() {
        val model = model()
        for (code in listOf(7, 6)) {
            answer(release(code))
            model.check(asked = true)
            model.until { it.note == UpdateNote.NEWEST }
            assertNull(model.state.release)
        }
    }

    @Test
    fun `it looks now and then, and at once when asked`() {
        val model = model()
        answer(release(7))
        model.check()
        model.until { !it.checking }
        model.check()
        assertFalse(model.state.checking)
        answer(release(7))
        model.check(asked = true)
        model.until { it.note == UpdateNote.NEWEST }
        clock += 7L * 3600 * 1_000_000_000
        answer(release(8))
        model.check()
        model.until { it.release != null }
    }

    @Test
    fun `no answer is said only to who asked`() {
        val model = model()
        answer("not found", 404)
        model.check()
        model.until { !it.checking }
        assertNull(model.state.note)
        for (body in listOf("<html>", "x".repeat(70_000))) {
            answer(body)
            model.check(asked = true)
            model.until { it.note == UpdateNote.NO_ANSWER }
        }
    }

    @Test
    fun `a broken download can be tried again, and a no is no error`() {
        val model = model()
        answer(release(8))
        model.check()
        model.until { it.release != null }
        answer(release(8))
        answer("gone", 404)
        model.install()
        model.until { it.note == UpdateNote.FAILED }
        assertEquals(8, model.state.release?.versionCode)
        phone.answer = false
        answer(release(8))
        answer("apk")
        model.install()
        model.until { it.progress == null }
        assertNull(model.state.note)
        assertEquals(8, model.state.release?.versionCode)
    }

    @Test
    fun `a release published since is the one that is installed`() {
        val model = model()
        answer(release(8))
        model.check()
        model.until { it.release != null }
        answer(release(9))
        answer("nine")
        model.install()
        model.until { it.progress == null }
        assertNull(model.state.note)
        assertEquals("nine", phone.got.toString())
        repeat(2) { server.takeRequest() }
        assertEquals("/releases/latest/download/familymon-9.apk", server.takeRequest().target)
        answer(release(7)) // and one taken back is not
        model.install()
        model.until { it.note == UpdateNote.NEWEST }
        assertNull(model.state.release)
        assertNull(model.state.progress)
    }

    @Test
    fun `a question that got lost does not block the next try`() {
        val model = model()
        answer(release(8))
        model.check()
        model.until { it.release != null }
        phone.questionLost = true
        answer(release(8))
        answer("apk")
        model.install()
        model.until { it.progress == null }
        assertNull(model.state.note)
        phone.questionLost = false
        answer(release(8))
        answer("again")
        model.install()
        model.until { it.progress == null }
        assertEquals("again", phone.got.toString())
        assertNull(model.state.note)
    }

    @Test
    fun `a build without an address never looks`() {
        val model = model(url = "")
        assertFalse(model.state.enabled)
        model.check(asked = true)
        assertFalse(model.state.checking)
        assertEquals(0, server.requestCount)
    }
}
