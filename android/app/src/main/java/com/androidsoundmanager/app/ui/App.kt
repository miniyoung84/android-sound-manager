package com.androidsoundmanager.app.ui

import android.Manifest
import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Alarm
import androidx.compose.material.icons.rounded.Contacts
import androidx.compose.material.icons.rounded.MusicNote
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.NavigationRail
import androidx.compose.material3.NavigationRailItem
import androidx.compose.material3.NavigationRailItemDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Snackbar
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.LifecycleResumeEffect
import com.androidsoundmanager.app.data.SoundRepository
import com.androidsoundmanager.app.data.SoundType
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

private val audioPermission =
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) Manifest.permission.READ_MEDIA_AUDIO
    else Manifest.permission.READ_EXTERNAL_STORAGE

private fun granted(context: Context, permission: String) =
    ContextCompat.checkSelfPermission(context, permission) == PackageManager.PERMISSION_GRANTED

private data class Destination(val label: String, val icon: ImageVector)

private val destinations = listOf(
    Destination("Ringtones", Icons.Rounded.MusicNote),
    Destination("Notifications", Icons.Rounded.NotificationsActive),
    Destination("Alarms", Icons.Rounded.Alarm),
    Destination("Contacts", Icons.Rounded.Contacts),
)

/** Tabs 0-2 show these folders, in this order. */
private val soundTabs = listOf(SoundType.RINGTONE, SoundType.NOTIFICATION, SoundType.ALARM)

/** No import going on (or its end was already told). */
private const val IMPORT_NONE = 0

/** Looking through picked or dropped files, or asking where they go. */
private const val IMPORT_LOOKING = 1

/** Adding sounds (the user pressed Add). */
private const val IMPORT_ADDING = 2

/**
 * The whole app. [shared] is what another app shared with us: one file opens in the editor on
 * top of everything (no permission needed to edit it), several files or a zip open the
 * add-several-sounds dialog. [onShareTaken] is told once Add is pressed for a shared import, so
 * the share is never offered again (which would add the sounds twice). [onShareClosed] is told
 * whether anything was saved (or attempted).
 */
