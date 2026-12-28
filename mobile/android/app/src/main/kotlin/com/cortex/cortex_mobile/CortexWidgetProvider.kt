package com.cortex.cortex_mobile

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.util.Log
import android.view.View
import android.widget.RemoteViews
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/**
 * The home-screen presence mirror. It renders the last published snapshot from
 * [WidgetSnapshot] synchronously on update and runs at most one background
 * `GET /health` per explicit refresh or system update when paired.
 *
 * The body tap opens the app with its plain launcher intent; the refresh
 * control sends an explicit, package-scoped broadcast to this provider.
 */
class CortexWidgetProvider : AppWidgetProvider() {
    override fun onUpdate(
        context: Context,
        appWidgetManager: AppWidgetManager,
        appWidgetIds: IntArray,
    ) {
        renderWidgets(context, appWidgetIds)
    }

    override fun onReceive(context: Context, intent: Intent) {
        val action = intent.action
        if (action != ACTION_REFRESH && action != AppWidgetManager.ACTION_APPWIDGET_UPDATE) {
            super.onReceive(context, intent)
            return
        }
        // For APPWIDGET_UPDATE this dispatches onUpdate and renders the stored
        // snapshot synchronously before the refresh worker starts.
        super.onReceive(context, intent)
        if (singleFlight.get()) return
        val pending = goAsync()
        try {
            executor.execute {
                try {
                    refreshIfPaired(context.applicationContext)
                } catch (error: Exception) {
                    Log.w(TAG, "Widget refresh worker failed", error)
                } finally {
                    pending.finish()
                }
            }
        } catch (error: Exception) {
            Log.w(TAG, "Could not schedule widget refresh", error)
            pending.finish()
        }
    }

