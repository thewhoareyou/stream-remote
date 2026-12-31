package com.michael.streamremote

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PhraseTableTest {

    @Test fun pauseVariants() {
        assertEquals("pause", PhraseTable.parse("pause")!!.op)
        assertEquals("pause", PhraseTable.parse("pause it")!!.op)
        // pause is target-agnostic — trailing words don't block it
        assertEquals("pause", PhraseTable.parse("pause bluey")!!.op)
        assertEquals("pause", PhraseTable.parse("pause the show")!!.op)
        assertEquals("resume", PhraseTable.parse("resume")!!.op)
        assertEquals("resume", PhraseTable.parse("keep playing")!!.op)
    }

    @Test fun genericWatch() {
        val p = PhraseTable.parse("watch the office")!!
        assertEquals("watch", p.op)
        assertEquals("the office", p.title)
        assertEquals("bluey", PhraseTable.parse("watch bluey")!!.title)
        assertEquals("taskmaster",
            PhraseTable.parse("put on taskmaster")!!.title)
        assertEquals("the office",
            PhraseTable.parse("put the office on")!!.title)
        assertEquals("mrbeast",
            PhraseTable.parse("play mrbeast")!!.title)
        assertEquals("spotify",
            PhraseTable.parse("open spotify")!!.title)
    }

    @Test fun genericDetails() {
        val p = PhraseTable.parse("show taskmaster details")!!
        assertEquals("details", p.op)
        assertEquals("taskmaster", p.title)
        assertEquals("details",
            PhraseTable.parse("bluey details")!!.op)
    }

    @Test fun unmatchedReturnsNull() {
        assertNull(PhraseTable.parse("how tall is the eiffel tower"))
        assertNull(PhraseTable.parse("don't pause"))
    }

    @Test fun navOps() {
        assertEquals("next_episode", PhraseTable.parse("next episode")!!.op)
        assertEquals("skip_intro", PhraseTable.parse("skip intro")!!.op)
        assertEquals(-10, PhraseTable.parse("back 10 seconds")!!.seconds)
        assertEquals(30, PhraseTable.parse("forward 30 seconds")!!.seconds)
        assertEquals(-10, PhraseTable.parse("volume down")!!.points)
    }

    @Test fun skipAd() {
        assertEquals("skip_ad", PhraseTable.parse("skip the ad")!!.op)
        assertEquals("skip_ad", PhraseTable.parse("skip ad")!!.op)
        assertEquals("skip_ad", PhraseTable.parse("skip this ad")!!.op)
    }
}
