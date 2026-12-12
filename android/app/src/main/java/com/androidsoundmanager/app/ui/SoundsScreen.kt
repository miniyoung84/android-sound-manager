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
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Alarm
import androidx.compose.material.icons.rounded.AudioFile
import androidx.compose.material.icons.rounded.ContentCut
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.FolderOpen
import androidx.compose.material.icons.rounded.FolderZip
import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.material.icons.rounded.LibraryMusic
import androidx.compose.material.icons.rounded.MusicNote
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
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
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import androidx.lifecycle.compose.LifecycleResumeEffect
import com.androidsoundmanager.app.data.AudioEngine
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
import com.androidsoundmanager.app.data.runCatchingCancellable
import com.androidsoundmanager.app.data.soundsCount
import com.androidsoundmanager.app.data.treeRows
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** Width at which list and details sit side by side (the Fold's inner screen, tablets). */
val TwoPaneWidth = 600.dp

/** Saving new sounds needs Android 10+ (scoped storage); trash needs Android 11+. */
private val canSave = Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q
private val canTrash = Build.VERSION.SDK_INT >= Build.VERSION_CODES.R

/**
 * [title]: the screen's large title (the section, e.g. "Ringtones").
 * [selectOnLoad]: a sound saved from elsewhere (a share) to open once the list has loaded.
 * [openOnLoad]: a folder that just received sounds, opened once the list has reloaded.
 * [onImport]: start adding several sounds (picked here, or dropped on the list).
 */
@Composable
fun SoundsScreen(
    type: SoundType,
    title: String,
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
    val notifier = LocalNotifier.current
    val waves = remember { WaveCache() }
    var dropHover by remember { mutableStateOf(false) }
    var pendingOpen by remember { mutableStateOf<String?>(null) }
    // Access to a dropped file being edited; given back when the editor closes.
    var editorPermissions by remember { mutableStateOf<DragAndDropPermissions?>(null) }

    var sounds by remember(type) { mutableStateOf<List<Sound>>(emptyList()) }
    var loaded by remember(type) { mutableStateOf(false) }
    var current by remember(type) { mutableStateOf<CurrentDefault?>(null) }
    var selected by remember(type) { mutableStateOf<Sound?>(null) }
    var canChange by remember { mutableStateOf(repo.canChangeDefaults()) }
    var reload by remember { mutableIntStateOf(0) }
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
                    notifier.show("Only sound files and zip files can be dropped here.", lasting = true)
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
        loaded = true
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
            result.fold(
                onSuccess = { notifier.show("“${sound.title}” is now your ${type.label}.") },
                onFailure = { notifier.show("Couldn't change the ${type.label}: ${it.message}", lasting = true) },
            )
            reload++
        }
    }
    val grantAccess = { openWriteSettings(context) }

    BoxWithConstraints(Modifier.fillMaxSize()) {
        val twoPane = maxWidth >= TwoPaneWidth
        val header = @Composable {
            ScreenHeader(title, subtitle = if (loaded) soundsCount(sounds.size) else null) {
                if (canSave) {
                    AddMenu(
                        onOpen = { player.stop() },
                        onOne = addOne,
                        onSeveral = { pickSeveral.launch(arrayOf("audio/*")) },
                        onFolder = { pickFolder.launch(null) },
                        onZip = {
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
                    type, sounds, loaded, current, selected?.id, player, openFolders,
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
                            .border(2.dp, MaterialTheme.colorScheme.primary, MaterialTheme.shapes.medium),
                        contentAlignment = Alignment.Center,
                    ) {
                        Pill("Drop to add sounds")
                    }
                }
            }
        }
        val detail = @Composable { sound: Sound, onBack: (() -> Unit)? ->
            SoundDetail(
                sound, type, isDefault = current?.mediaId == sound.id, canChange = canChange,
                player = player, waves = waves, backLabel = title, onBack = onBack,
                onSetDefault = setDefault, onGrantAccess = grantAccess,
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
                            .onFailure { notifier.show("Couldn't delete it: ${it.message}", lasting = true) }
                    }
                } else {
                    null
                },
            )
        }
        if (twoPane) {
            Column(Modifier.fillMaxSize()) {
                header()
                Row(Modifier.weight(1f).fillMaxWidth()) {
                    list(Modifier.weight(1f))
                    Box(Modifier.weight(1f).fillMaxSize()) {
                        selected?.let { detail(it, null) }
                            ?: EmptyState(
                                "Pick a sound to preview it or make it your ${type.label}.",
                                icon = Icons.Rounded.GraphicEq,
                            )
                    }
                }
            }
        } else {
            val sel = selected
            if (sel == null) {
                Column(Modifier.fillMaxSize()) {
                    header()
                    list(Modifier.weight(1f).fillMaxWidth())
                }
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
                    notifier.show(savedMessage(savedType, title, madeDefault), lasting = madeDefault == false)
                },
            )
        }
    }
}

