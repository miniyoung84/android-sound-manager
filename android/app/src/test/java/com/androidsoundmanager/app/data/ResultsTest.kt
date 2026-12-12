package com.androidsoundmanager.app.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.IOException
import kotlin.coroutines.cancellation.CancellationException

class ResultsTest {
    @Test
    fun successAndFailureBecomeResults() {
        assertEquals(42, runCatchingCancellable { 42 }.getOrNull())
        val failed = runCatchingCancellable<Int> { throw IOException("nope") }
        assertTrue(failed.exceptionOrNull() is IOException)
    }

    @Test
    fun cancellationIsNotSwallowed() {
        try {
            runCatchingCancellable<Int> { throw CancellationException("left the screen") }
            fail("cancellation should pass through")
        } catch (e: CancellationException) {
            assertEquals("left the screen", e.message)
        }
    }
}
