package com.michael.streamremote

import com.sun.net.httpserver.HttpServer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.InetSocketAddress
import java.util.concurrent.atomic.AtomicReference

/** The pairing contract: a host is "Connected" only when the
 *  authenticated /v1/state probe gets a valid response. Wrong tokens,
 *  cert problems and dead endpoints keep distinct outcomes — an
 *  invalid token can never look like a success. */
class PairingProbeTest {

    private var seenAuth = AtomicReference<String?>()

    private fun serve(status: Int, body: String): Pair<HttpServer, String> {
        seenAuth.set(null)
        val s = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        s.createContext("/v1/state") { ex ->
            seenAuth.set(ex.requestHeaders.getFirst("Authorization"))
            ex.sendResponseHeaders(status, body.length.toLong())
            ex.responseBody.use { it.write(body.toByteArray()) }
        }
        s.start()
        return s to "http://127.0.0.1:${s.address.port}"
    }

    @Test
    fun okResponseMeansConnectedAndCarriesTheBody() {
        val (s, endpoint) = serve(200, """{"status":"ok"}""")
        try {
            val p = RemoteClient.probe(endpoint, "tok", null)
            assertTrue(p is RemoteClient.Probe.Connected)
            assertEquals("""{"status":"ok"}""",
                (p as RemoteClient.Probe.Connected).body)
            assertEquals("Bearer tok", seenAuth.get())
        } finally { s.stop(0) }
    }

    @Test
    fun rejectedTokenIsAuthRejectedNotSuccess() {
        val (s, endpoint) = serve(401, """{"status":"rejected"}""")
        try {
            val p = RemoteClient.probe(endpoint, "wrong", null)
            assertEquals(RemoteClient.Probe.AuthRejected(401), p)
        } finally { s.stop(0) }
    }

    @Test
    fun forbiddenIsAuthRejectedToo() {
        val (s, endpoint) = serve(403, "{}")
        try {
            assertEquals(RemoteClient.Probe.AuthRejected(403),
                RemoteClient.probe(endpoint, "tok", null))
        } finally { s.stop(0) }
    }

    @Test
    fun deadHostIsUnreachable() {
        val (s, endpoint) = serve(200, "{}")
        s.stop(0)   // listener gone — connection refused
        assertEquals(RemoteClient.Probe.Unreachable,
            RemoteClient.probe(endpoint, "tok", null))
    }

    @Test
    fun unexpectedStatusIsUnreachable() {
        val (s, endpoint) = serve(503, "{}")
        try {
            assertEquals(RemoteClient.Probe.Unreachable,
                RemoteClient.probe(endpoint, "tok", null))
        } finally { s.stop(0) }
    }
}