@Composable
fun App(
    shared: Incoming? = null,
    onShareTaken: () -> Unit = {},
    onShareClosed: (saved: Boolean) -> Unit = {},
) {
    val context = LocalContext.current
    val snackbar = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    val notifier = remember { Notifier(snackbar, scope) }
    var tab by rememberSaveable { mutableIntStateOf(0) }
    var shareSource by remember { mutableStateOf<EditorSource?>(null) }
    var savedId by remember { mutableStateOf<Long?>(null) } // select a just-saved sound
    var openFolder by remember { mutableStateOf<String?>(null) } // open a folder that got sounds
    var importRequest by remember { mutableStateOf<ImportRequest?>(null) }
    var importFromShare by remember { mutableStateOf(false) }
    // An import stops when the activity is recreated (dark mode, language, ...) and can't be
    // picked up again, so what it was doing is kept to say so afterwards. A shared import that
    // is still being looked at isn't counted: the share itself is offered again.
    var importPhase by rememberSaveable { mutableIntStateOf(IMPORT_NONE) }
    // An import that ended with problems (skipped files, ...): a list to read, so a dialog.
    var importReport by remember { mutableStateOf<String?>(null) }

    LaunchedEffect(shared) {
        when (shared) {
            is Incoming.Edit -> {
                // The name comes from the other app's provider: read it off the main thread.
                val repo = SoundRepository(context.applicationContext)
                val uri = shared.uri
                shareSource = EditorSource(uri, withContext(Dispatchers.IO) { repo.displayTitle(uri) }, isCopy = false)
            }
            is Incoming.Import -> {
                importRequest = ImportRequest(shared.source)
                importFromShare = true
            }
            null -> shareSource = null
        }
    }

    CompositionLocalProvider(LocalNotifier provides notifier) {
        BoxWithConstraints(Modifier.fillMaxSize()) {
            // Inner screen of the Fold (and tablets): navigation rail on the side.
            // Cover screen (and phones): navigation bar at the bottom.
            val wide = maxWidth >= TwoPaneWidth
            Scaffold(
                snackbarHost = {
                    SnackbarHost(snackbar) { Snackbar(it, shape = MaterialTheme.shapes.medium) }
                },
                bottomBar = {
                    if (!wide) {
                        Column {
                            HorizontalDivider(color = LocalListColors.current.separator)
                            NavigationBar(containerColor = LocalListColors.current.cell) {
                                destinations.forEachIndexed { i, d ->
                                    NavigationBarItem(
                                        selected = tab == i,
                                        onClick = { tab = i },
                                        icon = { Icon(d.icon, contentDescription = null) },
                                        label = { Text(d.label, maxLines = 1) },
                                        colors = navBarColors(),
                                    )
                                }
                            }
                        }
                    }
                },
            ) { padding ->
                Row(Modifier.padding(padding).fillMaxSize()) {
                    if (wide) {
                        NavigationRail(
                            containerColor = MaterialTheme.colorScheme.background,
                            // The cake stays here (and on the launcher icon) only.
                            header = {
                                BakeryLogo(40.dp, Modifier.padding(top = 8.dp, bottom = 12.dp))
                            },
                        ) {
                            Spacer(Modifier.height(8.dp))
                            destinations.forEachIndexed { i, d ->
                                NavigationRailItem(
                                    selected = tab == i,
                                    onClick = { tab = i },
                                    icon = { Icon(d.icon, contentDescription = null) },
                                    label = { Text(d.label, maxLines = 1) },
                                    colors = navRailColors(),
                                )
                            }
                        }
                    }
                    Box(Modifier.weight(1f).fillMaxSize()) {
                        val title = destinations[tab].label
                        when (tab) {
                            in soundTabs.indices -> AudioGate(title) {
                                SoundsScreen(
                                    soundTabs[tab],
                                    title = title,
                                    selectOnLoad = savedId,
                                    onSelectedOnLoad = { savedId = null },
                                    openOnLoad = openFolder,
                                    onOpenedOnLoad = { openFolder = null },
                                    onImport = { request ->
                                        importFromShare = false
                                        importRequest = request
                                        importPhase = IMPORT_LOOKING
                                    },
                                )
                            }
                            else -> PermissionGate(Manifest.permission.WRITE_CONTACTS, CONTACTS_REASON, title) {
                                AudioGate(title) { ContactsScreen() }
                            }
                        }
                    }
                }
            }
        }

        val src = shareSource
        if (src != null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            SoundEditor(
                source = src,
                initialType = soundTabs.getOrElse(tab) { SoundType.RINGTONE },
                onDismiss = {
                    shareSource = null
                    onShareClosed(false)
                },
                onSaved = { type, id, title, madeDefault ->
                    shareSource = null
                    tab = soundTabs.indexOf(type)
                    savedId = id
                    notifier.show(savedMessage(type, title, madeDefault), lasting = madeDefault == false)
                    onShareClosed(true)
                },
            )
        }
        val request = importRequest
        if (request != null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            BulkImportFlow(
                request = request,
                initialType = soundTabs.getOrElse(tab) { SoundType.RINGTONE },
                onAdding = {
                    importPhase = IMPORT_ADDING
                    if (importFromShare) onShareTaken()
                },
            ) { done ->
                importRequest = null
                importPhase = IMPORT_NONE
                if (done != null) {
                    tab = soundTabs.indexOf(done.type)
                    if (done.added > 0) openFolder = done.folder
                    if (done.problems) importReport = done.message else notifier.show(done.message)
                }
                if (importFromShare) {
                    importFromShare = false
                    // Cancelled before adding: straight back to the app the files came from.
                    onShareClosed(done != null)
                }
            }
        }
        // Back after the activity was recreated mid-import: the import itself is gone.
        if (request == null && importPhase != IMPORT_NONE) {
            LaunchedEffect(Unit) {
                notifier.show(
                    if (importPhase == IMPORT_ADDING) {
                        "Adding sounds was interrupted. Sounds already added were kept."
                    } else {
                        "Adding sounds was interrupted before anything was added. Choose them again to add them."
                    },
                    lasting = true,
                )
                importPhase = IMPORT_NONE
            }
        }
        importReport?.let {
            AlertDialog(
                onDismissRequest = { importReport = null },
                confirmButton = { TextButton(onClick = { importReport = null }) { Text("OK") } },
                title = { Text("Adding sounds") },
                text = { Text(it, Modifier.verticalScroll(rememberScrollState())) },
            )
        }
    }
}

