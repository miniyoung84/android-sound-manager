package com.androidsoundmanager.app.data

/*
 * Rules for adding many sounds at once (several files, a folder, or a zip), kept free of Android
 * so they can be unit-tested. The desktop app follows the same rules.
 *
 * Everything here comes from another app or from inside a zip, so it is untrusted: names are
 * cleaned before they are shown or used, and a name is never used as a path on the phone's
 * storage. Cleaned names only end up in MediaStore's DISPLAY_NAME and RELATIVE_PATH.
 */

/** At most this many sounds are added in one go. */
const val MAX_IMPORT_SOUNDS = 2000

/** At most this much sound data (real bytes read, not what a zip or app claims) per import. */
const val MAX_IMPORT_TOTAL_BYTES = 4L * 1024 * 1024 * 1024

/** A zip is read for at most this many entries (files and folders). */
const val MAX_ZIP_ENTRIES = 20_000

/** A picked folder is walked at most this many levels down... */
const val MAX_WALK_DEPTH = 10

/** ...and for at most this many files and folders. */
const val MAX_WALK_ENTRIES = 20_000

/** Longest folder or file name kept, in characters... */
const val MAX_NAME_LENGTH = 200

/** ...and in bytes, so it (plus an extension) fits the phone's 255-byte file name limit. */
const val MAX_NAME_BYTES = 240

/** Sound files that are added as they are. */
val AUDIO_EXTENSIONS = setOf("mp3", "ogg", "oga", "opus", "m4a", "aac", "wav", "flac", "amr", "mid", "midi")

/** Video files: the editor can take their audio out, one at a time. */
val VIDEO_EXTENSIONS = setOf(
    "mp4", "m4v", "mkv", "webm", "3gp", "3gpp", "3g2", "mov", "avi", "wmv", "flv", "mpg", "mpeg", "ts",
)

/** What zip files are sent as. "application/octet-stream" only counts with a ".zip" name. */
val ZIP_MIME_TYPES = setOf("application/zip", "application/x-zip-compressed")

/** MIME types used when the phone's own table doesn't know an extension. */
private val FALLBACK_MIME = mapOf(
    "mp3" to "audio/mpeg",
    "ogg" to "audio/ogg",
    "oga" to "audio/ogg",
    "opus" to "audio/ogg",
    "m4a" to "audio/mp4",
    "aac" to "audio/aac",
    "wav" to "audio/x-wav",
    "flac" to "audio/flac",
    "amr" to "audio/amr",
    "mid" to "audio/midi",
    "midi" to "audio/midi",
)

/** Why a file wasn't added. Shown to the user next to its name. */
object SkipReason {
    const val VIDEO = "video: open it with One sound to take the audio out"
    const val NOT_AUDIO = "not a sound file this app can add"
    const val ZIP_IN_ZIP = "a zip inside the zip (not opened)"
    const val ZIP_NOT_HERE = "a zip file: add it on its own with A zip file"
    const val NO_NAME = "its name has no usable characters"
    const val TOO_BIG = "bigger than 200 MB"
    const val TOO_MANY = "over the limit of $MAX_IMPORT_SOUNDS sounds at a time"
    const val TOTAL = "over the limit of 4 GB at a time"
    const val TOO_DEEP = "folder more than $MAX_WALK_DEPTH levels deep (not opened)"
    const val NOT_PLAYABLE = "not a playable sound"
    const val CHANGED = "the zip changed while it was being read"
    const val UNREADABLE = "couldn't be read"
}

const val UNSAFE_ZIP_PATHS = "This zip contains unsafe file paths."

/** Where the files of one import came from; decides how folders are named. */
enum class ImportOrigin { FILES, FOLDER, ZIP }

/** Text-direction controls: they can make a name look like something else ("a<U+202E>3pm.exe"). */
private fun isBidiControl(cp: Int) =
    cp in 0x202A..0x202E || cp in 0x2066..0x2069 || cp == 0x200E || cp == 0x200F || cp == 0x061C

