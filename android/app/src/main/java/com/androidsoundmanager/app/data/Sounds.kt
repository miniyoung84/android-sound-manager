package com.androidsoundmanager.app.data

import android.app.PendingIntent
import android.content.ContentUris
import android.content.ContentValues
import android.content.Context
import android.media.RingtoneManager
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.os.Process
import android.provider.MediaStore
import android.provider.OpenableColumns
import android.provider.Settings
import android.webkit.MimeTypeMap
import androidx.annotation.RequiresApi
import java.io.IOException
import java.io.OutputStream

/** The three shared folders Android's sound pickers read from. */
enum class SoundType(val folder: String, val ringtoneType: Int, val label: String) {
    RINGTONE(Environment.DIRECTORY_RINGTONES, RingtoneManager.TYPE_RINGTONE, "ringtone"),
    NOTIFICATION(
        Environment.DIRECTORY_NOTIFICATIONS,
        RingtoneManager.TYPE_NOTIFICATION,
        "notification sound",
    ),
    ALARM(Environment.DIRECTORY_ALARMS, RingtoneManager.TYPE_ALARM, "alarm"),
}

data class Sound(
    val id: Long,
    val title: String,
    val fileName: String,
    val durationMs: Long,
    val sizeBytes: Long,
    /** Subfolder inside the sound folder, e.g. "Cartoons" or "Games/Zelda"; "" = top level. */
    val folder: String = "",
) {
    val uri: Uri get() = ContentUris.withAppendedId(MediaStore.Audio.Media.EXTERNAL_CONTENT_URI, id)
}

data class CurrentDefault(val title: String, val mediaId: Long?)

/** Sounds may be organized in subfolders this many levels deep (the desktop app's limit too). */
const val MAX_SUBFOLDER_DEPTH = 3

/**
 * The subfolder of a file inside [typeFolder], from its folder relative to shared storage
 * ("Notifications/Cartoons/" -> "Cartoons", "Notifications/" -> ""). Null when the file isn't in
 * [typeFolder], is in a hidden folder, or is nested deeper than [MAX_SUBFOLDER_DEPTH].
 */
fun subfolderOf(relativePath: String, typeFolder: String): String? {
    val prefix = "$typeFolder/"
    if (!relativePath.startsWith(prefix, ignoreCase = true)) return null
    val rest = relativePath.substring(prefix.length)
    if (rest.isEmpty()) return ""
    val sub = rest.removeSuffix("/")
    val parts = sub.split('/')
    if (parts.size > MAX_SUBFOLDER_DEPTH) return null
    if (parts.any { it.isBlank() || it.startsWith(".") }) return null
    return sub
}

/** A MediaStore audio item: its ID and whether it's on the phone's built-in (system) volume. */
data class MediaRef(val id: Long, val internal: Boolean)

/** Android gives each user (the owner, a work profile, ...) this many app IDs. */
private const val PER_USER_RANGE = 100_000

/** The Android user (profile) this app runs as: 0 for the phone's owner. */
fun myUserId(): Int = Process.myUid() / PER_USER_RANGE

/**
 * The MediaStore item a ringtone link points at, however it's written:
 * "content://media/external/audio/media/123", with a "0@" user prefix, on "external_primary"
 * (or another external volume, which share one set of IDs), with a query string, or as a
 * "/file/123" link. Null for anything else (settings links, files, other apps' providers).
 *
 * A link with another user's prefix ("10@" from a work profile, say) names an item in that
 * user's catalogue, not ours, so it is null too. [userId] is this app's user, see [myUserId].
 */
fun mediaRefOf(uri: String?, userId: Int): MediaRef? {
    if (uri == null) return null
    val prefix = "content://"
    if (!uri.startsWith(prefix, ignoreCase = true)) return null
    val rest = uri.substring(prefix.length).substringBefore('#').substringBefore('?')
    val authority = rest.substringBefore('/')
    val host = authority.substringAfter('@')
    if (!host.equals("media", ignoreCase = true)) return null
    if (host.length != authority.length) {
        val user = authority.substringBefore('@')
        if (user.isEmpty() || user.length > 9 || !user.all { it in '0'..'9' }) return null
        if (user.toInt() != userId) return null
    }
    val path = rest.substringAfter('/', "").split('/').filter { it.isNotEmpty() }
    val volume = path.firstOrNull()?.lowercase() ?: return null
    val idText = when {
        path.size == 4 && path[1] == "audio" && path[2] == "media" -> path[3]
        path.size == 3 && path[1] == "file" -> path[2]
        else -> return null
    }
    val id = idText.toLongOrNull()?.takeIf { it >= 0 } ?: return null
    return MediaRef(id, internal = volume == "internal")
}

