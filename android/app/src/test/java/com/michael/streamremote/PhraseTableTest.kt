package com.michael.streamremote

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PhraseTableTest {

    @Test fun `watch aliases`() {
        for (s in listOf("Open Bluey", "play bluey", "put on Bluey",
                         "put bluey on", "Please open Bluey.", "watch bluey")) {
            assertEquals(PhraseTable.Parsed("watch", title = "bluey"),
                PhraseTable.parse(s))
        }
    }

    @Test fun `details never plays`() {
        for (s in listOf("Show Bluey details", "bluey details", "bluey info")) {
            assertEquals(PhraseTable.Parsed("details", title = "bluey"),
                PhraseTable.parse(s))
        }
    }

    @Test fun `pause and resume`() {
        assertEquals(PhraseTable.Parsed("pause"), PhraseTable.parse("Pause"))
        assertEquals(PhraseTable.Parsed("pause"), PhraseTable.parse("pause it"))
        assertEquals(PhraseTable.Parsed("resume"), PhraseTable.parse("resume"))
        assertEquals(PhraseTable.Parsed("resume"), PhraseTable.parse("keep playing"))
        assertEquals(PhraseTable.Parsed("resume"), PhraseTable.parse("play"))
    }

    @Test fun `bounded seeks`() {
        assertEquals(PhraseTable.Parsed("seek", seconds = -10),
            PhraseTable.parse("go back ten seconds"))
        assertEquals(PhraseTable.Parsed("seek", seconds = -10),
            PhraseTable.parse("rewind 10 seconds"))
        assertEquals(PhraseTable.Parsed("seek", seconds = 30),
            PhraseTable.parse("skip ahead thirty seconds"))
    }

    @Test fun `volume steps`() {
        assertEquals(PhraseTable.Parsed("volume_step", points = -10),
            PhraseTable.parse("turn it down"))
        assertEquals(PhraseTable.Parsed("volume_step", points = 10),
            PhraseTable.parse("volume up"))
    }

    @Test fun `episode and intro`() {
        assertEquals(PhraseTable.Parsed("next_episode"),
            PhraseTable.parse("next episode"))
        assertEquals(PhraseTable.Parsed("skip_intro"),
            PhraseTable.parse("skip intro"))
    }

    @Test fun `rejections send nothing`() {
        // negation, compounds, wrong services, unknown phrases, partial noise
        for (s in listOf(
            "don't pause", "open Bluey and skip", "open Netflix",
            "bluey", "pause please don't", "volume", "skip ahead",
            "rewind ten seconds please stop", "what time is it",
            "", "   ", "please",
        )) {
            assertNull("should reject: '$s'", PhraseTable.parse(s))
        }
    }

    @Test fun `normalization`() {
        assertEquals(PhraseTable.Parsed("pause"),
            PhraseTable.parse("  PAUSE!!  "))
        assertEquals(PhraseTable.Parsed("watch", title = "bluey"),
            PhraseTable.parse("open    BLUEY"))
    }
}
