package com.cortex.cortex_mobile

import android.content.Context
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel

/**
 * Handles the one-way `cortex/widget` writes from Dart: pairing base URL,
 * mascot state and the app's health answer. Invalid payloads are rejected and
 * leave the stored snapshot untouched.
 */
class WidgetChannel(
    private val context: Context,
    messenger: BinaryMessenger,
) : MethodChannel.MethodCallHandler {
    val channel: MethodChannel = MethodChannel(messenger, CHANNEL)

    private val snapshot = WidgetSnapshot(context)

    fun attach() {
        channel.setMethodCallHandler(this)
    }

    fun detach() {
        channel.setMethodCallHandler(null)
    }

    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        when (call.method) {
            "setPairing" -> pair(call, result)
            "setMascotState" -> mascot(call, result)
            "setHealth" -> health(call, result)
            else -> result.notImplemented()
        }
    }

    private fun pair(call: MethodCall, result: MethodChannel.Result) {
        val arguments = call.arguments as? Map<*, *>
        if (arguments == null || !arguments.containsKey("baseUrl")) {
            result.error("INVALID_ARGUMENT", "setPairing requires baseUrl", null)
            return
        }
        when (val baseUrl = arguments["baseUrl"]) {
            null -> snapshot.clearServerState()
            is String -> {
                if (baseUrl.isEmpty()) {
                    result.error("INVALID_ARGUMENT", "baseUrl must not be empty", null)
                    return
                }
                snapshot.setBaseUrl(baseUrl)
            }
            else -> {
                result.error("INVALID_ARGUMENT", "baseUrl must be a string or null", null)
                return
            }
        }
        CortexWidgetProvider.updateAll(context)
        result.success(null)
    }

    private fun mascot(call: MethodCall, result: MethodChannel.Result) {
        val arguments = call.arguments as? Map<*, *>
        val state = arguments?.get("state") as? String
        if (state == null || state !in WidgetSnapshot.MASCOT_STATES) {
            result.error("INVALID_ARGUMENT", "setMascotState requires a known state", null)
            return
        }
        if (!snapshot.setMascotState(state)) {
            result.error("INVALID_ARGUMENT", "setMascotState was rejected", null)
            return
        }
        CortexWidgetProvider.updateAll(context)
        result.success(null)
    }

    private fun health(call: MethodCall, result: MethodChannel.Result) {
        val arguments = call.arguments as? Map<*, *>
        if (arguments == null) {
            result.error("INVALID_ARGUMENT", "setHealth requires arguments", null)
            return
        }
        val status = (arguments["status"] as? String)
            ?.let { WidgetSnapshot.HealthStatus.fromWire(it) }
        if (status == null) {
            result.error("INVALID_ARGUMENT", "setHealth requires a known status", null)
            return
        }
        val version = when (val rawVersion = arguments["version"]) {
            null -> null
            is String -> rawVersion.takeIf { it.isNotEmpty() }
            else -> {
                result.error("INVALID_ARGUMENT", "version must be a string or null", null)
                return
            }
        }
        val checkedAt = (arguments["at"] as? Number)?.toLong()
        if (checkedAt == null || checkedAt < 0L) {
            result.error("INVALID_ARGUMENT", "setHealth requires a non-negative at", null)
            return
        }
        snapshot.setAppHealth(
            WidgetSnapshot.WidgetHealth(
                status = status,
                version = version,
                checkedAt = checkedAt,
            ),
        )
        CortexWidgetProvider.updateAll(context)
        result.success(null)
    }

    companion object {
        const val CHANNEL = "cortex/widget"
    }
}
