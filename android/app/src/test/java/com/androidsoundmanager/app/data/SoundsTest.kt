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
}
