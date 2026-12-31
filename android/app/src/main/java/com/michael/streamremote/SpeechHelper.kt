package com.michael.streamremote

import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer

/**
 * Single-shot recognition session. Prefers the on-device recognizer on
 * API 31+; on API 33+ adds bias phrases. Final text only — partials are
 * never delivered to the caller.
 */
class SpeechHelper(
    private val ctx: Context,
    private val cb: Callback,
) {
    interface Callback {
        fun onReady()
        fun onFinal(text: String)
        fun onError(message: String)
    }

    private var recognizer: SpeechRecognizer? = null
    private val handler = Handler(Looper.getMainLooper())
    private var finished = false

    /** Which engine actually handled this session — shown in the log so
     *  on-device vs network behavior is observable, not assumed. */
    var engineName = "unknown"
        private set

    val onDeviceAvailable: Boolean
        get() = Build.VERSION.SDK_INT >= 31 && runCatching {
            SpeechRecognizer.isOnDeviceRecognitionAvailable(ctx)
        }.getOrDefault(false)

    fun start() {
        finished = false
        // createOnDeviceSpeechRecognizer/createSpeechRecognizer may throw or
        // return null on devices without a compatible recognition service.
        // strictLocal: refuse the networked fallback entirely — audio
        // never leaves the device when the on-device engine is missing.
        var onDevice = false
        recognizer = try {
            if (onDeviceAvailable)
                SpeechRecognizer.createOnDeviceSpeechRecognizer(ctx)
                    .also { onDevice = true }
            else null
        } catch (e: Exception) {
            null
        } ?: if (strictLocal(ctx)) null
             else runCatching { SpeechRecognizer.createSpeechRecognizer(ctx) }
                .getOrNull()
        engineName = if (onDevice) "on-device" else "network"
        if (recognizer == null) {
            cb.onError(if (strictLocal(ctx))
                "On-device speech unavailable (strict-local is on)"
                else "No speech recognizer on this device")
            return
        }
        recognizer?.setRecognitionListener(listener)
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, false)
            putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 3)
            putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, "en-US")
            if (Build.VERSION.SDK_INT >= 33) {
                putStringArrayListExtra(RecognizerIntent.EXTRA_BIASING_STRINGS,
                    arrayListOf("pause", "resume", "watch", "play",
                        "next episode", "skip intro", "search",
                        "volume up", "volume down"))
            }
        }
        try {
            recognizer?.startListening(intent)
        } catch (e: Exception) {
            finished = true
            cb.onError("Recognizer failed: ${e.message ?: e.javaClass.simpleName}")
        }
    }

    fun stop() = runOnMain { recognizer?.stopListening() }

    fun destroy() = runOnMain {
        finished = true
        recognizer?.destroy()
        recognizer = null
    }

    private fun runOnMain(f: () -> Unit) {
        if (Looper.myLooper() == Looper.getMainLooper()) f()
        else handler.post(f)
    }

    private val listener = object : RecognitionListener {
        override fun onReadyForSpeech(params: Bundle?) = cb.onReady()
        override fun onBeginningOfSpeech() {}
        override fun onRmsChanged(rmsdB: Float) {}
        override fun onBufferReceived(buffer: ByteArray?) {}
        override fun onPartialResults(partialResults: Bundle?) {}
        override fun onEvent(eventType: Int, params: Bundle?) {}

        override fun onEndOfSpeech() {}

        override fun onResults(results: Bundle?) {
            if (finished) return
            finished = true
            val text = results
                ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                ?.firstOrNull().orEmpty()
            if (text.isEmpty()) cb.onError("Nothing heard") else cb.onFinal(text)
        }

        override fun onError(error: Int) {
            if (finished) return
            finished = true
            cb.onError(when (error) {
                SpeechRecognizer.ERROR_AUDIO -> "Audio error"
                SpeechRecognizer.ERROR_NO_MATCH -> "No match"
                SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "Nothing heard"
                SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "No mic permission"
                else -> "Recognizer error $error"
            })
        }
    }

    companion object {
        fun strictLocal(ctx: Context): Boolean =
            ctx.getSharedPreferences("settings", Context.MODE_PRIVATE)
                .getBoolean("strict_local_speech", false)

        fun setStrictLocal(ctx: Context, on: Boolean) {
            ctx.getSharedPreferences("settings", Context.MODE_PRIVATE)
                .edit().putBoolean("strict_local_speech", on).apply()
        }
    }
}