/** Characters that FAT-style storage (and Windows, when the phone is plugged in) can't hold. */
private const val RESERVED_CHARS = "\\/:*?\"<>|"

/**
 * A folder or file name from another app or a zip, made safe to show and to store: control
 * characters, text-direction controls and other invisible formatting characters are dropped
 * (except the zero-width joiner and non-joiner, which emoji and some scripts need), characters
 * storage can't hold become "_", leading dots and spaces and trailing dots and spaces go, and it
 * is cut to [MAX_NAME_LENGTH] characters / [MAX_NAME_BYTES] bytes. "" when nothing usable is
 * left (including for "." and ".."): the caller then skips that file or drops that folder level.
 */
fun cleanName(raw: String): String {
    val out = StringBuilder(raw.length)
    var i = 0
    while (i < raw.length) {
        val cp = raw.codePointAt(i)
        i += Character.charCount(cp)
        val type = Character.getType(cp)
        val drop = when {
            cp == 0x200C || cp == 0x200D -> false
            isBidiControl(cp) -> true
            type == Character.CONTROL.toInt() -> true
            type == Character.FORMAT.toInt() -> true
            type == Character.SURROGATE.toInt() -> true // a broken half of a pair
            type == Character.LINE_SEPARATOR.toInt() -> true
            type == Character.PARAGRAPH_SEPARATOR.toInt() -> true
            else -> false
        }
        if (drop) continue
        if (cp < 0x80 && cp.toChar() in RESERVED_CHARS) out.append('_') else out.appendCodePoint(cp)
    }
    var name = trimName(out.toString())
    if (name.codePointCount(0, name.length) > MAX_NAME_LENGTH) {
        name = name.substring(0, name.offsetByCodePoints(0, MAX_NAME_LENGTH))
    }
    while (name.toByteArray(Charsets.UTF_8).size > MAX_NAME_BYTES) {
        name = name.substring(0, name.offsetByCodePoints(0, name.codePointCount(0, name.length) - 1))
    }
    return trimName(name)
}

private fun trimName(name: String): String =
    name.trimStart { it == '.' || it.isWhitespace() }.trimEnd { it == '.' || it.isWhitespace() }

/** Hidden files and folders (".x"), and the "__MACOSX" folder macOS adds to zips. */
fun isHiddenOrSystem(rawName: String): Boolean =
    rawName.startsWith(".") || rawName.equals("__MACOSX", ignoreCase = true)

/** Whether a file is a zip: by its MIME type, or by its name when the type says nothing. */
fun isZipFile(mime: String?, name: String?): Boolean =
    mime?.lowercase() in ZIP_MIME_TYPES ||
        (mime == "application/octet-stream" && name != null && name.endsWith(".zip", ignoreCase = true))

/**
 * The MIME type to save a sound with, from its extension. [lookup] is the phone's own table
 * (MediaStore checks the type against the extension the same way); [FALLBACK_MIME] covers gaps.
 */
fun mimeForExtension(extension: String, lookup: (String) -> String?): String {
    val ext = extension.lowercase()
    return lookup(ext)?.takeIf { it.startsWith("audio/") } ?: FALLBACK_MIME[ext] ?: "audio/mpeg"
}

/** A zip entry's name as folder and file names. Both "/" and "\" separate folders. */
fun splitZipPath(name: String): List<String> = name.split('/', '\\').filter { it.isNotEmpty() }

/** A sound to add: where it comes from ([ref]), the folders it sits in, and its title. */
data class PlannedSound<T>(
    val ref: T,
    /** Cleaned folder names inside the import (below the import's own folder). */
    val folders: List<String>,
    val title: String,
    val extension: String,
    /** The original file name, for messages (clean it before showing it). */
    val name: String,
)

data class Skipped(val name: String, val reason: String)