/**
 * Which of [sounds] (all on external storage) a contact's or default ringtone link is.
 * [userId] is this app's user, see [myUserId].
 */
fun soundForRingtone(uri: String?, sounds: List<Sound>, userId: Int): Sound? {
    val ref = mediaRefOf(uri, userId)?.takeIf { !it.internal } ?: return null
    return sounds.firstOrNull { it.id == ref.id }
}

class SoundRepository(private val context: Context) {

    private val resolver get() = context.contentResolver

    /**
     * Sounds in one of the three folders and their subfolders: the top level first, then each
     * subfolder by name, each sorted by title. Hidden files and folders (".x") are skipped.
     */
    fun list(type: SoundType): List<Sound> {
        val modern = Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q
        @Suppress("DEPRECATION")
        val root = Environment.getExternalStorageDirectory().absolutePath
        @Suppress("DEPRECATION")
        val location = if (modern) MediaStore.Audio.Media.RELATIVE_PATH else MediaStore.Audio.Media.DATA
        val projection = arrayOf(
            MediaStore.Audio.Media._ID,
            MediaStore.Audio.Media.TITLE,
            MediaStore.Audio.Media.DISPLAY_NAME,
            MediaStore.Audio.Media.DURATION,
            MediaStore.Audio.Media.SIZE,
            location,
        )
        // Folder names here are fixed ("Ringtones" etc.), so they hold no LIKE wildcards.
        val (selection, args) = if (modern) {
            "$location LIKE ?" to arrayOf("${type.folder}/%")
        } else {
            "$location LIKE ?" to arrayOf("$root/${type.folder}/%")
        }
        val sounds = mutableListOf<Sound>()
        resolver.query(
            MediaStore.Audio.Media.EXTERNAL_CONTENT_URI, projection, selection, args, null,
        )?.use { c ->
            val id = c.getColumnIndexOrThrow(MediaStore.Audio.Media._ID)
            val title = c.getColumnIndexOrThrow(MediaStore.Audio.Media.TITLE)
            val name = c.getColumnIndexOrThrow(MediaStore.Audio.Media.DISPLAY_NAME)
            val duration = c.getColumnIndexOrThrow(MediaStore.Audio.Media.DURATION)
            val size = c.getColumnIndexOrThrow(MediaStore.Audio.Media.SIZE)
            val where = c.getColumnIndexOrThrow(location)
            while (c.moveToNext()) {
                val fileName = c.getString(name) ?: continue
                if (fileName.startsWith(".")) continue
                val relative = if (modern) {
                    c.getString(where) ?: continue
                } else {
                    val path = c.getString(where) ?: continue
                    path.removePrefix("$root/").substringBeforeLast('/', "") + "/"
                }
                val folder = subfolderOf(relative, type.folder) ?: continue
                sounds += Sound(
                    id = c.getLong(id),
                    title = c.getString(title)?.takeIf { it.isNotBlank() } ?: fileName,
                    fileName = fileName,
                    durationMs = c.getLong(duration),
                    sizeBytes = c.getLong(size),
                    folder = folder,
                )
            }
        }
        return sounds.sortedWith(compareBy({ it.folder.lowercase() }, { it.title.lowercase() }))
    }

    fun currentDefault(type: SoundType): CurrentDefault {
        val uri = RingtoneManager.getActualDefaultRingtoneUri(context, type.ringtoneType)
            ?: return CurrentDefault("Silent", null)
        val title = runCatching { RingtoneManager.getRingtone(context, uri)?.getTitle(context) }
            .getOrNull() ?: "Unknown"
        val mediaId = mediaRefOf(uri.toString(), myUserId())?.takeIf { !it.internal }?.id
        return CurrentDefault(title, mediaId)
    }

    /** "Modify system settings" special access, needed to change the default sounds. */
    fun canChangeDefaults(): Boolean = Settings.System.canWrite(context)

    fun setDefault(type: SoundType, sound: Sound) = setDefault(type, sound.id)

