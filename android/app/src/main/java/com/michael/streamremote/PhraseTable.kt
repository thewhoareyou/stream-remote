package com.michael.streamremote

/**
 * Versioned phrase table — whole-utterance exact matching only.
 *
 * Rules from spec §3: normalize case/whitespace/punctuation and number words;
 * allow only listed aliases plus polite wrappers; reject negation, compounds,
 * and anything not listed. A non-match returns null and sends nothing.
 */
object PhraseTable {
    const val VERSION = 1

    data class Parsed(
        val op: String,
        val title: String? = null,
        val seconds: Int? = null,
        val points: Int? = null,
    )

    private val NUMBER_WORDS = mapOf(
        "ten" to 10, "thirty" to 30,
    )

    private val POLITE = listOf("please", "thanks", "thank you")

    fun parse(raw: String): Parsed? {
        var s = raw.lowercase()
            .replace(Regex("[^a-z0-9 ]"), " ")
            .replace(Regex("\\s+"), " ")
            .trim()
        if (s.isEmpty()) return null

        // number words -> digits
        s = s.split(" ").joinToString(" ") { w -> NUMBER_WORDS[w]?.toString() ?: w }

        // strip polite wrappers at either end
        var changed = true
        while (changed) {
            changed = false
            for (p in POLITE) {
                if (s.startsWith("$p ")) { s = s.removePrefix("$p "); changed = true }
                if (s.endsWith(" $p")) { s = s.removeSuffix(" $p"); changed = true }
                if (s == p) { s = ""; changed = true }
            }
        }
        if (s.isEmpty()) return null

        return when {
            // watch — "open bluey", "play bluey", "put on bluey", "put bluey on"
            s in setOf(
                "open bluey", "play bluey", "put on bluey", "put bluey on",
                "watch bluey",
            ) -> Parsed("watch", title = "bluey")

            // details — "show bluey details", never a playback control
            s in setOf(
                "show bluey details", "bluey details", "bluey info",
                "show bluey info",
            ) -> Parsed("details", title = "bluey")

            // pause / resume — already-in-state is a successful no-op
            s in setOf("pause", "pause it", "pause that") -> Parsed("pause")
            s in setOf(
                "resume", "keep playing", "play", "play it", "unpause",
            ) -> Parsed("resume")

            // bounded seeks only
            s in setOf(
                "go back 10 seconds", "rewind 10 seconds",
                "back 10 seconds", "rewind 10",
            ) -> Parsed("seek", seconds = -10)
            s in setOf(
                "skip ahead 30 seconds", "forward 30 seconds",
                "fast forward 30 seconds", "skip ahead 30",
            ) -> Parsed("seek", seconds = 30)

            // volume steps — only the managed player
            s in setOf(
                "volume down", "turn it down", "turn down", "quieter",
            ) -> Parsed("volume_step", points = -10)
            s in setOf(
                "volume up", "turn it up", "turn up", "louder",
            ) -> Parsed("volume_step", points = 10)

            s in setOf("next episode", "next") -> Parsed("next_episode")
            s in setOf("skip intro", "skip the intro") -> Parsed("skip_intro")

            else -> null
        }
    }
}