data class ImportPlan<T>(
    val sounds: List<PlannedSound<T>>,
    val skipped: List<Skipped>,
    /** Hidden files and folders and "__MACOSX" entries left out (counted, not listed). */
    val hidden: Int,
    /** Limits that were reached while looking, and similar remarks. */
    val notes: List<String>,
    /** The folder the import becomes (a picked folder's or zip's name), "" for none. */
    val root: String,
)

/**
 * Collects the files of one import into an [ImportPlan]: decides which are sounds, why the rest
 * are skipped, and which folder each sound goes into.
 *
 * - [ImportOrigin.FILES]: loose files go straight into the destination folder.
 * - [ImportOrigin.FOLDER]: the picked folder becomes a subfolder named [sourceName], keeping its
 *   inner structure.
 * - [ImportOrigin.ZIP]: like a folder named after the zip ([sourceName] without ".zip"), except
 *   when everything in it sits inside one top folder: that folder is used instead (so
 *   "Pack.zip" holding "Pack/..." doesn't become "Pack/Pack/...").
 *
 * [extensionForMime] gives an extension for a MIME type (for files whose name has none).
 */
class ImportPlanner<T>(
    private val origin: ImportOrigin,
    private val sourceName: String = "",
    private val extensionForMime: (String) -> String? = { null },
) {
    private class Candidate<T>(val ref: T, val folders: List<String>, val title: String, val ext: String, val name: String)

    private val candidates = mutableListOf<Candidate<T>>()
    private val skipped = mutableListOf<Skipped>()
    private val notes = mutableListOf<String>()
    private var hidden = 0
    private val tops = mutableSetOf<String>()
    private var loose = false

    /** Sounds found so far (before the per-import limit). */
    val found: Int get() = candidates.size

    /**
     * One file or folder. [path] is its raw folder names inside the import plus its own name.
     * [tooBig]: more than 200 MB was actually read from it.
     */
    fun add(path: List<String>, isDirectory: Boolean, mime: String? = null, ref: T, tooBig: Boolean = false) {
        if (path.isEmpty()) return
        if (path.any(::isHiddenOrSystem)) {
            hidden++
            return
        }
        if (path.size > 1 || isDirectory) tops += path[0] else loose = true
        if (isDirectory) return

        val name = path.last()
        val nameExt = name.substringAfterLast('.', "").lowercase()
        val mimeType = mime?.lowercase()
        if (nameExt == "zip" || isZipFile(mimeType, name)) {
            skip(name, if (origin == ImportOrigin.ZIP) SkipReason.ZIP_IN_ZIP else SkipReason.ZIP_NOT_HERE)
            return
        }
        val ext = when {
            nameExt in AUDIO_EXTENSIONS -> nameExt
            nameExt in VIDEO_EXTENSIONS || mimeType?.startsWith("video/") == true -> {
                skip(name, SkipReason.VIDEO)
                return
            }
            mimeType?.startsWith("audio/") == true ->
                extensionForMime(mimeType)?.lowercase()?.takeIf { it in AUDIO_EXTENSIONS }
            else -> null
        }
        if (ext == null) {
            skip(name, SkipReason.NOT_AUDIO)
            return
        }
        val base = if (ext == nameExt) name.substringBeforeLast('.') else name
        val title = cleanName(base)
        if (title.isEmpty()) {
            skip(name, SkipReason.NO_NAME)
            return
        }
        if (tooBig) {
            skip(name, SkipReason.TOO_BIG)
            return
        }
        candidates += Candidate(ref, path.dropLast(1), title, ext, name)
    }

    fun skip(name: String, reason: String) {
        skipped += Skipped(name, reason)
    }

    /** A hidden folder that wasn't looked into. */
    fun hiddenFolder() {
        hidden++
    }

    fun note(text: String) {
        if (text !in notes) notes += text
    }

    fun build(): ImportPlan<T> {
        var dropFirst = false
        val root = when (origin) {
            ImportOrigin.FILES -> ""
            ImportOrigin.FOLDER -> cleanName(sourceName)
            ImportOrigin.ZIP -> {
                val single = tops.singleOrNull()?.takeIf { !loose }?.let(::cleanName).orEmpty()
                if (single.isNotEmpty()) {
                    dropFirst = true
                    single
                } else {
                    val name = sourceName.substringAfterLast('/')
                    cleanName(if (name.endsWith(".zip", ignoreCase = true)) name.dropLast(4) else name)
                }
            }
        }
        val sounds = mutableListOf<PlannedSound<T>>()
        val overflow = mutableListOf<Skipped>()
        for (c in candidates) {
            if (sounds.size >= MAX_IMPORT_SOUNDS) {
                overflow += Skipped(c.name, SkipReason.TOO_MANY)
                continue
            }
            val inner = (if (dropFirst) c.folders.drop(1) else c.folders).map(::cleanName).filter { it.isNotEmpty() }
            sounds += PlannedSound(c.ref, inner, c.title, c.ext, c.name)
        }
        return ImportPlan(sounds, skipped + overflow, hidden, notes.toList(), root)
    }
}

