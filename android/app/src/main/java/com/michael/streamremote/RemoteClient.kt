package com.michael.streamremote

import android.content.Context
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.UUID
import javax.net.ssl.HostnameVerifier
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLException
import javax.net.ssl.SSLSocketFactory
import javax.net.ssl.X509TrustManager

/**
 * One-shot command client: POST /v1/commands, then poll /v1/commands/{id}
 * if the response is lost. Never reissues the command itself.
 */
object RemoteClient {
    private const val CONNECT_MS = 5_000
    private const val READ_MS = 35_000   // above worst-case host time (15s browser-launch wait + 15s nav)
    private const val READ_MS_TASK = 140_000  // VLM task loop can take ~2min
    private const val MAX_BODY = 2048

    data class Outcome(
        val status: String,
        val code: String,
        val message: String,
        val requestId: String,
    )

    sealed class Reply {
        data class Done(val outcome: Outcome) : Reply()
        data object Offline : Reply()
        data class AuthFailed(val code: Int) : Reply()
    }

    /** sha256 fingerprint of a leaf cert, colon-hex (openssl style). */
    fun fingerprint(c: X509Certificate): String =
        MessageDigest.getInstance("SHA-256").digest(c.encoded)
            .joinToString(":") { "%02X".format(it) }

    /** Trust manager accepting ONLY the pinned leaf cert — for pinned
     *  hosts the pin IS the identity, so hostname checks are skipped. */
    private fun pinnedFactory(pin: String): SSLSocketFactory {
        val tm = object : X509TrustManager {
            override fun checkServerTrusted(
                    chain: Array<X509Certificate>, authType: String) {
                if (!fingerprint(chain[0]).equals(pin, ignoreCase = true))
                    throw CertificateException("cert pin mismatch")
            }
            override fun checkClientTrusted(
                    chain: Array<X509Certificate>, authType: String) {}
            override fun getAcceptedIssuers(): Array<X509Certificate> =
                emptyArray()
        }
        return SSLContext.getInstance("TLS")
            .apply { init(null, arrayOf(tm), null) }.socketFactory
    }

    /** Capture an endpoint's leaf-cert fingerprint without trusting it —
     *  pairing UI only: shows what would be pinned. Never used to carry
     *  a request. */
    fun serverCertFingerprint(endpoint: String): String? = runCatching {
        val all = object : X509TrustManager {
            override fun checkServerTrusted(
                    chain: Array<X509Certificate>, authType: String) {}
            override fun checkClientTrusted(
                    chain: Array<X509Certificate>, authType: String) {}
            override fun getAcceptedIssuers(): Array<X509Certificate> =
                emptyArray()
        }
        val sc = SSLContext.getInstance("TLS")
            .apply { init(null, arrayOf(all), null) }
        val c = (URL("$endpoint/v1/arm").openConnection()
                as HttpsURLConnection).apply {
            sslSocketFactory = sc.socketFactory
            hostnameVerifier = HostnameVerifier { _, _ -> true }
            connectTimeout = CONNECT_MS
            readTimeout = CONNECT_MS
        }
        runCatching { c.responseCode }
        (c.serverCertificates?.firstOrNull() as? X509Certificate)
            ?.let { fingerprint(it) }
    }.getOrNull()

    /** Pairing verification: authenticated GET /v1/state with an
     *  EXPLICIT endpoint/token/cert — called before anything is stored.
     *  Reachable, authorized and browser-ready are separate facts;
     *  Connected means a valid 2xx response, nothing else. */
    sealed class Probe {
        data class Connected(val body: String) : Probe()
        data class AuthRejected(val code: Int) : Probe()
        data object CertMismatch : Probe()
        data object Unreachable : Probe()
    }

    fun probe(endpoint: String, token: String, pin: String?): Probe {
        return try {
            val c = (URL("$endpoint/v1/state").openConnection()
                    as HttpURLConnection).apply {
                if (this is HttpsURLConnection && pin != null) {
                    sslSocketFactory = pinnedFactory(pin)
                    hostnameVerifier = HostnameVerifier { _, _ -> true }
                }
                connectTimeout = CONNECT_MS
                readTimeout = CONNECT_MS
                setRequestProperty("Authorization", "Bearer $token")
            }
            when (val rc = c.responseCode) {
                in 200..299 -> {
                    val body = c.inputStream.readBytes()
                        .toString(Charsets.UTF_8)
                    // a 2xx alone isn't proof — a captive portal or
                    // stray server can answer one. The real endpoint
                    // returns JSON carrying a status field.
                    val ok = runCatching {
                        JSONObject(body).optString("status")
                            .isNotEmpty() }.getOrDefault(false)
                    if (ok) Probe.Connected(body) else Probe.Unreachable
                }
                401, 403 -> Probe.AuthRejected(rc)
                else -> Probe.Unreachable
            }
        } catch (e: SSLException) {
            // pin mismatch (or any TLS failure) — not a verifiable host
            Probe.CertMismatch
        } catch (e: Exception) {
            Probe.Unreachable
        }
    }

