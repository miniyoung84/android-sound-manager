package com.androidsoundmanager.app.ui

import android.content.Context
import android.media.AudioAttributes
import android.media.MediaPlayer
import android.net.Uri
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext

/** Plays one sound at a time for previewing. Released automatically with the screen. */
class PreviewPlayer(private val context: Context) {
    private var player: MediaPlayer? = null

    /** Started playing (only then may its position be read). */
    private var started = false
    var playing by mutableStateOf<Uri?>(null)
        private set

    /** How far the playing sound has got, for drawing a playhead; null before it starts. */
    fun positionMs(): Long? {
        val p = player?.takeIf { started } ?: return null
        return runCatching { p.currentPosition.toLong() }.getOrNull()
    }

    fun toggle(uri: Uri) {
        if (playing == uri) stop() else play(uri)
    }

    private fun play(uri: Uri) {
        stop()
        val p = newMediaPlayer(context, uri) ?: return
        // Callbacks come on the main thread; ones from a player already replaced are ignored.
        p.setOnPreparedListener {
            if (player === it) {
                it.start()
                started = true
            }
        }
        p.setOnCompletionListener { ended(it) }
        p.setOnErrorListener { mp, _, _ ->
            ended(mp)
            true
        }
        player = p
        playing = uri
        try {
            p.prepareAsync() // off the main thread; starts in onPrepared
        } catch (_: IllegalStateException) {
            stop()
        }
    }

    /** Finished or failed: this class's stop(), not MediaPlayer.stop(), so it's released. */
    private fun ended(mp: MediaPlayer) {
        if (player === mp) stop()
    }

    fun stop() {
        player?.run {
            runCatching { stop() }
            release()
        }
        player = null
        started = false
        playing = null
    }
}

/**
 * A media player with [uri] loaded but not yet prepared, or null if the file can't be opened
 * (the player is released again then, so it doesn't leak).
 */
internal fun newMediaPlayer(context: Context, uri: Uri): MediaPlayer? {
    val p = MediaPlayer()
    return try {
        p.setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).build())
        p.setDataSource(context, uri)
        p
    } catch (_: Exception) {
        p.release()
        null
    }
}

@Composable
fun rememberPreviewPlayer(): PreviewPlayer {
    val context = LocalContext.current
    val player = remember { PreviewPlayer(context.applicationContext) }
    DisposableEffect(Unit) { onDispose { player.stop() } }
    return player
}
