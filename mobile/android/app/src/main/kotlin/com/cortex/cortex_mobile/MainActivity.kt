package com.cortex.cortex_mobile

import android.content.Intent
import android.provider.Settings
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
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
    }
}
