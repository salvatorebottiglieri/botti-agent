package com.cortex.cortex_mobile

import android.content.Context
import android.content.SharedPreferences
import android.util.Log

/**
 * The widget's own snapshot store in the app-internal `cortex_widget`
 * preferences file. The Flutter app pushes the base URL, mascot state and its
 * own health record through [WidgetChannel]; the widget refresh writes the
 * separate `widget_health_*` record. The renderer reads the whole record with
 * the greater `checked_at` and renders from here with the Flutter engine dead.
 *
 * All instances share one companion [LOCK], so a refresh worker's health write
 * and an unpair clear serialize even though they construct separate
 * [WidgetSnapshot] objects. A widget health write refuses to persist when no
 * base URL is present, so no `widget_health_*` key can survive an unpair.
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
        val widgetHealth: WidgetHealth?,
    )

    private val prefs: SharedPreferences = context.applicationContext
        .getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    fun setBaseUrl(baseUrl: String) {
        synchronized(LOCK) {
            val ok = prefs.edit().putString(KEY_BASE_URL, baseUrl).commit()
            if (!ok) Log.w(TAG, "Could not persist base URL")
        }
    }

    fun setMascotState(state: String): Boolean {
        synchronized(LOCK) {
            if (state !in MASCOT_STATES) return false
            val ok = prefs.edit().putString(KEY_MASCOT_STATE, state).commit()
            if (!ok) {
                Log.w(TAG, "Could not persist mascot state")
                return false
            }
            return true
        }
    }

    fun setAppHealth(health: WidgetHealth) {
        synchronized(LOCK) {
            val ok = writeHealth(
                KEY_APP_HEALTH_STATUS,
                KEY_APP_HEALTH_VERSION,
                KEY_APP_HEALTH_CHECKED_AT,
                health,
            )
            if (!ok) Log.w(TAG, "Could not persist app health")
        }
    }

    fun setWidgetHealth(health: WidgetHealth) {
        synchronized(LOCK) {
            val baseUrl = prefs.getString(KEY_BASE_URL, null)?.takeIf { it.isNotEmpty() }
            if (baseUrl == null) return
            val ok = writeHealth(
                KEY_WIDGET_HEALTH_STATUS,
                KEY_WIDGET_HEALTH_VERSION,
                KEY_WIDGET_HEALTH_CHECKED_AT,
                health,
            )
            if (!ok) Log.w(TAG, "Could not persist widget health")
        }
    }

    fun clearServerState() {
        synchronized(LOCK) {
            val ok = prefs.edit()
                .remove(KEY_BASE_URL)
                .remove(KEY_APP_HEALTH_STATUS)
                .remove(KEY_APP_HEALTH_VERSION)
                .remove(KEY_APP_HEALTH_CHECKED_AT)
                .remove(KEY_WIDGET_HEALTH_STATUS)
                .remove(KEY_WIDGET_HEALTH_VERSION)
                .remove(KEY_WIDGET_HEALTH_CHECKED_AT)
                .commit()
            if (!ok) Log.w(TAG, "Could not clear server state")
        }
    }

    fun read(): WidgetState {
        synchronized(LOCK) {
            return try {
                val baseUrl = prefs.getString(KEY_BASE_URL, null)?.takeIf { it.isNotEmpty() }
                val mascotState = prefs.getString(KEY_MASCOT_STATE, null)
                    ?.takeIf { it in MASCOT_STATES } ?: DEFAULT_MASCOT_STATE
                WidgetState(
                    baseUrl = baseUrl,
                    mascotState = mascotState,
                    appHealth = readHealth(PREFIX_APP_HEALTH),
                    widgetHealth = readHealth(PREFIX_WIDGET_HEALTH),
                )
            } catch (error: Exception) {
                Log.w(TAG, "Unreadable widget snapshot; using defaults", error)
                WidgetState(
                    baseUrl = null,
                    mascotState = DEFAULT_MASCOT_STATE,
                    appHealth = null,
                    widgetHealth = null,
                )
            }
        }
    }

    private fun writeHealth(
        statusKey: String,
        versionKey: String,
        checkedAtKey: String,
        health: WidgetHealth,
    ): Boolean {
        val version = health.version
        val editor = prefs.edit()
            .putString(statusKey, health.status.wire)
            .putLong(checkedAtKey, health.checkedAt)
        if (version.isNullOrEmpty()) {
            editor.remove(versionKey)
        } else {
            editor.putString(versionKey, version)
        }
        return editor.commit()
    }

    private fun readHealth(prefix: String): WidgetHealth? {
        val status = prefs.getString(prefix + "status", null) ?: return null
        val parsedStatus = HealthStatus.fromWire(status) ?: return null
        val checkedAtKey = prefix + "checked_at"
        if (!prefs.contains(checkedAtKey)) return null
        val checkedAt = prefs.getLong(checkedAtKey, 0L)
        val version = prefs.getString(prefix + "version", null)?.takeIf { it.isNotEmpty() }
        return WidgetHealth(status = parsedStatus, version = version, checkedAt = checkedAt)
    }

    companion object {
        private const val TAG = "CortexWidget"
        private val LOCK = Any()
        const val PREFS_NAME = "cortex_widget"
        const val KEY_BASE_URL = "base_url"
        const val KEY_MASCOT_STATE = "mascot_state"
        const val PREFIX_APP_HEALTH = "app_health_"
        const val KEY_APP_HEALTH_STATUS = PREFIX_APP_HEALTH + "status"
        const val KEY_APP_HEALTH_VERSION = PREFIX_APP_HEALTH + "version"
        const val KEY_APP_HEALTH_CHECKED_AT = PREFIX_APP_HEALTH + "checked_at"
        const val PREFIX_WIDGET_HEALTH = "widget_health_"
        const val KEY_WIDGET_HEALTH_STATUS = PREFIX_WIDGET_HEALTH + "status"
        const val KEY_WIDGET_HEALTH_VERSION = PREFIX_WIDGET_HEALTH + "version"
        const val KEY_WIDGET_HEALTH_CHECKED_AT = PREFIX_WIDGET_HEALTH + "checked_at"
        const val DEFAULT_MASCOT_STATE = "idle"
        val MASCOT_STATES = setOf("idle", "thinking", "acting", "error")

        /**
         * Returns the whole health record with the greater `checked_at`.
         * An exact tie picks the widget refresh record; fields are never mixed.
         */
        fun effectiveHealth(app: WidgetHealth?, widget: WidgetHealth?): WidgetHealth? {
            if (app == null) return widget
            if (widget == null) return app
            return if (widget.checkedAt >= app.checkedAt) widget else app
        }
    }
}
