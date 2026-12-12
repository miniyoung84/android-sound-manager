package com.androidsoundmanager.app.ui

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.os.Build
import android.net.Uri
import android.provider.Settings
import android.view.DragAndDropPermissions
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.IntentSenderRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.border
import androidx.compose.foundation.draganddrop.dragAndDropTarget
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.AudioFile
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.ContentCut
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.FolderOpen
import androidx.compose.material.icons.rounded.FolderZip
import androidx.compose.material.icons.rounded.LibraryMusic
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draganddrop.DragAndDropEvent
import androidx.compose.ui.draganddrop.DragAndDropTarget
import androidx.compose.ui.draganddrop.mimeTypes
import androidx.compose.ui.draganddrop.toAndroidDragEvent
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import androidx.lifecycle.compose.LifecycleResumeEffect
import com.androidsoundmanager.app.data.CurrentDefault
import com.androidsoundmanager.app.data.ImportSource
import com.androidsoundmanager.app.data.MAX_IMPORT_SOUNDS
import com.androidsoundmanager.app.data.Sound
import com.androidsoundmanager.app.data.SoundRepository
import com.androidsoundmanager.app.data.SoundType
import com.androidsoundmanager.app.data.TreeRow
import com.androidsoundmanager.app.data.acceptsDropMime
import com.androidsoundmanager.app.data.acceptsIncomingUris
import com.androidsoundmanager.app.data.folderAndParents
import com.androidsoundmanager.app.data.isZipFile
import com.androidsoundmanager.app.data.treeRows
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** Width at which list and details sit side by side (the Fold's inner screen, tablets). */
val TwoPaneWidth = 600.dp

/** Saving new sounds needs Android 10+ (scoped storage); trash needs Android 11+. */
private val canSave = Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q
private val canTrash = Build.VERSION.SDK_INT >= Build.VERSION_CODES.R

/**
 * [selectOnLoad]: a sound saved from elsewhere (a share) to open once the list has loaded.
 * [openOnLoad]: a folder that just received sounds, opened once the list has reloaded.
 * [onImport]: start adding several sounds (picked here, or dropped on the list).
 */
@Composable
fun SoundsScreen(
    type: SoundType,
    selectOnLoad: Long? = null,
    onSelectedOnLoad: () -> Unit = {},
    openOnLoad: String? = null,
    onOpenedOnLoad: () -> Unit = {},
    onImport: (ImportRequest) -> Unit = {},
) {
    val context = LocalContext.current
    val repo = remember { SoundRepository(context.applicationContext) }
    val player = rememberPreviewPlayer()
    val scope = rememberCoroutineScope()
    var addMenu by remember { mutableStateOf(false) }
    var dropHover by remember { mutableStateOf(false) }
    var pendingOpen by remember { mutableStateOf<String?>(null) }
    // Access to a dropped file being edited; given back when the editor closes.
    var editorPermissions by remember { mutableStateOf<DragAndDropPermissions?>(null) }

    var sounds by remember(type) { mutableStateOf<List<Sound>>(emptyList()) }
    var current by remember(type) { mutableStateOf<CurrentDefault?>(null) }
    var selected by remember(type) { mutableStateOf<Sound?>(null) }
    var canChange by remember { mutableStateOf(repo.canChangeDefaults()) }
    var reload by remember { mutableIntStateOf(0) }
    var message by remember { mutableStateOf<String?>(null) }
    var editor by remember { mutableStateOf<EditorSource?>(null) }
    var selectId by remember { mutableStateOf<Long?>(null) } // select a just-saved sound
    // Subfolders start closed so a big collection stays easy to scan; kept while browsing.
    var openFolders by remember(type) { mutableStateOf(setOf<String>()) }

    val pickFile = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) {
            scope.launch {
                // The name comes from the picked file's provider (maybe a cloud drive): read it
                // off the main thread.
                val title = withContext(Dispatchers.IO) { repo.displayTitle(uri) }
                editor = EditorSource(uri, title, isCopy = false)
            }
        }
    }
    val trash = rememberLauncherForActivityResult(
        ActivityResultContracts.StartIntentSenderForResult(),
    ) { result ->
        if (result.resultCode == Activity.RESULT_OK) {
            selected = null
            reload++
        }
    }
    // Several sounds, a folder, or a zip go straight into the sound folders (no editor).
    // No lasting access is kept to anything picked here.
    val pickSeveral = rememberLauncherForActivityResult(
        ActivityResultContracts.OpenMultipleDocuments(),
    ) { uris ->
        if (uris.isNotEmpty()) {
            val taken = uris.take(MAX_IMPORT_SOUNDS)
            onImport(ImportRequest(ImportSource.Files(taken, leftOut = uris.size - taken.size)))
        }
    }
    val pickFolder = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri != null) onImport(ImportRequest(ImportSource.Folder(uri)))
    }
    val pickZip = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) onImport(ImportRequest(ImportSource.Zip(uri)))
    }
    val addOne = {
        player.stop()
        pickFile.launch(arrayOf("audio/*", "video/*"))
    }

    // Files dropped from another app (split screen on the Fold): one sound opens in the editor,
    // a zip or several files go to the add-several-sounds dialog.
    val activity = context.findActivity()
    val onDropped by rememberUpdatedState { uris: List<Uri>, permissions: DragAndDropPermissions? ->
        scope.launch {
            val single = uris.singleOrNull()
            val kind = withContext(Dispatchers.IO) {
                when {
                    !context.acceptsIncomingUris(uris) -> null
                    single == null -> "files"
                    else -> {
                        val mime = runCatching { context.contentResolver.getType(single) }.getOrNull()
                        when {
                            isZipFile(mime, repo.displayName(single)) -> "zip"
                            mime != null && (mime.startsWith("audio/") || mime.startsWith("video/")) -> "edit"
                            else -> null
                        }
                    }
                }
            }
            when (kind) {
                "files" -> {
                    val taken = uris.take(MAX_IMPORT_SOUNDS)
                    onImport(ImportRequest(ImportSource.Files(taken, uris.size - taken.size), permissions))
                }
                "zip" -> onImport(ImportRequest(ImportSource.Zip(single!!), permissions))
                "edit" -> {
                    player.stop()
                    val title = withContext(Dispatchers.IO) { repo.displayTitle(single!!) }
                    editorPermissions?.let { runCatching { it.release() } }
                    editorPermissions = permissions
                    editor = EditorSource(single!!, title, isCopy = false)
                }
                else -> {
                    runCatching { permissions?.release() }
                    message = "Only sound files and zip files can be dropped here."
                }
            }
        }
    }
    val dropTarget = remember {
        object : DragAndDropTarget {
            override fun onEntered(event: DragAndDropEvent) {
                dropHover = true
            }

            override fun onExited(event: DragAndDropEvent) {
                dropHover = false
            }

            override fun onEnded(event: DragAndDropEvent) {
                dropHover = false
            }

            override fun onDrop(event: DragAndDropEvent): Boolean {
                dropHover = false
                val drag = event.toAndroidDragEvent()
                val clip = drag.clipData ?: return false
                val uris = (0 until clip.itemCount).mapNotNull { clip.getItemAt(it).uri }
                    .filter { it.scheme == "content" } // never file:// links
                if (uris.isEmpty()) return false
                // Only valid while the drop is being handled; given back once the import ends.
                val permissions = runCatching { activity?.requestDragAndDropPermissions(drag) }.getOrNull()
                onDropped(uris, permissions)
                return true
            }
        }
    }
    DisposableEffect(Unit) {
        onDispose { editorPermissions?.let { runCatching { it.release() } } }
    }

    LaunchedEffect(selectOnLoad) {
        if (selectOnLoad != null) {
            selectId = selectOnLoad
            reload++
            onSelectedOnLoad()
        }
    }
    LaunchedEffect(openOnLoad) {
        if (openOnLoad != null) {
            pendingOpen = openOnLoad
            reload++
            onOpenedOnLoad()
        }
    }
    LaunchedEffect(type, reload) {
        val (list, def) = withContext(Dispatchers.IO) { repo.list(type) to repo.currentDefault(type) }
        sounds = list
        current = def
        val wanted = selectId ?: selected?.id
        selected = wanted?.let { id -> list.firstOrNull { it.id == id } }
        selected?.let { openFolders = openFolders + folderAndParents(it.folder) }
        selectId = null
        pendingOpen?.let { folder ->
            // Show the folder that just received sounds (not a sound's details).
            selected = null
            openFolders = openFolders + folderAndParents(folder)
            pendingOpen = null
        }
    }
    // Re-check after returning from Settings (permission) or another app (new files).
    LifecycleResumeEffect(Unit) {
        canChange = repo.canChangeDefaults()
        reload++
        onPauseOrDispose { player.stop() }
    }

    val setDefault: (Sound) -> Unit = { sound ->
        scope.launch {
            val result = withContext(Dispatchers.IO) { runCatching { repo.setDefault(type, sound) } }
            message = result.fold(
                onSuccess = { "“${sound.title}” is now your ${type.label}." },
                onFailure = { "Couldn't change the ${type.label}: ${it.message}" },
            )
            reload++
        }
    }
    val grantAccess = { openWriteSettings(context) }

    BoxWithConstraints(Modifier.fillMaxSize()) {
        val twoPane = maxWidth >= TwoPaneWidth
        val list = @Composable { modifier: Modifier ->
            val droppable = if (canSave) {
                modifier.dragAndDropTarget(
                    shouldStartDragAndDrop = { event -> event.mimeTypes().any(::acceptsDropMime) },
                    target = dropTarget,
                )
            } else {
                modifier
            }
            Box(droppable) {
                SoundList(
                    type, sounds, current, selected?.id, player, openFolders,
                    onToggleFolder = { f ->
                        openFolders = if (f in openFolders) openFolders - f else openFolders + f
                    },
                    modifier = Modifier.fillMaxSize(),
                ) {
                    selected = it
                }
                if (dropHover) {
                    Box(
                        Modifier
                            .matchParentSize()
                            .padding(8.dp)
                            .border(3.dp, MaterialTheme.colorScheme.primary, MaterialTheme.shapes.large),
                        contentAlignment = Alignment.Center,
                    ) {
                        Pill("Drop to add sounds")
                    }
                }
                if (canSave) {
                    Box(Modifier.align(Alignment.BottomEnd).padding(20.dp)) {
                        ExtendedFloatingActionButton(
                            onClick = {
                                player.stop()
                                addMenu = true
                            },
                            icon = { Icon(Icons.Rounded.Add, contentDescription = null) },
                            text = { Text("Add sound") },
                        )
                        DropdownMenu(expanded = addMenu, onDismissRequest = { addMenu = false }) {
                            DropdownMenuItem(
                                text = { Text("One sound (open in editor)") },
                                leadingIcon = { Icon(Icons.Rounded.AudioFile, contentDescription = null) },
                                onClick = {
                                    addMenu = false
                                    addOne()
                                },
                            )
                            DropdownMenuItem(
                                text = { Text("Several sounds") },
                                leadingIcon = { Icon(Icons.Rounded.LibraryMusic, contentDescription = null) },
                                onClick = {
                                    addMenu = false
                                    pickSeveral.launch(arrayOf("audio/*"))
                                },
                            )
                            DropdownMenuItem(
                                text = { Text("A folder") },
                                leadingIcon = { Icon(Icons.Rounded.Folder, contentDescription = null) },
                                onClick = {
                                    addMenu = false
                                    pickFolder.launch(null)
                                },
                            )
                            DropdownMenuItem(
                                text = { Text("A zip file") },
                                leadingIcon = { Icon(Icons.Rounded.FolderZip, contentDescription = null) },
                                onClick = {
                                    addMenu = false
                                    pickZip.launch(
                                        arrayOf(
                                            "application/zip",
                                            "application/x-zip-compressed",
                                            "application/octet-stream",
                                        ),
                                    )
                                },
                            )
                        }
                    }
                }
            }
        }
        val detail = @Composable { sound: Sound, onBack: (() -> Unit)? ->
            SoundDetail(
                sound, type, isDefault = current?.mediaId == sound.id, canChange = canChange,
                player = player, onBack = onBack, onSetDefault = setDefault,
                onGrantAccess = grantAccess,
                onEdit = if (canSave) {
                    {
                        player.stop()
                        editor = EditorSource(sound.uri, sound.title, isCopy = true)
                    }
                } else {
                    null
                },
                onDelete = if (canTrash) {
                    {
                        player.stop()
                        runCatching { repo.trashRequest(sound) }
                            .onSuccess { trash.launch(IntentSenderRequest.Builder(it).build()) }
                            .onFailure { message = "Couldn't delete it: ${it.message}" }
                    }
                } else {
                    null
                },
            )
        }
        if (twoPane) {
            Row(Modifier.fillMaxSize()) {
                list(Modifier.weight(1f))
                Box(Modifier.weight(1f).fillMaxSize().padding(end = 16.dp, bottom = 16.dp)) {
                    selected?.let { detail(it, null) }
                        ?: EmptyState("Pick a sound to preview it or make it your ${type.label}.")
                }
            }
        } else {
            val sel = selected
            if (sel == null) {
                list(Modifier.fillMaxSize())
            } else {
                BackHandler { selected = null }
                detail(sel) { selected = null }
            }
        }
    }

    editor?.let { src ->
        if (canSave) {
            SoundEditor(
                source = src,
                initialType = type,
                onDismiss = {
                    editor = null
                    editorPermissions?.let { runCatching { it.release() } }
                    editorPermissions = null
                },
                onSaved = { savedType, id, title, madeDefault ->
                    editor = null
                    editorPermissions?.let { runCatching { it.release() } }
                    editorPermissions = null
                    if (savedType == type) selectId = id
                    reload++
                    message = savedMessage(savedType, title, madeDefault)
                },
            )
        }
    }

    message?.let {
        AlertDialog(
            onDismissRequest = { message = null },
            confirmButton = { TextButton(onClick = { message = null }) { Text("OK") } },
            text = { Text(it) },
        )
    }
}

