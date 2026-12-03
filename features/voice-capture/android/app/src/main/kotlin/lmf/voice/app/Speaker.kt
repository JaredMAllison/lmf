package lmf.voice.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.os.Handler
import android.os.Looper
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import lmf.voice.core.SpeechChunks

/**
 * On-device text-to-speech that any press can stop at once (barge-in). Holds audio focus while
 * speaking and releases it on completion or interruption (FR-032 as amended). Main thread only.
 */
class Speaker(context: Context) {
    private val app = context.applicationContext
    private val main = Handler(Looper.getMainLooper())
    private val audio = app.getSystemService(AudioManager::class.java)
    private val attrs = AudioAttributes.Builder()
        .setUsage(AudioAttributes.USAGE_ASSISTANT)
        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
        .build()
    private val focus = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK).setAudioAttributes(attrs).build()
    private var ready: Boolean? = null // null = still starting
    private val waiting = mutableListOf<Pair<String, (() -> Unit)?>>()
    private val callbacks = mutableMapOf<String, (() -> Unit)?>()
    private var next = 0
    private var shut = false
    /** Called as each item starts: proof the answer is still moving (AssistActivity's watchdog). */
    var onProgress: (() -> Unit)? = null // after shutdown(), say() does nothing: no focus taken, no dead engine called
    private val tts = TextToSpeech(app) { status -> main.post { started(status == TextToSpeech.SUCCESS) } }

    init {
        tts.setAudioAttributes(attrs)
        tts.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(id: String) { main.post { onProgress?.invoke() } }
            override fun onDone(id: String) { main.post { finished(id) } }
            @Deprecated("Deprecated in Java") override fun onError(id: String) { main.post { finished(id) } }
            // An utterance the engine stops on its own (not via stop()) still counts as finished,
            // or the flow waiting on it would never end.
            override fun onStop(id: String, interrupted: Boolean) { main.post { finished(id) } }
        })
        // Text-to-speech gets 6 s to start; after that the words go to a notification instead.
        // (2 s in the design proved too short for a cold engine on the A16, 2026-10-01.)
        main.postDelayed({ if (ready == null) started(false) }, 6_000)
    }

    /** Queue `text`; `onDone` runs when it has been spoken (or shown, if speech is unavailable). */
    fun say(text: String, onDone: (() -> Unit)? = null) {
        if (shut) return
        when (ready) {
            null -> waiting += text to onDone
            false -> { notify(text); onDone?.invoke() }
            true -> enqueue(text, onDone)
        }
    }

    /** Barge-in: silence now, drop everything queued, run no callbacks. */
    fun stop() {
        waiting.clear()
        callbacks.clear()
        tts.stop()
        audio.abandonAudioFocusRequest(focus)
    }

    fun shutdown() {
        shut = true
        stop()
        tts.shutdown()
    }

    private fun started(ok: Boolean) {
        if (ready != null) return
        ready = ok
        val queued = waiting.toList()
        waiting.clear()
        queued.forEach { (text, done) -> say(text, done) }
    }

    /** Each item is its own utterance, with a short silence between; `onDone` follows the last. */
    private fun enqueue(text: String, onDone: (() -> Unit)?) {
        val items = SpeechChunks.split(text).ifEmpty { listOf(text) }
        if (callbacks.isEmpty()) audio.requestAudioFocus(focus)
        items.forEachIndexed { i, item ->
            if (i > 0) tts.playSilentUtterance(PAUSE_MS, TextToSpeech.QUEUE_ADD, "p${next++}")
            val id = "u${next++}"
            callbacks[id] = if (i == items.lastIndex) onDone else null
            tts.speak(item, TextToSpeech.QUEUE_ADD, null, id)
        }
    }

    private companion object {
        const val PAUSE_MS = 350L
    }

    private fun finished(id: String) {
        if (!callbacks.containsKey(id)) return // stopped: its callback was dropped on purpose
        val done = callbacks.remove(id)
        if (callbacks.isEmpty()) audio.abandonAudioFocusRequest(focus)
        done?.invoke()
    }

    private fun notify(text: String) {
        val nm = app.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel("speech", "Spoken answers", NotificationManager.IMPORTANCE_DEFAULT))
        nm.notify(4, Notification.Builder(app, "speech")
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle("Voice")
            .setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text))
            .setAutoCancel(true)
            .build())
    }
}
