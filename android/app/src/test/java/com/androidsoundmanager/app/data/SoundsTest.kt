package com.androidsoundmanager.app.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class SoundsTest {
    @Test
    fun topLevelAndSubfolders() {
        assertEquals("", subfolderOf("Notifications/", "Notifications"))
        assertEquals("Cartoons", subfolderOf("Notifications/Cartoons/", "Notifications"))
        assertEquals("A/B/C", subfolderOf("Notifications/A/B/C/", "Notifications"))
        assertEquals("Cartoons", subfolderOf("notifications/Cartoons/", "Notifications"))
    }

    @Test
    fun skipsOtherFoldersHiddenAndTooDeep() {
        assertNull(subfolderOf("Ringtones/", "Notifications"))
        assertNull(subfolderOf("NotificationsX/", "Notifications"))
        assertNull(subfolderOf("Download/Notifications/", "Notifications"))
        assertNull(subfolderOf("Notifications/.thumbnails/", "Notifications"))
        assertNull(subfolderOf("Notifications/A/.hidden/", "Notifications"))
        assertNull(subfolderOf("Notifications/A/B/C/D/", "Notifications"))
        assertNull(subfolderOf("Notifications//", "Notifications"))
    }

    @Test
    fun mediaRefFromEveryFormOfRingtoneLink() {
        val ext = MediaRef(123, internal = false)
        assertEquals(ext, mediaRefOf("content://media/external/audio/media/123"))
        assertEquals(ext, mediaRefOf("content://0@media/external/audio/media/123"))
        assertEquals(ext, mediaRefOf("content://10@media/external/audio/media/123"))
        assertEquals(ext, mediaRefOf("content://media/external_primary/audio/media/123"))
        assertEquals(ext, mediaRefOf("content://media/external/audio/media/123?title=Ding&canonical=1"))
        assertEquals(ext, mediaRefOf("content://0@media/external_primary/audio/media/123?canonical=1"))
        assertEquals(ext, mediaRefOf("content://media/external/audio/media/123/"))
        assertEquals(ext, mediaRefOf("content://media/external/file/123"))
        assertEquals(ext, mediaRefOf("content://media/1234-abcd/audio/media/123"))
        assertEquals(MediaRef(45, internal = true), mediaRefOf("content://media/internal/audio/media/45"))
        assertEquals(
            MediaRef(45, internal = true),
            mediaRefOf("content://0@media/internal/audio/media/45?title=Over%20the%20Horizon"),
        )
    }

    @Test
    fun mediaRefRejectsOtherLinks() {
        assertNull(mediaRefOf(null))
        assertNull(mediaRefOf(""))
        assertNull(mediaRefOf("content://settings/system/ringtone"))
        assertNull(mediaRefOf("content://com.example.provider/external/audio/media/123"))
        assertNull(mediaRefOf("content://media/external/audio/media/abc"))
        assertNull(mediaRefOf("content://media/external/audio/media"))
        assertNull(mediaRefOf("content://media/external/video/media/123"))
        assertNull(mediaRefOf("file:///sdcard/Ringtones/a.mp3"))
        assertNull(mediaRefOf("content://media/external/audio/media/123/extra"))
    }

    @Test
    fun ringtoneMatchesTheSameSoundHoweverItIsWritten() {
        val a = Sound(7, "Ding", "ding.mp3", 1_000, 10)
        val b = Sound(123, "Chime", "chime.ogg", 2_000, 20)
        val sounds = listOf(a, b)
        assertEquals(b, soundForRingtone("content://media/external/audio/media/123", sounds))
        assertEquals(b, soundForRingtone("content://0@media/external_primary/audio/media/123?x=1", sounds))
        assertEquals(a, soundForRingtone("content://media/external/audio/media/7", sounds))
        // A system sound with the same number is a different sound.
        assertNull(soundForRingtone("content://media/internal/audio/media/7", sounds))
        assertNull(soundForRingtone("content://media/external/audio/media/8", sounds))
        assertNull(soundForRingtone(null, sounds))
    }
}
