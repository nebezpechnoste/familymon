package io.github.nebezpechnoste.familymon

import android.annotation.SuppressLint
import java.io.IOException
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.time.Duration
import java.time.LocalDate
import javax.net.ssl.HostnameVerifier
import javax.net.ssl.SSLContext
import javax.net.ssl.X509TrustManager
import kotlin.coroutines.resume
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.serialization.KSerializer
import kotlinx.serialization.SerializationException
import okhttp3.Call
import okhttp3.Callback
import okhttp3.ConnectionPool
import okhttp3.ConnectionSpec
import okhttp3.Credentials
import okhttp3.EventListener
import okhttp3.FormBody
import okhttp3.HttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response

/** What a request came to. */
internal sealed interface Reply<out T> {
    data class Ok<T>(val value: T) : Reply<T>

    /** The laptop answered with a sentence for the parent. */
    data class Refused(val reason: String?) : Reply<Nothing>

    data object WrongPassword : Reply<Nothing>

    data object TooManyTries : Reply<Nothing>

    /** Something else than the paired laptop answers there. Nothing was sent to it. */
    data object WrongKey : Reply<Nothing>

    /** This laptop's familymon has no such page yet. */
    data object TooOld : Reply<Nothing>

    /** No answer. `sent`: the request had left the phone, so it may have worked. */
    data class NoAnswer(val sent: Boolean) : Reply<Nothing>
}

/** One laptop's dashboard. An interface for the tests of the screens. */
internal interface Dashboard {
    suspend fun state(): Reply<State>
    suspend fun day(day: LocalDate?): Reply<Day>
    suspend fun study(): Reply<StudyList>
    suspend fun press(press: Press): Reply<Outcome>
}

private class KeyMismatch : CertificateException("not the paired key")

internal fun keyHash(cert: X509Certificate): String =
    MessageDigest.getInstance("SHA-256").digest(cert.publicKey.encoded)
        .joinToString("") { "%02x".format(it) }

private fun sameHash(a: String, b: String) = MessageDigest.isEqual(a.toByteArray(), b.toByteArray())

/**
 * Trusts exactly one key. The laptop signs its own certificate and may change its address, so
 * neither an authority nor the name in the certificate says who it is: the key does. With no pin
 * it trusts nothing and only remembers the key it was shown.
 */
@SuppressLint("CustomX509TrustManager")
private class KeyTrust(private val pin: String?) : X509TrustManager {
    @Volatile
    var seen: String? = null

    override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
        val hash = keyHash(chain?.firstOrNull() ?: throw KeyMismatch())
        seen = hash
        if (pin == null || !sameHash(hash, pin)) throw KeyMismatch()
    }

    override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) =
        throw KeyMismatch()

    override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
}

private fun client(trust: KeyTrust, pin: String?): OkHttpClient {
    val tls = SSLContext.getInstance("TLS").apply { init(null, arrayOf(trust), null) }
    return OkHttpClient.Builder()
        .sslSocketFactory(tls.socketFactory, trust)
        .hostnameVerifier(
            HostnameVerifier { _, session ->
                val cert = runCatching { session.peerCertificates.first() }.getOrNull()
                pin != null && cert is X509Certificate && sameHash(keyHash(cert), pin)
            }
        )
        .connectionSpecs(listOf(ConnectionSpec.MODERN_TLS))
        .followRedirects(false)
        .followSslRedirects(false)
        // A repeated POST could give game time twice. Without idle connections there is no
        // stale one to fail on either, which is what the repeating is for.
        .retryOnConnectionFailure(false)
        .connectionPool(ConnectionPool(0, 1, java.util.concurrent.TimeUnit.SECONDS))
        .connectTimeout(Duration.ofSeconds(4))
        .writeTimeout(Duration.ofSeconds(5))
        // The laptop waits up to 12 seconds for its own answer to a press.
        .readTimeout(Duration.ofSeconds(20))
        .callTimeout(Duration.ofSeconds(30))
        .build()
}

/** The key at an address, without sending anything to it. Null when nobody answers with one. */
internal suspend fun readKey(address: HttpUrl): String? {
    val trust = KeyTrust(pin = null)
    // Ends in the handshake, before the request is written.
    client(trust, pin = null).newCall(Request.Builder().url(address).build()).await { }
    return trust.seen
}

internal class LaptopClient(private val base: HttpUrl, private val laptop: Laptop) : Dashboard {
    private val http = client(KeyTrust(laptop.pin), laptop.pin)

    override suspend fun state() = ask(get("api/state"), State.serializer())

    override suspend fun day(day: LocalDate?) = ask(get("api/day", day), Day.serializer())

    override suspend fun study() = ask(get("api/study"), StudyList.serializer())

    override suspend fun press(press: Press): Reply<Outcome> {
        val form = FormBody.Builder().apply { press.fields.forEach { (k, v) -> add(k, v) } }.build()
        return ask(
            request(base.newBuilder().addPathSegment(press.path).build())
                // The laptop takes presses only from its own page, or from one who says so.
                .header("Origin", "https://" + base.authority())
                .post(form)
                .build(),
            Outcome.serializer(),
        )
    }

    private fun get(path: String, day: LocalDate? = null) = request(
        base.newBuilder().addPathSegments(path)
            .apply { if (day != null) addQueryParameter("day", "$day") }
            .build()
    ).build()

    private fun request(url: HttpUrl) = Request.Builder().url(url)
        .header("Authorization", Credentials.basic(laptop.user, laptop.password, Charsets.UTF_8))
        .header("Accept", "application/json")

    private suspend fun <T> ask(request: Request, type: KSerializer<T>): Reply<T> {
        var sent = false
        val listening = http.newBuilder().eventListener(object : EventListener() {
            override fun requestHeadersStart(call: Call) {
                sent = true
            }
        }).build()
        val got = listening.newCall(request).await { r -> r.code to r.text() }
        val (code, body) = got.getOrElse { e ->
            val mismatch = generateSequence<Throwable>(e) { it.cause }.take(9).any { it is KeyMismatch }
            return if (mismatch) Reply.WrongKey else Reply.NoAnswer(sent)
        }
        return when (code) {
            200 -> parse(type, body)?.let { Reply.Ok(it) } ?: Reply.Refused(null)
            401 -> Reply.WrongPassword
            429 -> Reply.TooManyTries
            404 -> Reply.TooOld
            else -> Reply.Refused(parse(Detail.serializer(), body)?.detail)
        }
    }

    private fun <T> parse(type: KSerializer<T>, body: String): T? = try {
        json.decodeFromString(type, body)
    } catch (_: SerializationException) {
        null
    } catch (_: IllegalArgumentException) {
        null
    }
}

private const val MAX_BODY = 8L * 1024 * 1024

private fun Response.text(): String {
    val source = body.source()
    if (source.request(MAX_BODY + 1)) throw IOException("answer too large")
    return source.buffer.readUtf8()
}

private suspend fun <T> Call.await(read: (Response) -> T): Result<T> =
    suspendCancellableCoroutine { going ->
        going.invokeOnCancellation { cancel() }
        enqueue(object : Callback {
            override fun onResponse(call: Call, response: Response) =
                going.resume(runCatching { response.use(read) })

            override fun onFailure(call: Call, e: IOException) = going.resume(Result.failure(e))
        })
    }
