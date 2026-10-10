package lmf.voice.app

import android.content.Context
import android.content.Intent
import android.media.AudioFormat
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.ParcelFileDescriptor
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.system.ErrnoException
import android.system.Os
import android.system.OsConstants
import android.util.Log
import java.io.FileDescriptor
import java.io.IOException
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.TimeUnit
import lmf.voice.core.UtterancePolicy

/**
 * Recognition for one utterance, fed from our own capture through a pipe
 * ([RecognizerIntent.EXTRA_AUDIO_SOURCE]), so the recognizer never opens the mic itself: one
 * input, one capture (FR-021). On-device only. ⚠️ Whether the phone's on-device recognizer
 * accepts an external source is unverified (plan 7, Task 7): its errors are logged under `VoicePtt`.
 *
 * Threads: [start], [finish] and [close] are called on the agent thread; [offer] on the frame
 * thread. The SpeechRecognizer lives on the main thread, as Android requires, and the pipe is
 * written by a feeder thread, so a recognizer that stops reading can never stall the frame
 * thread (the utterance's own audio is kept whole whatever the recognizer does).
 *
 * [heard] runs on the main thread, at most once, and only after [finish]: a final result that
 * arrives earlier (the recognizer's own end-pointing) is held until the session asks for it,
 * because the session ignores a result while it is still listening.
 */
