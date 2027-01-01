package com.michael.streamremote

import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ShortcutInfo
import android.content.pm.ShortcutManager
import android.graphics.drawable.Icon
import android.os.CancellationSignal
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.View
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.EditText
import android.app.AlertDialog
import android.widget.Spinner
import android.widget.TextView
import java.util.concurrent.Executors

/**
 * Button remote + pairing screen. First run: enter endpoint + token.
 * Paired: big buttons send the same validated ops the voice path uses.
 */
class MainActivity : Activity() {

    companion object { const val BUILD = BuildConfig.VERSION_NAME }

    private val executor = Executors.newSingleThreadExecutor()
    // Arm beats must not queue behind long blocking calls (helper
    // install can take minutes) — separate pool keeps them timely.
    private val netExec = Executors.newCachedThreadPool()
    private val handler = Handler(Looper.getMainLooper())
    private lateinit var pairingView: View
    private lateinit var remoteView: View
    private lateinit var hostsView: View
    private lateinit var hostsList: android.widget.LinearLayout
    private lateinit var navbar: View
    private lateinit var lockView: View
    private lateinit var lastResult: TextView
    private var settingPin = false

    /** Presence heartbeat: arms ONLY the selected host's task tier while
     *  the app is in front — other paired machines stay disarmed. Stops
     *  on pause — 2 minutes later that host disarms on its own. */
    private val armBeat = object : Runnable {
        override fun run() {
            netExec.execute {
                PairingStore.activeHost(this@MainActivity)?.let { h ->
                    runCatching { RemoteClient.arm(this@MainActivity, h) }
                }
            }
            handler.postDelayed(this, 45_000)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        pairingView = findViewById(R.id.pairing)
        remoteView = findViewById(R.id.remote)
        hostsView = findViewById(R.id.hosts)
        hostsList = findViewById(R.id.hosts_list)
        navbar = findViewById(R.id.navbar)
        lockView = findViewById(R.id.lock)
        lastResult = findViewById(R.id.last_result)

        findViewById<Button>(R.id.nav_remote).setOnClickListener {
            if (PairingStore.isPaired(this)) showRemote() }
        findViewById<Button>(R.id.nav_listen).setOnClickListener {
            startActivity(Intent(this, VoiceActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP)) }
        findViewById<Button>(R.id.nav_hosts).setOnClickListener {
            if (PairingStore.isPaired(this)) showHosts() }

        findViewById<Button>(R.id.btn_pair_save).setOnClickListener { savePairing() }
        findViewById<Button>(R.id.btn_pair_code).setOnClickListener {
            redeemPairCode() }
        findViewById<Button>(R.id.btn_bluey).setOnClickListener {
            send(PhraseTable.Parsed("watch", title = "bluey")) }
        findViewById<Button>(R.id.btn_pause).setOnClickListener {
            send(PhraseTable.Parsed("pause")) }
        findViewById<Button>(R.id.btn_resume).setOnClickListener {
            send(PhraseTable.Parsed("resume")) }
        findViewById<Button>(R.id.btn_mic).setOnClickListener {
            startActivity(Intent(this, VoiceActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP)) }
        findViewById<Button>(R.id.btn_pin).setOnClickListener { pinShortcut() }
        findViewById<Button>(R.id.btn_perms).setOnClickListener {
            requestPerms() }
        findViewById<Button>(R.id.btn_addhost).setOnClickListener {
            showPairing() }
        findViewById<Button>(R.id.btn_setpin).setOnClickListener {
            settingPin = true; showLock() }
        findViewById<Button>(R.id.btn_locknow).setOnClickListener {
            // Expire the window immediately — verify the gate (and the
            // fingerprint prompt) without waiting 5 minutes.
            LockStore.relock(this)
            settingPin = false
            showLock()
        }
        findViewById<Button>(R.id.btn_unlock).setOnClickListener { tryUnlock() }
        findViewById<Button>(R.id.btn_fav).setOnClickListener {
            offerFavorite() }
        findViewById<Button>(R.id.btn_strictlocal).setOnClickListener {
            val on = !SpeechHelper.strictLocal(this)
            SpeechHelper.setStrictLocal(this, on)
            refreshStrictLocal()
            lastResult.text = if (on)
                "On-device speech only — cloud recognizer disabled"
            else "Speech may use the network recognizer"
        }
        refreshStrictLocal()

        if (LockStore.hasPin(this) && !LockStore.unlocked(this)) {
            showLock()
        } else if (intent.data?.scheme == "sr" &&
                   intent.data?.host == "pair") {
            // Scanned QR / tapped pairing link arrives already filled
            showPairing()
            findViewById<EditText>(R.id.pair_code).setText(
                intent.dataString)
            redeemPairCode()
        } else if (PairingStore.isPaired(this)) {
            if (intent.getStringExtra("tab") == "hosts") showHosts()
            else showRemote()
        } else {
            showPairing()
        }

        // Surface the last crash for field debugging
        val crash = java.io.File(filesDir, "crash.log")
        if (crash.exists()) {
            lastResult.text = "Last crash:\n" +
                crash.readText().lines().take(8).joinToString("\n")
            crash.delete()
        }
    }

    private fun refreshStrictLocal() {
        findViewById<Button>(R.id.btn_strictlocal).text =
            "On-device speech: " +
                if (SpeechHelper.strictLocal(this)) "on" else "off"
    }

    private fun showPairing() {
        pairingView.visibility = View.VISIBLE
        remoteView.visibility = View.GONE
        hostsView.visibility = View.GONE
        navbar.visibility = View.GONE
        lockView.visibility = View.GONE
    }

    private fun showRemote() {
        pairingView.visibility = View.GONE
        remoteView.visibility = View.VISIBLE
        hostsView.visibility = View.GONE
        navbar.visibility = View.VISIBLE
        lockView.visibility = View.GONE
        refreshHosts()
    }

    private fun showHosts() {
        pairingView.visibility = View.GONE
        remoteView.visibility = View.GONE
        hostsView.visibility = View.VISIBLE
        navbar.visibility = View.VISIBLE
        lockView.visibility = View.GONE
        buildHosts()
    }

    /** Hosts screen: one row per paired host — label + endpoint +
     *  cert-pin badge, with Use (make active) and Remove buttons. */
    private fun buildHosts() {
        hostsList.removeAllViews()
        val active = PairingStore.activeHost(this)?.label
        PairingStore.hosts(this).forEach { h ->
            val row = android.widget.LinearLayout(this).apply {
                orientation = android.widget.LinearLayout.VERTICAL
                setPadding(0, 8, 0, 8)
            }
            row.addView(TextView(this).apply {
                text = buildString {
                    append(h.label)
                    if (h.label == active) append("  (active)")
                    append("\n").append(h.endpoint)
                    if (h.certPin != null) append("\ncert pinned")
                }
                textSize = 15f
            })
            val btns = android.widget.LinearLayout(this).apply {
                orientation = android.widget.LinearLayout.HORIZONTAL }
            if (h.label != active) {
                btns.addView(Button(this).apply {
                    text = "Use"
                    setOnClickListener {
                        PairingStore.setActive(this@MainActivity, h.label)
                        buildHosts()
                        lastResult.text = "Host: ${h.label}"
                    }
                })
            }
            btns.addView(Button(this).apply {
                text = "Remove"
                setOnClickListener {
                    PairingStore.remove(this@MainActivity, h.label)
                    if (PairingStore.isPaired(this@MainActivity)) buildHosts()
                    else showPairing()
                }
            })
            row.addView(btns)
            hostsList.addView(row)
        }
    }

    private fun showLock() {
        pairingView.visibility = View.GONE
        remoteView.visibility = View.GONE
        hostsView.visibility = View.GONE
        navbar.visibility = View.GONE
        lockView.visibility = View.VISIBLE
        findViewById<TextView>(R.id.lock_title).text =
            if (settingPin) "Choose an app PIN" else "App PIN"
        findViewById<Button>(R.id.btn_unlock).text =
            if (settingPin) "Set PIN" else "Unlock"
        findViewById<EditText>(R.id.lock_pin).text.clear()
        findViewById<TextView>(R.id.lock_status).text =
            if (settingPin) ""
            else "fingerprint can unlock instead — prompting…"
        if (!settingPin) {
            // authenticate() needs a resumed activity — calling it
            // during onCreate (cold start) is silently dropped. Post
            // past onResume so the window is focused.
            handler.postDelayed({ promptBiometric() }, 250)
        }
    }

    /** Fingerprint as an alternative to the PIN — same unlock gate,
     *  whichever succeeds first. Framework API (deprecated since 30
     *  but supported on 31+); androidx.biometric would need a
     *  FragmentActivity + deps this minimal app doesn't carry. */
    private fun promptBiometric() {
        val st = findViewById<TextView>(R.id.lock_status)
        if (!packageManager.hasSystemFeature(
                PackageManager.FEATURE_FINGERPRINT)) {
            st.text = "No fingerprint sensor — enter PIN"
            return
        }
        @Suppress("DEPRECATION")
        val bp = android.hardware.biometrics.BiometricPrompt.Builder(this)
            .setTitle("Stream Remote")
            .setSubtitle("Fingerprint or enter PIN")
            // API 30+ default includes DEVICE_CREDENTIAL, which can't
            // combine with a negative button — authenticate() throws.
            .setAllowedAuthenticators(
                android.hardware.biometrics.BiometricManager
                    .Authenticators.BIOMETRIC_WEAK)
            .setNegativeButton("Use PIN", mainExecutor) { _, _ -> }
            .build()
        try {
            @Suppress("DEPRECATION")
            bp.authenticate(CancellationSignal(), mainExecutor,
                object : android.hardware.biometrics.BiometricPrompt
                    .AuthenticationCallback() {
                    override fun onAuthenticationSucceeded(
                        result: android.hardware.biometrics.BiometricPrompt
                            .AuthenticationResult) {
                        LockStore.markUnlocked(this@MainActivity)
                        if (PairingStore.isPaired(this@MainActivity))
                            showRemote() else showPairing()
                    }
                    override fun onAuthenticationError(
                        errorCode: Int, errString: CharSequence) {
                        // e.g. ERROR_NO_BIOMETRICS when nothing's
                        // enrolled — surface it instead of failing quiet
                        if (errorCode != android.hardware.biometrics
                                .BiometricPrompt.BIOMETRIC_ERROR_CANCELED)
                            st.text = "Fingerprint: $errString"
                    }
                })
        } catch (e: Exception) {
            st.text = "Fingerprint unavailable: " +
                (e.message ?: e.javaClass.simpleName)
        }
    }

    private fun tryUnlock() {
        val pin = findViewById<EditText>(R.id.lock_pin)
            .text.toString().trim()
        val st = findViewById<TextView>(R.id.lock_status)
        when {
            pin.length < 4 -> st.text = "4+ digits"
            settingPin -> {
                LockStore.setPin(this, pin)
                settingPin = false
                showRemote()
                lastResult.text =
                    "PIN set — locks on cold start or after 5 min away"
            }
            LockStore.check(this, pin) -> {
                LockStore.markUnlocked(this)
                if (PairingStore.isPaired(this)) showRemote()
                else showPairing()
            }
            else -> st.text = "Wrong PIN"
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (intent.data?.scheme == "sr" && intent.data?.host == "pair"
                && LockStore.unlocked(this)) {
            showPairing()
            findViewById<EditText>(R.id.pair_code).setText(
                intent.dataString)
            redeemPairCode()
        } else if (intent.getStringExtra("tab") == "hosts" &&
                PairingStore.isPaired(this) && LockStore.unlocked(this))
            showHosts()
    }

    override fun onResume() {
        super.onResume()
        // Re-check on warm resume too: the process can outlive the
        // 5-minute window, and onCreate doesn't re-run in that case.
        if (LockStore.hasPin(this) && !LockStore.unlocked(this)) {
            settingPin = false
            showLock()
            return
        }
        if (LockStore.unlocked(this)) handler.post(armBeat)
        if (hostsView.visibility == View.VISIBLE) buildHosts()
    }

    override fun onPause() {
        handler.removeCallbacks(armBeat)
        super.onPause()
    }

    private var selectingHost = false

    private fun refreshHosts() {
        val hs = PairingStore.hosts(this)
        findViewById<TextView>(R.id.version_line).text =
            "v$BUILD · host: ${PairingStore.activeHost(this)?.label ?: "-"}"
        val spinner = findViewById<Spinner>(R.id.host_spinner)
        spinner.adapter = ArrayAdapter(this,
            android.R.layout.simple_spinner_dropdown_item,
            hs.map { it.label })
        selectingHost = true
        spinner.setSelection(
            hs.indexOfFirst { it.label == PairingStore.activeHost(this)?.label }
                .coerceAtLeast(0))
        spinner.onItemSelectedListener =
            object : AdapterView.OnItemSelectedListener {
                override fun onItemSelected(
                    p: AdapterView<*>?, v: View?, pos: Int, id: Long) {
                    if (selectingHost) { selectingHost = false; return }
                    PairingStore.setActive(this@MainActivity, hs[pos].label)
                    findViewById<TextView>(R.id.version_line).text =
                        "v$BUILD · host: ${hs[pos].label}"
                    lastResult.text = "Host: ${hs[pos].label}"
                    checkPerms()
                    checkCaps()
                }
                override fun onNothingSelected(p: AdapterView<*>?) {}
            }
        selectingHost = false
        checkPerms()
        checkCaps()
    }

    /** /v1/state capabilities decide which buttons exist for THIS host:
     *  media ops only make sense when the host has a connected
     *  browser-pipeline personality. Older hosts (no caps field) keep
     *  all buttons visible. */
    private fun checkCaps() {
        netExec.execute {
            val caps = runCatching {
                RemoteClient.state(this@MainActivity)
            }.getOrNull()?.optJSONObject("capabilities") ?: return@execute
            val mediaOps = caps.optBoolean("media_ops", true)
            // Reachable+authorized (the 200 above), media-capable and
            // browser-ready are three separate facts — a Mac can be
            // fully ready with no Firefox bridge.
            val browserUp = caps.optBoolean("browser_connected", true)
            runOnUiThread {
                val vis = if (mediaOps) View.VISIBLE else View.GONE
                findViewById<Button>(R.id.btn_bluey).visibility = vis
                findViewById<Button>(R.id.btn_pause).visibility = vis
                findViewById<Button>(R.id.btn_resume).visibility = vis
                if (!mediaOps)
                    lastResult.text =
                        "This host has no media controls — voice tasks only"
                else if (!browserUp)
                    lastResult.text = "Firefox disconnected — open the " +
                        "managed Firefox window"
            }
            buildFavorites()
        }
    }

    private var helperMissing = false

    private fun checkPerms() {
        val btn = findViewById<Button>(R.id.btn_perms)
        btn.visibility = View.GONE
        executor.execute {
            val p = runCatching { RemoteClient.permissions(this) }.getOrNull()
            runOnUiThread {
                if (p == null) return@runOnUiThread
                helperMissing = !p.optBoolean("helper_installed", false)
                if (helperMissing) {
                    btn.text = "Install Mac helper"
                    btn.visibility = View.VISIBLE
                    return@runOnUiThread
                }
                val missing = listOf("screen_recording", "accessibility")
                    .filter { !p.optBoolean(it, false) }
                if (missing.isEmpty()) {
                    btn.visibility = View.GONE
                } else {
                    btn.text = "Grant needed: " + missing.joinToString(", ")
                        .replace('_', ' ')
                    btn.visibility = View.VISIBLE
                }
            }
        }
    }

    private fun requestPerms() {
        lastResult.text =
            if (helperMissing) "Building + installing helper…"
            else "Requesting…"
        executor.execute {
            val msg = if (helperMissing)
                RemoteClient.installHelper(this)
            else RemoteClient.requestPermissions(this)
            runOnUiThread {
                lastResult.text = msg ?: "No permission request on this host"
                handler.postDelayed({ checkPerms() },
                    if (helperMissing) 5_000 else 15_000)
            }
        }
    }

    /** "Pair with code" — the URI the computer displayed carries
     *  endpoint + cert fingerprint + single-use invite, so the phone
     *  is already pinned when it redeems (no TOFU step). The host
     *  must approve on its own screen; the credential this device
     *  gets back is its own — revoking it leaves other phones alone. */
    private fun redeemPairCode() {
        val raw = findViewById<EditText>(R.id.pair_code)
            .text.toString().trim()
        val status = findViewById<TextView>(R.id.pair_status)
        val uri = try { android.net.Uri.parse(raw) } catch (e: Exception) { null }
        if (uri == null || uri.scheme != "sr" || uri.host != "pair") {
            status.text = "That doesn't look like a pairing code " +
                "(starts sr://pair?)"
            return
        }
        val endpoint = uri.getQueryParameter("e") ?: ""
        val invite = uri.getQueryParameter("i") ?: ""
        val pin = (uri.getQueryParameter("f") ?: "")
            .replace(":", "")
            .chunked(2).joinToString(":") { it.uppercase() }
        val label = uri.getQueryParameter("l") ?: ""
        if (!endpoint.startsWith("https://") || invite.isEmpty()) {
            status.text = "Pairing code is missing its endpoint or invite"
            return
        }
        val ep = endpoint.removeSuffix("/")
        val device = "${android.os.Build.MANUFACTURER} " +
            android.os.Build.MODEL
        status.text = "Asking $ep to pair…"
        netExec.execute {
            var attempts = 0
            while (attempts < 150) {   // ~5min: invite window + slack
                val resp = RemoteClient.redeem(ep, pin, invite, device)
                if (resp == null) {
                    runOnUiThread { status.text = getString(R.string.offline) }
                    return@execute
                }
                val o = try { org.json.JSONObject(resp) } catch (e: Exception) { null }
                val code = o?.optString("code") ?: ""
                when {
                    code == "approved" -> {
                        val token = o!!.optString("token", "")
                        if (token.isEmpty()) {
                            runOnUiThread { status.text =
                                "Approved but no credential came back" }
                            return@execute
                        }
                        // Approved credential is pinned by the URI's
                        // fingerprint — verify through the SAME probe
                        // + mapping as manual pairing before saving.
                        val certPin = pin.takeIf { it.isNotEmpty() }
                        val p = RemoteClient.probe(ep, token, certPin)
                        runOnUiThread {
                            finishPairing(label, ep, token, certPin, p)
                        }
                        return@execute
                    }
                    code == "pending" -> {
                        if (attempts == 0) runOnUiThread {
                            status.text = "Approve on the computer to " +
                                "finish pairing…" }
                    }
                    else -> {
                        val msg = o?.optString("message")
                            ?: "Pairing rejected"
                        runOnUiThread { status.text = msg }
                        return@execute
                    }
                }
                attempts++
                try { Thread.sleep(2_000) } catch (e: InterruptedException) {
                    return@execute }
            }
            runOnUiThread { status.text =
                "Timed out waiting for approval — ask for a new code" }
        }
    }

    private fun savePairing() {
        val label = findViewById<EditText>(R.id.pair_label)
            .text.toString().trim()
        val endpoint = findViewById<EditText>(R.id.pair_endpoint)
            .text.toString().trim()
        val token = findViewById<EditText>(R.id.pair_token).text.toString().trim()
        if (!endpoint.startsWith("https://") || token.isEmpty()) {
            findViewById<TextView>(R.id.pair_status).text =
                "Need https:// endpoint and token"
            return
        }
        findViewById<TextView>(R.id.pair_status).text = "Checking endpoint…"
        netExec.execute {
            // Authenticated /v1/state probe before ANYTHING is saved:
            // a CA-valid cert answers directly; a TLS failure on a
            // self-signed LAN host offers to pin the presented cert.
            when (val p = RemoteClient.probe(endpoint, token, null)) {
                is RemoteClient.Probe.CertMismatch -> {
                    val pin = RemoteClient.serverCertFingerprint(endpoint)
                    runOnUiThread {
                        if (pin != null)
                            confirmPin(label, endpoint, token, pin)
                        else findViewById<TextView>(R.id.pair_status).text =
                            "Unreachable — check the address"
                    }
                }
                else -> runOnUiThread {
                    finishPairing(label, endpoint, token, null, p)
                }
            }
        }
    }

    /** One mapping, both cert paths: Connected only on a valid
     *  /v1/state response. A wrong token, changed cert or dead host
     *  each keeps its own actionable state — and a changed cert saves
     *  nothing. A FAILED probe never overwrites a working host of the
     *  same name — remove it first if you really mean to replace it. */
    private fun finishPairing(label: String, endpoint: String,
                              token: String, pin: String?,
                              p: RemoteClient.Probe) {
        val name = label.ifEmpty { "host" }
        val pinned = if (pin != null) " (cert pinned)" else ""
        val replacing = PairingStore.hosts(this).any { it.label == label }
        when (p) {
            is RemoteClient.Probe.Connected -> {
                PairingStore.save(this, label, endpoint, token, pin)
                showRemote()
                lastResult.text = "Connected$pinned: $name"
            }
            is RemoteClient.Probe.AuthRejected -> {
                if (replacing) {
                    findViewById<TextView>(R.id.pair_status).text =
                        "Token rejected — kept the existing pairing " +
                        "for $name (remove it first to replace)"
                } else {
                    PairingStore.save(this, label, endpoint, token, pin)
                    showRemote()
                    lastResult.text =
                        "Saved$pinned: $name — token rejected (check token)"
                }
            }
            is RemoteClient.Probe.Unreachable -> {
                if (replacing) {
                    findViewById<TextView>(R.id.pair_status).text =
                        "Unreachable — kept the existing pairing for " +
                        "$name (remove it first to replace)"
                } else {
                    PairingStore.save(this, label, endpoint, token, pin)
                    showRemote()
                    lastResult.text = "Saved offline$pinned: $name " +
                        "(unreachable — checked on first command)"
                }
            }
            is RemoteClient.Probe.CertMismatch -> {
                findViewById<TextView>(R.id.pair_status).text =
                    "Certificate changed between probes — not saved"
            }
        }
    }

    private fun confirmPin(label: String, endpoint: String,
                           token: String, pin: String) {
        AlertDialog.Builder(this)
            .setTitle("Self-signed certificate")
            .setMessage("The host presented a self-signed certificate.\n\n" +
                "SHA-256:\n$pin\n\nCompare with `deploy/tls.sh --show` on " +
                "the host, then trust to pin it — future connections " +
                "accept only this cert.")
            .setPositiveButton("Trust & pair") { _, _ ->
                findViewById<TextView>(R.id.pair_status).text =
                    "Verifying with pinned cert…"
                netExec.execute {
                    // Trust established — now prove the credentials on
                    // that exact host+cert before saving or claiming
                    // success.
                    val p = RemoteClient.probe(endpoint, token, pin)
                    runOnUiThread {
                        finishPairing(label, endpoint, token, pin, p)
                    }
                }
            }
            .setNegativeButton("Cancel") { _, _ ->
                findViewById<TextView>(R.id.pair_status).text =
                    "Pairing cancelled — certificate not trusted"
            }
            .show()
    }

    private var lastParsed: PhraseTable.Parsed? = null

    private fun send(p: PhraseTable.Parsed) {
        lastResult.text = "Sending…"
        executor.execute {
            val reply = RemoteClient.command(this, p)
            runOnUiThread {
                lastResult.text = when (reply) {
                    is RemoteClient.Reply.Done -> {
                        if (reply.outcome.status == "ok") lastParsed = p
                        reply.outcome.message.ifEmpty {
                            "${reply.outcome.status}: ${reply.outcome.code}" }
                    }
                    is RemoteClient.Reply.AuthFailed ->
                        "Pairing rejected — re-pair on the host"
                    RemoteClient.Reply.Offline -> getString(R.string.offline)
                }
            }
        }
    }

    // ---------- favorites ----------

    /** Display label is the user's name for it; the ACTION is whatever
     *  was saved — a parsed command or a phrase replayed through the
     *  same routing it originally took. The two never conflate. */
    private data class Fav(val label: String, val op: String? = null,
                           val title: String? = null,
                           val text: String? = null)

    private fun saveFav(f: Fav) {
        netExec.execute {
            val msg = RemoteClient.favoriteAdd(this@MainActivity,
                f.label, f.text, f.op, f.title, null)
            runOnUiThread {
                lastResult.text = msg ?: "Couldn't save favorite"
                buildFavorites()
            }
        }
    }

    private fun offerFavorite() {
        val lp = lastParsed
        val lastTask = getSharedPreferences("last", MODE_PRIVATE)
            .getString("task_text", null)
        val choices = mutableListOf<Pair<String, () -> Unit>>()
        lp?.let { p ->
            choices.add("Last command" +
                (p.title?.let { ": $it" } ?: "") to {
                val input = EditText(this).apply {
                    setText(p.title ?: p.op) }
                AlertDialog.Builder(this@MainActivity)
                    .setTitle("Favorite label")
                    .setView(input)
                    .setPositiveButton("Save") { _, _ ->
                        val l = input.text.toString().trim()
                        if (l.isNotEmpty()) saveFav(
                            Fav(l, op = p.op, title = p.title))
                    }
                    .setNegativeButton("Cancel", null).show()
            })
        }
        lastTask?.let { t ->
            choices.add("Last voice task: \"$t\"" to {
                saveFav(Fav(t.take(60), text = t))
            })
        }
        choices.add("Type a phrase…" to {
            val input = EditText(this).apply {
                hint = "e.g. \"play jazz on youtube\"" }
            AlertDialog.Builder(this@MainActivity)
                .setTitle("Phrase favorite")
                .setView(input)
                .setPositiveButton("Save") { _, _ ->
                    val l = input.text.toString().trim()
                    if (l.isNotEmpty()) saveFav(Fav(l, text = l))
                }
                .setNegativeButton("Cancel", null).show()
        })
        AlertDialog.Builder(this)
            .setTitle("Save a favorite")
            .setItems(choices.map { it.first }.toTypedArray()) { _, i ->
                choices[i].second() }
            .setNegativeButton("Cancel", null)
            .show()
    }

    /** Favorites row on the remote screen — tap replays (command when
     *  op is stored, task-tier text otherwise); long-press removes.
     *  org.json optString returns the literal "null" for JSON null —
     *  isNull is the check that matters. */
    private fun buildFavorites() {
        netExec.execute {
            val favs = RemoteClient.favorites(this@MainActivity)
                ?.optJSONArray("favorites") ?: return@execute
            val list = (0 until favs.length()).map { favs.getJSONObject(it) }
            runOnUiThread {
                val box = findViewById<android.widget.LinearLayout>(
                    R.id.favs_list)
                box.removeAllViews()
                list.forEach { f ->
                    box.addView(Button(this@MainActivity).apply {
                        text = "★ " + f.optString("label")
                        textSize = 16f
                        setOnClickListener {
                            val op = if (f.isNull("op")) ""
                                else f.optString("op")
                            val title = if (f.isNull("title")) ""
                                else f.optString("title")
                            val text = if (f.isNull("text")) ""
                                else f.optString("text")
                            when {
                                op.isNotEmpty() ->
                                    send(PhraseTable.Parsed(op,
                                        title = title.ifEmpty { null }))
                                text.isNotEmpty() -> {
                                    lastResult.text = "Sending…"
                                    executor.execute {
                                        val r = RemoteClient.task(
                                            this@MainActivity, text)
                                        runOnUiThread {
                                            lastResult.text =
                                                when (r) {
                                                    is RemoteClient.Reply.Done ->
                                                        r.outcome.message
                                                    else -> getString(R.string.offline)
                                                }
                                        }
                                    }
                                }
                            }
                        }
                        setOnLongClickListener {
                            netExec.execute {
                                RemoteClient.favoriteRemove(
                                    this@MainActivity,
                                    f.optString("fav_id"))
                                runOnUiThread { buildFavorites() }
                            }
                            true
                        }
                    })
                }
            }
        }
    }

    private fun pinShortcut() {
        val sm = getSystemService(ShortcutManager::class.java) ?: return
        if (!sm.isRequestPinShortcutSupported) {
            lastResult.text = "Launcher can't pin shortcuts"
            return
        }
        val info = ShortcutInfo.Builder(this, "listen")
            .setShortLabel(getString(R.string.sc_listen))
            .setIcon(Icon.createWithResource(this, R.mipmap.ic_launcher))
            .setIntent(Intent(this, VoiceActivity::class.java)
                .setAction(Intent.ACTION_VIEW))
            .build()
        sm.requestPinShortcut(info, null)
        lastResult.text = "Check your home screen"
    }

    override fun onDestroy() {
        executor.shutdown()
        netExec.shutdown()
        super.onDestroy()
    }
}