    /** Redeem a pairing invitation: the URI carried the host's endpoint
     *  + cert fingerprint + invite id, so this call is already pinned —
     *  no TOFU step. Returns the controller's raw JSON string so the
     *  caller can distinguish pending/approved/rejected; null on
     *  network failure. */
    fun redeem(endpoint: String, pin: String, invite: String,
               device: String): String? {
        return try {
            val c = (URL("$endpoint/v1/pair/redeem").openConnection()
                    as HttpURLConnection).apply {
                if (this is HttpsURLConnection && pin.isNotEmpty()) {
                    sslSocketFactory = pinnedFactory(pin)
                    hostnameVerifier = HostnameVerifier { _, _ -> true }
                }
                connectTimeout = CONNECT_MS
                readTimeout = CONNECT_MS
                requestMethod = "POST"
                doOutput = true
                setRequestProperty("Content-Type", "application/json")
            }
            c.outputStream.use {
                it.write(JSONObject().apply {
                    put("invite", invite)
                    put("device", device.take(80))
                }.toString().toByteArray())
            }
            val rc = c.responseCode
            ((if (rc in 200..299) c.inputStream else c.errorStream)
                ?: c.inputStream).readBytes().toString(Charsets.UTF_8)
        } catch (e: Exception) {
            null
        }
    }

    private fun conn(ctx: Context, path: String,
                     host: PairingStore.Host? = null): HttpURLConnection {
        val h = host ?: PairingStore.activeHost(ctx)
            ?: throw IllegalStateException("not paired")
        return (URL("${h.endpoint}$path").openConnection() as HttpURLConnection).apply {
            if (this is HttpsURLConnection && h.certPin != null) {
                sslSocketFactory = pinnedFactory(h.certPin)
                hostnameVerifier = HostnameVerifier { _, _ -> true }
            }
            connectTimeout = CONNECT_MS
            readTimeout = READ_MS
            setRequestProperty("Authorization",
                "Bearer ${PairingStore.tokenFor(ctx, h)}")
            setRequestProperty("Accept", "application/json")
            instanceFollowRedirects = false
        }
    }

    fun command(ctx: Context, parsed: PhraseTable.Parsed,
                host: PairingStore.Host? = null,
                interaction: String? = null): Reply {
        val id = UUID.randomUUID().toString()
        val body = JSONObject().apply {
            put("id", id)
            put("sent_at", isoNow())
            put("op", parsed.op)
            // Voice flows pass the utterance's interaction id so the
            // whole path lands on one ledger row; plain button presses
            // mint their own.
            put("interaction", interaction ?: UUID.randomUUID().toString())
            parsed.title?.let { put("title", it) }
            parsed.seconds?.let { put("seconds", it) }
            parsed.points?.let { put("points", it) }
        }.toString()
        if (body.toByteArray().size > MAX_BODY) return Reply.Offline

        return try {
            val c = conn(ctx, "/v1/commands", host).apply {
                requestMethod = "POST"
                doOutput = true
                setRequestProperty("Content-Type", "application/json")
            }
            c.outputStream.use { it.write(body.toByteArray()) }
            when (c.responseCode) {
                200 -> parseOutcome(id, c.inputStream.readBytes().toString(Charsets.UTF_8))
                401, 403 -> Reply.AuthFailed(c.responseCode)
                else -> {
                    // Rejections (422 invalid, 409 busy, 503 unavailable)
                    // carry {status, code, message} — show THAT, not the
                    // misleading offline line. Only a truly empty or
                    // unparseable body falls through to the id lookup.
                    val errBody = runCatching {
                        (c.errorStream ?: c.inputStream)
                            .readBytes().toString(Charsets.UTF_8) }.getOrNull()
                    errBody?.let { parseOutcome(id, it) }
                        ?.takeIf { it is Reply.Done } ?: lookup(ctx, id, host)
                }
            }
        } catch (e: IOException) {
            lookup(ctx, id, host)
        }
    }

