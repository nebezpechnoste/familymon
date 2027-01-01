package io.github.nebezpechnoste.familymon.update

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.content.pm.PackageInstaller.SessionParams
import android.os.Build
import android.util.Log
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import java.io.IOException
import java.io.OutputStream
import java.security.MessageDigest
import java.time.Duration
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNamingStrategy
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response

@OptIn(ExperimentalSerializationApi::class)
private val json = Json {
    ignoreUnknownKeys = true
    coerceInputValues = true
    explicitNulls = false
    namingStrategy = JsonNamingStrategy.SnakeCase
}

/**
 * What scripts/release-app.sh publishes beside the APK. `sha256`: of the APK, in hex. Without one
 * the file is not compared with anything.
 */
@Serializable
data class Release(
    val versionCode: Int,
    val versionName: String,
    val apk: String,
    val sha256: String? = null,
)

/**
 * The published releases. Nothing here has to be trusted: Android installs an update only when it
 * is signed with the key of the installed app and is newer.
 *
 * `url` is the address of a [Release] as JSON; empty: there are no updates. `login` is asked
 * before each request for the value of its "Authorization" header; null: none is sent. Only the
 * server of `url` gets it, over HTTPS, wherever the APK is.
 */
class Updates internal constructor(
    url: String,
    private val login: () -> String?,
    private val http: OkHttpClient,
) {
    constructor(url: String, login: () -> String? = { null }) : this(
        url,
        login,
        OkHttpClient.Builder().followSslRedirects(false).callTimeout(Duration.ofMinutes(10)).build(),
    )

    private val url: HttpUrl? = url.toHttpUrlOrNull()
    val enabled get() = url != null

    suspend fun latest(): Release = withContext(Dispatchers.IO) {
        get(url!!) { r ->
            val source = r.body.source()
            if (source.request(MAX_JSON + 1)) throw IOException("answer too large")
            json.decodeFromString(Release.serializer(), source.buffer.readUtf8())
        }
    }

    /**
     * Copies the APK to `out` and tells how far it is, from 0 to 1. Throws at the end when it is
     * not the file that the release names: then what is in `out` is not to be used.
     */
    suspend fun download(release: Release, out: OutputStream, onProgress: suspend (Float) -> Unit) =
        withContext(Dispatchers.IO) {
            val at = url!!.resolve(release.apk) ?: throw IOException("no address")
            get(at) { r ->
                val size = r.body.contentLength()
                val input = r.body.byteStream()
                val piece = ByteArray(64 * 1024)
                val sum = MessageDigest.getInstance("SHA-256")
                var done = 0L
                var told = 0L
                while (true) {
                    ensureActive()
                    val n = input.read(piece)
                    if (n < 0) break
                    done += n
                    if (done > MAX_APK) throw IOException("file too large")
                    sum.update(piece, 0, n)
                    out.write(piece, 0, n)
                    if (size > 0 && (done - told) * 100 >= size) {
                        told = done
                        onProgress(done.toFloat() / size)
                    }
                }
                val got = sum.digest().joinToString("") { "%02x".format(it) }
                if (release.sha256?.equals(got, ignoreCase = true) == false) {
                    throw IOException("not the file that was offered")
                }
            }
        }

    private inline fun <T> get(at: HttpUrl, read: (Response) -> T): T =
        http.newCall(request(at)).execute().use { r ->
            if (!r.isSuccessful) throw IOException("HTTP ${r.code}")
            read(r)
        }

    /** OkHttp takes the login off again when it is redirected to another server. */
    private fun request(at: HttpUrl) = Request.Builder().url(at).apply {
        val home = at.isHttps && at.host == url?.host && at.port == url.port
        if (home) login()?.let { header("Authorization", it) }
    }.build()

    private companion object {
        const val MAX_JSON = 64L * 1024
        const val MAX_APK = 200L * 1024 * 1024
    }
}

/** Hands an APK to the phone. An interface for the tests. */
interface Installer {
    /**
     * True: installed, though this app is gone by then. False: the parent said no. `asking` is
     * called when Android wants to ask the parent. That question may never be seen or answered:
     * then cancel this and begin again.
     */
    suspend fun install(asking: () -> Unit, write: suspend (OutputStream) -> Unit): Boolean
}

