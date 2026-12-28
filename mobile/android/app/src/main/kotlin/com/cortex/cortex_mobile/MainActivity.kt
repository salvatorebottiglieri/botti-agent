package com.cortex.cortex_mobile

import android.content.Intent
import android.provider.Settings
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    private var pendingShare: Map<String, String?>? = null

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        // The Flutter engine does not surface Android's "touch feedback"
        // setting, so the app asks the view that owns it (see
        // lib/src/platform/haptics.dart).
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "cortex/haptics")
            .setMethodCallHandler { call, result ->
                when (call.method) {
                    "isHapticsEnabled" -> {
                        val view = window?.decorView
                        result.success(view == null || view.isHapticFeedbackEnabled)
                    }
                    else -> result.notImplemented()
                }
            }
        // A denied notification permission cannot be re-asked from Dart once
        // Android stops showing the dialog, so the app opens this app's
        // notification settings page (see lib/src/platform/notifications.dart).
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "cortex/notifications")
            .setMethodCallHandler { call, result ->
                when (call.method) {
                    "openNotificationSettings" -> {
                        val intent = Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                            .putExtra(Settings.EXTRA_APP_PACKAGE, packageName)
                            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                        try {
                            startActivity(intent)
                            result.success(true)
                        } catch (error: Exception) {
                            result.error(
                                "unavailable",
                                "Could not open the notification settings.",
                                error.message,
                            )
                        }
                    }
                    else -> result.notImplemented()
                }
            }
        // A cold start from the share sheet: the share is the launch intent
        // (see lib/src/platform/share_intent.dart).
        pendingShare = shareFrom(intent)
        registerShareChannel(flutterEngine)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        pendingShare = shareFrom(intent)
    }

    private fun shareFrom(intent: Intent?): Map<String, String?>? {
        if (intent?.action != Intent.ACTION_SEND) return null
        return mapOf(
            "mimeType" to intent.type,
            "text" to intent.getStringExtra(Intent.EXTRA_TEXT),
        )
    }

    private fun registerShareChannel(flutterEngine: FlutterEngine) {
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "cortex/share")
            .setMethodCallHandler { call, result ->
                when (call.method) {
                    "takeSharedContent" -> {
                        result.success(pendingShare)
                        pendingShare = null
                    }
                    else -> result.notImplemented()
                }
            }
    }
}
