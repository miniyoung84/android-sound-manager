package com.androidsoundmanager.app.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class BulkImportTest {
    /** Plans [paths] ("a/b/c.mp3"; a trailing "/" marks a folder) the way a zip would be read. */
    private fun zip(name: String, vararg paths: String): ImportPlan<String> {
        val planner = ImportPlanner<String>(ImportOrigin.ZIP, name)
        for (p in paths) planner.add(splitZipPath(p), isDirectory = p.endsWith("/"), ref = p)
        return planner.build()
    }

    private fun ImportPlan<String>.targets(destination: String = "") =
        sounds.map { importFolder(destination, root, it.folders) + "|" + it.title + "." + it.extension }

    // --- Names ---

    @Test
    fun cleanNameKeepsOrdinaryNames() {
        assertEquals("Zelda - Item get", cleanName("Zelda - Item get"))
        assertEquals("Pokémon 日本語", cleanName("Pokémon 日本語"))
        assertEquals("v1.2 mix", cleanName("v1.2 mix"))
    }

    @Test
    fun cleanNameDropsHiddenAndDirectionControls() {
        assertEquals("tonepm3.exe", cleanName("tone\u202Epm3.exe"))
        assertEquals("ab", cleanName("a\u2066\u2069b"))
        assertEquals("ab", cleanName("a\u200E\u200F\u061Cb"))
        assertEquals("ab", cleanName("a\u0000\u0007\n\tb"))
        assertEquals("ab", cleanName("a\u2028\u2029b"))
        assertEquals("ab", cleanName("a\uFEFF\u00ADb")) // other invisible format characters
        assertEquals("ab", cleanName("a\uD800b")) // a broken surrogate half
    }

    @Test
    fun cleanNameKeepsJoinersForEmoji() {
        val family = "\uD83D\uDC68\u200D\uD83D\uDC69\u200D\uD83D\uDC67"
        assertEquals(family, cleanName(family))
        assertEquals("a\u200Cb", cleanName("a\u200Cb"))
    }

    @Test
    fun cleanNameTrimsDotsAndSpacesAndRejectsDotNames() {
        assertEquals("hidden", cleanName(".hidden"))
        assertEquals("name", cleanName("  name. . "))
        assertEquals("", cleanName("."))
        assertEquals("", cleanName(".."))
        assertEquals("", cleanName(" ... "))
        assertEquals("", cleanName("\u202E"))
        assertEquals("a_b_c", cleanName("a/b\\c"))
        assertEquals("what_ now_", cleanName("what? now|"))
    }

    @Test
    fun cleanNameCapsLength() {
        assertEquals(MAX_NAME_LENGTH, cleanName("x".repeat(500)).length)
        val wide = cleanName("日".repeat(150)) // 3 bytes each
        assertTrue(wide.toByteArray(Charsets.UTF_8).size <= MAX_NAME_BYTES)
        val emoji = cleanName("\uD83C\uDFB5".repeat(100)) // never split a pair
        assertTrue(emoji.toByteArray(Charsets.UTF_8).size <= MAX_NAME_BYTES)
        assertEquals(0, emoji.length % 2)
    }

    @Test
    fun hiddenAndSystemNames() {
        assertTrue(isHiddenOrSystem(".DS_Store"))
        assertTrue(isHiddenOrSystem("__MACOSX"))
        assertTrue(isHiddenOrSystem("__macosx"))
        assertFalse(isHiddenOrSystem("Sounds"))
    }

    // --- File kinds and MIME types ---

    @Test
    fun classifiesFiles() {
        val planner = ImportPlanner<String>(ImportOrigin.FILES, extensionForMime = { if (it == "audio/mpeg") "mp3" else null })
        for (name in listOf("a.mp3", "b.OGG", "c.oga", "d.opus", "e.m4a", "f.aac", "g.wav", "h.flac", "i.amr", "j.mid", "k.MIDI")) {
            planner.add(listOf(name), isDirectory = false, ref = name)
        }
        planner.add(listOf("clip.mp4"), false, ref = "clip")
        planner.add(listOf("clip2"), false, mime = "video/webm", ref = "clip2")
        planner.add(listOf("notes.txt"), false, mime = "text/plain", ref = "txt")
        planner.add(listOf("song"), false, mime = "audio/mpeg", ref = "song") // no extension
        planner.add(listOf("odd.wma"), false, mime = "audio/x-ms-wma", ref = "wma")
        planner.add(listOf("pack.zip"), false, ref = "zip")
        planner.add(listOf("\u202E.mp3"), false, ref = "noname")
        val plan = planner.build()
        assertEquals(12, plan.sounds.size)
        assertEquals("b", plan.sounds[1].title)
        assertEquals("ogg", plan.sounds[1].extension)
        assertEquals("midi", plan.sounds[10].extension)
        assertEquals("song", plan.sounds.last().title)
        assertEquals("mp3", plan.sounds.last().extension)
        assertEquals(
            listOf(
                "clip.mp4" to SkipReason.VIDEO,
                "clip2" to SkipReason.VIDEO,
                "notes.txt" to SkipReason.NOT_AUDIO,
                "odd.wma" to SkipReason.NOT_AUDIO,
                "pack.zip" to SkipReason.ZIP_NOT_HERE,
                "\u202E.mp3" to SkipReason.NO_NAME,
            ),
            plan.skipped.map { it.name to it.reason },
        )
        assertEquals("", plan.root)
    }

    @Test
    fun mimeFromExtension() {
        assertEquals("audio/mpeg", mimeForExtension("MP3") { if (it == "mp3") "audio/mpeg" else null })
        assertEquals("audio/ogg", mimeForExtension("opus") { null })
        assertEquals("audio/flac", mimeForExtension("flac") { "application/x-flac" }) // not audio/*
        assertEquals("audio/midi", mimeForExtension("mid") { null })
        assertEquals("audio/x-wav", mimeForExtension("wav") { "audio/x-wav" })
    }

    @Test
    fun zipFiles() {
        assertTrue(isZipFile("application/zip", "x"))
        assertTrue(isZipFile("application/x-zip-compressed", null))
        assertTrue(isZipFile("application/octet-stream", "Pack.ZIP"))
        assertFalse(isZipFile("application/octet-stream", "Pack.bin"))
        assertFalse(isZipFile("application/octet-stream", null))
        assertFalse(isZipFile(null, "Pack.zip"))
        assertFalse(isZipFile("audio/mpeg", "Pack.zip"))
    }

    // --- Folders ---

    @Test
    fun looseFilesGoStraightIntoTheDestination() {
        val planner = ImportPlanner<String>(ImportOrigin.FILES)
        planner.add(listOf("a.mp3"), false, ref = "a")
        val plan = planner.build()
        assertEquals(listOf("|a.mp3"), plan.targets())
        assertEquals(listOf("Games/Zelda|a.mp3"), plan.targets("Games/Zelda"))
    }

    @Test
    fun aFolderBecomesASubfolderKeepingItsStructure() {
        val planner = ImportPlanner<String>(ImportOrigin.FOLDER, "Zelda")
        planner.add(listOf("Item.mp3"), false, ref = "1")
        planner.add(listOf("Menus", "Open.ogg"), false, ref = "2")
        planner.add(listOf("Menus", "Deep", "Deeper", "Close.ogg"), false, ref = "3")
        planner.add(listOf(".thumbs", "x.mp3"), false, ref = "4")
        val plan = planner.build()
        assertEquals("Zelda", plan.root)
        assertEquals(
            listOf("Zelda|Item.mp3", "Zelda/Menus|Open.ogg", "Zelda/Menus/Deep|Close.ogg"),
            plan.targets(),
        )
        // With a destination, deeper levels merge into the deepest allowed folder.
        assertEquals(
            listOf("Games/Zelda|Item.mp3", "Games/Zelda/Menus|Open.ogg", "Games/Zelda/Menus|Close.ogg"),
            plan.targets("Games"),
        )
        assertEquals(1, plan.hidden)
    }

    @Test
    fun aZipIsAFolderNamedAfterIt() {
        val plan = zip("Pack.zip", "a.mp3", "Sub/b.mp3")
        assertEquals("Pack", plan.root)
        assertEquals(listOf("Pack|a.mp3", "Pack/Sub|b.mp3"), plan.targets())
    }

    @Test
    fun aZipWithOneTopFolderUsesThatFolder() {
        val plan = zip(
            "Download (3).zip",
            "Pack/", "Pack/a.mp3", "Pack/Sub/b.mp3",
            "__MACOSX/Pack/._a.mp3", "Pack/.DS_Store",
        )
        assertEquals("Pack", plan.root)
        assertEquals(listOf("Pack|a.mp3", "Pack/Sub|b.mp3"), plan.targets())
        assertEquals(2, plan.hidden)
        assertTrue(plan.skipped.isEmpty())
    }

    @Test
    fun aZipWithTwoTopFoldersOrLooseFilesUsesItsOwnName() {
        assertEquals("Mix", zip("Mix.zip", "A/a.mp3", "B/b.mp3").root)
        assertEquals("Mix", zip("Mix.zip", "A/a.mp3", "readme.txt").root)
        assertEquals("Mix", zip("Mix.zip", "a.mp3").root)
    }

    @Test
    fun zipPathsCantEscape() {
        val plan = zip("Evil.zip", "../../etc/a.mp3", "/abs/b.mp3", "C:\\Windows\\c.mp3", "x/./../d.mp3")
        // Paths with "." or ".." levels are left out like hidden files; the rest only ever
        // become cleaned MediaStore folder names.
        assertEquals(listOf("Evil/abs|b.mp3", "Evil/C_/Windows|c.mp3"), plan.targets())
        assertEquals(2, plan.hidden)
        for (t in plan.targets()) assertTrue(isValidSubfolder(t.substringBefore('|')))
    }

    @Test
    fun zipsInsideZipsAndVideosAreSkipped() {
        val plan = zip("Pack.zip", "a.mp3", "inner.zip", "movie.mkv")
        assertEquals(
            listOf(SkipReason.ZIP_IN_ZIP, SkipReason.VIDEO),
            plan.skipped.map { it.reason },
        )
    }

    @Test
    fun zipEntriesOver200MbAreSkipped() {
        val planner = ImportPlanner<String>(ImportOrigin.ZIP, "Big.zip")
        planner.add(listOf("huge.wav"), false, ref = "h", tooBig = true)
        val plan = planner.build()
        assertTrue(plan.sounds.isEmpty())
        assertEquals(SkipReason.TOO_BIG, plan.skipped.single().reason)
    }

    @Test
    fun atMost2000SoundsPerImport() {
        val planner = ImportPlanner<Int>(ImportOrigin.FILES)
        repeat(MAX_IMPORT_SOUNDS + 5) { planner.add(listOf("s$it.mp3"), false, ref = it) }
        val plan = planner.build()
        assertEquals(MAX_IMPORT_SOUNDS, plan.sounds.size)
        assertEquals(5, plan.skipped.size)
        assertTrue(plan.skipped.all { it.reason == SkipReason.TOO_MANY })
    }

    @Test
    fun importFolderDepth() {
        assertEquals("", importFolder("", ""))
        assertEquals("Pack", importFolder("", "Pack"))
        assertEquals("A/B/C", importFolder("A/B/C", "Pack", listOf("X")))
        assertEquals("A/Pack/X", importFolder("A", "Pack", listOf("X", "Y")))
    }

    @Test
    fun validSubfolders() {
        assertTrue(isValidSubfolder(""))
        assertTrue(isValidSubfolder("Games/Zelda"))
        assertFalse(isValidSubfolder("A/B/C/D"))
        assertFalse(isValidSubfolder("/A"))
        assertFalse(isValidSubfolder("A//B"))
        assertFalse(isValidSubfolder(".."))
        assertFalse(isValidSubfolder("A/.hidden"))
        assertFalse(isValidSubfolder("A\u202E"))
    }

    @Test
    fun destinationField() {
        assertEquals(DestinationCheck("", null), checkDestination("  "))
        assertEquals(DestinationCheck("Games/Zelda", null), checkDestination(" Games / Zelda "))
        assertNull(checkDestination("/Games").folder)
        assertNull(checkDestination("Games/").folder)
        assertNull(checkDestination("Games//Zelda").folder)
        assertNull(checkDestination("../Games").folder)
        assertNull(checkDestination(".hidden").folder)
        assertNull(checkDestination("A\\B").folder)
        assertNull(checkDestination("A:B").folder)
        assertNull(checkDestination("A\u202EB").folder)
        assertNull(checkDestination("A/B/C/D").folder)
        assertEquals("A/B/C", checkDestination("A/B/C").folder)
    }

    // --- Limits ---

    @Test
    fun budgetCountsRealBytes() {
        val budget = ImportBudget(maxTotal = 1000, maxFile = 300)
        assertEquals(300, budget.nextLimit())
        budget.record(800)
        assertEquals(200, budget.nextLimit())
        assertEquals(SkipReason.TOTAL, budget.reasonFor(200))
        assertEquals(SkipReason.TOO_BIG, budget.reasonFor(300))
        budget.record(200)
        assertTrue(budget.nextLimit() <= 0)
    }

    @Test
    fun zipErrors() {
        assertEquals(UNSAFE_ZIP_PATHS, zipErrorMessage("Invalid zip entry path: ../a.mp3"))
        assertTrue(zipErrorMessage("encrypted ZIP entry not supported").contains("password"))
        assertTrue(zipErrorMessage("invalid compression method").contains("compression"))
        assertTrue(zipErrorMessage(null).contains("damaged"))
    }

    // --- Messages ---

    @Test
    fun skippedSummaryShowsTenNamesThenACount() {
        val skipped = (1..14).map { Skipped("f$it.txt", SkipReason.NOT_AUDIO) }
        val lines = summarizeSkipped(skipped, hidden = 3)
        assertEquals(12, lines.size)
        assertEquals("f1.txt: ${SkipReason.NOT_AUDIO}", lines[0])
        assertEquals("and 4 more", lines[10])
        assertEquals("3 hidden or system files left out", lines[11])
        // Names are cleaned before they are shown.
        assertEquals("ab.mp3: x", summarizeSkipped(listOf(Skipped("a\u202Eb.mp3", "x")), 0).single())
    }

    @Test
    fun resultMessage() {
        val text = importResultMessage(
            added = 3,
            where = "Notifications/Pack",
            skipped = listOf(Skipped("x.mp3", SkipReason.NOT_PLAYABLE)),
            hidden = 0,
            notes = emptyList(),
            stopped = true,
            error = null,
        )
        assertTrue(text.startsWith("Added 3 sounds to Notifications/Pack."))
        assertTrue(text.contains("Stopped"))
        assertTrue(text.contains("x.mp3: not a playable sound"))
        assertTrue(importResultMessage(0, "Alarms", emptyList(), 0, emptyList(), false, UNSAFE_ZIP_PATHS)
            .contains(UNSAFE_ZIP_PATHS))
    }

    // --- Share and drop acceptance ---

    private val send = "android.intent.action.SEND"
    private val sendMultiple = "android.intent.action.SEND_MULTIPLE"

    @Test
    fun shareKinds() {
        assertEquals(ShareKind.EDIT, shareKind(send, "audio/mpeg", listOf("content")))
        assertEquals(ShareKind.EDIT, shareKind(send, "video/mp4", listOf("content")))
        assertEquals(ShareKind.ZIP, shareKind(send, "application/zip", listOf("content")))
        assertEquals(ShareKind.ZIP, shareKind(send, "application/x-zip-compressed", listOf("content")))
        assertEquals(ShareKind.FILES, shareKind(sendMultiple, "audio/*", listOf("content", "content")))
        assertEquals(ShareKind.FILES, shareKind(sendMultiple, "audio/mpeg", listOf("content")))
    }

    @Test
    fun sharesRejected() {
        assertNull("file links could reach private files", shareKind(sendMultiple, "audio/*", listOf("content", "file")))
        assertNull(shareKind(send, "application/zip", listOf("file")))
        assertNull(shareKind(send, "application/octet-stream", listOf("content")))
        assertNull(shareKind(sendMultiple, "video/*", listOf("content")))
        assertNull(shareKind(sendMultiple, "*/*", listOf("content")))
        assertNull(shareKind(sendMultiple, "application/zip", listOf("content")))
        assertNull(shareKind(sendMultiple, "audio/*", emptyList()))
        assertNull(shareKind(send, "audio/mpeg", listOf("content", "content")))
        assertNull(shareKind(send, null, listOf("content")))
        assertNull(shareKind("android.intent.action.VIEW", "audio/mpeg", listOf("content")))
    }

    @Test
    fun incomingUris() {
        assertTrue(acceptsIncomingUri("content", "com.android.providers.downloads.documents", null))
        assertFalse(acceptsIncomingUri("file", "", null))
        assertFalse(acceptsIncomingUri("content", "0@media", "0"))
        assertFalse(acceptsIncomingUri("content", "media", "0"))
        assertFalse(acceptsIncomingUri("content", null, null))
        assertFalse(acceptsIncomingUri("http", "example.org", null))
    }

    @Test
    fun dropMimes() {
        assertTrue(acceptsDropMime("audio/ogg"))
        assertTrue(acceptsDropMime("video/mp4"))
        assertTrue(acceptsDropMime("application/zip"))
        assertTrue(acceptsDropMime("application/octet-stream"))
        assertFalse(acceptsDropMime("text/plain"))
        assertFalse(acceptsDropMime("image/png"))
    }
}
