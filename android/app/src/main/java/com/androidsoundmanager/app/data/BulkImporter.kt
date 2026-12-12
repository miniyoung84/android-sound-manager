package com.androidsoundmanager.app.data

import android.content.Context
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.os.Build
import android.provider.DocumentsContract
import android.provider.OpenableColumns
import android.webkit.MimeTypeMap
import androidx.annotation.RequiresApi
import java.io.BufferedInputStream
import java.io.EOFException
import java.io.IOException
import java.io.InputStream
import java.util.zip.ZipException
import java.util.zip.ZipInputStream

/** What the user picked, shared, or dropped to add several sounds at once. */
sealed interface ImportSource {
    /** Loose files. [leftOut] more were offered than one import takes. */
    data class Files(val uris: List<Uri>, val leftOut: Int = 0) : ImportSource

    /** A folder picked with the system folder picker (a "tree" link; no lasting access kept). */
    data class Folder(val tree: Uri) : ImportSource

    data class Zip(val uri: Uri) : ImportSource
}

/** Where one planned sound's bytes come from. */
sealed interface ImportRef {
    data class Doc(val uri: Uri) : ImportRef

    /** The [index]th entry (1-based) of the zip, which must still be called [rawName]. */
    data class Entry(val index: Int, val rawName: String) : ImportRef
}

/** What a look through the source found. [error]: why it stopped early (what was found stays). */
class ImportScan(val source: ImportSource, val plan: ImportPlan<ImportRef>, val error: String?)

class ImportProgress(val done: Int, val total: Int, val title: String)

/** How an import ended. [folder]: the subfolder that received the sounds ("" = top level). */
class ImportResult(val added: Int, val folder: String, val message: String)

/** The written file isn't audio the phone can play. */
private class NotPlayable : Exception("not a playable sound")

/**
 * Whether links from another app (Share, drag and drop) may be opened: content:// links only,
 * with no user prefix ("0@"), and not into this app's own providers (which would let another
 * app read our files through us). Android only lets an app grant access it has itself, so
 * other apps' providers are safe to read.
 */
fun Context.acceptsIncomingUris(uris: List<Uri>): Boolean {
    if (uris.isEmpty()) return false
    if (uris.any { !acceptsIncomingUri(it.scheme, it.authority, it.userInfo) }) return false
    return uris.mapNotNull { it.authority }.distinct().all { authority ->
        val owner = runCatching { packageManager.resolveContentProvider(authority, 0) }.getOrNull()
        owner?.packageName != packageName
    }
}

/**
 * Adds many sounds at once. [scan] looks through what was picked and plans every sound;
 * [save] then writes them one by one. Both do file I/O: call them off the main thread.
 */
class BulkImporter(private val context: Context) {
    private val resolver get() = context.contentResolver
    private val repo = SoundRepository(context)

    private fun extensionForMime(mime: String): String? =
        MimeTypeMap.getSingleton().getExtensionFromMimeType(mime)

