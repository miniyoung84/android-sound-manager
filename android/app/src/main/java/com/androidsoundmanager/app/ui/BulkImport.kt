package com.androidsoundmanager.app.ui

import android.net.Uri
import android.os.Build
import android.view.DragAndDropPermissions
import androidx.annotation.RequiresApi
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.FilterChip
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.DialogProperties
import com.androidsoundmanager.app.data.BulkImporter
import com.androidsoundmanager.app.data.CopyStopped
import com.androidsoundmanager.app.data.ImportProgress
import com.androidsoundmanager.app.data.ImportScan
import com.androidsoundmanager.app.data.ImportSource
import com.androidsoundmanager.app.data.SoundType
import com.androidsoundmanager.app.data.checkDestination
import com.androidsoundmanager.app.data.importFolder
import com.androidsoundmanager.app.data.runCatchingCancellable
import com.androidsoundmanager.app.data.soundsCount
import com.androidsoundmanager.app.data.summarizeSkipped
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.util.concurrent.atomic.AtomicBoolean

/** Something another app handed us through Share. */
sealed interface Incoming {
    /** One audio or video file: opens in the editor. */
    data class Edit(val uri: Uri) : Incoming

    /** Several files or a zip: the add-several-sounds dialog. */
    data class Import(val source: ImportSource) : Incoming
}

/**
 * A request to add several sounds. [permissions]: access to dropped files, given back once the
 * import is over.
 */
class ImportRequest(val source: ImportSource, val permissions: DragAndDropPermissions? = null)

/**
 * How an import ended: [type] and [folder] received [added] sounds; [message] says what happened.
 * [problems]: something was skipped, stopped or failed, so [message] is a list worth reading.
 */
class ImportDone(
    val type: SoundType,
    val folder: String,
    val added: Int,
    val message: String,
    val problems: Boolean,
)

private val importTypes = listOf(SoundType.RINGTONE, SoundType.NOTIFICATION, SoundType.ALARM)

private val Locked = DialogProperties(dismissOnBackPress = false, dismissOnClickOutside = false)

/**
 * Adds several sounds straight into the sound folders: looks through [request] ("Looking for
 * sounds…"), asks where they should go (type and folder, listing what will be skipped), then
 * saves them one by one ("Adding 5 of 40…") with Cancel. [onAdding] is told when the user
 * presses Add. [onFinished] gets null when nothing was attempted (cancelled before adding, or
 * nothing readable).
 *
 * All reading and writing happens off the main thread. Cancel stops between files, or during a
 * file's copy, in which case that half-written (still invisible) file is removed.
 */
