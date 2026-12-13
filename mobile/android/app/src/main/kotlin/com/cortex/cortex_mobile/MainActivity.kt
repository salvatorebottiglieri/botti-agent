package com.cortex.cortex_mobile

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
    }
}
