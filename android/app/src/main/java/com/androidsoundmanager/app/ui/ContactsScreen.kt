package com.androidsoundmanager.app.ui

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.BackHandler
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
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Message
import androidx.compose.material.icons.automirrored.rounded.Undo
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Contacts
import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TextField
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.androidsoundmanager.app.data.Contact
import com.androidsoundmanager.app.data.ContactRepository
import com.androidsoundmanager.app.data.Sound
import com.androidsoundmanager.app.data.SoundRepository
import com.androidsoundmanager.app.data.SoundType
import com.androidsoundmanager.app.data.myUserId
import com.androidsoundmanager.app.data.soundForRingtone
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

private data class Undo(val contactId: Long, val previous: String?, val name: String)

/** What's picked in a contact's ringtone list. */
private sealed interface Choice {
    /** The phone's default ringtone (no ringtone of their own). */
    data object PhoneDefault : Choice

    /** Their current ringtone, a sound not in the list (e.g. a system one): leave it alone. */
    data object Keep : Choice

    data class Pick(val sound: Sound) : Choice
}

private fun contactsCount(n: Int) = if (n == 1) "1 contact" else "$n contacts"

@Composable
fun ContactsScreen() {
    val context = LocalContext.current
    val contactsRepo = remember { ContactRepository(context.applicationContext) }
    val soundsRepo = remember { SoundRepository(context.applicationContext) }
    val player = rememberPreviewPlayer()
    val scope = rememberCoroutineScope()
    val notifier = LocalNotifier.current

    var contacts by remember { mutableStateOf<List<Contact>>(emptyList()) }
    var loaded by remember { mutableStateOf(false) }
    var ringtones by remember { mutableStateOf<List<Sound>>(emptyList()) }
    var query by remember { mutableStateOf("") }
    var selected by remember { mutableStateOf<Contact?>(null) }
    var reload by remember { mutableIntStateOf(0) }
    var undo by remember { mutableStateOf<Undo?>(null) }
    // The undo goes with this screen: an Undo note left showing would do nothing.
    DisposableEffect(Unit) { onDispose { notifier.dismissAction() } }

    LaunchedEffect(reload) {
        val (c, r) = withContext(Dispatchers.IO) {
            contactsRepo.list() to soundsRepo.list(SoundType.RINGTONE)
        }
        contacts = c
        ringtones = r
        loaded = true
        selected = selected?.let { s -> c.firstOrNull { it.id == s.id } }
    }

    // Undoes [u], but only while it is still the last change (an older note's Undo button
    // must not undo a newer change).
    val undoChange: (Undo) -> Unit = { u ->
        if (undo == u) {
            scope.launch {
                val result = withContext(Dispatchers.IO) {
                    runCatching { contactsRepo.restoreRingtone(u.contactId, u.previous) }
                }
                result.fold(
                    onSuccess = { notifier.show("Undid the ringtone change for ${u.name}.") },
                    onFailure = {
                        notifier.show("Couldn't undo the change for ${u.name}. ${it.message ?: ""}".trim(), lasting = true)
                    },
                )
                undo = null
                reload++
            }
        }
    }
    val apply: (Contact, Sound?) -> Unit = { contact, sound ->
        scope.launch {
            val result = withContext(Dispatchers.IO) {
                runCatching { contactsRepo.setRingtone(contact, sound) }
            }
            result.fold(
                onSuccess = { previous ->
                    val u = Undo(contact.id, previous, contact.name)
                    undo = u
                    notifier.show(
                        "Ringtone for ${contact.name}: ${sound?.title ?: "phone default"}.",
                        action = "Undo",
                    ) { undoChange(u) }
                },
                onFailure = {
                    notifier.show("Couldn't change the ringtone. ${it.message ?: ""}".trim(), lasting = true)
                },
            )
            reload++
        }
    }

    val filtered = contacts.filter { query.isBlank() || it.name.contains(query.trim(), ignoreCase = true) }
    val cell = LocalListColors.current.cell

    BoxWithConstraints(Modifier.fillMaxSize()) {
        val twoPane = maxWidth >= TwoPaneWidth
        val header = @Composable {
            ScreenHeader("Contacts", subtitle = if (loaded) contactsCount(contacts.size) else null)
        }
        val list = @Composable { modifier: Modifier ->
            LazyColumn(modifier, contentPadding = PaddingValues(bottom = 24.dp)) {
                item(key = "search") {
                    TextField(
                        value = query,
                        onValueChange = { query = it },
                        placeholder = { Text("Search contacts") },
                        leadingIcon = { Icon(Icons.Rounded.Search, contentDescription = null) },
                        singleLine = true,
                        shape = MaterialTheme.shapes.medium,
                        colors = filledFieldColors(),
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = GroupInset, vertical = 8.dp),
                    )
                }
                undo?.let { u ->
                    item(key = "undo") {
                        ListRow(
                            "Undo last change",
                            subtitle = u.name,
                            onClick = { undoChange(u) },
                            leading = {
                                Icon(
                                    Icons.AutoMirrored.Rounded.Undo,
                                    contentDescription = null,
                                    tint = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                            },
                            modifier = Modifier.padding(top = 8.dp).groupItem(first = true, last = true, cell = cell),
                        )
                    }
                }
                item(key = "gap") { Spacer(Modifier.height(16.dp)) }
                itemsIndexed(filtered, key = { _, c -> c.id }) { i, c ->
                    ListRow(
                        c.name,
                        // The ringtone's name says it has one of its own; none means the default.
                        subtitle = c.ringtone?.let {
                            soundForRingtone(it, ringtones, myUserId())?.title ?: "Custom ringtone"
                        },
                        selected = c.id == selected?.id,
                        onClick = { selected = c },
                        divider = i > 0,
                        leading = { InitialAvatar(c.name) },
                        modifier = Modifier.groupItem(i == 0, i == filtered.lastIndex, cell),
                    )
                }
                if (loaded && filtered.isEmpty() && query.isNotBlank()) {
                    item(key = "none") {
                        EmptyState("No contacts match “${query.trim()}”.", Modifier.padding(top = 8.dp))
                    }
                }
            }
        }
        val detail = @Composable { c: Contact, onBack: (() -> Unit)? ->
            ContactDetail(c, ringtones, player, onBack, apply) {
                openConversationSettings(context) { notifier.show(it, lasting = true) }
            }
        }
        if (twoPane) {
            Column(Modifier.fillMaxSize()) {
                header()
                Row(Modifier.weight(1f).fillMaxWidth()) {
                    list(Modifier.weight(1f))
                    Box(Modifier.weight(1f).fillMaxSize()) {
                        selected?.let { detail(it, null) }
                            ?: EmptyState(
                                "Pick a contact to give them their own ringtone.",
                                icon = Icons.Rounded.Contacts,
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
}

@Composable
private fun ContactDetail(
    contact: Contact,
    ringtones: List<Sound>,
    player: PreviewPlayer,
    onBack: (() -> Unit)?,
    onApply: (Contact, Sound?) -> Unit,
    onMessageSound: () -> Unit,
) {
    // Matched by media ID: the same sound can be written as several different links.
    val current = soundForRingtone(contact.ringtone, ringtones, myUserId())
    val initial = when {
        contact.ringtone == null -> Choice.PhoneDefault
        current != null -> Choice.Pick(current)
        else -> Choice.Keep
    }
    var choice by remember(contact.id, initial) { mutableStateOf(initial) }
    var confirm by remember { mutableStateOf(false) }
    val currentLabel = contact.ringtone?.let { current?.title ?: "Custom ringtone" }
        ?: "Phone default"
    val chosenSound = (choice as? Choice.Pick)?.sound
    val changed = when (val ch = choice) {
        Choice.Keep -> false
        Choice.PhoneDefault -> contact.ringtone != null
        is Choice.Pick -> current?.id != ch.sound.id
    }
    val cell = LocalListColors.current.cell
    // The rows of the choice group: keep (only when their ringtone isn't listed), default, sounds.
    val choices = buildList {
        if (initial == Choice.Keep) add(Choice.Keep)
        add(Choice.PhoneDefault)
        ringtones.forEach { add(Choice.Pick(it)) }
    }

    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 24.dp)) {
        if (onBack != null) {
            item(key = "back") { BackBar("Contacts", onBack) }
        }
        item(key = "header") {
            Row(
                Modifier.padding(
                    start = GroupInset + 4.dp,
                    end = GroupInset,
                    top = if (onBack != null) 4.dp else 20.dp,
                ),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(16.dp),
            ) {
                InitialAvatar(contact.name, size = 56.dp)
                Column(Modifier.weight(1f)) {
                    Text(
                        contact.name,
                        style = MaterialTheme.typography.titleLarge,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.semantics { heading() },
                    )
                    Text(
                        "Ringtone: $currentLabel",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        }
        item(key = "choose") { SectionLabel("Choose a ringtone") }
        itemsIndexed(
            choices,
            key = { _, ch ->
                when (ch) {
                    Choice.Keep -> "keep"
                    Choice.PhoneDefault -> "default"
                    is Choice.Pick -> "sound:${ch.sound.id}"
                }
            },
        ) { i, ch ->
            val label = when (ch) {
                Choice.Keep -> "Keep current ringtone (another sound)"
                Choice.PhoneDefault -> "Phone default"
                is Choice.Pick -> ch.sound.title
            }
            val isChosen = when (ch) {
                is Choice.Pick -> chosenSound?.id == ch.sound.id
                else -> choice == ch
            }
            val playing = ch is Choice.Pick && player.playing == ch.sound.uri
            ChoiceRow(
                label, isChosen, playing,
                first = i == 0, last = i == choices.lastIndex, cell = cell,
            ) {
                choice = ch
                // A sound plays (or stops) as it's picked; the others stop the preview.
                if (ch is Choice.Pick) player.toggle(ch.sound.uri) else player.stop()
            }
        }
        item(key = "actions") {
            Row(
                Modifier.padding(start = GroupInset, end = GroupInset, top = 16.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Button(
                    onClick = { confirm = true },
                    enabled = changed,
                    shape = MaterialTheme.shapes.medium,
                ) { Text("Apply…") }
                TextButton(
                    onClick = { player.stop() },
                    colors = ButtonDefaults.textButtonColors(contentColor = MaterialTheme.colorScheme.onSurface),
                ) { Text("Stop preview") }
            }
        }
        item(key = "message-label") { SectionLabel("Message sound") }
        item(key = "message") {
            ListRow(
                "Open conversation settings",
                onClick = onMessageSound,
                leading = {
                    Icon(
                        Icons.AutoMirrored.Rounded.Message,
                        contentDescription = null,
                        tint = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                },
                modifier = Modifier.groupItem(first = true, last = true, cell = cell),
            )
        }
        item(key = "message-footer") {
            SectionFooter(
                "Android keeps each conversation's sound in your messaging app's settings. " +
                    "This opens your conversations: tap ${contact.name}, then Sound.",
            )
        }
    }

    if (confirm) {
        AlertDialog(
            onDismissRequest = { confirm = false },
            title = { Text("Change ringtone?") },
            text = {
                Text("${contact.name}: $currentLabel → ${chosenSound?.title ?: "Phone default"}")
            },
            confirmButton = {
                TextButton(
                    onClick = {
                        confirm = false
                        if (changed) onApply(contact, chosenSound)
                    },
                ) { Text("Change") }
            },
            dismissButton = { TextButton(onClick = { confirm = false }) { Text("Cancel") } },
        )
    }
}

/** One ringtone choice: a check marks the picked one; a small wave shows it's playing. */
@Composable
private fun ChoiceRow(
    label: String,
    selected: Boolean,
    playing: Boolean,
    first: Boolean,
    last: Boolean,
    cell: Color,
    onClick: () -> Unit,
) {
    ListRow(
        label,
        selected = selected,
        highlightSelected = false,
        role = Role.RadioButton,
        onClick = onClick,
        divider = !first,
        trailing = if (selected || playing) {
            {
                if (playing) {
                    Icon(
                        Icons.Rounded.GraphicEq,
                        contentDescription = "Playing",
                        tint = MaterialTheme.colorScheme.primary,
                    )
                }
                if (selected) {
                    Icon(Icons.Rounded.Check, contentDescription = null, tint = MaterialTheme.colorScheme.primary)
                }
            }
        } else {
            null
        },
        modifier = Modifier.groupItem(first, last, cell),
    )
}

/** Settings > Notifications > Conversations. Not a public SDK constant, but present since 11. */
private const val ACTION_CONVERSATION_SETTINGS = "android.settings.CONVERSATION_SETTINGS"

private fun openConversationSettings(context: Context, onError: (String) -> Unit) {
    val actions = buildList {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) add(ACTION_CONVERSATION_SETTINGS)
        add(Settings.ACTION_SOUND_SETTINGS)
    }
    for (action in actions) {
        try {
            context.startActivity(Intent(action))
            return
        } catch (_: ActivityNotFoundException) {
            // try the next, more general screen
        }
    }
    onError("This phone doesn't have a conversation settings screen.")
}