    companion object {
        private const val TAG = "CortexWidget"
        const val ACTION_REFRESH = "com.cortex.cortex_mobile.action.REFRESH_WIDGET"
        private const val REFRESH_REQUEST_CODE = 1

        private val singleFlight = AtomicBoolean(false)

        @Volatile
        private var refreshing: Boolean = false

        private val executor: ExecutorService = Executors.newSingleThreadExecutor { runnable ->
            Thread(runnable, "cortex-widget-refresh").apply { isDaemon = true }
        }

        fun updateAll(context: Context) {
            try {
                val manager = AppWidgetManager.getInstance(context)
                val ids = manager.getAppWidgetIds(
                    ComponentName(context.applicationContext, CortexWidgetProvider::class.java),
                )
                if (ids.isEmpty()) return
                renderWidgets(context, ids)
            } catch (error: Exception) {
                Log.w(TAG, "Could not update widgets", error)
            }
        }

        internal fun refreshIfPaired(context: Context) {
            val appContext = context.applicationContext
            val snapshot = WidgetSnapshot(appContext)
            val baseUrl = snapshot.read().baseUrl
            if (baseUrl == null) {
                renderWidgets(appContext)
                return
            }
            if (!singleFlight.compareAndSet(false, true)) return
            try {
                refreshing = true
                renderWidgets(appContext)
                val result = WidgetHealthClient().fetch(baseUrl)
                snapshot.setWidgetHealth(result)
            } catch (error: Exception) {
                Log.w(TAG, "Could not refresh widget health", error)
            } finally {
                singleFlight.set(false)
                refreshing = false
                renderWidgets(appContext)
            }
        }

        internal fun renderWidgets(context: Context, ids: IntArray? = null) {
            try {
                val manager = AppWidgetManager.getInstance(context)
                val targetIds = ids ?: manager.getAppWidgetIds(
                    ComponentName(context.applicationContext, CortexWidgetProvider::class.java),
                )
                if (targetIds.isEmpty()) return
                val state = WidgetSnapshot(context).read()
                for (id in targetIds) {
                    try {
                        val views = buildViews(context, state)
                        manager.updateAppWidget(id, views)
                    } catch (error: Exception) {
                        Log.w(TAG, "Could not render widget $id", error)
                    }
                }
            } catch (error: Exception) {
                Log.w(TAG, "Could not read widget state", error)
            }
        }

        internal fun statusText(
            context: Context,
            state: WidgetSnapshot.WidgetState,
            refreshing: Boolean,
        ): String {
            if (state.baseUrl == null) {
                return context.getString(R.string.widget_status_not_paired)
            }
            if (refreshing) {
                return context.getString(R.string.widget_status_checking)
            }
            val health = WidgetSnapshot.effectiveHealth(state.appHealth, state.widgetHealth)
                ?: return context.getString(R.string.widget_status_not_checked)
            return when (health.status) {
                WidgetSnapshot.HealthStatus.HEALTHY -> context.getString(R.string.widget_status_healthy)
                WidgetSnapshot.HealthStatus.UNHEALTHY ->
                    context.getString(R.string.widget_status_unhealthy)
                WidgetSnapshot.HealthStatus.OFFLINE -> context.getString(R.string.widget_status_offline)
            }
        }

        internal fun statusColor(state: WidgetSnapshot.WidgetState, refreshing: Boolean): Int {
            if (state.baseUrl == null || refreshing) return R.color.cortex_widget_text_muted
            val health = WidgetSnapshot.effectiveHealth(state.appHealth, state.widgetHealth)
                ?: return R.color.cortex_widget_text_muted
            return when (health.status) {
                WidgetSnapshot.HealthStatus.HEALTHY -> R.color.cortex_widget_success
                WidgetSnapshot.HealthStatus.UNHEALTHY,
                WidgetSnapshot.HealthStatus.OFFLINE -> R.color.cortex_widget_danger
            }
        }

        internal fun secondaryText(context: Context, state: WidgetSnapshot.WidgetState): String {
            if (state.baseUrl == null) return ""
            val health = WidgetSnapshot.effectiveHealth(state.appHealth, state.widgetHealth)
                ?: return context.getString(R.string.widget_status_not_checked_hint)
            val time = formatTime(context, health.checkedAt)
            val version = health.version
            return when {
                health.status == WidgetSnapshot.HealthStatus.OFFLINE -> time
                version.isNullOrEmpty() -> time
                else -> context.getString(R.string.widget_secondary_format, version, time)
            }
        }

        internal fun formatTime(context: Context, epochMs: Long): String {
            val pattern = context.getString(R.string.widget_time_format)
            return SimpleDateFormat(pattern, Locale.getDefault()).format(Date(epochMs))
        }

        internal fun mascotFor(mascotState: String): Int = when (mascotState) {
            "thinking", "error" -> R.drawable.cortex_widget_mascot_thinking
            else -> R.drawable.cortex_widget_mascot
        }

        internal fun ringFor(mascotState: String): Int = when (mascotState) {
            "thinking" -> R.drawable.cortex_widget_ring_thinking
            "acting" -> R.drawable.cortex_widget_ring_acting
            "error" -> R.drawable.cortex_widget_ring_error
            else -> R.drawable.cortex_widget_ring_idle
        }

        internal fun semanticsFor(context: Context, mascotState: String): String = context.getString(
            when (mascotState) {
                "thinking" -> R.string.widget_semantics_thinking
                "acting" -> R.string.widget_semantics_acting
                "error" -> R.string.widget_semantics_error
                else -> R.string.widget_semantics_idle
            },
        )

        fun refreshIntent(context: Context): PendingIntent {
            val appContext = context.applicationContext
            val intent = Intent()
                .setClass(appContext, CortexWidgetProvider::class.java)
                .setAction(ACTION_REFRESH)
            val flags = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
            return PendingIntent.getBroadcast(appContext, REFRESH_REQUEST_CODE, intent, flags)
        }

        fun bodyIntent(context: Context): PendingIntent {
            val intent = Intent(context.applicationContext, MainActivity::class.java).apply {
                action = Intent.ACTION_MAIN
                addCategory(Intent.CATEGORY_LAUNCHER)
                flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP
            }
            val flags = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
            return PendingIntent.getActivity(context.applicationContext, 0, intent, flags)
        }

        private fun buildViews(context: Context, state: WidgetSnapshot.WidgetState): RemoteViews {
            val views = RemoteViews(context.packageName, R.layout.cortex_widget)
            val checking = refreshing
            val status = statusText(context, state, checking)
            views.setTextViewText(R.id.cortex_widget_status, status)
            views.setTextColor(R.id.cortex_widget_status, context.getColor(statusColor(state, checking)))
            views.setTextViewText(R.id.cortex_widget_secondary, secondaryText(context, state))
            views.setImageViewResource(R.id.cortex_widget_mascot, mascotFor(state.mascotState))
            views.setInt(R.id.cortex_widget_ring, "setBackgroundResource", ringFor(state.mascotState))
            val description = context.getString(
                R.string.widget_content_description,
                semanticsFor(context, state.mascotState),
                status,
            )
            views.setContentDescription(R.id.cortex_widget_root, description)
            views.setOnClickPendingIntent(R.id.cortex_widget_root, bodyIntent(context))
            if (state.baseUrl != null) {
                views.setViewVisibility(R.id.cortex_widget_refresh, View.VISIBLE)
                views.setFloat(R.id.cortex_widget_refresh, "setAlpha", if (checking) 0.5f else 1.0f)
                views.setOnClickPendingIntent(
                    R.id.cortex_widget_refresh,
                    refreshIntent(context),
                )
            } else {
                views.setViewVisibility(R.id.cortex_widget_refresh, View.GONE)
            }
            return views
        }
    }
}