/**
 * The subfolder (inside Ringtones/, Notifications/ or Alarms/) a sound goes into: the chosen
 * [destination], then the import's own folder [root], then its [inner] folders. At most
 * [MAX_SUBFOLDER_DEPTH] levels: deeper ones are merged into the deepest allowed folder.
 */
fun importFolder(destination: String, root: String, inner: List<String> = emptyList()): String =
    (destination.split('/').filter { it.isNotEmpty() } + listOf(root).filter { it.isNotEmpty() } + inner)
        .take(MAX_SUBFOLDER_DEPTH)
        .joinToString("/")

/** A subfolder path that's safe to save into: "" or 1-3 clean, visible folder names. */
fun isValidSubfolder(folder: String): Boolean {
    if (folder.isEmpty()) return true
    val parts = folder.split('/')
    return parts.size <= MAX_SUBFOLDER_DEPTH && parts.all { it.isNotEmpty() && cleanName(it) == it }
}

/** The destination folder typed in the confirm dialog: usable as-is ([folder]), or why not. */
data class DestinationCheck(val folder: String?, val error: String?)

fun checkDestination(text: String): DestinationCheck {
    val trimmed = text.trim()
    if (trimmed.isEmpty()) return DestinationCheck("", null)
    val parts = trimmed.split('/').map { it.trim() }
    val error = when {
        parts.any { it.isEmpty() } -> "Leave out empty folder names (no “/” at the start or end, or “//”)."
        parts.any { it.startsWith(".") } -> "Folder names can't start with a dot."
        parts.any { cleanName(it) != it } ->
            "Folder names can't contain \\ : * ? \" < > | or invisible characters."
        parts.size > MAX_SUBFOLDER_DEPTH -> "At most $MAX_SUBFOLDER_DEPTH folder levels, like Games/Zelda/Items."
        else -> null
    }
    return if (error == null) DestinationCheck(parts.joinToString("/"), null) else DestinationCheck(null, error)
}

/**
 * Keeps the running total of one import under [maxTotal], counting the bytes actually copied.
 * Each file may be at most [maxFile], and never more than what's left of the total.
 */
class ImportBudget(private val maxTotal: Long = MAX_IMPORT_TOTAL_BYTES, private val maxFile: Long = MAX_COPY_BYTES) {
    var used = 0L
        private set

    /** The most the next file may be. 0 (or less) once the total is used up. */
    fun nextLimit(): Long = minOf(maxFile, maxTotal - used)

    fun record(bytes: Long) {
        used += bytes
    }

    /** Why a file that went over [limit] (a value of [nextLimit]) was skipped. */
    fun reasonFor(limit: Long): String = if (limit < maxFile) SkipReason.TOTAL else SkipReason.TOO_BIG
}