    private fun mimeLookup(ext: String): String? = MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext)

    private fun displayName(uri: Uri): String? = runCatching {
        resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
            if (c.moveToFirst()) c.getString(0) else null
        }
    }.getOrNull()

    private fun typeOf(uri: Uri): String? = runCatching { resolver.getType(uri) }.getOrNull()

    /** Looks through [source]. Throws [CopyStopped] when [shouldStop] says so. */
    fun scan(source: ImportSource, shouldStop: () -> Boolean): ImportScan = when (source) {
        is ImportSource.Files -> scanFiles(source, shouldStop)
        is ImportSource.Folder -> scanFolder(source, shouldStop)
        is ImportSource.Zip -> scanZip(source, shouldStop)
    }

    private fun failed(source: ImportSource, origin: ImportOrigin, message: String) =
        ImportScan(source, ImportPlanner<ImportRef>(origin).build(), message)

    private fun scanFiles(source: ImportSource.Files, shouldStop: () -> Boolean): ImportScan {
        val planner = ImportPlanner<ImportRef>(ImportOrigin.FILES, extensionForMime = ::extensionForMime)
        if (!context.acceptsIncomingUris(source.uris)) {
            return failed(source, ImportOrigin.FILES, "Those files can't be opened.")
        }
        for (uri in source.uris) {
            if (shouldStop()) throw CopyStopped()
            val name = displayName(uri) ?: "Sound"
            planner.add(listOf(name), isDirectory = false, mime = typeOf(uri), ref = ImportRef.Doc(uri))
        }
        if (source.leftOut > 0) {
            planner.note("${source.leftOut} more files weren't looked at: at most $MAX_IMPORT_SOUNDS at a time.")
        }
        return ImportScan(source, planner.build(), null)
    }

    /**
     * Walks the picked folder with the system's document queries, breadth first, at most
     * [MAX_WALK_DEPTH] levels down and [MAX_WALK_ENTRIES] entries. Hidden folders aren't opened.
     */
    private fun scanFolder(source: ImportSource.Folder, shouldStop: () -> Boolean): ImportScan {
        val tree = source.tree
        if (!context.acceptsIncomingUris(listOf(tree))) {
            return failed(source, ImportOrigin.FOLDER, "That folder can't be opened.")
        }
        val rootId = runCatching { DocumentsContract.getTreeDocumentId(tree) }.getOrNull()
            ?: return failed(source, ImportOrigin.FOLDER, "That folder can't be opened.")
        val rootName = displayName(DocumentsContract.buildDocumentUriUsingTree(tree, rootId)).orEmpty()
        val planner = ImportPlanner<ImportRef>(ImportOrigin.FOLDER, rootName, ::extensionForMime)

        class Dir(val id: String, val path: List<String>, val depth: Int)
        val queue = ArrayDeque(listOf(Dir(rootId, emptyList(), 0)))
        val seen = hashSetOf(rootId) // providers with links could otherwise loop
        val columns = arrayOf(
            DocumentsContract.Document.COLUMN_DOCUMENT_ID,
            DocumentsContract.Document.COLUMN_DISPLAY_NAME,
            DocumentsContract.Document.COLUMN_MIME_TYPE,
        )
        var entries = 0
        var full = false
        var error: String? = null
        while (queue.isNotEmpty() && !full) {
            val dir = queue.removeFirst()
            val children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, dir.id)
            val cursor = try {
                resolver.query(children, columns, null, null, null)
            } catch (e: Exception) {
                error = "Couldn't read every folder inside."
                null
            } ?: continue
            cursor.use { c ->
                while (!full && c.moveToNext()) {
                    if (shouldStop()) throw CopyStopped()
                    if (++entries > MAX_WALK_ENTRIES) {
                        planner.note("Stopped looking after $MAX_WALK_ENTRIES files and folders.")
                        full = true
                        break
                    }
                    val id = c.getString(0) ?: continue
                    val name = c.getString(1) ?: continue
                    val mime = c.getString(2)
                    val path = dir.path + name
                    if (mime == DocumentsContract.Document.MIME_TYPE_DIR) {
                        when {
                            isHiddenOrSystem(name) -> planner.hiddenFolder()
                            isPathTooLong(path) -> planner.skip(name, SkipReason.PATH_TOO_LONG)
                            dir.depth + 1 >= MAX_WALK_DEPTH -> planner.skip(name, SkipReason.TOO_DEEP)
                            seen.add(id) -> queue.addLast(Dir(id, path, dir.depth + 1))
                        }
                    } else {
                        val doc = DocumentsContract.buildDocumentUriUsingTree(tree, id)
                        planner.add(path, isDirectory = false, mime = mime, ref = ImportRef.Doc(doc))
                    }
                }
            }
        }
        return ImportScan(source, planner.build(), error)
    }

    /**
     * Reads the whole zip once to list it (the folder it becomes depends on every entry). Entry
     * sizes are measured by reading them, never taken from the zip. Reading stops after
     * [MAX_ZIP_ENTRIES] entries or [MAX_IMPORT_TOTAL_BYTES] of data, see [ZipReader].
     */
    private fun scanZip(source: ImportSource.Zip, shouldStop: () -> Boolean): ImportScan {
        val uri = source.uri
        if (!context.acceptsIncomingUris(listOf(uri))) {
            return failed(source, ImportOrigin.ZIP, "That zip can't be opened.")
        }
        val name = displayName(uri) ?: "Sounds.zip"
        if (!isZipFile(typeOf(uri), name)) return failed(source, ImportOrigin.ZIP, "That isn't a zip file.")
        val planner = ImportPlanner<ImportRef>(ImportOrigin.ZIP, name, ::extensionForMime)
        var error: String? = null
        try {
            val input = resolver.openInputStream(uri)
                ?: return failed(source, ImportOrigin.ZIP, "Couldn't open the zip.")
            input.use { raw ->
                val zip = ZipReader(ZipInputStream(BufferedInputStream(raw)), shouldStop = shouldStop)
                var index = 0
                while (true) {
                    val entry = zip.next() ?: break
                    if (++index > MAX_ZIP_ENTRIES) {
                        planner.note("Only the first $MAX_ZIP_ENTRIES files in the zip were looked at.")
                        break
                    }
                    val size = zip.skipRest()
                    // Over-long names are skipped before being split (see addZipEntry), and only
                    // the sound entries' names are kept.
                    planner.addZipEntry(
                        entry.name,
                        isDirectory = entry.isDirectory,
                        ref = ImportRef.Entry(index, entry.name),
                        tooBig = size > MAX_COPY_BYTES,
                    )
                }
            }
        } catch (e: CopyStopped) {
            throw e
        } catch (e: ZipTooBig) {
            // The entry that went over isn't listed; everything before it is.
            planner.note("Only the first 4 GB of the zip were looked at.")
        } catch (e: ZipException) {
            error = zipErrorMessage(e.message)
        } catch (e: EOFException) {
            error = zipErrorMessage(null)
        } catch (e: IllegalArgumentException) {
            error = zipErrorMessage(null) // e.g. names that aren't valid UTF-8
        } catch (e: IOException) {
            error = "Couldn't read the zip."
        }
        return ImportScan(source, planner.build(), error)
    }

    /**
     * Saves every planned sound of [scan] into [type]'s folder, under [destination] (checked
     * with [checkDestination]). Stops between files (or mid-copy, removing the half-written
     * file) once [shouldStop] says so; everything saved before that stays.
     */
    @RequiresApi(Build.VERSION_CODES.Q)
    fun save(
        scan: ImportScan,
        type: SoundType,
        destination: String,
        shouldStop: () -> Boolean,
        onProgress: (ImportProgress) -> Unit,
    ): ImportResult {
        require(checkDestination(destination).folder == destination) { "Not a usable folder name." }
        val plan = scan.plan
        val sounds = plan.sounds
        val budget = ImportBudget()
        val skipped = mutableListOf<Skipped>()
        var added = 0
        var stopped = false
        var error: String? = null
        var processed = 0

        /** Saves one sound from [input]; false to stop the whole import. */
        fun saveOne(input: InputStream, sound: PlannedSound<ImportRef>): Boolean {
            val limit = budget.nextLimit()
            if (limit <= 0) {
                skipped += Skipped(sound.name, SkipReason.TOTAL)
                return false
            }
            var copied = 0L
            val result = runCatchingCancellable {
                repo.save(
                    type,
                    sound.title,
                    mimeForExtension(sound.extension, ::mimeLookup),
                    sound.extension,
                    subfolder = importFolder(destination, plan.root, sound.folders),
                    verify = ::checkPlayable,
                ) { out -> copied = copyAtMost(input, out, limit, shouldStop) }
            }
            budget.record(copied)
            val e = result.exceptionOrNull() ?: run {
                added++
                return true
            }
            when (e) {
                is CopyStopped -> {
                    stopped = true
                    return false
                }
                is FileTooBig -> {
                    val reason = budget.reasonFor(e.limit)
                    skipped += Skipped(sound.name, reason)
                    return reason != SkipReason.TOTAL
                }
                // More data than when the zip was looked at: it changed, stop reading it.
                is ZipTooBig -> {
                    skipped += Skipped(sound.name, SkipReason.CHANGED)
                    return false
                }
                is NotPlayable -> skipped += Skipped(sound.name, SkipReason.NOT_PLAYABLE)
                // The zip itself broke mid-entry: nothing after this can be read.
                is ZipException, is EOFException -> {
                    error = zipErrorMessage(e.message)
                    return false
                }
                else -> skipped += Skipped(sound.name, SkipReason.UNREADABLE)
            }
            return true
        }

        if (scan.source is ImportSource.Zip) {
            val wanted = sounds.associateBy { (it.ref as ImportRef.Entry).index }
            try {
                resolver.openInputStream(scan.source.uri)?.use { raw ->
                    // Entries that aren't wanted (and what's left of one that was cut short) are
                    // read through measured, against the same 4 GB limit as the first look, and
                    // stop as soon as asked: see ZipReader.
                    val zip = ZipReader(ZipInputStream(BufferedInputStream(raw)), shouldStop = shouldStop)
                    var index = 0
                    while (processed < wanted.size) {
                        val entry = zip.next() ?: break
                        val sound = wanted[++index] ?: continue
                        processed++
                        if (entry.name != (sound.ref as ImportRef.Entry).rawName) {
                            skipped += Skipped(sound.name, SkipReason.CHANGED)
                            continue
                        }
                        onProgress(ImportProgress(processed, sounds.size, sound.title))
                        if (!saveOne(zip.entryData, sound)) break
                    }
                } ?: run { error = "Couldn't open the zip." }
            } catch (e: CopyStopped) {
                stopped = true
            } catch (e: ZipTooBig) {
                // More data than the first look found: the zip changed. The sounds not reached
                // are listed as such below.
            } catch (e: ZipException) {
                error = zipErrorMessage(e.message)
            } catch (e: EOFException) {
                error = zipErrorMessage(null)
            } catch (e: IllegalArgumentException) {
                error = zipErrorMessage(null)
            } catch (e: IOException) {
                error = "Couldn't read the zip."
            }
        } else {
            for (sound in sounds) {
                if (shouldStop()) {
                    stopped = true
                    break
                }
                processed++
                onProgress(ImportProgress(processed, sounds.size, sound.title))
                val uri = (sound.ref as ImportRef.Doc).uri
                val input = try {
                    resolver.openInputStream(uri)
                } catch (e: Exception) {
                    null
                }
                if (input == null) {
                    skipped += Skipped(sound.name, SkipReason.UNREADABLE)
                    continue
                }
                if (!input.use { saveOne(it, sound) }) break
            }
        }
        // Sounds never reached because of the total limit, or because the zip ended sooner the
        // second time, say why. (Stopping and zip errors are told once, in the message.)
        val rest = sounds.drop(processed)
        if (rest.isNotEmpty() && !stopped && error == null) {
            val reason = if (skipped.lastOrNull()?.reason == SkipReason.TOTAL) SkipReason.TOTAL else SkipReason.CHANGED
            rest.forEach { skipped += Skipped(it.name, reason) }
        }

        val folder = importFolder(destination, plan.root)
        val where = if (folder.isEmpty()) type.folder else "${type.folder}/$folder"
        val message = importResultMessage(
            added = added,
            where = where,
            skipped = plan.skipped + skipped,
            hidden = plan.hidden,
            notes = plan.notes,
            stopped = stopped,
            error = error ?: scan.error,
        )
        return ImportResult(added, folder, message)
    }

    /** Throws [NotPlayable] unless the phone's media framework finds audio in [uri]. */
    private fun checkPlayable(uri: Uri) {
        val retriever = MediaMetadataRetriever()
        val playable = try {
            retriever.setDataSource(context, uri)
            retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_HAS_AUDIO) == "yes"
        } catch (e: Exception) {
            false
        } finally {
            runCatching { retriever.release() }
        }
        if (!playable) throw NotPlayable()
    }
}