    /** One-tap correction: 'That didn't work' marks the interaction row
     *  — a user report always outweighs the model's own success claim. */
    fun feedback(ctx: Context, interaction: String,
                 host: PairingStore.Host? = null) {
        try {
            val c = conn(ctx, "/v1/feedback", host).apply {
                requestMethod = "POST"
                doOutput = true
                setRequestProperty("Content-Type", "application/json")
            }
            c.outputStream.use {
                it.write(JSONObject()
                    .put("interaction", interaction).toString().toByteArray())
            }
            c.responseCode  // drain
        } catch (_: Exception) {}
    }

    /** Fire-and-forget: record a heard phrase on the host so misses feed
     *  back into the phrase table. Never blocks, never surfaces errors. */
    fun logUtterance(ctx: Context, text: String, parsed: PhraseTable.Parsed?,
                     host: PairingStore.Host? = null,
                     interaction: String? = null, ignored: Boolean = false) {
        val body = JSONObject().apply {
            put("text", text.take(300))
            put("matched", parsed != null && !ignored)
            if (ignored) put("ignored", true)
            interaction?.let { put("interaction", it) }
            parsed?.op?.let { put("op", it) }
        }.toString()
        try {
            val c = conn(ctx, "/v1/utterances", host).apply {
                requestMethod = "POST"
                doOutput = true
                setRequestProperty("Content-Type", "application/json")
            }
            c.outputStream.use { it.write(body.toByteArray()) }
            c.responseCode  // drain
        } catch (_: Exception) {}
    }

    /** Freeform task escalation — utterance that missed the phrase
     *  table. Host runs the agent loop; may take ~2min. */
    fun task(ctx: Context, text: String,
             host: PairingStore.Host? = null,
             interaction: String? = null): Reply {
        val body = JSONObject().apply {
            put("text", text.take(300))
            interaction?.let { put("interaction", it) }
        }.toString()
        return try {
            val c = conn(ctx, "/v1/task", host).apply {
                requestMethod = "POST"
                doOutput = true
                readTimeout = READ_MS_TASK
                setRequestProperty("Content-Type", "application/json")
            }
            c.outputStream.use { it.write(body.toByteArray()) }
            when (c.responseCode) {
                200 -> {
                    val o = JSONObject(c.inputStream.readBytes().toString(Charsets.UTF_8))
                    val ms = o.optJSONObject("timing_ms")
                        ?.optLong("elapsed") ?: 0L
                    Reply.Done(Outcome(
                        o.optString("status", "unknown"),
                        o.optString("code", ""),
                        o.optString("message", "") +
                            if (ms > 0)
                                " · ${"%.1f".format(ms / 1000.0)}s"
                            else "", ""))
                }
                401, 403 -> Reply.AuthFailed(c.responseCode)
                else -> Reply.Offline
            }
        } catch (e: IOException) {
            Reply.Offline
        }
    }

    /** Privacy-grant probe on a macOS host; null when unsupported. */
    fun permissions(ctx: Context, host: PairingStore.Host? = null): JSONObject? {
        return try {
            val c = conn(ctx, "/v1/permissions", host)
            if (c.responseCode != 200) return null
            JSONObject(c.inputStream.readBytes().toString(Charsets.UTF_8))
        } catch (e: Exception) {
            null
        }
    }

    /** Opens the settings pane for the first missing grant on the host;
     *  returns the host's message, or null when unsupported/failed. */
    fun requestPermissions(ctx: Context, host: PairingStore.Host? = null): String? {
        return try {
            val c = conn(ctx, "/v1/permissions/request", host).apply {
                requestMethod = "POST"
                doOutput = true
                setRequestProperty("Content-Type", "application/json")
            }
            c.outputStream.use { it.write("{}".toByteArray()) }
            if (c.responseCode != 200) return null
            JSONObject(c.inputStream.readBytes().toString(Charsets.UTF_8))
                .optString("message").ifEmpty { null }
        } catch (e: Exception) {
            null
        }
    }

    /** Builds + installs streamremote-helper on the host (macOS);
     *  returns the install log tail, or null when unsupported. */
    fun installHelper(ctx: Context, host: PairingStore.Host? = null): String? {
        return try {
            val c = conn(ctx, "/v1/helper/install", host).apply {
                requestMethod = "POST"
                doOutput = true
                setRequestProperty("Content-Type", "application/json")
                readTimeout = 300_000
            }
            c.outputStream.use { it.write("{}".toByteArray()) }
            if (c.responseCode != 200) return null
            val o = JSONObject(
                c.inputStream.readBytes().toString(Charsets.UTF_8))
            if (o.optBoolean("installed")) "Helper installed — grant next"
            else o.optString("log").ifEmpty { null }
        } catch (e: Exception) {
            null
        }
    }

