package com.androidsoundmanager.app.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.unit.dp
import kotlin.math.roundToLong

/** Loudness per bar (0 to 1) across a sound [durationMs] long, ready to draw. */
class WaveData(val bars: FloatArray, val durationMs: Long)

/**
 * The waveform, the app's one showpiece: bars between [startMs] and [endMs] in the accent,
 * the rest dimmed, and the [playheadMs] (while playing) in the accent too, with the part still
 * to play lighter. [wave] null draws a quiet flat placeholder (still loading, or unreadable).
 * [onTap] (the editor) gets the tapped time and shows the trim edges.
 */
@Composable
fun Waveform(
    wave: WaveData?,
    startMs: Long,
    endMs: Long,
    playheadMs: Long?,
    modifier: Modifier = Modifier,
    onTap: ((Long) -> Unit)? = null,
) {
    val accent = MaterialTheme.colorScheme.primary
    val ahead = accent.copy(alpha = 0.45f)
    val dim = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.35f)
    val quiet = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.18f)
    val edge = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.7f)
    val band = accent.copy(alpha = 0.10f)
    val bars = wave?.bars
    val scale = remember(bars) { 1f / maxOf(bars?.maxOrNull() ?: 0f, 0.05f) }
    val duration = (wave?.durationMs ?: 1L).coerceAtLeast(1)
    val tap by rememberUpdatedState(onTap)
    val tappable = if (onTap != null) {
        Modifier.pointerInput(duration) {
            detectTapGestures { pos -> tap?.invoke((pos.x / size.width * duration).roundToLong()) }
        }
    } else {
        Modifier
    }
    Canvas(modifier.then(tappable)) {
        val w = size.width
        val h = size.height
        if (bars == null || bars.isEmpty()) {
            // Placeholder: a row of short, faint bars.
            val count = 48
            val step = w / count
            for (i in 0 until count) {
                val x = i * step + step / 2
                drawLine(
                    quiet, Offset(x, h / 2 - 2.dp.toPx()), Offset(x, h / 2 + 2.dp.toPx()),
                    strokeWidth = maxOf(1f, step * 0.5f), cap = StrokeCap.Round,
                )
            }
            return@Canvas
        }
        val x0 = startMs.toFloat() / duration * w
        val x1 = endMs.toFloat() / duration * w
        val trimmed = onTap != null
        if (trimmed) drawRect(band, topLeft = Offset(x0, 0f), size = Size(x1 - x0, h))
        val play = playheadMs?.let { it.toFloat() / duration * w }
        val barWidth = w / bars.size
        val stroke = maxOf(1f, barWidth * 0.6f)
        val round = barWidth >= 3.dp.toPx()
        bars.forEachIndexed { i, peak ->
            val x = i * barWidth + barWidth / 2
            val half = maxOf(1f, peak * scale * (h / 2 - 4.dp.toPx()))
            val color = when {
                x !in x0..x1 -> dim
                play != null && x > play -> ahead
                else -> accent
            }
            drawLine(
                color, Offset(x, h / 2 - half), Offset(x, h / 2 + half),
                strokeWidth = stroke, cap = if (round) StrokeCap.Round else StrokeCap.Butt,
            )
        }
        if (trimmed) {
            for (x in listOf(x0, x1)) drawLine(edge, Offset(x, 0f), Offset(x, h), strokeWidth = 2.dp.toPx())
        }
        if (play != null) {
            drawLine(accent, Offset(play, 0f), Offset(play, h), strokeWidth = 2.dp.toPx())
            drawCircle(accent, radius = 4.dp.toPx(), center = Offset(play, 4.dp.toPx()))
        }
    }
}