@Composable
private fun navBarColors() = NavigationBarItemDefaults.colors(
    selectedIconColor = MaterialTheme.colorScheme.primary,
    selectedTextColor = MaterialTheme.colorScheme.primary,
    indicatorColor = MaterialTheme.colorScheme.primary.copy(alpha = 0.12f),
    unselectedIconColor = MaterialTheme.colorScheme.onSurfaceVariant,
    unselectedTextColor = MaterialTheme.colorScheme.onSurfaceVariant,
)

@Composable
private fun navRailColors() = NavigationRailItemDefaults.colors(
    selectedIconColor = MaterialTheme.colorScheme.primary,
    selectedTextColor = MaterialTheme.colorScheme.primary,
    indicatorColor = MaterialTheme.colorScheme.primary.copy(alpha = 0.12f),
    unselectedIconColor = MaterialTheme.colorScheme.onSurfaceVariant,
    unselectedTextColor = MaterialTheme.colorScheme.onSurfaceVariant,
)

@Composable
private fun AudioGate(title: String, content: @Composable () -> Unit) =
    PermissionGate(audioPermission, AUDIO_REASON, title, content)

private const val AUDIO_REASON =
    "To list the sounds in your Ringtones, Notifications and Alarms folders, Sound Manager needs " +
        "access to audio files on this phone."
private const val CONTACTS_REASON =
    "To give contacts their own ringtone, Sound Manager needs access to your contacts. It only " +
        "reads names and ringtones (never phone numbers) and never sends anything off the phone."

/**
 * Shows [content] once [permission] is granted; otherwise explains why (under the screen's
 * [title]) and asks. Once Android stops asking ("Don't ask again", or denied twice), the
 * button opens the app's settings page instead, and the permission is checked again on
 * returning.
 */
@Composable
fun PermissionGate(permission: String, reason: String, title: String, content: @Composable () -> Unit) {
    val context = LocalContext.current
    var ok by remember(permission) { mutableStateOf(granted(context, permission)) }
    var blocked by rememberSaveable(permission) { mutableStateOf(false) }
    val request = if (permission == Manifest.permission.WRITE_CONTACTS) {
        arrayOf(Manifest.permission.READ_CONTACTS, permission)
    } else {
        arrayOf(permission)
    }
    val launcher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions(),
    ) { results ->
        // Checked directly: a cancelled request comes back with no results at all.
        ok = granted(context, permission)
        // Refused, and Android won't show its dialog again: only Settings can grant it now.
        val activity = context.findActivity()
        blocked = !ok && activity != null && results.any { (p, yes) ->
            !yes && !ActivityCompat.shouldShowRequestPermissionRationale(activity, p)
        }
    }
    LifecycleResumeEffect(permission) {
        ok = granted(context, permission)
        onPauseOrDispose { }
    }

    if (ok) {
        content()
    } else {
        Column(Modifier.fillMaxSize()) {
            ScreenHeader(title)
            Column(
                Modifier.fillMaxSize().padding(32.dp),
                verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Text(
                    reason,
                    style = MaterialTheme.typography.bodyLarge,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.widthIn(max = 420.dp),
                )
                if (blocked) {
                    Text(
                        "Android won't ask again. In Settings, open Permissions and allow it there.",
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        textAlign = TextAlign.Center,
                        modifier = Modifier.widthIn(max = 420.dp),
                    )
                    Button(
                        onClick = { openAppSettings(context) },
                        shape = MaterialTheme.shapes.medium,
                    ) { Text("Open settings") }
                } else {
                    Button(
                        onClick = { launcher.launch(request) },
                        shape = MaterialTheme.shapes.medium,
                    ) { Text("Allow access") }
                }
            }
        }
    }
}

internal tailrec fun Context.findActivity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.findActivity()
    else -> null
}

/** This app's page in Settings (permissions, notifications, ...). */
private fun openAppSettings(context: Context) {
    val intent = Intent(
        Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
        Uri.fromParts("package", context.packageName, null),
    )
    if (context.findActivity() == null) intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    try {
        context.startActivity(intent)
    } catch (_: ActivityNotFoundException) {
        // No settings app to open: nothing more to do here.
    }
}