class PhoneInstaller(private val context: Context) : Installer {
    override suspend fun install(asking: () -> Unit, write: suspend (OutputStream) -> Unit): Boolean {
        val installer = context.packageManager.packageInstaller
        val params = SessionParams(SessionParams.MODE_FULL_INSTALL)
        // Whatever the file is: an update of this app, or nothing.
        params.setAppPackageName(context.packageName)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            params.setRequireUserAction(SessionParams.USER_ACTION_NOT_REQUIRED)
        }
        val id = installer.createSession(params)
        try {
            installer.openSession(id).use { session ->
                withContext(Dispatchers.IO) {
                    session.openWrite("app", 0, -1).use {
                        write(it)
                        session.fsync(it)
                    }
                }
                val result = CompletableDeferred<Int>()
                InstallResult.waiting = InstallResult.Waiting(id, asking, result)
                val back = PendingIntent.getBroadcast(
                    context,
                    id,
                    Intent(context, InstallResult::class.java),
                    // Android adds the outcome to it.
                    PendingIntent.FLAG_UPDATE_CURRENT or
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) PendingIntent.FLAG_MUTABLE else 0,
                )
                session.commit(back.intentSender)
                return when (val status = result.await()) {
                    PackageInstaller.STATUS_SUCCESS -> true
                    PackageInstaller.STATUS_FAILURE_ABORTED -> false
                    else -> throw IOException("not installed, status $status")
                }
            }
        } catch (e: Exception) {
            runCatching { installer.abandonSession(id) }
            throw e
        }
    }
}

/** What Android says about the installation: first perhaps that it has to ask the parent. */
class InstallResult : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val status = intent.getIntExtra(
            PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE
        )
        // An answer about an earlier try, given up since, is nobody's business.
        val waiting = waiting?.takeIf {
            it.session == intent.getIntExtra(PackageInstaller.EXTRA_SESSION_ID, -1)
        } ?: return
        if (status != PackageInstaller.STATUS_PENDING_USER_ACTION) {
            waiting.result.complete(status)
            return
        }
        // Before the question: Android drops it silently when this app is not in front.
        waiting.asking()
        @Suppress("DEPRECATION") // the typed one needs Android 13
        val question = intent.getParcelableExtra<Intent>(Intent.EXTRA_INTENT)
        try {
            context.startActivity(question!!.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        } catch (e: RuntimeException) {
            Log.w("familymon", "the question about the update cannot be shown", e)
            waiting.result.complete(PackageInstaller.STATUS_FAILURE)
        }
    }

    class Waiting(val session: Int, val asking: () -> Unit, val result: CompletableDeferred<Int>)

    companion object {
        @Volatile
        var waiting: Waiting? = null
    }
}

enum class UpdateNote { NEWEST, NO_ANSWER, FAILED }

/**
 * `release` is one newer than this app; `progress` is set while it is being installed, until
 * Android asks the parent: then the button is there again, should the question get lost.
 */
data class UpdateState(
    val version: String,
    val enabled: Boolean = false,
    val checking: Boolean = false,
    val release: Release? = null,
    val progress: Float? = null,
    val note: UpdateNote? = null,
)

/** `installed` and `version`: the code and the name of the version that is running. */
class UpdateModel(
    private val updates: Updates,
    private val installer: Installer,
    private val installed: Int,
    version: String,
    private val clock: () -> Long = System::nanoTime,
) : ViewModel() {
    var state by mutableStateOf(UpdateState(version, updates.enabled))
        private set

    private var checkedAt: Long? = null
    private var installing: Job? = null

    /** When the app comes to the front, now and then; and when the parent `asked`. */
    fun check(asked: Boolean = false) {
        val recent = checkedAt?.let { clock() - it < PAUSE } == true
        if (!state.enabled || state.checking || state.progress != null || recent && !asked) return
        state = state.copy(checking = true, note = null)
        viewModelScope.launch {
            val found = attempt { updates.latest() }
            if (found != null) checkedAt = clock()
            val newer = found?.takeIf { it.versionCode > installed }
            state = state.copy(
                checking = false,
                release = newer ?: state.release.takeIf { found == null },
                note = when {
                    !asked || newer != null -> null
                    found == null -> UpdateNote.NO_ANSWER
                    else -> UpdateNote.NEWEST
                },
            )
        }
    }

    fun install() {
        if (state.release == null || state.progress != null) return
        installing?.cancel()
        state = state.copy(progress = 0f, note = null)
        installing = viewModelScope.launch {
            var note: UpdateNote? = UpdateNote.FAILED
            attempt {
                // The address always leads to the newest release, so look which one that is now.
                val release = updates.latest()
                if (release.versionCode <= installed) {
                    state = state.copy(release = null)
                    note = UpdateNote.NEWEST
                } else {
                    state = state.copy(release = release)
                    installer.install(asking = { state = state.copy(progress = null) }) { out ->
                        updates.download(release, out) {
                            withContext(Dispatchers.Main) { state = state.copy(progress = it) }
                        }
                    }
                    note = null
                }
            }
            state = state.copy(progress = null, note = note)
        }
    }

    private suspend fun <T> attempt(what: suspend () -> T): T? = try {
        what()
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        Log.w("familymon", "update", e)
        null
    }

    private companion object {
        const val PAUSE = 6 * 3600 * 1_000_000_000L
    }
}