/** The Add action on the trailing edge of the title, with what to add in a menu. */
@Composable
private fun AddMenu(
    onOpen: () -> Unit,
    onOne: () -> Unit,
    onSeveral: () -> Unit,
    onFolder: () -> Unit,
    onZip: () -> Unit,
) {
    var open by remember { mutableStateOf(false) }
    Box {
        IconButton(
            onClick = {
                onOpen()
                open = true
            },
        ) {
            Icon(Icons.Rounded.Add, contentDescription = "Add sounds")
        }
        DropdownMenu(
            expanded = open,
            onDismissRequest = { open = false },
            shape = MaterialTheme.shapes.medium,
        ) {
            val item = @Composable { text: String, icon: ImageVector, action: () -> Unit ->
                DropdownMenuItem(
                    text = { Text(text) },
                    leadingIcon = { Icon(icon, contentDescription = null) },
                    onClick = {
                        open = false
                        action()
                    },
                )
            }
            item("One sound (open in editor)", Icons.Rounded.AudioFile, onOne)
            item("Several sounds", Icons.Rounded.LibraryMusic, onSeveral)
            item("A folder", Icons.Rounded.Folder, onFolder)
            item("A zip file", Icons.Rounded.FolderZip, onZip)
        }
    }
}

/**
 * The sounds as one inset group: folders are plain rows that open and close, nested folders
 * push in only their symbol and name, and the current default says "Current" in the accent.
 * Above it, what's set right now (it may be a sound that isn't in the list).
 */
