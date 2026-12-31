package com.michael.streamremote

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Pairing state: one or more controller hosts, each an HTTPS endpoint +
 * per-device bearer token. Tokens live AES/GCM-encrypted under an
 * AndroidKeyStore key; plaintext never touches disk. App backups are
 * disabled in the manifest.
 *
 * One host is "active" — RemoteClient/VoiceActivity always talk to it.
 * Legacy single-host prefs (endpoint/token_iv/token_ct) are migrated
 * into the hosts list on first access.
 */
object PairingStore {
    private const val KEY_ALIAS = "stream_remote_token_key"
    private const val PREFS = "pairing"
    private const val P_HOSTS = "hosts"
    private const val P_ACTIVE = "active"
    // legacy single-host keys
    private const val P_ENDPOINT = "endpoint"
    private const val P_IV = "token_iv"
    private const val P_CT = "token_ct"

    data class Host(val label: String, val endpoint: String,
                    val iv: String, val ct: String,
                    val certPin: String? = null)

    private fun prefs(ctx: Context) =
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    private fun key(): SecretKey {
        val ks = java.security.KeyStore.getInstance("AndroidKeyStore")
        ks.load(null)
        (ks.getEntry(KEY_ALIAS, null) as? java.security.KeyStore.SecretKeyEntry)
            ?.let { return it.secretKey }
        val gen = KeyGenerator.getInstance(
            KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        gen.init(
            KeyGenParameterSpec.Builder(
                KEY_ALIAS,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build())
        return gen.generateKey()
    }

    private fun encrypt(token: String): Pair<String, String> {
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.ENCRYPT_MODE, key())
        return Base64.encodeToString(c.iv, Base64.NO_WRAP) to
            Base64.encodeToString(c.doFinal(
                token.toByteArray(Charsets.UTF_8)), Base64.NO_WRAP)
    }

    private fun decrypt(h: Host): String? = runCatching {
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.DECRYPT_MODE, key(),
            GCMParameterSpec(128, Base64.decode(h.iv, Base64.NO_WRAP)))
        String(c.doFinal(Base64.decode(h.ct, Base64.NO_WRAP)), Charsets.UTF_8)
    }.getOrNull()

    private fun migrate(ctx: Context) {
        val p = prefs(ctx)
        val ep = p.getString(P_ENDPOINT, null)
        val iv = p.getString(P_IV, null)
        val ct = p.getString(P_CT, null)
        if (ep != null && iv != null && ct != null && !p.contains(P_HOSTS)) {
            p.edit()
                .putString(P_HOSTS, JSONArray().put(JSONObject()
                    .put("label", "primary").put("endpoint", ep)
                    .put("iv", iv).put("ct", ct)).toString())
                .putString(P_ACTIVE, "primary")
                .remove(P_ENDPOINT).remove(P_IV).remove(P_CT)
                .apply()
        }
    }

    fun hosts(ctx: Context): List<Host> {
        migrate(ctx)
        val raw = prefs(ctx).getString(P_HOSTS, null) ?: return emptyList()
        return runCatching {
            val arr = JSONArray(raw)
            (0 until arr.length()).map { i ->
                val o = arr.getJSONObject(i)
                Host(o.getString("label"), o.getString("endpoint"),
                     o.getString("iv"), o.getString("ct"),
                     o.optString("pin").ifEmpty { null })
            }
        }.getOrDefault(emptyList())
    }

    private fun writeHosts(ctx: Context, hs: List<Host>) {
        val arr = JSONArray()
        hs.forEach { h -> arr.put(JSONObject()
            .put("label", h.label).put("endpoint", h.endpoint)
            .put("iv", h.iv).put("ct", h.ct)
            .apply { h.certPin?.let { put("pin", it) } }) }
        prefs(ctx).edit().putString(P_HOSTS, arr.toString()).apply()
    }

    fun activeHost(ctx: Context): Host? {
        val hs = hosts(ctx)
        val want = prefs(ctx).getString(P_ACTIVE, null)
        return hs.firstOrNull { it.label == want } ?: hs.firstOrNull()
    }

    fun setActive(ctx: Context, label: String) {
        prefs(ctx).edit().putString(P_ACTIVE, label).apply()
    }

    fun isPaired(ctx: Context): Boolean = activeHost(ctx) != null

    fun endpoint(ctx: Context): String? = activeHost(ctx)?.endpoint

    /** Add or replace a host by label; makes it active. certPin pins a
     *  self-signed leaf cert (sha256 hex) — TOFU for LAN installs. */
    fun save(ctx: Context, label: String, endpoint: String, token: String,
             certPin: String? = null) {
        val (iv, ct) = encrypt(token)
        val name = label.trim().ifEmpty { "host" }
        val hs = hosts(ctx).filterNot { it.label == name } +
            Host(name, endpoint.trimEnd('/'), iv, ct, certPin)
        writeHosts(ctx, hs)
        setActive(ctx, name)
    }

    fun token(ctx: Context): String? =
        activeHost(ctx)?.let { decrypt(it) }

    fun tokenFor(ctx: Context, h: Host): String? = decrypt(h)

    /** Remove one host; if it was active, the first remaining becomes
     *  active. The host-side verifier stays until the token rotates. */
    fun remove(ctx: Context, label: String) {
        val hs = hosts(ctx).filterNot { it.label == label }
        writeHosts(ctx, hs)
        val p = prefs(ctx)
        if (p.getString(P_ACTIVE, null) == label)
            p.edit().putString(P_ACTIVE, hs.firstOrNull()?.label).apply()
    }

    /** Revoke everything (all hosts). */
    fun clear(ctx: Context) = prefs(ctx).edit().clear().apply()
}
