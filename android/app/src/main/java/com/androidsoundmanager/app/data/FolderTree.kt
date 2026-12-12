package com.androidsoundmanager.app.data

/** One row of a folder tree laid out as a list: a folder heading, or an item in an open folder. */
sealed interface TreeRow<out T> {
    /** How many folders this row sits inside (0 = top level). */
    val depth: Int

    /**
     * A folder heading. [count] is every item inside it, subfolders included; [marked] is true
     * when one of those items matched the `marked` test (for example, the current default).
     */
    data class Folder(
        val path: String,
        val name: String,
        override val depth: Int,
        val count: Int,
        val open: Boolean,
        val marked: Boolean,
    ) : TreeRow<Nothing>

    data class Item<T>(val item: T, override val depth: Int) : TreeRow<T>
}

/** [folder] and every folder above it, outermost first: "A/B/C" gives ["A", "A/B", "A/B/C"]. */
fun folderAndParents(folder: String): List<String> {
    if (folder.isEmpty()) return emptyList()
    val parts = folder.split('/')
    return parts.indices.map { parts.subList(0, it + 1).joinToString("/") }
}

/**
 * Lays [items] out as a folder tree. In each folder its subfolders come first (by name, ignoring
 * case), then its own items in the order given. A folder's contents are listed only when it and
 * every folder above it are in [open]. [folderOf] gives an item's folder path ("" = top level,
 * parts separated by "/").
 */
fun <T> treeRows(
    items: List<T>,
    open: Set<String>,
    folderOf: (T) -> String,
    marked: (T) -> Boolean = { false },
): List<TreeRow<T>> {
    class Node(val path: String, val name: String) {
        // Case-insensitive order, but differently spelled folders stay separate.
        val children = sortedMapOf<String, Node>(compareBy<String>({ it.lowercase() }, { it }))
        val items = mutableListOf<T>()
        var count = 0
        var marked = false
    }

    val root = Node("", "")
    for (item in items) {
        val isMarked = marked(item)
        var node = root
        val folder = folderOf(item)
        if (folder.isNotEmpty()) {
            for (part in folder.split('/')) {
                val parent = node
                node = parent.children.getOrPut(part) {
                    Node(if (parent.path.isEmpty()) part else "${parent.path}/$part", part)
                }
                node.count++
                if (isMarked) node.marked = true
            }
        }
        node.items += item
    }

    val rows = mutableListOf<TreeRow<T>>()
    fun walk(node: Node, depth: Int) {
        for (child in node.children.values) {
            val isOpen = child.path in open
            rows += TreeRow.Folder(child.path, child.name, depth, child.count, isOpen, child.marked)
            if (isOpen) walk(child, depth + 1)
        }
        node.items.mapTo(rows) { TreeRow.Item(it, depth) }
    }
    walk(root, 0)
    return rows
}