@Composable
private fun SoundList(
    type: SoundType,
    sounds: List<Sound>,
    loaded: Boolean,
    current: CurrentDefault?,
    selectedId: Long?,
    player: PreviewPlayer,
    openFolders: Set<String>,
    onToggleFolder: (String) -> Unit,
    modifier: Modifier,
    onSelect: (Sound) -> Unit,
) {
    val currentSound = current?.mediaId?.let { id -> sounds.firstOrNull { it.id == id } }
    val cell = LocalListColors.current.cell
    val secondary = MaterialTheme.colorScheme.onSurfaceVariant
    // Folders nest like on the phone's storage; each opens and closes on its own.
    val rows = treeRows(sounds, openFolders, { it.folder }) { it.id == current?.mediaId }
    LazyColumn(modifier, contentPadding = PaddingValues(bottom = 24.dp)) {
        if (current != null) {
            item(key = "current-label") { SectionLabel("Your ${type.label}") }
            item(key = "current") {
                ListRow(
                    title = current.title,
                    subtitle = currentSound?.let { formatDuration(it.durationMs) },
                    tabularSubtitle = true,
                    onClick = currentSound?.let { s -> { onSelect(s) } },
                    leading = currentSound?.let { s ->
                        { PlayButton(player.playing == s.uri, onClick = { player.toggle(s.uri) }) }
                    },
                    modifier = Modifier.groupItem(first = true, last = true, cell = cell),
                )
            }
        }
        if (loaded && sounds.isEmpty()) {
            item(key = "empty") {
                EmptyState(
                    if (canSave) {
                        "No sounds in this folder yet. Tap + above to add some, or send them " +
                            "from the desktop app."
                    } else {
                        "No sounds in this folder yet. Send some from the desktop app."
                    },
                    Modifier.padding(top = 24.dp),
                    icon = Icons.Rounded.LibraryMusic,
                )
            }
        } else if (rows.isNotEmpty()) {
            item(key = "all-label") { SectionLabel(if (current != null) "All sounds" else "Sounds") }
        }
        rows.forEachIndexed { i, row ->
            val first = i == 0
            val last = i == rows.lastIndex
            val indent = FolderIndent * row.depth
            when (row) {
                is TreeRow.Folder -> item(key = "folder:${row.path}") {
                    ListRow(
                        title = row.name,
                        subtitle = soundsCount(row.count),
                        tabularSubtitle = true,
                        onClick = { onToggleFolder(row.path) },
                        indent = indent,
                        divider = !first,
                        leading = {
                            Icon(
                                if (row.open) Icons.Rounded.FolderOpen else Icons.Rounded.Folder,
                                contentDescription = null,
                                tint = secondary,
                            )
                        },
                        trailing = {
                            // A closed folder says it holds the current sound.
                            if (row.marked && !row.open) CurrentLabel()
                            Icon(
                                if (row.open) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore,
                                contentDescription = if (row.open) "Hide sounds" else "Show sounds",
                                tint = secondary,
                            )
                        },
                        modifier = Modifier.groupItem(first, last, cell),
                    )
                }
                is TreeRow.Item -> item(key = row.item.id) {
                    val s = row.item
                    ListRow(
                        title = s.title,
                        subtitle = formatDuration(s.durationMs),
                        tabularSubtitle = true,
                        selected = s.id == selectedId,
                        onClick = { onSelect(s) },
                        indent = indent,
                        divider = !first,
                        leading = { PlayButton(player.playing == s.uri, onClick = { player.toggle(s.uri) }) },
                        trailing = if (current?.mediaId == s.id) ({ CurrentLabel() }) else null,
                        modifier = Modifier.groupItem(first, last, cell),
                    )
                }
            }
        }
    }
}

/** How far each folder level pushes in its symbol and name (the row stays full width). */
private val FolderIndent = 16.dp

/** Bars in a sound page's waveform: fewer and thicker than the editor's. */
private const val DETAIL_BARS = 96

/** Waveforms already worked out while browsing, so going back to a sound is instant. */
private class WaveCache {
    private val map = object : LinkedHashMap<String, WaveData>(16, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, WaveData>?) = size > 32
    }

    operator fun get(sound: Sound): WaveData? = map[key(sound)]

    operator fun set(sound: Sound, wave: WaveData) {
        map[key(sound)] = wave
    }

    // A changed file gets a new size or length, so it is read again.
    private fun key(sound: Sound) = "${sound.id}:${sound.sizeBytes}:${sound.durationMs}"
}

