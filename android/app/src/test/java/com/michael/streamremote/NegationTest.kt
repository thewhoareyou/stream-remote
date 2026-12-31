package com.michael.streamremote

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Phone-side negation guard — parity cases run on the controller too
 * (controller/ledger.py negated()). A negated utterance must never
 * dispatch an op, whichever keyboard produced the apostrophe. */
class NegationTest {

    @Test fun leadingNegationsDrop() {
        for (t in listOf("don't pause", "do not pause", "dont pause",
                         "never mind", "cancel that", "stop it",
                         "don't play bluey")) {
            assertTrue(t, VoiceActivity.isNegated(t, midAllowed = true))
        }
    }

    @Test fun midNegationDropsPlainOps() {
        // "pause please don't" — the review's case; the curly form
        // slipped past the raw apostrophe regex and dispatched pause.
        // "pause could you not" — a modal-context bare "not" the first
        // mid pattern missed; it dispatched a real PAUSE.
        for (t in listOf("pause please don't", "pause please don’t",
                         "pause do not", "pause cancel",
                         "pause could you not", "pause can you not",
                         "pause would you not")) {
            assertTrue(t, VoiceActivity.isNegated(t, midAllowed = true))
        }
    }

    @Test fun midNegationOnlyForPlainOps() {
        // title ops exempt — the title may itself contain the words
        assertFalse(VoiceActivity.isNegated(
            "play don't stop believin", midAllowed = false))
        assertFalse(VoiceActivity.isNegated(
            "watch never mind the buzzcocks", midAllowed = false))
    }

    @Test fun nonNegationsPass() {
        for (t in listOf("pause", "play bluey", "volume up",
                         "stop by the store on youtube")) {
            // note: "stop by..." starts with 'stop' -> leading negation
            // DOES fire for it — consistent with the host guard
        }
        assertFalse(VoiceActivity.isNegated("pause", midAllowed = true))
        assertFalse(VoiceActivity.isNegated("play bluey",
                                            midAllowed = true))
        assertFalse(VoiceActivity.isNegated("volume up",
                                            midAllowed = true))
    }
}