class UtteranceRecognizer(
    private val context: Context,
    private val main: Handler,
    private val heard: (String?) -> Unit,
) {
    private val frames = ArrayBlockingQueue<ShortArray>(QUEUE_FRAMES)
    @Volatile private var finishing = false // the feeder drains what is queued, then closes the pipe
    @Volatile private var closed = false

    // Main thread only.
    private var recognizer: SpeechRecognizer? = null
    private var readEnd: ParcelFileDescriptor? = null
    private var finishRequested = false
    private var feederDone = false
    private var arrived = false
    private var result: String? = null
    private var delivered = false

    /** Agent thread: StartRecognizer. */
    fun start() {
        main.post(::begin)
    }

    /** Frame thread: one captured frame. Dropped if the feeder is behind (the recognizer only). */
    fun offer(frame: ShortArray) {
        if (!closed && !finishing) frames.offer(frame)
    }

    /** Agent thread: FinishRecognizer. The pipe is closed once what is queued is written, then stopListening. */
    fun finish() {
        finishing = true
        main.post {
            finishRequested = true
            if (feederDone) stop()
            if (arrived) deliver(result)
        }
    }

    /** Agent thread: CancelRecognizer, or the session is over. Nothing is delivered after this. */
    fun close() {
        closed = true
        frames.clear()
        main.post(::teardown)
    }

    /** Main thread: idempotent; also called directly at service teardown. */
    fun teardown() {
        closed = true // a begin still queued on main must not create a recognizer after this
        delivered = true
        release()
    }

    private fun release() {
        recognizer?.let {
            try { it.cancel() } catch (_: Exception) {}
            it.destroy()
        }
        recognizer = null
        readEnd?.let { try { it.close() } catch (_: IOException) {} }
        readEnd = null
    }

    private fun begin() {
        if (closed) return
        val onDevice = Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            SpeechRecognizer.isOnDeviceRecognitionAvailable(context)
        if (!onDevice) {
            Log.i(TAG, "recognizer: unavailable (sdk=${Build.VERSION.SDK_INT}); the result will be unrecognized")
            unavailable()
            return
        }
        var writeEnd: ParcelFileDescriptor? = null
        try {
            val (read, write) = ParcelFileDescriptor.createPipe()
            readEnd = read
            writeEnd = write
            // Non-blocking, so a recognizer that stops reading can't wedge the feeder forever.
            Os.fcntlInt(write.fileDescriptor, OsConstants.F_SETFL, OsConstants.O_NONBLOCK)
            val r = SpeechRecognizer.createOnDeviceSpeechRecognizer(context)
            recognizer = r
            r.setRecognitionListener(listener)
            r.startListening(Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                .putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
                .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE, read)
                .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_CHANNEL_COUNT, 1)
                .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_ENCODING, AudioFormat.ENCODING_PCM_16BIT)
                .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_SAMPLING_RATE, SAMPLE_RATE)
                // Hints only: the session, not the recognizer, decides when the utterance ends.
                .putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, UtterancePolicy.MAX_MS)
                .putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_POSSIBLY_COMPLETE_SILENCE_LENGTH_MILLIS, UtterancePolicy.MAX_MS))
            Log.i(TAG, "recognizer: listening on the pipe")
            Thread({ feed(write) }, "voice-recognizer-feed").start()
        } catch (e: Exception) {
            Log.w(TAG, "recognizer: could not start (${e.javaClass.simpleName}: ${e.message})")
            writeEnd?.let { try { it.close() } catch (_: IOException) {} }
            release()
            unavailable()
        }
    }

    /** No recognition: the result is "nothing heard", given once the session asks for it. */
    private fun unavailable() {
        frames.clear()
        feederDone = true
        arrive(null)
    }

    /** Main thread: the recognizer's one final result, or null for an error or nothing heard. */
    private fun arrive(text: String?) {
        if (arrived) return
        arrived = true
        result = text
        if (finishRequested) deliver(text) else Log.i(TAG, "recognizer: final result before the utterance ended; held")
    }

    private fun deliver(text: String?) {
        if (delivered || closed) return
        delivered = true
        heard(text)
    }

    private fun stop() {
        try { recognizer?.stopListening() } catch (e: Exception) { Log.w(TAG, "recognizer: stopListening failed (${e.javaClass.simpleName})") }
    }

    /** Feeder thread: queued frames to the pipe as 16-bit little-endian PCM, then close the write end. */
    private fun feed(write: ParcelFileDescriptor) {
        val fd = write.fileDescriptor
        var bytes = ByteArray(0)
        var reason = "finished"
        try {
            while (!closed) {
                val f = frames.poll(POLL_MS, TimeUnit.MILLISECONDS)
                if (f == null) {
                    if (finishing) break else continue
                }
                if (bytes.size != f.size * 2) bytes = ByteArray(f.size * 2)
                for (i in f.indices) {
                    bytes[2 * i] = f[i].toInt().toByte()
                    bytes[2 * i + 1] = (f[i].toInt() shr 8).toByte()
                }
                writeFully(fd, bytes)
            }
            if (closed) reason = "closed"
        } catch (e: InterruptedException) {
            reason = "interrupted"
        } catch (e: IOException) {
            reason = e.message ?: "write failed"
        } finally {
            try { write.close() } catch (_: IOException) {}
        }
        Log.i(TAG, "recognizer feed: $reason")
        main.post {
            feederDone = true
            if (finishRequested) stop()
        }
    }

    /** Write all of [b]; a pipe full for longer than [STALL_MS] (the recognizer stopped reading) gives up. */
    private fun writeFully(fd: FileDescriptor, b: ByteArray) {
        var off = 0
        var waited = 0L
        while (off < b.size) {
            if (closed) throw IOException("closed")
            try {
                off += Os.write(fd, b, off, b.size - off)
            } catch (e: ErrnoException) {
                if (e.errno != OsConstants.EAGAIN) throw IOException("pipe: ${OsConstants.errnoName(e.errno)}")
                if (waited >= STALL_MS) throw IOException("the recognizer stopped reading")
                Thread.sleep(5)
                waited += 5
            }
        }
    }

    private val listener = object : RecognitionListener {
        override fun onResults(results: Bundle?) {
            val top = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()
            Log.i(TAG, "recognizer: result ${if (top.isNullOrBlank()) "empty" else "(${top.length} chars)"}")
            arrive(top)
        }

        override fun onError(error: Int) {
            Log.i(TAG, "recognizer: error code=$error")
            arrive(null)
        }

        override fun onReadyForSpeech(params: Bundle?) {}
        override fun onBeginningOfSpeech() {}
        override fun onRmsChanged(rmsdB: Float) {}
        override fun onBufferReceived(buffer: ByteArray?) {}
        override fun onEndOfSpeech() {}
        override fun onPartialResults(partialResults: Bundle?) {}
        override fun onEvent(eventType: Int, params: Bundle?) {}
    }

    private companion object {
        const val TAG = "VoicePtt"
        const val SAMPLE_RATE = 16_000
        const val QUEUE_FRAMES = 1_600 // more than the 30 s cap
        const val POLL_MS = 20L
        const val STALL_MS = 1_000L
    }
}
