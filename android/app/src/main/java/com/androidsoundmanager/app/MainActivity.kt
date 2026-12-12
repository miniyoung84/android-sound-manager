package com.androidsoundmanager.app

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.IntentCompat
import androidx.core.os.BundleCompat
import com.androidsoundmanager.app.data.ImportSource
import com.androidsoundmanager.app.data.MAX_IMPORT_SOUNDS
import com.androidsoundmanager.app.data.ShareKind
import com.androidsoundmanager.app.data.acceptsIncomingUris
import com.androidsoundmanager.app.data.shareKind
import com.androidsoundmanager.app.data.sharedLinks
import com.androidsoundmanager.app.ui.App
import com.androidsoundmanager.app.ui.Incoming
import com.androidsoundmanager.app.ui.SoundManagerTheme

class MainActivity : ComponentActivity() {
    /** What another app shared with us, waiting in the editor or the add-sounds dialog. */
    private var shared by mutableStateOf<Incoming?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        shared = if (savedInstanceState == null) {
            incomingShare(this, intent)
        } else {
            restore(savedInstanceState)
        }
        enableEdgeToEdge()
        setContent {
            SoundManagerTheme {
                App(
                    shared = shared,
                    // Adding has started: if the activity is recreated now, the share must not be
                    // offered again (pressing Add twice would add every sound twice).
                    onShareTaken = { shared = null },
                    onShareClosed = { saved ->
                        shared = null
                        // Cancelled: go straight back to the app the file came from.
                        if (!saved) finish()
                    },
                )
            }
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        when (val s = shared) {
            is Incoming.Edit -> outState.putParcelable(KEY_SHARED, s.uri)
            is Incoming.Import -> when (val src = s.source) {
                is ImportSource.Files -> {
                    outState.putParcelableArrayList(KEY_FILES, ArrayList(src.uris))
                    outState.putInt(KEY_LEFT_OUT, src.leftOut)
                }
                is ImportSource.Zip -> outState.putParcelable(KEY_ZIP, src.uri)
                is ImportSource.Folder -> Unit // shares never hold folders
            }
            null -> Unit
        }
    }

    private fun restore(state: Bundle): Incoming? {
        BundleCompat.getParcelable(state, KEY_SHARED, Uri::class.java)?.let { return Incoming.Edit(it) }
        BundleCompat.getParcelable(state, KEY_ZIP, Uri::class.java)?.let {
            return Incoming.Import(ImportSource.Zip(it))
        }
        BundleCompat.getParcelableArrayList(state, KEY_FILES, Uri::class.java)?.let {
            return Incoming.Import(ImportSource.Files(it.filterNotNull(), state.getInt(KEY_LEFT_OUT)))
        }
        return null
    }

    private companion object {
        const val KEY_SHARED = "shared"
        const val KEY_ZIP = "shared_zip"
        const val KEY_FILES = "shared_files"
        const val KEY_LEFT_OUT = "shared_left_out"
    }
}

/**
 * What a Share intent holds, if the app takes it. Another app chose everything in the intent,
 * so it's checked:
 *  - one audio/video file (editor), one zip, or several audio files, as content:// links only
 *    (see [shareKind]);
 *  - the sender granted read access to them, which Android does for the links in the intent's
 *    ClipData: when there is one, only links listed in it are taken (see [sharedLinks]).
 *    Android only lets an app grant access it has itself, so another app can't use this one to
 *    read files it couldn't read on its own;
 *  - none is one of this app's own content providers, including with a "0@" user prefix (which
 *    would let another app read our files through us), see [acceptsIncomingUris].
 * At most [MAX_IMPORT_SOUNDS] files are taken from one share; the rest are counted and reported.
 */
private fun incomingShare(context: Context, intent: Intent?): Incoming? {
    if (intent == null) return null
    if (intent.flags and Intent.FLAG_GRANT_READ_URI_PERMISSION == 0) return null
    val streams: List<Uri> = when (intent.action) {
        Intent.ACTION_SEND ->
            listOfNotNull(IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, Uri::class.java))
        Intent.ACTION_SEND_MULTIPLE ->
            IntentCompat.getParcelableArrayListExtra(intent, Intent.EXTRA_STREAM, Uri::class.java)
                ?.filterNotNull()
                .orEmpty()
        else -> return null
    }
    // Read access is granted to the ClipData's links only: prefer those (see sharedLinks).
    val clip = intent.clipData?.let { c -> (0 until c.itemCount).mapNotNull { c.getItemAt(it).uri } }
    val uris = sharedLinks(intent.action == Intent.ACTION_SEND_MULTIPLE, streams, clip)
    val kind = shareKind(intent.action, intent.type, uris.map { it.scheme }) ?: return null
    val taken = uris.take(MAX_IMPORT_SOUNDS)
    if (!context.acceptsIncomingUris(taken)) return null
    return when (kind) {
        ShareKind.EDIT -> Incoming.Edit(taken[0])
        ShareKind.ZIP -> Incoming.Import(ImportSource.Zip(taken[0]))
        ShareKind.FILES -> Incoming.Import(ImportSource.Files(taken, leftOut = uris.size - taken.size))
    }
}