    /** Arm the host's task tier for the next ~2 minutes — the app's
     *  presence handshake. Called on resume + heartbeat while open. */
    fun arm(ctx: Context, host: PairingStore.Host? = null,
            warm: Boolean = false) {
        try {
            val c = conn(ctx, "/v1/arm" + if (warm) "?warm=1" else "",
                         host).apply {
                requestMethod = "POST"
                doOutput = true
                setRequestProperty("Content-Type", "application/json")
            }
            c.outputStream.use { it.write("{}".toByteArray()) }
            c.responseCode  // drain
        } catch (_: Exception) {}
    }

    /** Host state incl. installed capabilities — null when unreachable.
     *  Drives which UI controls are meaningful on THIS host. */
    fun state(ctx: Context, host: PairingStore.Host? = null): JSONObject? {
        return try {
            val c = conn(ctx, "/v1/state", host)
            if (c.responseCode != 200) return null
            JSONObject(c.inputStream.readBytes().toString(Charsets.UTF_8))
        } catch (e: Exception) {
            null
        }
    }

    /** Quick-launch favorites — stored host-side so every paired phone
     *  sees the same buttons. POST is fire-and-forget; the list call
     *  returns the raw favorites array or null when unreachable. */
    fun favorites(ctx: Context, host: PairingStore.Host? = null): JSONObject? {
        return try {
            val c = conn(ctx, "/v1/favorites", host)
            if (c.responseCode != 200) return null
            JSONObject(c.inputStream.readBytes().toString(Charsets.UTF_8))
        } catch (e: Exception) {
            null
        }
    }

    fun favoriteAdd(ctx: Context, label: String, text: String?,
                    op: String?, title: String?, service: String?,
                    host: PairingStore.Host? = null): String? {
        return try {
            val c = conn(ctx, "/v1/favorites", host).apply {
                requestMethod = "POST"
                doOutput = true
                setRequestProperty("Content-Type", "application/json")
            }
            c.outputStream.use {
                it.write(JSONObject().apply {
                    put("label", label.take(80))
                    text?.let { put("text", it.take(300)) }
                    op?.let { put("op", it) }
                    title?.let { put("title", it.take(200)) }
                    service?.let { put("service", it) }
                }.toString().toByteArray())
            }
            if (c.responseCode != 200) return null
            JSONObject(c.inputStream.readBytes().toString(Charsets.UTF_8))
                .optString("message").ifEmpty { null }
        } catch (e: Exception) {
            null
        }
    }

    fun favoriteRemove(ctx: Context, favId: String,
                       host: PairingStore.Host? = null): Boolean {
        return try {
            val c = conn(ctx, "/v1/favorites/$favId", host).apply {
                requestMethod = "DELETE"
            }
            c.responseCode == 200
        } catch (e: Exception) {
            false
        }
    }

    /** Live progress line from the running task agent; null when idle. */
    fun taskProgress(ctx: Context, host: PairingStore.Host? = null): String? {
        return try {
            val c = conn(ctx, "/v1/task/progress", host)
            if (c.responseCode != 200) return null
            JSONObject(c.inputStream.readBytes().toString(Charsets.UTF_8))
                .optString("line").ifEmpty { null }
        } catch (e: Exception) {
            null
        }
    }

    /** After a lost response, look up the original ID — never re-execute. */
    private fun lookup(ctx: Context, id: String,
                       host: PairingStore.Host? = null): Reply {
        return try {
            val c = conn(ctx, "/v1/commands/$id", host)
            when (c.responseCode) {
                200 -> parseOutcome(id, c.inputStream.readBytes().toString(Charsets.UTF_8))
                202 -> Reply.Done(Outcome("pending", "pending",
                    "Still working on it.", id))
                401, 403 -> Reply.AuthFailed(c.responseCode)
                else -> Reply.Offline
            }
        } catch (e: IOException) {
            Reply.Offline
        }
    }

    private fun parseOutcome(id: String, json: String): Reply {
        return try {
            val o = JSONObject(json)
            Reply.Done(Outcome(
                status = o.optString("status", "unknown"),
                code = o.optString("code", ""),
                message = o.optString("message", ""),
                requestId = o.optString("id", id)))
        } catch (e: Exception) {
            Reply.Offline
        }
    }

    private fun isoNow(): String {
        val f = java.text.SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'",
            java.util.Locale.US)
        f.timeZone = java.util.TimeZone.getTimeZone("UTC")
        return f.format(java.util.Date())
    }
}
