package lmf.voice.app

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import lmf.voice.core.ElaborateGate
import lmf.voice.core.ElaborateMatcher

/**
 * After a brief answer, listen about 4 s for "elaborate", with on-device recognition only. With
 * no mic permission, no on-device recogniser, or capture recording, there is no window: it
 * closes silently (ElaborateGate). Main thread.
 */
class ElaborateWindow(private val context: Context) {
    private val main = Handler(Looper.getMainLooper())
    private var recognizer: SpeechRecognizer? = null
    private var close: ((Boolean) -> Unit)? = null

    fun listen(onElaborate: () -> Unit, onClosed: () -> Unit) {
        val micGranted = context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        if (!ElaborateGate.mayListen(CaptureService.current?.mode, micGranted, SpeechRecognizer.isOnDeviceRecognitionAvailable(context))) {
            onClosed()
            return
        }
        val r = SpeechRecognizer.createOnDeviceSpeechRecognizer(context)
        recognizer = r
        val timeout = Runnable { finish(false) }
        close = { matched ->
            main.removeCallbacks(timeout)
            r.destroy()
            recognizer = null
            close = null
            if (matched) onElaborate() else onClosed()
        }
        r.setRecognitionListener(object : RecognitionListener {
            override fun onResults(results: Bundle?) = finish(heard(results))
            override fun onPartialResults(partial: Bundle?) { if (heard(partial)) finish(true) }
            override fun onError(error: Int) = finish(false)
            override fun onReadyForSpeech(params: Bundle?) {}
            override fun onBeginningOfSpeech() {}
            override fun onRmsChanged(rmsdB: Float) {}
            override fun onBufferReceived(buffer: ByteArray?) {}
            override fun onEndOfSpeech() {}
            override fun onEvent(eventType: Int, params: Bundle?) {}
        })
        r.startListening(Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            .putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 5))
        main.postDelayed(timeout, 4_000)
    }

    /** Barge-in or teardown: close without acting on anything heard. */
    fun cancel() {
        recognizer?.cancel()
        close = null
        recognizer?.destroy()
        recognizer = null
    }

    private fun finish(matched: Boolean) {
        close?.invoke(matched)
    }

    private fun heard(b: Bundle?) =
        ElaborateMatcher.matches(b?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION) ?: emptyList())
}
