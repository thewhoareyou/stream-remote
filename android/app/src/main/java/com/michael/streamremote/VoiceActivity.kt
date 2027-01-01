package com.michael.streamremote

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.VibrationEffect
import android.os.Vibrator
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import java.util.UUID
import java.util.concurrent.Executors

/**
 * Press-to-record remote behind the pinned "Listen" shortcut.
 * The screen splits into labeled zones — one per paired host:
 * tap a zone -> haptic, captures one utterance -> parses and sends
 * to THAT host -> result appends to the log -> back to idle.
 * Tap while listening stops the capture early. Back button exits.
 */
class VoiceActivity : Activity() {

    private enum class Phase { IDLE, LISTENING, SENDING, DONE }

    private val handler = Handler(Looper.getMainLooper())
    private val executor = Executors.newSingleThreadExecutor()
    // Polls/heartbeats can't share the single thread — a blocking
    // task call would starve them for the whole task duration.
    private val netExec = Executors.newCachedThreadPool()
    private var speech: SpeechHelper? = null
    private var phase = Phase.IDLE
    private val log = ArrayDeque<String>()
    private var zoneHost: PairingStore.Host? = null

    private lateinit var status: TextView
    private lateinit var result: TextView
    private lateinit var spinner: ProgressBar
    private lateinit var zones: LinearLayout
    private lateinit var feedbackBtn: Button
    private var engineTag = ""
    private var lastInteraction: String? = null
    private var lastHost: PairingStore.Host? = null

    private val stopper = Runnable { speech?.stop() }

    private val armBeat = object : Runnable {
        override fun run() {
            netExec.execute {
                // Only the selected host stays armed — background heartbeats
                // must not arm every paired machine.
                PairingStore.activeHost(this@VoiceActivity)?.let { h ->
                    runCatching { RemoteClient.arm(this@VoiceActivity, h) }
                }
            }
            handler.postDelayed(this, 45_000)
        }
    }

    private var lastProgress = ""