@Composable
private fun SoundDetail(
    sound: Sound,
    type: SoundType,
    isDefault: Boolean,
    canChange: Boolean,
    player: PreviewPlayer,
    waves: WaveCache,
    backLabel: String,
    onBack: (() -> Unit)?,
    onSetDefault: (Sound) -> Unit,
    onGrantAccess: () -> Unit,
    onEdit: (() -> Unit)?,
    onDelete: (() -> Unit)?,
) {
    val context = LocalContext.current
    var confirm by remember { mutableStateOf(false) }
    var confirmDelete by remember { mutableStateOf(false) }
    var explainAccess by remember { mutableStateOf(false) }
    val playing = player.playing == sound.uri
    val secondary = MaterialTheme.colorScheme.onSurfaceVariant

    // The waveform is read off the main thread; a quiet placeholder shows meanwhile (and stays
    // if the file can't be read, e.g. too long).
    var wave by remember(sound) { mutableStateOf(waves[sound]) }
    LaunchedEffect(sound) {
        if (wave == null) {
            runCatchingCancellable {
                val analysis = AudioEngine.analyze(context.applicationContext, sound.uri)
                withContext(Dispatchers.Default) { WaveData(analysis.bars(DETAIL_BARS), analysis.durationMs) }
            }.onSuccess {
                waves[sound] = it
                wave = it
            }
        }
    }
    var playhead by remember(sound) { mutableStateOf<Long?>(null) }
    LaunchedEffect(playing) {
        playhead = null
        while (playing) {
            playhead = player.positionMs()
            delay(40)
        }
    }

    Column(
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(bottom = 24.dp),
    ) {
        if (onBack != null) BackBar(backLabel, onBack)
        Column(
            Modifier
                .fillMaxWidth()
                .padding(start = GroupInset + 4.dp, end = GroupInset, top = if (onBack != null) 4.dp else 20.dp),
            verticalArrangement = Arrangement.spacedBy(2.dp),
        ) {
            if (isDefault) {
                Text(
                    "Current ${type.label}",
                    style = MaterialTheme.typography.labelLarge,
                    color = MaterialTheme.colorScheme.primary,
                )
            }
            Text(
                sound.title,
                style = MaterialTheme.typography.titleLarge,
                maxLines = 3,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.semantics { heading() },
            )
            Text(
                if (sound.folder.isEmpty()) sound.fileName else "${sound.folder}/${sound.fileName}",
                style = MaterialTheme.typography.bodySmall,
                color = secondary,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
        val w = wave
        Waveform(
            w, startMs = 0, endMs = w?.durationMs ?: 0, playheadMs = playhead,
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = GroupInset, vertical = 20.dp)
                .height(120.dp),
        )
        Column(
            Modifier.fillMaxWidth(),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            PlayButton(playing, onClick = { player.toggle(sound.uri) }, prominent = true)
            Text(
                "${formatDuration(sound.durationMs)} · ${formatSize(sound.sizeBytes)}",
                style = MaterialTheme.typography.bodySmall.tabular(),
                color = secondary,
            )
        }

        if (!isDefault || onEdit != null) {
            Spacer(Modifier.height(24.dp))
            Group {
                if (!isDefault) {
                    // Two steps (this, then a confirmation) so it can't be changed by accident.
                    ListRow(
                        "Set as ${type.label}…",
                        onClick = { if (canChange) confirm = true else explainAccess = true },
                        leading = { Icon(typeIcon(type), contentDescription = null, tint = secondary) },
                    )
                }
                if (onEdit != null) {
                    ListRow(
                        "Edit a copy",
                        onClick = onEdit,
                        divider = !isDefault,
                        leading = { Icon(Icons.Rounded.ContentCut, contentDescription = null, tint = secondary) },
                    )
                }
            }
        }
        if (type == SoundType.RINGTONE) {
            if (isDefault && onEdit == null) Spacer(Modifier.height(24.dp))
            SectionFooter("On dual-SIM phones this sets SIM 1. Use the desktop app for SIM 2.")
        }
        if (onDelete != null) {
            Spacer(Modifier.height(32.dp))
            Group {
                ListRow(
                    "Delete",
                    titleColor = MaterialTheme.colorScheme.error,
                    onClick = { if (isDefault) confirmDelete = true else onDelete() },
                    leading = {
                        Icon(Icons.Rounded.Delete, contentDescription = null, tint = MaterialTheme.colorScheme.error)
                    },
                )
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

private fun typeIcon(type: SoundType): ImageVector = when (type) {
    SoundType.RINGTONE -> Icons.Rounded.MusicNote
    SoundType.NOTIFICATION -> Icons.Rounded.NotificationsActive
    SoundType.ALARM -> Icons.Rounded.Alarm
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
