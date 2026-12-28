package com.cortex.cortex_mobile

import android.content.Intent
import android.provider.Settings
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    private var pendingTab: String? = null
    private var launchChannel: MethodChannel? = null
    private var widgetChannel: WidgetChannel? = null
    private var pendingShare: Map<String, String?>? = null
    private var voiceBridge: VoiceBridge? = null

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

        // Launcher shortcuts (see lib/src/platform/launch_source.dart):
        // a cold start answers `initialTab` once; a warm `onNewIntent`
        // invokes `openTab` into Dart.
        pendingTab = LaunchIntents.tabIdFrom(intent)
        val channel = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "cortex/launch")
        launchChannel = channel
        channel.setMethodCallHandler { call, result ->
            when (call.method) {
                "initialTab" -> {
                    result.success(pendingTab)
                    pendingTab = null
                }
                else -> result.notImplemented()
            }
        }

        // Home widget presence mirror (see lib/src/platform/widget_bridge.dart):
        // one-way writes the native snapshot stores and re-renders.
        val widget = WidgetChannel(applicationContext, flutterEngine.dartExecutor.binaryMessenger)
        widgetChannel = widget
        widget.attach()
        // A cold start from the share sheet: the share is the launch intent
        // (see lib/src/platform/share_intent.dart).
        pendingShare = shareFrom(intent)
        registerShareChannel(flutterEngine)

        // Speech recognition and text-to-speech (see
        // lib/src/platform/voice.dart and VoiceBridge.kt).
        val voice = VoiceBridge(this, flutterEngine.dartExecutor.binaryMessenger)
        voiceBridge = voice
        voice.register()
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray,
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        voiceBridge?.onRequestPermissionsResult(requestCode, grantResults)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        pendingShare = shareFrom(intent)
        val tab = LaunchIntents.tabIdFrom(intent) ?: return
        val channel = launchChannel
        if (channel == null) {
            pendingTab = tab
        } else {
            channel.invokeMethod("openTab", tab)
        }
    }

    override fun cleanUpFlutterEngine(flutterEngine: FlutterEngine) {
        voiceBridge?.dispose()
        voiceBridge = null
        widgetChannel?.detach()
        widgetChannel = null
        launchChannel?.setMethodCallHandler(null)
        launchChannel = null
        super.cleanUpFlutterEngine(flutterEngine)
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
