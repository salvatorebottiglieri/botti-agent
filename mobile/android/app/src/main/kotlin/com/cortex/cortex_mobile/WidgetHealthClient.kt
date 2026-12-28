package com.cortex.cortex_mobile

import android.util.Log
import org.json.JSONException
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/**
 * Performs one unauthenticated `GET <baseUrl>/health` per refresh trigger and
 * turns the answer into a whole [WidgetSnapshot.WidgetHealth] record.
 *
 * Every failure (malformed URL, transport error, timeout, non-2xx, malformed
 * JSON, wrong JSON types) becomes `offline` checked at the attempt time.
 */
class WidgetHealthClient(
    private val connectTimeoutMs: Int = CONNECT_TIMEOUT_MS,
    private val readTimeoutMs: Int = READ_TIMEOUT_MS,
) {
    fun fetch(baseUrl: String): WidgetSnapshot.WidgetHealth {
        var connection: HttpURLConnection? = null
        return try {
            val url = URL(baseUrl.trimEnd('/') + HEALTH_PATH)
            val opened = url.openConnection() as HttpURLConnection
            connection = opened
            opened.requestMethod = REQUEST_METHOD
            opened.connectTimeout = connectTimeoutMs
            opened.readTimeout = readTimeoutMs
            opened.useCaches = false
            val code = opened.responseCode
            if (code in HTTP_SUCCESS_RANGE) {
                val body = opened.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
                parseHealth(body, System.currentTimeMillis())
            } else {
                offline(System.currentTimeMillis())
            }
        } catch (error: Exception) {
            Log.w(TAG, "Health check did not succeed", error)
            offline(System.currentTimeMillis())
        } finally {
            try {
                connection?.disconnect()
            } catch (_: Exception) {
                // Disconnect failures never escape the fetch.
            }
        }
    }

    internal fun parseHealth(body: String, now: Long): WidgetSnapshot.WidgetHealth {
        return try {
            val json = JSONObject(body)
            val rawStatus = json.opt("status")
            if (rawStatus !is String) return offline(now)
            val status = when (rawStatus) {
                "healthy" -> WidgetSnapshot.HealthStatus.HEALTHY
                "unhealthy" -> WidgetSnapshot.HealthStatus.UNHEALTHY
                else -> return offline(now)
            }
            val rawVersion = json.opt("version")
            val version: String? = when (rawVersion) {
                null, JSONObject.NULL -> null
                is String -> rawVersion.takeIf { it.isNotEmpty() }
                else -> return offline(now)
            }
            WidgetSnapshot.WidgetHealth(
                status = status,
                version = version,
                checkedAt = now,
            )
        } catch (error: JSONException) {
            offline(now)
        } catch (error: Exception) {
            offline(now)
        }
    }

    private fun offline(now: Long): WidgetSnapshot.WidgetHealth = WidgetSnapshot.WidgetHealth(
        status = WidgetSnapshot.HealthStatus.OFFLINE,
        version = null,
        checkedAt = now,
    )

    companion object {
        private const val TAG = "CortexWidget"
        private const val CONNECT_TIMEOUT_MS = 10_000
        private const val READ_TIMEOUT_MS = 10_000
        private const val HEALTH_PATH = "/health"
        private const val REQUEST_METHOD = "GET"
        private val HTTP_SUCCESS_RANGE = 200..299
    }
}