    fun setDefault(type: SoundType, mediaId: Long) {
        check(canChangeDefaults()) { "Permission to modify system settings is missing" }
        val uri = ContentUris.withAppendedId(MediaStore.Audio.Media.EXTERNAL_CONTENT_URI, mediaId)
        RingtoneManager.setActualDefaultRingtoneUri(context, type.ringtoneType, uri)
    }

    /**
     * Saves a new sound into [type]'s folder and returns its ID. [write] fills the file.
     *
     * The file stays "pending" (invisible to every other app and to the sound pickers) until it
     * is completely written, and is removed if anything fails, so an interrupted save never
     * leaves a broken sound behind. Android picks a free name if one is taken, so nothing is
     * ever overwritten.
     *
     * [subfolder] ("" = top level, or e.g. "Games/Zelda") must pass [isValidSubfolder].
     * [verify] runs on the written but still pending file, before it becomes visible; if it
     * throws, the file is removed like any other failure.
     */
    @RequiresApi(Build.VERSION_CODES.Q)
    fun save(
        type: SoundType,
        title: String,
        mimeType: String,
        extension: String,
        subfolder: String = "",
        verify: ((Uri) -> Unit)? = null,
        write: (OutputStream) -> Unit,
    ): Long {
        require(isValidSubfolder(subfolder)) { "Not a usable folder name." }
        val relativePath = if (subfolder.isEmpty()) "${type.folder}/" else "${type.folder}/$subfolder/"
        val values = ContentValues().apply {
            put(MediaStore.Audio.Media.DISPLAY_NAME, "${safeFileName(title)}.$extension")
            put(MediaStore.Audio.Media.TITLE, title.trim().ifEmpty { "Sound" })
            put(MediaStore.Audio.Media.MIME_TYPE, mimeType)
            put(MediaStore.Audio.Media.RELATIVE_PATH, relativePath)
            put(MediaStore.Audio.Media.IS_PENDING, 1)
            put(
                when (type) {
                    SoundType.RINGTONE -> MediaStore.Audio.Media.IS_RINGTONE
                    SoundType.NOTIFICATION -> MediaStore.Audio.Media.IS_NOTIFICATION
                    SoundType.ALARM -> MediaStore.Audio.Media.IS_ALARM
                },
                1,
            )
        }
        val collection = MediaStore.Audio.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY)
        val uri = resolver.insert(collection, values)
            ?: throw IOException("Android didn't allow a new file in ${type.folder}.")
        try {
            resolver.openOutputStream(uri, "w")?.use(write)
                ?: throw IOException("Couldn't write the new file.")
            verify?.invoke(uri)
            val done = ContentValues().apply { put(MediaStore.Audio.Media.IS_PENDING, 0) }
            resolver.update(uri, done, null, null)
        } catch (t: Throwable) {
            runCatching { resolver.delete(uri, null, null) }
            throw t
        }
        return ContentUris.parseId(uri)
    }

    /** Asks Android to move [sound] to the trash (recoverable for 30 days) after the user agrees. */
    @RequiresApi(Build.VERSION_CODES.R)
    fun trashRequest(sound: Sound): PendingIntent =
        MediaStore.createTrashRequest(resolver, listOf(sound.uri), true)

    /** The file name of a picked document, without its extension (for a default title). */
    fun displayTitle(uri: Uri): String {
        val name = displayName(uri) ?: return "New sound"
        return name.substringBeforeLast('.', name).ifBlank { "New sound" }
    }

    /** The file name another app gives for [uri] (untrusted: clean it before using it). */
    fun displayName(uri: Uri): String? = runCatching {
        resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
            if (c.moveToFirst()) c.getString(0) else null
        }
    }.getOrNull()

    /** MIME type and file extension of [uri], when it's a plain audio file. */
    fun audioType(uri: Uri): Pair<String, String>? {
        val mime = resolver.getType(uri)?.takeIf { it.startsWith("audio/") } ?: return null
        val ext = MimeTypeMap.getSingleton().getExtensionFromMimeType(mime) ?: return null
        return mime to ext
    }

    fun copy(from: Uri, to: OutputStream) {
        resolver.openInputStream(from)?.use { copyAtMost(it, to) }
            ?: throw IOException("Couldn't read the original file.")
    }
}