package com.androidsoundmanager.app.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextFieldColors
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.androidsoundmanager.app.R
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch

/** The cake logo: only on the launcher icon and the wide navigation rail. */
@Composable
fun BakeryLogo(size: Dp, modifier: Modifier = Modifier) {
    Image(
        painter = painterResource(R.drawable.bakery_logo),
        contentDescription = null,
        modifier = modifier.size(size),
    )
}

/** Space between the screen edge and a group (and its label). */
val GroupInset = 16.dp

/** Space from a row's leading edge to its text. */
private val RowPadding = 16.dp

/** Leading slot width (play button, folder icon, avatar) and the gap after it. */
val LeadingWidth = 48.dp
private val LeadingGap = 12.dp

/**
 * The screen's large title (the section: Ringtones, Contacts, ...), an optional [subtitle]
 * such as "24 sounds", and actions on the trailing edge.
 */
@Composable
fun ScreenHeader(
    title: String,
    subtitle: String? = null,
    actions: @Composable RowScope.() -> Unit = {},
) {
    Row(
        Modifier
            .fillMaxWidth()
            .heightIn(min = 64.dp)
            .padding(start = GroupInset + 4.dp, end = 4.dp, top = 8.dp, bottom = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f)) {
            Text(
                title,
                style = MaterialTheme.typography.headlineMedium,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.semantics { heading() },
            )
            if (subtitle != null) {
                Text(
                    subtitle,
                    style = MaterialTheme.typography.bodySmall.tabular(),
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
        actions()
    }
}

/** Back arrow with the name of the list it goes back to (one-pane layout). */
@Composable
fun BackBar(label: String, onBack: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().padding(start = 4.dp, top = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        IconButton(onClick = onBack) {
            Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = "Back to $label")
        }
        Text(
            label,
            style = MaterialTheme.typography.titleMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

/** Quiet text for an empty list or pane, with an optional simple symbol. */
@Composable
fun EmptyState(text: String, modifier: Modifier = Modifier, icon: ImageVector? = null) {
    Column(
        modifier.fillMaxSize().padding(32.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp, Alignment.CenterVertically),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        if (icon != null) {
            Icon(
                icon,
                contentDescription = null,
                tint = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.size(40.dp),
            )
        }
        Text(
            text,
            style = MaterialTheme.typography.bodyLarge,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            textAlign = TextAlign.Center,
            modifier = Modifier.widthIn(max = 360.dp),
        )
    }
}

/** Small label above a group ("Trim", "Your ringtone", ...). */
@Composable
fun SectionLabel(text: String, modifier: Modifier = Modifier) {
    Text(
        text,
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = modifier
            .fillMaxWidth()
            .padding(start = GroupInset + RowPadding, end = GroupInset, top = 20.dp, bottom = 6.dp)
            .semantics { heading() },
    )
}

/** Explanation under a group, like a settings footer. */
@Composable
fun SectionFooter(text: String, modifier: Modifier = Modifier) {
    Text(
        text,
        style = MaterialTheme.typography.bodySmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = modifier
            .fillMaxWidth()
            .padding(start = GroupInset + RowPadding, end = GroupInset + RowPadding, top = 6.dp),
    )
}

/** Corner radius of a group (and of sheets and dialogs, see the theme). */
private val GroupCorner = 12.dp

/**
 * One row's slice of an inset group in a lazy list: the group is rounded at its [first] and
 * [last] rows only, so a whole section reads as one block. [cell]: [ListColors.cell].
 */
fun Modifier.groupItem(first: Boolean, last: Boolean, cell: Color): Modifier {
    val shape = RoundedCornerShape(
        topStart = if (first) GroupCorner else 0.dp,
        topEnd = if (first) GroupCorner else 0.dp,
        bottomStart = if (last) GroupCorner else 0.dp,
        bottomEnd = if (last) GroupCorner else 0.dp,
    )
    return this
        .padding(horizontal = GroupInset)
        .clip(shape)
        .background(cell)
}

/** A whole inset group outside a lazy list. Put [GroupDivider]s between its rows. */
@Composable
fun Group(modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    Column(
        modifier
            .fillMaxWidth()
            .padding(horizontal = GroupInset)
            .clip(RoundedCornerShape(GroupCorner))
            .background(LocalListColors.current.cell),
        content = content,
    )
}

/** Hairline between two rows, inset from the leading edge to where the text starts. */
@Composable
fun GroupDivider(withLeading: Boolean = false, indent: Dp = 0.dp) {
    HorizontalDivider(
        Modifier.padding(start = RowPadding + indent + if (withLeading) LeadingWidth + LeadingGap else 0.dp),
        thickness = Dp.Hairline,
        color = LocalListColors.current.separator,
    )
}

/**
 * A plain list row inside a group. [selected] non-null makes it a selectable row (TalkBack
 * announces the selection) shown with a quiet neutral fill (unless [highlightSelected] is
 * false, e.g. a list of choices marked with a check); otherwise [onClick] makes it a button. [indent] pushes in only the leading symbol and text (nested folders), never the
 * row itself. [divider] draws the hairline above it.
 */
@Composable
fun ListRow(
    title: String,
    modifier: Modifier = Modifier,
    subtitle: String? = null,
    tabularSubtitle: Boolean = false,
    titleColor: Color = Color.Unspecified,
    selected: Boolean? = null,
    highlightSelected: Boolean = true,
    role: Role? = null,
    onClick: (() -> Unit)? = null,
    indent: Dp = 0.dp,
    divider: Boolean = false,
    leading: (@Composable () -> Unit)? = null,
    trailing: (@Composable RowScope.() -> Unit)? = null,
) {
    val interaction = when {
        onClick == null -> Modifier
        selected != null -> Modifier.selectable(selected = selected, role = role, onClick = onClick)
        else -> Modifier.clickable(role = role ?: Role.Button, onClick = onClick)
    }
    Box(
        modifier
            .fillMaxWidth()
            .background(
                if (selected == true && highlightSelected) LocalListColors.current.selectedCell else Color.Transparent,
            )
            .then(interaction),
    ) {
        if (divider) GroupDivider(withLeading = leading != null, indent = indent)
        Row(
            Modifier
                .fillMaxWidth()
                .heightIn(min = 56.dp)
                .padding(start = RowPadding + indent, end = 12.dp, top = 6.dp, bottom = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (leading != null) {
                Box(Modifier.size(LeadingWidth), contentAlignment = Alignment.Center) { leading() }
                Box(Modifier.size(LeadingGap))
            }
            Column(Modifier.weight(1f).padding(vertical = 4.dp)) {
                Text(
                    title,
                    style = MaterialTheme.typography.titleMedium,
                    color = titleColor,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
                if (subtitle != null) {
                    val style = MaterialTheme.typography.bodySmall
                    Text(
                        subtitle,
                        style = if (tabularSubtitle) style.tabular() else style,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
            if (trailing != null) {
                Row(
                    Modifier.padding(start = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    content = trailing,
                )
            }
        }
    }
}

/** The one marker of the current default: the word "Current" in the accent color. */
@Composable
fun CurrentLabel() {
    Text(
        "Current",
        style = MaterialTheme.typography.labelLarge,
        color = MaterialTheme.colorScheme.primary,
    )
}

/** Small neutral label, e.g. "Drop to add sounds". */
@Composable
fun Pill(text: String) {
    Surface(
        shape = MaterialTheme.shapes.small,
        color = MaterialTheme.colorScheme.inverseSurface,
        contentColor = MaterialTheme.colorScheme.inverseOnSurface,
    ) {
        Text(
            text,
            style = MaterialTheme.typography.labelLarge,
            modifier = Modifier.padding(horizontal = 14.dp, vertical = 8.dp),
        )
    }
}

/**
 * Round play / stop button. Quiet gray while idle; the accent while playing. [prominent]:
 * the large accent button on a sound's page. Always at least 48 dp to touch.
 */
@Composable
fun PlayButton(
    playing: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    prominent: Boolean = false,
    enabled: Boolean = true,
) {
    val colors = MaterialTheme.colorScheme
    val accent = playing || prominent
    FilledIconButton(
        onClick = onClick,
        enabled = enabled,
        shape = CircleShape,
        colors = IconButtonDefaults.filledIconButtonColors(
            containerColor = if (accent) colors.primary else LocalListColors.current.fill,
            contentColor = if (accent) colors.onPrimary else colors.onSurface,
        ),
        modifier = modifier.size(if (prominent) 64.dp else 40.dp),
    ) {
        Icon(
            if (playing) Icons.Rounded.Stop else Icons.Rounded.PlayArrow,
            contentDescription = if (playing) "Stop" else "Play",
            modifier = Modifier.size(if (prominent) 32.dp else 24.dp),
        )
    }
}

/** A gray filled text field (search, names) with no underline. */
@Composable
fun filledFieldColors(): TextFieldColors {
    val fill = LocalListColors.current.fill
    return TextFieldDefaults.colors(
        focusedContainerColor = fill,
        unfocusedContainerColor = fill,
        disabledContainerColor = fill,
        focusedIndicatorColor = Color.Transparent,
        unfocusedIndicatorColor = Color.Transparent,
        disabledIndicatorColor = Color.Transparent,
    )
}

/** Circle with a contact's initial, in one of a few muted colors picked by the name. */
@Composable
fun InitialAvatar(name: String, size: Dp = 40.dp) {
    val list = LocalListColors.current
    val key = name.trim().lowercase()
    Surface(
        shape = CircleShape,
        color = list.avatars[Math.floorMod(key.hashCode(), list.avatars.size)],
        contentColor = list.onAvatar,
        modifier = Modifier.size(size),
    ) {
        Box(contentAlignment = Alignment.Center) {
            Text(
                name.trim().firstOrNull()?.uppercase() ?: "?",
                style = if (size > 48.dp) MaterialTheme.typography.titleLarge else MaterialTheme.typography.titleMedium,
            )
        }
    }
}

/**
 * Short notes at the bottom of the screen (a snackbar) instead of a dialog: for things that
 * went well, or a single problem. A newer note replaces the one showing.
 */
class Notifier(private val host: SnackbarHostState, private val scope: CoroutineScope) {
    /** [lasting]: a problem, shown longer and with a close button. */
    fun show(text: String, lasting: Boolean = false, action: String? = null, onAction: () -> Unit = {}) {
        scope.launch {
            host.currentSnackbarData?.dismiss()
            val result = host.showSnackbar(
                message = text,
                actionLabel = action,
                withDismissAction = lasting,
                duration = if (lasting || action != null) SnackbarDuration.Long else SnackbarDuration.Short,
            )
            if (result == SnackbarResult.ActionPerformed) onAction()
        }
    }

    /** Takes away a note with an action (e.g. Undo) whose screen has closed. */
    fun dismissAction() {
        host.currentSnackbarData?.takeIf { it.visuals.actionLabel != null }?.dismiss()
    }
}

val LocalNotifier = staticCompositionLocalOf<Notifier> { error("No Notifier provided") }
