package com.androidsoundmanager.app.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AudioEditTest {

    @Test
    fun untouchedOnlyWhenNothingChanges() {
        assertTrue(Edit(0, 5000).isUntouched(5000))
        assertFalse(Edit(100, 5000).isUntouched(5000))
        assertFalse(Edit(0, 5000, fadeInMs = 500).isUntouched(5000))
        assertFalse(Edit(0, 5000, gainDb = 3f).isUntouched(5000))
        assertFalse(Edit(0, 5000, normalize = true).isUntouched(5000))
    }

    @Test
    fun clampedKeepsAValidSelection() {
        val e = Edit(-50, 99_999, fadeInMs = 9_999, fadeOutMs = -3, gainDb = 99f).clamped(2_000)
        assertEquals(0L, e.startMs)
        assertEquals(2_000L, e.endMs)
        assertEquals(2_000L, e.fadeInMs)
        assertEquals(0L, e.fadeOutMs)
        assertEquals(24f, e.gainDb)
        val tiny = Edit(1_990, 1_995).clamped(2_000)
        assertTrue(tiny.lengthMs >= MIN_SELECTION_MS)
        assertTrue(tiny.endMs <= 2_000)
    }

    @Test
    fun clampRangeKeepsAMinimumSelection() {
        assertEquals(0L to 2_000L, clampRange(-50, 99_999, 2_000))
        assertEquals(1_900L to 2_000L, clampRange(1_990, 1_995, 2_000))
        assertEquals(500L to 600L, clampRange(500, 520, 2_000))
        assertEquals(300L to 1_000L, clampRange(300, 1_000, 2_000))
    }

    @Test
    fun clampRangeHandlesSoundsShorterThanTheMinimum() {
        // A 50 ms sound: the whole sound, instead of an exception from an empty range.
        assertEquals(0L to 50L, clampRange(0, 50, 50))
        assertEquals(0L to 50L, clampRange(40, 45, 50))
        assertEquals(0L to 50L, clampRange(-100, 100, 50)) // nudged either way
        assertEquals(0L to 0L, clampRange(10, 20, 0))
        assertEquals(0L to 0L, clampRange(10, 20, -5))
        assertEquals(0L to 100L, clampRange(30, 40, 100))
    }

    private fun mix(channels: Int, vararg frame: Float): Pair<Float, Float> {
        val (toLeft, toRight) = stereoDownmix(channels)
        var l = 0f
        var r = 0f
        for (c in 0 until channels) {
            l += frame[c] * toLeft[c]
            r += frame[c] * toRight[c]
        }
        return l to r
    }

    @Test
    fun surroundDownmixUsesTheItuMatrix() {
        // 5.1 in Android's order: FL, FR, FC, LFE, BL, BR.
        val norm = 1f + 0.7071f + 0.7071f
        val (cl, cr) = mix(6, 0f, 0f, 1f, 0f, 0f, 0f)
        assertEquals("centre goes to both sides equally", cl, cr, 1e-6f)
        assertEquals(0.7071f / norm, cl, 1e-4f)
        val (ll, lr) = mix(6, 0f, 0f, 0f, 1f, 0f, 0f)
        assertEquals("LFE is dropped", 0f, ll, 1e-6f)
        assertEquals(0f, lr, 1e-6f)
        val (fl, fr) = mix(6, 1f, 0f, 0f, 0f, 0f, 0f)
        assertEquals(1f / norm, fl, 1e-4f)
        assertEquals("front left stays left", 0f, fr, 1e-6f)
        val (bl, br) = mix(6, 0f, 0f, 0f, 0f, 0f, 1f)
        assertEquals(0f, bl, 1e-6f)
        assertEquals(0.7071f / norm, br, 1e-4f)
    }

    @Test
    fun downmixNeverClips() {
        for (channels in 1..10) {
            val full = FloatArray(channels) { 1f }
            val (l, r) = mix(channels, *full)
            assertTrue("$channels channels, left $l", l <= 1f + 1e-5f)
            assertTrue("$channels channels, right $r", r <= 1f + 1e-5f)
        }
        val (l, r) = mix(6, 1f, 1f, 1f, 1f, 1f, 1f)
        assertEquals(1f, l, 1e-5f)
        assertEquals(1f, r, 1e-5f)
    }

    @Test
    fun unusualLayoutsAreAveragedIntoBothSides() {
        val (l, r) = mix(7, 1f, 0f, 0f, 0f, 0f, 0f, 0f)
        assertEquals(1f / 7, l, 1e-6f)
        assertEquals(1f / 7, r, 1e-6f)
        assertEquals(1f to 0f, mix(2, 1f, 0f))
        assertEquals(0.5f to 0.5f, mix(1, 0.5f))
    }

    @Test
    fun gainFromDecibelsOrNormalize() {
        assertEquals(1f, Edit(0, 1).linearGain(0.5f), 1e-6f)
        assertEquals(2f, Edit(0, 1, gainDb = 6.0206f).linearGain(0.5f), 1e-3f)
        assertEquals(NORMALIZE_TARGET / 0.25f, Edit(0, 1, normalize = true).linearGain(0.25f), 1e-6f)
        assertEquals(1f, Edit(0, 1, normalize = true).linearGain(0f), 1e-6f) // silence stays silent
    }

    @Test
    fun envelopeRampsInAndOut() {
        val len = 1000L
        assertEquals(0f, envelope(0, len, 100, 100, 1f), 1e-6f)
        assertEquals(0.5f, envelope(50, len, 100, 100, 1f), 1e-6f)
        assertEquals(2f, envelope(500, len, 100, 100, 2f), 1e-6f)
        assertEquals(0f, envelope(len - 1, len, 100, 100, 1f), 1e-6f)
        assertEquals(0.5f, envelope(len - 51, len, 100, 100, 1f), 1e-6f)
        assertEquals(1f, envelope(0, len, 0, 0, 1f), 1e-6f)
    }

    @Test
    fun analysisPeaksAndBars() {
        val a = Analysis(50, floatArrayOf(0.1f, 0.9f, 0.2f, 0.4f, 0.3f))
        assertEquals(0.9f, a.peakBetween(0, 50), 1e-6f)
        assertEquals(0.4f, a.peakBetween(20, 40), 1e-6f)
        val bars = a.bars(2)
        assertEquals(0.9f, bars[0], 1e-6f)
        assertEquals(0.4f, bars[1], 1e-6f)
        assertEquals(10, a.bars(10).size)
    }

    @Test
    fun peakCollectorWindows() {
        val c = PeakCollector(sampleRate = 1000) // 10 frames per 10 ms window
        repeat(25) { c.add(if (it == 12) -0.75f else 0.1f) }
        val peaks = c.finish()
        assertEquals(3, peaks.size)
        assertEquals(0.75f, peaks[1], 1e-6f)
    }

    @Test
    fun safeFileNames() {
        assertEquals("My tone", safeFileName("  My   tone "))
        assertEquals("a b c", safeFileName("a/b\\c"))
        assertEquals("hidden", safeFileName("...hidden"))
        assertEquals("Sound", safeFileName("???"))
        assertEquals(80, safeFileName("x".repeat(200)).length)
    }
}
