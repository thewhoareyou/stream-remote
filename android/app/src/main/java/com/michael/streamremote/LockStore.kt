package com.michael.streamremote

import android.content.Context
import java.security.MessageDigest

/**
 * Optional app PIN — a casual-access gate, not a security boundary
 * (the phone's own lock is that). If a PIN is set, the app requires it
 * on cold start and after 5 minutes away. Hash is sha256+salt in
 * SharedPrefs — enough for the intended threat (borrowed phone).
 */
object LockStore {
    private const val PREFS = "lock"
    private const val P_HASH = "pin_hash"
    private const val P_UNLOCKED = "unlocked_at"
    private const val SALT = "stream-remote-pin"
    private const val UNLOCK_MS = 5 * 60_000L

    private fun prefs(ctx: Context) =
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    private fun hash(pin: String): String =
        MessageDigest.getInstance("SHA-256")
            .digest((SALT + pin).toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }

    fun hasPin(ctx: Context): Boolean = prefs(ctx).contains(P_HASH)

    fun setPin(ctx: Context, pin: String) {
        prefs(ctx).edit()
            .putString(P_HASH, hash(pin))
            .putLong(P_UNLOCKED, System.currentTimeMillis())
            .apply()
    }

    fun check(ctx: Context, pin: String): Boolean =
        hash(pin) == prefs(ctx).getString(P_HASH, "")

    fun markUnlocked(ctx: Context) {
        prefs(ctx).edit()
            .putLong(P_UNLOCKED, System.currentTimeMillis()).apply()
    }

    /** Expire the unlock window immediately (manual "lock now"). */
    fun relock(ctx: Context) {
        prefs(ctx).edit().putLong(P_UNLOCKED, 0).apply()
    }

    fun unlocked(ctx: Context): Boolean {
        if (!hasPin(ctx)) return true
        return System.currentTimeMillis() -
            prefs(ctx).getLong(P_UNLOCKED, 0) < UNLOCK_MS
    }
}
