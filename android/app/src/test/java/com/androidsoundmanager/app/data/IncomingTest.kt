package com.androidsoundmanager.app.data

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.InputStream

class IncomingTest {
    private val send = "android.intent.action.SEND"

    @Test
    fun acceptsSharedAudioAndVideo() {
        assertTrue(acceptsShare(send, "audio/mpeg", "content"))
        assertTrue(acceptsShare(send, "video/mp4", "content"))
    }

    @Test
    fun rejectsEverythingElse() {
        assertFalse("file links could reach private files", acceptsShare(send, "audio/mpeg", "file"))
        assertFalse(acceptsShare(send, "audio/mpeg", null))
        assertFalse(acceptsShare(send, "audio/mpeg", "http"))
        assertFalse(acceptsShare(send, "image/png", "content"))
        assertFalse(acceptsShare(send, "*/*", "content"))
        assertFalse(acceptsShare(send, null, "content"))
        assertFalse(acceptsShare("android.intent.action.SEND_MULTIPLE", "audio/mpeg", "content"))
        assertFalse(acceptsShare(null, "audio/mpeg", "content"))
    }

    @Test
    fun sharedLinksComeFromTheClipData() {
        // EXTRA_STREAM only counts where ClipData (which carries the read grant) lists it too.
        assertEquals(listOf("a"), sharedLinks(false, listOf("a"), listOf("a")))
        assertEquals(emptyList<String>(), sharedLinks(false, listOf("a"), listOf("b")))
        assertEquals(listOf("a"), sharedLinks(false, listOf("a"), listOf("b", "a")))
        assertEquals(listOf("b"), sharedLinks(false, emptyList(), listOf("b")))
        assertEquals(emptyList<String>(), sharedLinks(false, emptyList(), listOf("a", "b")))
        assertEquals(emptyList<String>(), sharedLinks<String>(false, emptyList(), emptyList()))
        assertEquals(listOf("a", "c"), sharedLinks(true, listOf("a", "b", "c"), listOf("c", "a")))
        assertEquals(listOf("a", "b"), sharedLinks(true, emptyList(), listOf("a", "b")))
        assertEquals(emptyList<String>(), sharedLinks(true, listOf("a"), emptyList()))
        // No ClipData at all: EXTRA_STREAM is all there is.
        assertEquals(listOf("a"), sharedLinks(false, listOf("a"), null))
        assertEquals(listOf("a", "b"), sharedLinks(true, listOf("a", "b"), null))
        assertEquals(emptyList<String>(), sharedLinks(false, emptyList<String>(), null))
    }

    @Test
    fun copiesSmallFilesExactly() {
        val data = ByteArray(200_000) { it.toByte() }
        val out = ByteArrayOutputStream()
        assertEquals(data.size.toLong(), copyAtMost(ByteArrayInputStream(data), out, limit = 200_000))
        assertArrayEquals(data, out.toByteArray())
    }

    @Test
    fun stopsEndlessStreams() {
        val endless = object : InputStream() {
            override fun read() = 0
            override fun read(b: ByteArray, off: Int, len: Int) = len
        }
        try {
            copyAtMost(endless, ByteArrayOutputStream(), limit = 1_000_000)
            fail("expected the size limit")
        } catch (e: EditError) {
            assertTrue(e.message!!.contains("too big"))
            assertEquals(1_000_000L, (e as FileTooBig).limit)
        }
    }

    @Test
    fun stopsWhenAskedMidCopy() {
        val endless = object : InputStream() {
            override fun read() = 0
            override fun read(b: ByteArray, off: Int, len: Int) = len
        }
        var chunks = 0
        try {
            copyAtMost(endless, ByteArrayOutputStream(), limit = Long.MAX_VALUE) { ++chunks > 3 }
            fail("expected to stop")
        } catch (_: CopyStopped) {
            assertEquals(4, chunks)
        }
    }
}
