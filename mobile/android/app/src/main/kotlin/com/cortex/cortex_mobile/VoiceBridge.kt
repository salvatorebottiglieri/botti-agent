package com.cortex.cortex_mobile

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.EventChannel
import io.flutter.plugin.common.MethodChannel
import java.util.Locale
import java.util.UUID

/**
 * Android speech recognition and text-to-speech behind the two Dart seams
 * (`lib/src/platform/voice.dart`).
 *
 * Every channel call is answered exactly once and no native exception escapes:
 * failures become typed `VoiceFailureReason` strings or event maps.
 */
class VoiceBridge(
    private val activity: Activity,
    private val messenger: BinaryMessenger,
) {
    private companion object {
        const val REQUEST_RECORD_AUDIO = 4821
        const val RECOGNIZER_CHANNEL = "cortex/voice/recognizer"
        const val RECOGNIZER_EVENTS = "cortex/voice/recognizer/events"
        const val SPEAKER_CHANNEL = "cortex/voice/speaker"
        const val SPEAKER_EVENTS = "cortex/voice/speaker/events"
        const val PERMISSION_DENIED = "permissionDenied"
        const val LOCALE_UNSUPPORTED = "localeUnsupported"
        const val NO_MATCH = "noMatch"
        const val NO_RECOGNIZER = "noRecognizer"
        const val RECOGNIZER_ERROR = "recognizerError"
        const val NO_ENGINE = "noEngine"
        const val ENGINE_INIT_FAILED = "engineInitFailed"
    }

    private var recognizerChannel: MethodChannel? = null
    private var recognizerEventsChannel: EventChannel? = null
    private var speakerChannel: MethodChannel? = null
    private var speakerEventsChannel: EventChannel? = null
    private var recognizerSink: EventChannel.EventSink? = null
    private var speakerSink: EventChannel.EventSink? = null

    private var speechRecognizer: SpeechRecognizer? = null
    private var recognizerGeneration = 0
    private var listening = false
    private var pendingStartLanguage: String? = null
    private var pendingPermissionResult: MethodChannel.Result? = null

    private var tts: TextToSpeech? = null
    private var ttsReady = false
    private var ttsInitFailed = false
    private var pendingSpeakText: String? = null
    private var pendingSpeakLanguage: String? = null
    private var pendingSpeakResult: MethodChannel.Result? = null
    private var currentUtteranceId: String? = null

    fun register() {
        val recognizerMethod = MethodChannel(messenger, RECOGNIZER_CHANNEL)
        recognizerChannel = recognizerMethod
        recognizerMethod.setMethodCallHandler { call, result ->
            val once = SingleUseResult(result)
            try {
                when (call.method) {
                    "start" -> startDictation(call.argument<String>("language").orEmpty(), once)
                    "stop" -> stopDictation(once)
                    "cancel" -> cancelDictation(once)
                    else -> once.notImplemented()
                }
            } catch (error: Exception) {
                safeError(once, RECOGNIZER_ERROR, error.message)
            }
        }

        val recognizerEvents = EventChannel(messenger, RECOGNIZER_EVENTS)
        recognizerEventsChannel = recognizerEvents
        recognizerEvents.setStreamHandler(object : EventChannel.StreamHandler {
            override fun onListen(arguments: Any?, events: EventChannel.EventSink?) {
                recognizerSink = events
            }

            override fun onCancel(arguments: Any?) {
                recognizerSink = null
            }
        })

        val speakerMethod = MethodChannel(messenger, SPEAKER_CHANNEL)
        speakerChannel = speakerMethod
        speakerMethod.setMethodCallHandler { call, result ->
            val once = SingleUseResult(result)
            try {
                when (call.method) {
                    "speak" -> speak(
                        call.argument<String>("text").orEmpty(),
                        call.argument<String>("language").orEmpty(),
                        once,
                    )
                    "stop" -> stopSpeaking(once)
                    else -> once.notImplemented()
                }
            } catch (error: Exception) {
                safeError(once, ENGINE_INIT_FAILED, error.message)
            }
        }

        val speakerEvents = EventChannel(messenger, SPEAKER_EVENTS)
        speakerEventsChannel = speakerEvents
        speakerEvents.setStreamHandler(object : EventChannel.StreamHandler {
            override fun onListen(arguments: Any?, events: EventChannel.EventSink?) {
                speakerSink = events
            }

            override fun onCancel(arguments: Any?) {
                speakerSink = null
            }
        })
    }

    fun dispose() {
        try {
            recognizerGeneration++
            listening = false
            val pendingPermission = pendingPermissionResult
            pendingPermissionResult = null
            pendingStartLanguage = null
            if (pendingPermission != null) {
                safeError(pendingPermission, NO_RECOGNIZER, "Voice bridge disposed")
            }
            destroyRecognizer()
        } catch (_: Exception) {
        }
        try {
            recognizerChannel?.setMethodCallHandler(null)
        } catch (_: Exception) {
        }
        recognizerChannel = null
        try {
            recognizerEventsChannel?.setStreamHandler(null)
        } catch (_: Exception) {
        }
        recognizerEventsChannel = null
        recognizerSink = null

        try {
            val pendingSpeak = pendingSpeakResult
            clearPendingSpeak()
            if (pendingSpeak != null) {
                safeError(pendingSpeak, ENGINE_INIT_FAILED, "Voice bridge disposed")
            }
            currentUtteranceId = null
            val engine = tts
            tts = null
            ttsReady = false
            ttsInitFailed = false
            if (engine != null) {
                try {
                    engine.stop()
                } catch (_: Exception) {
                }
                try {
                    engine.shutdown()
                } catch (_: Exception) {
                }
            }
        } catch (_: Exception) {
        }
        try {
            speakerChannel?.setMethodCallHandler(null)
        } catch (_: Exception) {
        }
        speakerChannel = null
        try {
            speakerEventsChannel?.setStreamHandler(null)
        } catch (_: Exception) {
        }
        speakerEventsChannel = null
        speakerSink = null
    }

    /**
     * Forwarded from the host activity's `onRequestPermissionsResult`.
     * Answers the pending `start` call once the user decides.
     */
    fun onRequestPermissionsResult(requestCode: Int, grantResults: IntArray) {
        if (requestCode != REQUEST_RECORD_AUDIO) return
        val pending = pendingPermissionResult ?: return
        pendingPermissionResult = null
        val language = pendingStartLanguage
        pendingStartLanguage = null
        val granted = grantResults.isNotEmpty() &&
            grantResults[0] == PackageManager.PERMISSION_GRANTED
        if (!granted) {
            safeError(pending, PERMISSION_DENIED, "Microphone permission denied")
            return
        }
        if (language == null) {
            safeError(pending, RECOGNIZER_ERROR, "No pending dictation language")
            return
        }
        try {
            startRecognition(language, pending)
        } catch (error: Exception) {
            safeError(pending, RECOGNIZER_ERROR, error.message)
        }
    }

    private fun startDictation(languageTag: String, result: MethodChannel.Result) {
        if (!SpeechRecognizer.isRecognitionAvailable(activity)) {
            safeError(result, NO_RECOGNIZER, "No speech recognizer available")
            return
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M &&
            activity.checkSelfPermission(Manifest.permission.RECORD_AUDIO) !=
            PackageManager.PERMISSION_GRANTED
        ) {
            val previous = pendingPermissionResult
            if (previous != null) {
                safeError(previous, RECOGNIZER_ERROR, "Superseded by a new start")
            }
            pendingPermissionResult = result
            pendingStartLanguage = languageTag
            try {
                activity.requestPermissions(
                    arrayOf(Manifest.permission.RECORD_AUDIO),
                    REQUEST_RECORD_AUDIO,
                )
            } catch (error: Exception) {
                pendingPermissionResult = null
                pendingStartLanguage = null
                safeError(result, PERMISSION_DENIED, error.message)
            }
            return
        }
        startRecognition(languageTag, result)
    }

    private fun startRecognition(languageTag: String, result: MethodChannel.Result) {
        try {
            recognizerGeneration++
            destroyRecognizer()
            val recognizer = SpeechRecognizer.createSpeechRecognizer(activity)
            speechRecognizer = recognizer
            val generation = recognizerGeneration
            recognizer.setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(params: Bundle?) {}

                override fun onBeginningOfSpeech() {}

                override fun onRmsChanged(rmsdB: Float) {}

                override fun onBufferReceived(buffer: ByteArray?) {}

                override fun onEndOfSpeech() {}

                override fun onEvent(eventType: Int, params: Bundle?) {}

                override fun onPartialResults(partialResults: Bundle?) {
                    if (generation != recognizerGeneration) return
                    val text = partialResults
                        ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                        ?.firstOrNull()
                        .orEmpty()
                    sendRecognizerEvent(
                        mapOf<String, Any?>("type" to "partial", "text" to text),
                    )
                }

                override fun onResults(results: Bundle?) {
                    if (generation != recognizerGeneration) return
                    listening = false
                    val text = results
                        ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                        ?.firstOrNull()
                        .orEmpty()
                    sendRecognizerEvent(
                        mapOf<String, Any?>("type" to "final", "text" to text),
                    )
                    sendRecognizerEvent(mapOf<String, Any?>("type" to "done"))
                }

                override fun onError(error: Int) {
                    if (generation != recognizerGeneration) return
                    listening = false
                    val reason = when (error) {
                        SpeechRecognizer.ERROR_LANGUAGE_NOT_SUPPORTED,
                        SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE -> LOCALE_UNSUPPORTED

                        SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> PERMISSION_DENIED

                        SpeechRecognizer.ERROR_NO_MATCH,
                        SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> NO_MATCH

                        else -> RECOGNIZER_ERROR
                    }
                    sendRecognizerEvent(
                        mapOf<String, Any?>("type" to "failed", "reason" to reason),
                    )
                }
            })
            val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                putExtra(
                    RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                    RecognizerIntent.LANGUAGE_MODEL_FREE_FORM,
                )
                putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                putExtra(
                    RecognizerIntent.EXTRA_LANGUAGE,
                    resolveRecognizerLanguage(languageTag),
                )
            }
            recognizer.startListening(intent)
            listening = true
            result.success(true)
        } catch (error: Exception) {
            destroyRecognizer()
            listening = false
            safeError(result, RECOGNIZER_ERROR, error.message)
        }
    }

    private fun stopDictation(result: MethodChannel.Result) {
        try {
            val recognizer = speechRecognizer
            if (recognizer != null && listening) {
                try {
                    recognizer.stopListening()
                } catch (_: Exception) {
                }
            }
            result.success(true)
        } catch (error: Exception) {
            safeError(result, RECOGNIZER_ERROR, error.message)
        }
    }

    private fun cancelDictation(result: MethodChannel.Result) {
        try {
            recognizerGeneration++
            listening = false
            destroyRecognizer()
            result.success(true)
        } catch (error: Exception) {
            safeError(result, RECOGNIZER_ERROR, error.message)
        }
    }

    private fun destroyRecognizer() {
        val recognizer = speechRecognizer
        speechRecognizer = null
        if (recognizer != null) {
            try {
                recognizer.destroy()
            } catch (_: Exception) {
            }
        }
    }

    private fun resolveRecognizerLanguage(languageTag: String): String {
        return when (languageTag.trim().lowercase(Locale.ROOT)) {
            "it" -> "it-IT"
            "en" -> "en-US"
            else -> languageTag.ifBlank { "en-US" }
        }
    }

    private fun speak(text: String, languageTag: String, result: MethodChannel.Result) {
        if (text.isBlank()) {
            safeError(result, ENGINE_INIT_FAILED, "Nothing to read aloud")
            return
        }
        val engine = tts
        if (engine != null && ttsReady) {
            speakWithEngine(engine, text, languageTag, result)
            return
        }
        if (ttsInitFailed) {
            safeError(result, ENGINE_INIT_FAILED, "Text-to-speech initialization failed")
            return
        }
        val services = try {
            activity.packageManager.queryIntentServices(
                Intent(TextToSpeech.Engine.INTENT_ACTION_TTS_SERVICE),
                0,
            )
        } catch (_: Exception) {
            null
        }
        if (services.isNullOrEmpty()) {
            safeError(result, NO_ENGINE, "No text-to-speech engine available")
            return
        }
        val previous = pendingSpeakResult
        if (previous != null) {
            safeError(previous, ENGINE_INIT_FAILED, "Superseded by a new speak")
        }
        pendingSpeakText = text
        pendingSpeakLanguage = languageTag
        pendingSpeakResult = result
        if (engine == null) {
            try {
                tts = TextToSpeech(activity) { status ->
                    onTtsInit(status)
                }
            } catch (error: Exception) {
                clearPendingSpeak()
                safeError(result, ENGINE_INIT_FAILED, error.message)
            }
        }
    }

    private fun onTtsInit(status: Int) {
        if (status == TextToSpeech.SUCCESS) {
            ttsReady = true
            ttsInitFailed = false
            tts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                override fun onStart(utteranceId: String?) {}

                override fun onDone(utteranceId: String?) {
                    handleUtteranceDone(utteranceId)
                }

                @Deprecated("Deprecated in Java")
                override fun onError(utteranceId: String?) {
                    handleUtteranceError(utteranceId)
                }

                override fun onError(utteranceId: String?, errorCode: Int) {
                    handleUtteranceError(utteranceId)
                }
            })
            val pending = pendingSpeakResult
            val text = pendingSpeakText
            val language = pendingSpeakLanguage.orEmpty()
            clearPendingSpeak()
            val engine = tts
            if (pending != null && text != null && engine != null) {
                speakWithEngine(engine, text, language, pending)
            }
        } else {
            ttsInitFailed = true
            val pending = pendingSpeakResult
            clearPendingSpeak()
            try {
                tts?.shutdown()
            } catch (_: Exception) {
            }
            tts = null
            if (pending != null) {
                safeError(pending, ENGINE_INIT_FAILED, "Text-to-speech initialization failed")
            }
        }
    }

    private fun speakWithEngine(
        engine: TextToSpeech,
        text: String,
        languageTag: String,
        result: MethodChannel.Result,
    ) {
        try {
            val locale = chooseTtsLocale(engine, languageTag)
            if (locale == null) {
                safeError(result, LOCALE_UNSUPPORTED, "Language not supported by TTS")
                return
            }
            val available = engine.setLanguage(locale)
            if (available == TextToSpeech.LANG_MISSING_DATA ||
                available == TextToSpeech.LANG_NOT_SUPPORTED
            ) {
                safeError(result, LOCALE_UNSUPPORTED, "Language not supported by TTS")
                return
            }
            val utteranceId = UUID.randomUUID().toString()
            currentUtteranceId = utteranceId
            val status = engine.speak(text, TextToSpeech.QUEUE_FLUSH, null, utteranceId)
            if (status == TextToSpeech.ERROR) {
                currentUtteranceId = null
                safeError(result, ENGINE_INIT_FAILED, "Text-to-speech could not start")
                return
            }
            result.success(true)
        } catch (error: Exception) {
            currentUtteranceId = null
            safeError(result, ENGINE_INIT_FAILED, error.message)
        }
    }

    private fun chooseTtsLocale(engine: TextToSpeech, languageTag: String): Locale? {
        val normalized = languageTag.trim().lowercase(Locale.ROOT)
        val candidates = when {
            normalized.startsWith("it") -> listOf(Locale("it", "IT"), Locale("it"))
            normalized.startsWith("en") -> listOf(Locale.US, Locale.UK, Locale("en"))
            normalized.isNotEmpty() -> listOf(Locale.forLanguageTag(languageTag))
            else -> emptyList()
        }
        for (locale in candidates) {
            val availability = try {
                engine.isLanguageAvailable(locale)
            } catch (_: Exception) {
                TextToSpeech.LANG_NOT_SUPPORTED
            }
            if (availability >= TextToSpeech.LANG_AVAILABLE) return locale
        }
        return null
    }

    private fun stopSpeaking(result: MethodChannel.Result) {
        try {
            currentUtteranceId = null
            val engine = tts
            if (engine != null) {
                try {
                    engine.stop()
                } catch (_: Exception) {
                }
            }
            result.success(true)
        } catch (error: Exception) {
            safeError(result, ENGINE_INIT_FAILED, error.message)
        }
    }

    private fun handleUtteranceDone(utteranceId: String?) {
        if (utteranceId == null || utteranceId != currentUtteranceId) return
        currentUtteranceId = null
        sendSpeakerEvent(mapOf<String, Any?>("type" to "done"))
    }

    private fun handleUtteranceError(utteranceId: String?) {
        if (utteranceId == null || utteranceId != currentUtteranceId) return
        currentUtteranceId = null
        sendSpeakerEvent(
            mapOf<String, Any?>(
                "type" to "failed",
                "reason" to ENGINE_INIT_FAILED,
            ),
        )
    }

    private fun sendRecognizerEvent(event: Map<String, Any?>) {
        try {
            recognizerSink?.success(event)
        } catch (_: Exception) {
        }
    }

    private fun sendSpeakerEvent(event: Map<String, Any?>) {
        try {
            speakerSink?.success(event)
        } catch (_: Exception) {
        }
    }

    private fun clearPendingSpeak() {
        pendingSpeakText = null
        pendingSpeakLanguage = null
        pendingSpeakResult = null
    }

    private fun safeError(result: MethodChannel.Result, code: String, message: String?) {
        try {
            result.error(code, message, null)
        } catch (_: Exception) {
        }
    }

    /** Answers the wrapped channel result at most once even on double-faults. */
    private class SingleUseResult(
        private val delegate: MethodChannel.Result,
    ) : MethodChannel.Result {
        private var answered = false

        override fun success(result: Any?) {
            if (answered) return
            answered = true
            delegate.success(result)
        }

        override fun error(errorCode: String, errorMessage: String?, errorDetails: Any?) {
            if (answered) return
            answered = true
            delegate.error(errorCode, errorMessage, errorDetails)
        }

        override fun notImplemented() {
            if (answered) return
            answered = true
            delegate.notImplemented()
        }
    }
}
