package com.androidsoundmanager.app.data

import java.io.InputStream
import java.io.OutputStream

/*
 * Rules for files that come from other apps (Share, drag and drop, or the file picker). Anything
 * another app hands us is untrusted: it decides the type, the name, and what the stream contains.
 */

/** Largest file copied as-is. Real ringtones are a few MB; this stops endless streams. */
const val MAX_COPY_BYTES = 200L * 1024 * 1024

/**
 * Whether a share is one the editor should open: a single audio or video file, sent as a
 * content:// link. Never file:// links, which could point into this app's private files.
 * Several files and zips go to the add-several-sounds dialog instead, see [shareKind].
 */
fun acceptsShare(action: String?, mime: String?, scheme: String?): Boolean =
    shareKind(action, mime, listOf(scheme)) == ShareKind.EDIT

/** A copy that went over its size limit. */
class FileTooBig(val limit: Long) : EditError("That file is too big to save as a sound.")

/** A copy stopped because the user cancelled (or the screen went away). */
class CopyStopped : Exception("Stopped")

/**
 * Copies [input] to [output], failing with [FileTooBig] once more than [limit] bytes have come
 * through (real bytes, whatever the sender claimed), and with [CopyStopped] as soon as
 * [shouldStop] says so. Returns the number of bytes copied.
 */
fun copyAtMost(
    input: InputStream,
    output: OutputStream,
    limit: Long = MAX_COPY_BYTES,
    shouldStop: () -> Boolean = { false },
): Long {
    val buffer = ByteArray(64 * 1024)
    var total = 0L
    while (true) {
        if (shouldStop()) throw CopyStopped()
        val n = input.read(buffer)
        if (n < 0) return total
        total += n
        if (total > limit) throw FileTooBig(limit)
        output.write(buffer, 0, n)
    }
}