@Composable
private fun SoundList(
    type: SoundType,
    sounds: List<Sound>,
    current: CurrentDefault?,
    selectedId: Long?,
    player: PreviewPlayer,
    openFolders: Set<String>,
    onToggleFolder: (String) -> Unit,
    modifier: Modifier,
    onSelect: (Sound) -> Unit,
) {
    val currentSound = current?.mediaId?.let { id -> sounds.firstOrNull { it.id == id } }
    // Folders nest like on the phone's storage; each opens and closes on its own.
    val rows = treeRows(sounds, openFolders, { it.folder }) { it.id == current?.mediaId }
    LazyColumn(
        modifier,
        contentPadding = PaddingValues(start = 16.dp, top = 16.dp, end = 16.dp, bottom = 96.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        if (current != null) {
            item(key = "current") { CurrentCard(type, current, currentSound, player) }
        }
        if (sounds.isEmpty()) {
            item(key = "empty") {
                EmptyState(
                    "No sounds in this folder yet. Tap Add sound, or send some from the " +
                        "desktop app.",
                    Modifier.padding(top = 24.dp),
                )
            }
        }
        for (row in rows) {
            val indent = Modifier.padding(start = FolderIndent * row.depth)
            when (row) {
                is TreeRow.Folder -> item(key = "folder:${row.path}") {
                    FolderHeader(
                        name = row.name,
                        count = row.count,
                        open = row.open,
                        hasCurrent = row.marked,
                        modifier = indent,
                        onClick = { onToggleFolder(row.path) },
                    )
                }
                is TreeRow.Item -> item(key = row.item.id) {
                    val s = row.item
                    Box(indent) {
                        RowCard(
                            selected = s.id == selectedId,
                            onClick = { onSelect(s) },
                            leading = { PlayButton(player.playing == s.uri) { player.toggle(s.uri) } },
                            title = s.title,
                            subtitle = formatDuration(s.durationMs),
                            trailing = if (current?.mediaId == s.id) ({ Pill("Current") }) else null,
                        )
                    }
                }
            }
        }
    }
}

/** How far each folder level is pushed in. */
private val FolderIndent = 20.dp

/** A folder's title row: tap to show or hide what's in it. [count] includes its subfolders. */
@Composable
private fun FolderHeader(
    name: String,
    count: Int,
    open: Boolean,
    hasCurrent: Boolean,
    modifier: Modifier = Modifier,
    onClick: () -> Unit,
) {
    Card(
        onClick = onClick,
        shape = MaterialTheme.shapes.medium,
        colors = CardDefaults.cardColors(
            containerColor = MaterialTheme.colorScheme.secondaryContainer,
            contentColor = MaterialTheme.colorScheme.onSecondaryContainer,
        ),
        modifier = modifier.fillMaxWidth(),
    ) {
        Row(
            Modifier.padding(horizontal = 16.dp, vertical = 14.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Icon(
                if (open) Icons.Rounded.FolderOpen else Icons.Rounded.Folder,
                contentDescription = null,
            )
            Text(
                name,
                style = MaterialTheme.typography.titleMedium,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
            if (hasCurrent) Pill("Current")
            Text("$count", style = MaterialTheme.typography.labelLarge)
            Icon(
                if (open) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore,
                contentDescription = if (open) "Hide sounds" else "Show sounds",
            )
        }
    }
}

/** Highlighted card showing what's set right now, with its own play button. */
@Composable
private fun CurrentCard(
    type: SoundType,
    current: CurrentDefault,
    sound: Sound?,
    player: PreviewPlayer,
) {
    Card(
        colors = CardDefaults.cardColors(
            containerColor = MaterialTheme.colorScheme.tertiaryContainer,
            contentColor = MaterialTheme.colorScheme.onTertiaryContainer,
        ),
        shape = MaterialTheme.shapes.large,
        modifier = Modifier.fillMaxWidth().padding(bottom = 6.dp),
    ) {
        Row(
            Modifier.padding(16.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            BakeryLogo(48.dp)
            Column(Modifier.weight(1f)) {
                Text(
                    "Your ${type.label}",
                    style = MaterialTheme.typography.labelLarge,
                )
                Text(
                    current.title,
                    style = MaterialTheme.typography.titleLarge,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            if (sound != null) PlayButton(player.playing == sound.uri) { player.toggle(sound.uri) }
        }
    }
}

@Composable
private fun SoundDetail(
    sound: Sound,
    type: SoundType,
    isDefault: Boolean,
    canChange: Boolean,
    player: PreviewPlayer,
    onBack: (() -> Unit)?,
    onSetDefault: (Sound) -> Unit,
    onGrantAccess: () -> Unit,
    onEdit: (() -> Unit)?,
    onDelete: (() -> Unit)?,
) {
    var confirm by remember { mutableStateOf(false) }
    var confirmDelete by remember { mutableStateOf(false) }
    var explainAccess by remember { mutableStateOf(false) }
    val playing = player.playing == sound.uri

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        if (onBack != null) {
            IconButton(onClick = onBack, modifier = Modifier.padding(8.dp)) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = "Back")
            }
        }
        Card(
            shape = MaterialTheme.shapes.large,
            colors = CardDefaults.cardColors(
                containerColor = MaterialTheme.colorScheme.surfaceContainerHigh,
            ),
            modifier = Modifier.fillMaxWidth().padding(16.dp),
        ) {
            Column(
                Modifier.padding(24.dp).fillMaxWidth(),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                BakeryLogo(96.dp)
                Text(
                    sound.title,
                    style = MaterialTheme.typography.headlineSmall,
                    maxLines = 3,
                    overflow = TextOverflow.Ellipsis,
                )
                Text(
                    "${formatDuration(sound.durationMs)} · ${formatSize(sound.sizeBytes)}",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Text(
                    if (sound.folder.isEmpty()) sound.fileName else "${sound.folder}/${sound.fileName}",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                FilledTonalButton(
                    onClick = { player.toggle(sound.uri) },
                    modifier = Modifier.widthIn(min = 200.dp),
                ) {
                    Icon(
                        if (playing) Icons.Rounded.Stop else Icons.Rounded.PlayArrow,
                        contentDescription = null,
                    )
                    Text(if (playing) "  Stop" else "  Play preview")
                }
                if (isDefault) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(
                            Icons.Rounded.CheckCircle,
                            contentDescription = null,
                            tint = MaterialTheme.colorScheme.primary,
                        )
                        Text(
                            "  This is your ${type.label}",
                            color = MaterialTheme.colorScheme.primary,
                        )
                    }
                } else {
                    // Two steps (button, then confirmation) so it can't be changed by accident.
                    Button(
                        onClick = { if (canChange) confirm = true else explainAccess = true },
                        modifier = Modifier.widthIn(min = 200.dp),
                    ) { Text("Set as ${type.label}…") }
                }
                if (onEdit != null) {
                    OutlinedButton(onClick = onEdit, modifier = Modifier.widthIn(min = 200.dp)) {
                        Icon(Icons.Rounded.ContentCut, contentDescription = null)
                        Text("  Edit a copy")
                    }
                }
                if (onDelete != null) {
                    TextButton(
                        onClick = { if (isDefault) confirmDelete = true else onDelete() },
                        colors = ButtonDefaults.textButtonColors(
                            contentColor = MaterialTheme.colorScheme.error,
                        ),
                    ) {
                        Icon(Icons.Rounded.Delete, contentDescription = null)
                        Text("  Delete")
                    }
                }
                if (type == SoundType.RINGTONE) {
                    Text(
                        "On dual-SIM phones this sets SIM 1. Use the desktop app for SIM 2.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        }
    }

    if (confirm) {
        AlertDialog(
            onDismissRequest = { confirm = false },
            title = { Text("Change ${type.label}?") },
            text = { Text("Use “${sound.title}” as your ${type.label}?") },
            confirmButton = {
                TextButton(onClick = { confirm = false; onSetDefault(sound) }) { Text("Change") }
            },
            dismissButton = { TextButton(onClick = { confirm = false }) { Text("Cancel") } },
        )
    }
    if (confirmDelete && onDelete != null) {
        AlertDialog(
            onDismissRequest = { confirmDelete = false },
            title = { Text("Delete your ${type.label}?") },
            text = {
                Text(
                    "“${sound.title}” is your ${type.label} right now. If you delete it, the " +
                        "phone goes back to its built-in sound.",
                )
            },
            confirmButton = {
                TextButton(onClick = { confirmDelete = false; onDelete() }) { Text("Continue") }
            },
            dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text("Cancel") } },
        )
    }
    if (explainAccess) {
        WriteSettingsDialog(type, onOpen = onGrantAccess) { explainAccess = false }
    }
}

/** Opens the "Modify system settings" page for this app. */
fun openWriteSettings(context: Context) {
    context.startActivity(
        Intent(Settings.ACTION_MANAGE_WRITE_SETTINGS).setData("package:${context.packageName}".toUri()),
    )
}

/** Explains the one-time "Modify system settings" access before sending the user there. */
@Composable
fun WriteSettingsDialog(type: SoundType, onOpen: () -> Unit, onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("One-time permission") },
        text = {
            Text(
                "Android asks you to allow “Modify system settings” before an app " +
                    "can change your ${type.label}. Sound Manager only uses it for your " +
                    "ringtone, notification and alarm sounds.",
            )
        },
        confirmButton = {
            TextButton(onClick = { onDismiss(); onOpen() }) { Text("Open settings") }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Not now") } },
    )
}

/** What to tell the user after the editor saved a sound (and maybe made it a default). */
fun savedMessage(type: SoundType, title: String, madeDefault: Boolean?): String = when (madeDefault) {
    true -> "Saved “$title” to ${type.folder} and made it your ${type.label}."
    false -> "Saved “$title” to ${type.folder}, but couldn't make it your ${type.label}. " +
        "Open the sound and use Set as ${type.label}."
    null -> "Saved “$title” to ${type.folder}."
}

fun formatDuration(ms: Long): String {
    val s = (ms + 500) / 1000
    return "%d:%02d".format(s / 60, s % 60)
}

fun formatSize(bytes: Long): String = when {
    bytes >= 1_048_576 -> "%.1f MB".format(bytes / 1_048_576.0)
    bytes >= 1024 -> "%.0f KB".format(bytes / 1024.0)
    else -> "$bytes B"
}
