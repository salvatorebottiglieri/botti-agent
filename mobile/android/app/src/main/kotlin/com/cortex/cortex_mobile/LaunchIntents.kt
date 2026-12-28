package com.cortex.cortex_mobile

import android.content.Intent
import android.net.Uri

/**
 * Parses the launcher shortcut URI (`cortex://tab/<id>`) to a tab id.
 *
 * Only the three declared shortcut ids are accepted; a missing, foreign or
 * unknown URI returns null so the app opens on its default tab.
 */
object LaunchIntents {
    const val SCHEME = "cortex"
    const val HOST_TAB = "tab"

    private val TAB_IDS = setOf("chat", "goals", "status")

    fun tabIdFrom(intent: Intent?): String? {
        val data: Uri = intent?.data ?: return null
        if (data.scheme != SCHEME || data.host != HOST_TAB) return null
        val segments = data.pathSegments
        if (segments.size != 1) return null
        val tab = segments[0]
        return if (tab in TAB_IDS) tab else null
    }
}
