package com.cortex.cortex_mobile

import android.content.Context
import android.content.SharedPreferences
import android.util.Log

/**
 * The widget's own snapshot store in the app-internal `cortex_widget`
 * preferences file. The Flutter app pushes the base URL, mascot state and
 * health summary through [WidgetChannel]; the widget renders from here with
 * the Flutter engine dead.
 */
class WidgetSnapshot(context: Context) {
    enum class HealthStatus(val wire: String) {
        HEALTHY("healthy"),
        UNHEALTHY("unhealthy"),
        OFFLINE("offline");

        companion object {
            fun fromWire(value: String): HealthStatus? = entries.firstOrNull { it.wire == value }
        }
    }

    data class WidgetHealth(
        val status: HealthStatus,
        val version: String?,
        val checkedAt: Long,
    )

    data class WidgetState(
        val baseUrl: String?,
        val mascotState: String,
        val appHealth: WidgetHealth?,
    )

    private val prefs: SharedPreferences = context.applicationContext
        .getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    @Synchronized
    fun setBaseUrl(baseUrl: String?) {
        val editor = prefs.edit()
        if (baseUrl == null) {
            editor.remove(KEY_BASE_URL)
        } else {
            editor.putString(KEY_BASE_URL, baseUrl)
        }
        if (!editor.commit()) Log.w(TAG, "Could not persist base URL")
    }

    @Synchronized
    fun setMascotState(state: String): Boolean {
        if (state !in MASCOT_STATES) return false
        val ok = prefs.edit().putString(KEY_MASCOT_STATE, state).commit()
        if (!ok) {
            Log.w(TAG, "Could not persist mascot state")
            return false
        }
        return true
    }

    @Synchronized
    fun setAppHealth(health: WidgetHealth) {
        val version = health.version
        val editor = prefs.edit()
            .putString(KEY_APP_HEALTH_STATUS, health.status.wire)
            .putLong(KEY_APP_HEALTH_CHECKED_AT, health.checkedAt)
        if (version.isNullOrEmpty()) {
            editor.remove(KEY_APP_HEALTH_VERSION)
        } else {
            editor.putString(KEY_APP_HEALTH_VERSION, version)
        }
        if (!editor.commit()) Log.w(TAG, "Could not persist app health")
    }

    @Synchronized
    fun clearServerState() {
        val ok = prefs.edit()
            .remove(KEY_BASE_URL)
            .remove(KEY_APP_HEALTH_STATUS)
            .remove(KEY_APP_HEALTH_VERSION)
            .remove(KEY_APP_HEALTH_CHECKED_AT)
            .commit()
        if (!ok) Log.w(TAG, "Could not clear server state")
    }

    @Synchronized
    fun read(): WidgetState {
        return try {
            val baseUrl = prefs.getString(KEY_BASE_URL, null)?.takeIf { it.isNotEmpty() }
            val mascotState = prefs.getString(KEY_MASCOT_STATE, null)
                ?.takeIf { it in MASCOT_STATES } ?: DEFAULT_MASCOT_STATE
            WidgetState(
                baseUrl = baseUrl,
                mascotState = mascotState,
                appHealth = readAppHealth(),
            )
        } catch (error: Exception) {
            Log.w(TAG, "Unreadable widget snapshot; using defaults", error)
            WidgetState(baseUrl = null, mascotState = DEFAULT_MASCOT_STATE, appHealth = null)
        }
    }

    private fun readAppHealth(): WidgetHealth? {
        val status = prefs.getString(KEY_APP_HEALTH_STATUS, null) ?: return null
        val parsedStatus = HealthStatus.fromWire(status) ?: return null
        if (!prefs.contains(KEY_APP_HEALTH_CHECKED_AT)) return null
        val checkedAt = prefs.getLong(KEY_APP_HEALTH_CHECKED_AT, 0L)
        val version = prefs.getString(KEY_APP_HEALTH_VERSION, null)?.takeIf { it.isNotEmpty() }
        return WidgetHealth(status = parsedStatus, version = version, checkedAt = checkedAt)
    }

    companion object {
        private const val TAG = "CortexWidget"
        const val PREFS_NAME = "cortex_widget"
        const val KEY_BASE_URL = "base_url"
        const val KEY_MASCOT_STATE = "mascot_state"
        const val PREFIX_APP_HEALTH = "app_health_"
        const val KEY_APP_HEALTH_STATUS = PREFIX_APP_HEALTH + "status"
        const val KEY_APP_HEALTH_VERSION = PREFIX_APP_HEALTH + "version"
        const val KEY_APP_HEALTH_CHECKED_AT = PREFIX_APP_HEALTH + "checked_at"
        const val DEFAULT_MASCOT_STATE = "idle"
        val MASCOT_STATES = setOf("idle", "thinking", "acting", "error")
    }
}
