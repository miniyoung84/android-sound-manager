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
        assertEquals(ext, mediaRefOf("content://media/external/audio/media/123", 0))
        assertEquals(ext, mediaRefOf("content://0@media/external/audio/media/123", 0))
        assertEquals(ext, mediaRefOf("content://media/external_primary/audio/media/123", 0))
        assertEquals(ext, mediaRefOf("content://media/external/audio/media/123?title=Ding&canonical=1", 0))
        assertEquals(ext, mediaRefOf("content://0@media/external_primary/audio/media/123?canonical=1", 0))
        assertEquals(ext, mediaRefOf("content://media/external/audio/media/123/", 0))
        assertEquals(ext, mediaRefOf("content://media/external/file/123", 0))
        assertEquals(ext, mediaRefOf("content://media/1234-abcd/audio/media/123", 0))
        assertEquals(MediaRef(45, internal = true), mediaRefOf("content://media/internal/audio/media/45", 0))
        assertEquals(
            MediaRef(45, internal = true),
            mediaRefOf("content://0@media/internal/audio/media/45?title=Over%20the%20Horizon", 0),
        )
    }

    @Test
    fun mediaRefRejectsOtherLinks() {
        assertNull(mediaRefOf(null, 0))
        assertNull(mediaRefOf("", 0))
        assertNull(mediaRefOf("content://settings/system/ringtone", 0))
        assertNull(mediaRefOf("content://com.example.provider/external/audio/media/123", 0))
        assertNull(mediaRefOf("content://media/external/audio/media/abc", 0))
        assertNull(mediaRefOf("content://media/external/audio/media", 0))
        assertNull(mediaRefOf("content://media/external/video/media/123", 0))
        assertNull(mediaRefOf("file:///sdcard/Ringtones/a.mp3", 0))
        assertNull(mediaRefOf("content://media/external/audio/media/123/extra", 0))
    }

    @Test
    fun mediaRefOfAnotherUserIsNotOurs() {
        val ext = MediaRef(123, internal = false)
        // Another user's (a work profile's, say) item 123 is a different sound.
        assertNull(mediaRefOf("content://10@media/external/audio/media/123", 0))
        assertNull(mediaRefOf("content://0@media/external/audio/media/123", 10))
        assertNull(mediaRefOf("content://10@media/internal/audio/media/45", 0))
        assertEquals(ext, mediaRefOf("content://10@media/external/audio/media/123", 10))
        assertEquals(ext, mediaRefOf("content://media/external/audio/media/123", 10))
        // Only plain digits make a user prefix.
        assertNull(mediaRefOf("content://@media/external/audio/media/123", 0))
        assertNull(mediaRefOf("content://x@media/external/audio/media/123", 0))
        assertNull(mediaRefOf("content://0@0@media/external/audio/media/123", 0))
        assertNull(mediaRefOf("content://\u0660@media/external/audio/media/123", 0))
        assertNull(mediaRefOf("content://99999999999@media/external/audio/media/123", 0))
    }

    @Test
    fun ringtoneMatchesTheSameSoundHoweverItIsWritten() {
        val a = Sound(7, "Ding", "ding.mp3", 1_000, 10)
        val b = Sound(123, "Chime", "chime.ogg", 2_000, 20)
        val sounds = listOf(a, b)
        assertEquals(b, soundForRingtone("content://media/external/audio/media/123", sounds, 0))
        assertEquals(b, soundForRingtone("content://0@media/external_primary/audio/media/123?x=1", sounds, 0))
        assertEquals(a, soundForRingtone("content://media/external/audio/media/7", sounds, 0))
        // A system sound with the same number is a different sound.
        assertNull(soundForRingtone("content://media/internal/audio/media/7", sounds, 0))
        assertNull(soundForRingtone("content://media/external/audio/media/8", sounds, 0))
        assertNull(soundForRingtone(null, sounds, 0))
        assertNull(soundForRingtone("content://10@media/external/audio/media/123", sounds, 0))
    }
}