    private val progressPoll = object : Runnable {
        override fun run() {
            if (phase != Phase.SENDING) return
            netExec.execute {
                val line = runCatching {
                    RemoteClient.taskProgress(
                        this@VoiceActivity, zoneHost) }.getOrNull()
                runOnUiThread {
                    if (phase == Phase.SENDING && !line.isNullOrEmpty()
                        && line != lastProgress) {
                        lastProgress = line
                        status.text = "→ $line"
                        appendLog("→ $line")
                    }
                    handler.postDelayed(this, 2500)
                }
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!LockStore.unlocked(this)) {
            startActivity(Intent(this, MainActivity::class.java))
            finish()
            return
        }
        setContentView(R.layout.activity_voice)
        status = findViewById(R.id.voice_status)
        result = findViewById(R.id.voice_result)
        spinner = findViewById(R.id.voice_spinner)
        zones = findViewById(R.id.zones)
        feedbackBtn = findViewById(R.id.feedback)
        feedbackBtn.setOnClickListener {
            // "That didn't work" — lands on the interaction row so the
            // reviewer weighs the correction above the model's claim.
            val ix = lastInteraction ?: return@setOnClickListener
            feedbackBtn.visibility = View.GONE
            netExec.execute {
                runCatching {
                    RemoteClient.feedback(this@VoiceActivity, ix, lastHost) }
            }
        }
        buildZones()
        findViewById<TextView>(R.id.nav_remote).setOnClickListener {
            startActivity(Intent(this, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP)) }
        findViewById<TextView>(R.id.nav_listen).setOnClickListener { }
        findViewById<TextView>(R.id.nav_hosts).setOnClickListener {
            startActivity(Intent(this, MainActivity::class.java)
                .putExtra("tab", "hosts")
                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP)) }

        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO)
            != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 1)
        } else {
            maybeAutoStart()
        }
    }

    /** One paired host = an unambiguous target — the Listen shortcut
     *  starts recording immediately instead of requiring a zone tap.
     *  Multiple hosts keep the zone picker (the tap IS the choice). */
    private var autoStarted = false

    private fun maybeAutoStart() {
        val hosts = PairingStore.hosts(this)
        if (!autoStarted && hosts.size == 1 && phase == Phase.IDLE
                && checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                    == PackageManager.PERMISSION_GRANTED) {
            autoStarted = true
            startCapture(hosts[0])
        } else if (phase == Phase.IDLE) {
            status.text = "Tap a zone to record"
        }
    }

    /** One equal-height zone per paired host (max 4): 1 fills the
     *  screen, 2 split halves, 3 thirds, 4 quarters. */
    private fun buildZones() {
        val hosts = PairingStore.hosts(this).take(4)
        val labelSize = if (hosts.size > 2) 18f else 28f
        val list: List<PairingStore.Host?> =
            hosts.ifEmpty { listOf(null) }
        list.forEachIndexed { i, h ->
            val cell = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                gravity = Gravity.CENTER
                isClickable = true
                isFocusable = true
                setBackgroundColor(
                    if (i % 2 == 0) 0xFF14181F.toInt() else 0xFF1B212B.toInt())
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f)
                setOnClickListener { onZoneTap(h) }
                addView(TextView(context).apply {
                    text = h?.let { "${it.label}\ntap to record" }
                        ?: "tap to record"
                    gravity = Gravity.CENTER
                    textSize = labelSize
                })
            }
            zones.addView(cell)
            if (i < list.lastIndex) {
                zones.addView(View(this).apply {
                    layoutParams = LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.MATCH_PARENT, 2)
                    setBackgroundColor(0xFF3A4352.toInt())
                })
            }
        }
    }

    override fun onRequestPermissionsResult(
        requestCode: Int, permissions: Array<String>, grantResults: IntArray,
    ) {
        if (grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED) {
            maybeAutoStart()
        } else {
            phase = Phase.DONE
            status.text = getString(R.string.mic_perm)
        }
    }

    override fun onResume() {
        super.onResume()
        // Same warm-resume check as MainActivity: a kept-alive process
        // must re-lock once the 5-minute window expires.
        if (!LockStore.unlocked(this)) {
            startActivity(Intent(this, MainActivity::class.java))
            finish()
            return
        }
        if (phase == Phase.IDLE) {
            zones.removeAllViews()
            buildZones()
        }
        handler.post(armBeat)
    }

    override fun onPause() {
        handler.removeCallbacks(armBeat)
        super.onPause()
    }

    private fun onZoneTap(host: PairingStore.Host?) {
        when (phase) {
            Phase.IDLE -> startCapture(host)
            Phase.LISTENING -> {
                handler.removeCallbacks(stopper)
                speech?.stop()   // finalize with whatever was heard
            }
            Phase.SENDING, Phase.DONE -> Unit
        }
    }

    private fun startCapture(host: PairingStore.Host?) {
        if (host == null) {
            phase = Phase.DONE
            status.text = "Not paired — open Stream Remote first"
            return
        }
        zoneHost = host
        phase = Phase.LISTENING
        status.text = "Listening → ${host.label}"
        // Tapping a zone IS the deliberate act — arm that host now so a
        // task to it isn't refused as disarmed, and warm the pointer
        // model while ASR runs so a VLM step doesn't pay the cold load.
        netExec.execute {
            runCatching { RemoteClient.arm(this@VoiceActivity, host,
                                         warm = true) }
        }
        speech = SpeechHelper(this, object : SpeechHelper.Callback {
            override fun onReady() {
                if (phase != Phase.LISTENING) return
                status.setText(R.string.hearing_ready)
                @Suppress("DEPRECATION")
                runCatching {
                    (getSystemService(VIBRATOR_SERVICE) as? Vibrator)
                        ?.vibrate(VibrationEffect.createOneShot(
                            40, VibrationEffect.DEFAULT_AMPLITUDE))
                }
            }
            override fun onFinal(text: String) {
                if (phase != Phase.LISTENING) return
                status.text = "“$text”"
                // One interaction id for the whole flow: utterance log,
                // routed command, and any task-tier escalation all land
                // on the same ledger row.
                val iid = UUID.randomUUID().toString()
                lastInteraction = iid
                lastHost = zoneHost
                feedbackBtn.visibility = View.GONE
                val p = PhraseTable.parse(text)
                // Mid-negation applies only to plain ops — title ops are
                // exempt because titles legitimately contain these words
                // ("don't stop believing"); task-tier text is guarded by
                // the controller's own negation check.
                val negated = isNegated(
                    text, midAllowed = p != null && p.title == null)
                executor.execute {
                    runCatching { RemoteClient.logUtterance(
                        this@VoiceActivity, text, p, zoneHost,
                        interaction = iid,
                        ignored = negated) }
                }
                when {
                    negated -> {
                        // A negation must never reach the task agent or
                        // a command op — it's a dropped utterance.
                        appendLog("· \"$text\" — ignored")
                        toIdle()
                    }
                    p != null -> send(p, text, iid)
                    else -> sendTask(text, iid)
                }
            }
            override fun onError(message: String) {
                if (phase != Phase.LISTENING) return
                // A capture error is NOT a command failure — mark it
                // with · (quieter) not ✗, tagged with the engine so
                // on-device vs network behavior is visible in the log.
                appendLog("· $message · $engineTag")
                toIdle()
            }
        })
        speech?.start()
        engineTag = speech?.engineName ?: ""
        status.text = "Listening → ${host.label} · $engineTag"
        handler.postDelayed(stopper, CAPTURE_MS)
    }

    private fun send(p: PhraseTable.Parsed, text: String? = null,
                     iid: String? = null) {
        phase = Phase.SENDING
        spinner.visibility = View.VISIBLE
        executor.execute {
            val reply = runCatching {
                RemoteClient.command(this, p, zoneHost, iid) }
                .getOrDefault(RemoteClient.Reply.Offline)
            runOnUiThread {
                // unknown_title = deterministic path can't take it, but
                // the request is legitimate — hand the ORIGINAL words to
                // the task agent instead of failing dead. Arming still
                // gates the escalation the same as any other task.
                if (reply is RemoteClient.Reply.Done
                        && reply.outcome.code == "unknown_title"
                        && text != null) {
                    appendLog("→ not in catalog — asking the agent"
                        + " · $engineTag")
                    sendTask(text, iid)
                    return@runOnUiThread
                }
                spinner.visibility = View.GONE
                val line = when (reply) {
                    is RemoteClient.Reply.Done ->
                        reply.outcome.message.ifEmpty {
                            "${reply.outcome.status}: ${reply.outcome.code}" }
                    is RemoteClient.Reply.AuthFailed ->
                        "Pairing rejected — re-pair on the host"
                    RemoteClient.Reply.Offline -> getString(R.string.offline)
                }
                appendLog("→ $line · $engineTag")
                if (reply is RemoteClient.Reply.Done)
                    feedbackBtn.visibility = View.VISIBLE
                toIdle()
            }
        }
    }

    private fun toIdle() {
        phase = Phase.IDLE
        handler.removeCallbacks(stopper)
        handler.removeCallbacks(progressPoll)
        speech?.destroy()
        speech = null
        zoneHost = null
        status.text = "Tap a zone to record"
    }

    private fun sendTask(text: String, iid: String? = null) {
        phase = Phase.SENDING
        lastProgress = ""
        spinner.visibility = View.VISIBLE
        handler.postDelayed(progressPoll, 1500)
        executor.execute {
            val reply = runCatching {
                RemoteClient.task(this, text, zoneHost, iid) }
                .getOrDefault(RemoteClient.Reply.Offline)
            // The last step line can land after the final poll tick —
            // one extra fetch so fast tasks still show a trail.
            val tail = runCatching {
                RemoteClient.taskProgress(
                    this@VoiceActivity, zoneHost) }.getOrNull()
            runOnUiThread {
                if (!tail.isNullOrEmpty() && tail != lastProgress) {
                    lastProgress = tail
                    appendLog("→ $tail")
                }
                spinner.visibility = View.GONE
                val line = when (reply) {
                    is RemoteClient.Reply.Done ->
                        reply.outcome.message.ifEmpty {
                            "${reply.outcome.status}: ${reply.outcome.code}" }
                    is RemoteClient.Reply.AuthFailed ->
                        "Pairing rejected — re-pair on the host"
                    RemoteClient.Reply.Offline -> getString(R.string.offline)
                }
                appendLog("→ $line · $engineTag")
                if (reply is RemoteClient.Reply.Done) {
                    feedbackBtn.visibility = View.VISIBLE
                    // a spoken task is favorite-able on the Remote tab
                    if (reply.outcome.status == "ok")
                        getSharedPreferences("last", MODE_PRIVATE).edit()
                            .putString("task_text", text)
                            .putString("task_host",
                                zoneHost?.label ?: "").apply()
                }
                toIdle()
            }
        }
    }

    private fun appendLog(line: String) {
        log.addFirst(line)
        while (log.size > 6) log.removeLast()
        result.text = log.joinToString("\n")
    }

    override fun onDestroy() {
        handler.removeCallbacksAndMessages(null)
        speech?.destroy()
        executor.shutdown()
        netExec.shutdown()
        super.onDestroy()
    }

    companion object {
        private const val CAPTURE_MS = 10_000L
        private val NEGATION = Regex(
            "^\\s*(don't|do not|dont|never mind|cancel|stop)\\b",
            RegexOption.IGNORE_CASE)
        // Parity with the controller's _NEGATED mid-forms: bare
        // "not"/"dont" only count after a modal or pronoun, so titles
        // survive ("pause could you not" once dispatched a real pause).
        private val MID_NEGATION = Regex(
            "\\b(don't|do not|dont|never mind|cancel)\\b" +
                "|\\b(do|does|did|would|could|can|should|please|you|i)" +
                "\\s+(not|dont|don't)\\b",
            RegexOption.IGNORE_CASE)

        /** Typed input can carry curly apostrophes ASR never emits —
         * "pause please don’t" dispatched a PAUSE before this. */
        internal fun isNegated(text: String, midAllowed: Boolean): Boolean {
            val t = text.replace('’', '\'').replace('‘', '\'')
            return NEGATION.containsMatchIn(t) ||
                (midAllowed && MID_NEGATION.containsMatchIn(t))
        }
    }
}
