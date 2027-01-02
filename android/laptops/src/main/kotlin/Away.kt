package io.github.nebezpechnoste.familymon

import androidx.compose.runtime.Immutable
import java.io.Closeable
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Proxy
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketAddress
import java.net.SocketException
import java.util.concurrent.CancellationException
import java.util.concurrent.ExecutionException
import java.util.concurrent.FutureTask
import javax.net.SocketFactory
import kotlin.concurrent.thread

/** How the laptops can be reached now. */
@Immutable
class LaptopWays(val home: Boolean = true, val away: AwayLine? = null)

internal val HOME_WAYS = LaptopWays()

/** A line to a paired laptop, named by its key. It carries the same TLS as at home. */
fun interface AwayLine {
    /** Waits for the line to open, off the main thread. Interruption must end the wait. */
    @Throws(IOException::class)
    fun open(key: String): AwayStream
}

/** Both directions of a line. Closing it must promptly wake a blocked read or write. */
interface AwayStream : Closeable {
    val input: InputStream
    val output: OutputStream
}

internal val LOOPBACK: InetAddress = InetAddress.getLoopbackAddress()
internal const val AWAY_CONNECT_SECONDS = 12L

/** Gives Android's TLS a real socket. Only the two ends of this connection use the listener. */
internal class AwaySocket(line: AwayLine, key: String) : Socket(Proxy.NO_PROXY) {
    private val lock = Any()
    private var stopped = false
    private var stream: AwayStream? = null
    private var listener: ServerSocket? = null
    private var peer: Socket? = null

    private val opening = FutureTask {
        keep(line.open(key)) { stream = it }
    }

    val factory: SocketFactory = object : SocketFactory() {
        override fun createSocket(): Socket = this@AwaySocket
        override fun createSocket(host: String, port: Int): Socket = throw SocketException()
        override fun createSocket(host: InetAddress, port: Int): Socket = throw SocketException()
        override fun createSocket(host: String, port: Int, local: InetAddress, localPort: Int): Socket =
            throw SocketException()
        override fun createSocket(host: InetAddress, port: Int, local: InetAddress, localPort: Int): Socket =
            throw SocketException()
    }

    override fun connect(endpoint: SocketAddress, timeout: Int) {
        try {
            thread(name = "familymon away open", isDaemon = true) { opening.run() }
            val line = try {
                opening.get()
            } catch (e: ExecutionException) {
                throw IOException("could not open line", e.cause)
            } catch (e: CancellationException) {
                throw SocketException("line closed")
            } catch (e: InterruptedException) {
                Thread.currentThread().interrupt()
                throw IOException("opening interrupted", e)
            }
            val other = keep(ServerSocket()) { listener = it }.use { server ->
                server.bind(InetSocketAddress(LOOPBACK, 0), 1)
                super.connect(server.localSocketAddress, timeout)
                keep(server.accept()) { peer = it }.also {
                    if (it.port != localPort) throw SocketException("unexpected local peer")
                }
            }
            copy { line.input.into(other.getOutputStream()) }
            copy { other.getInputStream().into(line.output) }
        } catch (e: Exception) {
            close()
            throw e
        }
    }

    private fun <T : Closeable> keep(resource: T, save: (T) -> Unit): T {
        synchronized(lock) {
            if (!stopped) {
                save(resource)
                return resource
            }
        }
        resource.closeQuietly()
        throw SocketException("line closed")
    }

    private fun copy(bytes: () -> Unit) {
        thread(name = "familymon away copy", isDaemon = true) {
            try {
                bytes()
            } catch (_: IOException) {
                // A failed copy ends the line, just as end of input does.
            } finally {
                stop()
            }
        }
    }

    override fun close() {
        try {
            super.close()
        } finally {
            stop()
        }
    }

    private fun stop() {
        val ends = synchronized(lock) {
            if (stopped) return
            stopped = true
            listOfNotNull(listener, peer, stream).also {
                listener = null
                peer = null
                stream = null
            }
        }
        opening.cancel(true)
        // Let OkHttp read any bytes already copied into its socket before it sees the end.
        ends.forEach { it.closeQuietly() }
    }
}

private fun Closeable.closeQuietly() {
    try {
        close()
    } catch (_: Exception) {
        // The other ends still need closing.
    }
}

/** One buffer in each direction. A full destination makes its reader wait. */
private fun InputStream.into(out: OutputStream) {
    val buffer = ByteArray(8192)
    while (true) {
        val count = read(buffer)
        if (count < 0) return
        out.write(buffer, 0, count)
        out.flush()
    }
}