/** What went wrong reading a zip, in words, from the [java.util.zip.ZipException] message. */
fun zipErrorMessage(message: String?): String {
    val m = message.orEmpty().lowercase()
    return when {
        // Android 14+ refuses entries with ".." or an absolute path.
        "invalid zip entry path" in m || "zip entry path" in m -> UNSAFE_ZIP_PATHS
        "encrypted" in m -> "This zip is password-protected, so its sounds can't be read."
        "compression method" in m ->
            "This zip uses a kind of compression the phone can't open. Re-zip it on a computer."
        else -> "This zip is damaged or in a format the phone can't read."
    }
}

/**
 * The skipped files as lines to show: the first [maxNames] as "name: reason" (names cleaned for
 * display), then "and N more", then how many hidden files were left out.
 */
fun summarizeSkipped(skipped: List<Skipped>, hidden: Int, maxNames: Int = 10): List<String> {
    val lines = skipped.take(maxNames).map { "${cleanName(it.name).ifEmpty { "(no name)" }}: ${it.reason}" }.toMutableList()
    if (skipped.size > maxNames) lines += "and ${skipped.size - maxNames} more"
    if (hidden > 0) lines += "$hidden hidden or system ${if (hidden == 1) "file" else "files"} left out"
    return lines
}

fun soundsCount(n: Int): String = if (n == 1) "1 sound" else "$n sounds"

/** The message shown when an import ends. [where] is e.g. "Notifications/Games". */
fun importResultMessage(
    added: Int,
    where: String,
    skipped: List<Skipped>,
    hidden: Int,
    notes: List<String>,
    stopped: Boolean,
    error: String?,
): String = buildString {
    append(
        when {
            added == 0 -> "No sounds were added."
            else -> "Added ${soundsCount(added)} to $where."
        },
    )
    if (stopped) append("\nStopped before the end: what was added stays.")
    if (error != null) append("\n$error")
    for (note in notes) append("\n$note")
    if (skipped.isNotEmpty()) {
        append("\n\nSkipped ${skipped.size}:")
        for (line in summarizeSkipped(skipped, 0)) append("\n• $line")
    }
    if (hidden > 0) append("\n\n$hidden hidden or system ${if (hidden == 1) "file was" else "files were"} left out.")
}

/** What kind of Share the app accepts. */
enum class ShareKind {
    /** One audio or video file: opens in the editor. */
    EDIT,

    /** Several audio files: the add-several-sounds dialog. */
    FILES,

    /** One zip file: the add-several-sounds dialog. */
    ZIP,
}

/**
 * Which kind of share this is, or null if it isn't one the app takes. Every link must be a
 * content:// link: never file://, which could point into this app's private files.
 */
fun shareKind(action: String?, mime: String?, schemes: List<String?>): ShareKind? {
    if (schemes.isEmpty() || schemes.any { it != "content" }) return null
    val type = mime?.lowercase() ?: return null
    return when (action) {
        "android.intent.action.SEND" -> when {
            schemes.size != 1 -> null
            type.startsWith("audio/") || type.startsWith("video/") -> ShareKind.EDIT
            type in ZIP_MIME_TYPES -> ShareKind.ZIP
            else -> null
        }
        "android.intent.action.SEND_MULTIPLE" -> if (type.startsWith("audio/")) ShareKind.FILES else null
        else -> null
    }
}

/** The parts of a link from another app that must look right before it is opened at all. */
fun acceptsIncomingUri(scheme: String?, authority: String?, userInfo: String?): Boolean =
    scheme == "content" && !authority.isNullOrEmpty() && '@' !in authority && userInfo == null

/** Whether something being dragged over the list might be droppable (checked again on drop). */
fun acceptsDropMime(mime: String): Boolean {
    val m = mime.lowercase()
    return m.startsWith("audio/") || m.startsWith("video/") || m in ZIP_MIME_TYPES ||
        m == "application/octet-stream"
}
