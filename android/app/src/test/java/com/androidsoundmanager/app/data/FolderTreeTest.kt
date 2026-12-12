package com.androidsoundmanager.app.data

import org.junit.Assert.assertEquals
import org.junit.Test

class FolderTreeTest {
    // "folder|name" pairs, already sorted the way the repository sorts them.
    private val items = listOf(
        "|Loose",
        "Games/Mario|Coin",
        "Games/Mario/Galaxy|Star",
        "Games/Mario/Galaxy|Launch",
        "games|Lowercase twin",
        "Apps|Chime",
    )

    private fun rows(open: Set<String>, marked: String? = null) =
        treeRows(items, open, { it.substringBefore('|') }) { it == marked }.map {
            when (it) {
                is TreeRow.Folder ->
                    "${"  ".repeat(it.depth)}[${it.name} ${it.count}${if (it.open) " open" else ""}" +
                        "${if (it.marked) " *" else ""}]"
                is TreeRow.Item -> "  ".repeat(it.depth) + it.item.substringAfter('|')
            }
        }

    @Test
    fun closedFoldersShowOnlyTopLevel() {
        assertEquals(listOf("[Apps 1]", "[Games 3]", "[games 1]", "Loose"), rows(emptySet()))
    }

    @Test
    fun openFoldersNestSubfoldersBeforeItems() {
        assertEquals(
            listOf(
                "[Apps 1]",
                "[Games 3 open]",
                "  [Mario 3 open]",
                "    [Galaxy 2 open]",
                "      Star",
                "      Launch",
                "    Coin",
                "[games 1]",
                "Loose",
            ),
            rows(setOf("Games", "Games/Mario", "Games/Mario/Galaxy")),
        )
    }

    @Test
    fun aClosedParentHidesOpenChildrenAndMarksCarryUp() {
        assertEquals(
            listOf("[Apps 1]", "[Games 3 *]", "[games 1]", "Loose"),
            rows(setOf("Games/Mario", "Games/Mario/Galaxy"), marked = "Games/Mario/Galaxy|Star"),
        )
    }

    @Test
    fun parentsOfAFolder() {
        assertEquals(emptyList<String>(), folderAndParents(""))
        assertEquals(listOf("A"), folderAndParents("A"))
        assertEquals(listOf("A", "A/B", "A/B/C"), folderAndParents("A/B/C"))
    }
}