@RequiresApi(Build.VERSION_CODES.Q)
@Composable
fun BulkImportFlow(
    request: ImportRequest,
    initialType: SoundType,
    onAdding: () -> Unit = {},
    onFinished: (ImportDone?) -> Unit,
) {
    val context = LocalContext.current
    val importer = remember { BulkImporter(context.applicationContext) }
    val scope = rememberCoroutineScope()
    val stop = remember(request) { AtomicBoolean(false) }
    val finished = remember(request) { AtomicBoolean(false) }
    var scan by remember(request) { mutableStateOf<ImportScan?>(null) }
    var failure by remember(request) { mutableStateOf<String?>(null) }
    var type by remember(request) { mutableStateOf(initialType) }
    var folderText by remember(request) { mutableStateOf("") }
    var saving by remember(request) { mutableStateOf(false) }
    var stopping by remember(request) { mutableStateOf(false) }
    val progress = remember(request) { MutableStateFlow<ImportProgress?>(null) }
    val shown by progress.collectAsState()

    val finish: (ImportDone?) -> Unit = { done ->
        if (finished.compareAndSet(false, true)) {
            runCatching { request.permissions?.release() }
            onFinished(done)
        }
    }
    // Leaving early (the app closing): stop the work and give back dropped files' access.
    DisposableEffect(request) {
        onDispose {
            stop.set(true)
            if (finished.compareAndSet(false, true)) runCatching { request.permissions?.release() }
        }
    }

    LaunchedEffect(request) {
        val job = coroutineContext.job
        val result = withContext(Dispatchers.IO) {
            runCatchingCancellable { importer.scan(request.source) { stop.get() || !job.isActive } }
        }
        result
            .onSuccess { scan = it }
            .onFailure { if (it is CopyStopped) finish(null) else failure = "Couldn't read what you picked." }
    }

    val found = scan
    when {
        failure != null -> AlertDialog(
            onDismissRequest = { finish(null) },
            confirmButton = { TextButton(onClick = { finish(null) }) { Text("OK") } },
            text = { Text(failure.orEmpty()) },
        )

        found == null -> AlertDialog(
            onDismissRequest = {},
            properties = Locked,
            title = { Text("Looking for sounds…") },
            text = { LinearProgressIndicator(Modifier.fillMaxWidth()) },
            confirmButton = { TextButton(onClick = { stop.set(true) }) { Text("Cancel") } },
        )

        found.plan.sounds.isEmpty() -> AlertDialog(
            onDismissRequest = { finish(null) },
            title = { Text("No sounds to add") },
            text = { FoundDetails(found) },
            confirmButton = { TextButton(onClick = { finish(null) }) { Text("OK") } },
        )

        saving -> {
            val p = shown
            AlertDialog(
                onDismissRequest = {},
                properties = Locked,
                title = {
                    Text(if (p == null) "Adding sounds…" else "Adding ${p.done} of ${p.total}…")
                },
                text = {
                    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        if (p == null) {
                            LinearProgressIndicator(Modifier.fillMaxWidth())
                        } else {
                            LinearProgressIndicator(
                                progress = { p.done.toFloat() / p.total.coerceAtLeast(1) },
                                modifier = Modifier.fillMaxWidth(),
                            )
                            Text(p.title, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                        if (stopping) Text("Stopping after this file…")
                    }
                },
                confirmButton = {
                    TextButton(
                        onClick = {
                            stopping = true
                            stop.set(true)
                        },
                        enabled = !stopping,
                    ) { Text("Cancel") }
                },
            )
        }

        else -> {
            val check = checkDestination(folderText)
            val target = check.folder?.let { importFolder(it, found.plan.root) }
            AlertDialog(
                onDismissRequest = { finish(null) },
                properties = Locked,
                title = { Text("Add ${soundsCount(found.plan.sounds.size)}?") },
                text = {
                    Column(
                        Modifier.verticalScroll(rememberScrollState()),
                        verticalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        Text("Add them as:", style = MaterialTheme.typography.labelLarge)
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            for (t in importTypes) {
                                FilterChip(
                                    selected = type == t,
                                    onClick = { type = t },
                                    label = { Text(t.folder) },
                                )
                            }
                        }
                        OutlinedTextField(
                            value = folderText,
                            onValueChange = { folderText = it.take(300) },
                            label = { Text("Folder (optional)") },
                            placeholder = { Text("e.g. Games/Zelda") },
                            singleLine = true,
                            isError = check.error != null,
                            supportingText = {
                                Text(check.error ?: "Empty = straight into ${type.folder}.")
                            },
                            modifier = Modifier.fillMaxWidth(),
                        )
                        if (target != null) {
                            val into = if (target.isEmpty()) type.folder else "${type.folder}/$target"
                            Text(
                                "They go into $into" +
                                    if (found.plan.sounds.any { it.folders.isNotEmpty() }) {
                                        ", keeping the folders inside (up to 3 levels)."
                                    } else {
                                        "."
                                    },
                                style = MaterialTheme.typography.bodyMedium,
                            )
                        }
                        FoundDetails(found)
                    }
                },
                confirmButton = {
                    TextButton(
                        enabled = check.folder != null,
                        onClick = {
                            val destination = check.folder ?: return@TextButton
                            val chosen = type
                            saving = true
                            onAdding()
                            scope.launch {
                                val job = coroutineContext.job
                                val result = withContext(Dispatchers.IO) {
                                    runCatchingCancellable {
                                        importer.save(
                                            found, chosen, destination,
                                            shouldStop = { stop.get() || !job.isActive },
                                        ) { progress.value = it }
                                    }
                                }
                                finish(
                                    result.fold(
                                        onSuccess = {
                                            // Skipped files, a stop or an error come on lines
                                            // after "Added 5 sounds to ...".
                                            val problems = it.added == 0 || '\n' in it.message
                                            ImportDone(chosen, it.folder, it.added, it.message, problems)
                                        },
                                        onFailure = {
                                            val text = "Couldn't add the sounds: ${it.message}"
                                            ImportDone(chosen, "", 0, text, problems = true)
                                        },
                                    ),
                                )
                            }
                        },
                    ) { Text("Add") }
                },
                dismissButton = { TextButton(onClick = { finish(null) }) { Text("Cancel") } },
            )
        }
    }
}

/** What will be skipped, limits reached, and any problem reading the source. */
@Composable
private fun FoundDetails(scan: ImportScan) {
    val plan = scan.plan
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        scan.error?.let {
            Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium)
            if (plan.sounds.isNotEmpty()) {
                Text(
                    "The sounds found before that can still be added.",
                    style = MaterialTheme.typography.bodyMedium,
                )
            }
        }
        for (note in plan.notes) Text(note, style = MaterialTheme.typography.bodyMedium)
        val lines = summarizeSkipped(plan.skipped, plan.hidden)
        if (lines.isNotEmpty()) {
            Text(
                if (plan.skipped.isEmpty()) "Left out:" else "Skipped ${plan.skipped.size}:",
                style = MaterialTheme.typography.labelLarge,
            )
            for (line in lines) {
                Text(
                    "• $line",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}
