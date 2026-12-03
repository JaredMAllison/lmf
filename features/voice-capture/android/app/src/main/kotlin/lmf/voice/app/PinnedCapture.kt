package lmf.voice.app

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioRouting
import android.media.MediaRecorder
import android.os.Handler
import android.util.Log
import java.util.concurrent.atomic.AtomicBoolean
import lmf.voice.core.FrameRoute
import lmf.voice.core.InputKind
import lmf.voice.core.frameRoute

/**
 * One microphone capture pinned to one input by device id, with the per-frame route check
 * (SC-007): no frame from another input is ever handed on. Shared by Passive and by a
 * push-to-talk utterance opened while Off, so both enforce the same rule the same way.
 *
 * Two steps, so the caller can open its segment between them: [prepare] picks the input and
 * opens the recorder, [Prepared.start] starts the capture thread. Agent thread, both.
 */
class PinnedCapture private constructor(
    /** The input device id frames must come from. */
    val pin: Int,
    private val thread: Thread,
) {
    /** Agent thread only. False once stopped: a failure reported after that is dropped. */
    var live = true
        private set

    /** Agent thread. Stops the capture thread and waits up to 1 s for it to release the recorder. */
    fun stop() {
        live = false
        thread.interrupt()
        thread.join(1_000)
    }

    /** An opened recorder, pinned, not yet reading. Either [start] it or [release] it. */
    class Prepared internal constructor(private val record: AudioRecord, private val input: AudioDeviceInfo) {
        fun release() = record.release()

        /**
         * Start reading. [onFrame] runs on the capture thread for every frame that passed the
         * route check. [onFailed] runs on the agent thread, only while the capture is live, with
         * the sentence that says why it stopped.
         */
        fun start(agent: Handler, onFrame: (ShortArray) -> Unit, onFailed: (String) -> Unit): PinnedCapture {
            val pin = input.id
            record.setPreferredDevice(input)
            lateinit var capture: PinnedCapture
            val failed = { message: String -> agent.post { if (capture.live) onFailed(message) } }
            // Unplugging reroutes a live recording to another mic without asking. The flag stops
            // frames being handed on at once. The device callback's detach normally follows and
            // stops capture with the spec's reason (FR-018); if it hasn't within a second, this
            // capture fails on its own with [message]. Whichever path (listener or frame check) sees
            // it first sets the flag; the delayed check is scheduled once.
            val rerouted = AtomicBoolean(false)
            val reroute = { message: String ->
                if (rerouted.compareAndSet(false, true)) {
                    agent.postDelayed({
                        if (capture.live) {
                            Log.i(TAG, "reroute: capture still live after $REROUTE_GRACE_MS ms, failing it")
                            onFailed(message)
                        }
                    }, REROUTE_GRACE_MS)
                }
            }
            val onRoute = AudioRouting.OnRoutingChangedListener { r ->
                val routed = r.routedDevice ?: return@OnRoutingChangedListener
                val allowed = routed.id == pin
                Log.i(TAG, "route: id=${routed.id} type=${routed.type} kind=${inputKind(routed)} pinned=$pin allowed=$allowed")
                if (!allowed) reroute(SWITCHED_MIC)
            }
            record.addOnRoutingChangedListener(onRoute, agent)
            val thread = Thread({
                // Any failure here reports back, rather than spinning on errors or killing the
                // process while the display still says Recording (SC-003).
                try {
                    record.startRecording()
                    val routed = record.routedDevice
                    if (frameRoute(pin, routed?.id, framesSoFar = 0, routeSeen = false) != FrameRoute.ALLOWED) {
                        rerouted.set(true)
                        Log.i(TAG, "route at start: id=${routed.id} type=${routed.type} kind=${inputKind(routed)} not pinned $pin")
                        failed("Recording stopped: the phone would not route to that mic.")
                    } else if (record.recordingState != AudioRecord.RECORDSTATE_RECORDING) {
                        failed("Recording stopped: the microphone would not start.")
                    } else {
                        val frame = ShortArray(FRAME_SAMPLES)
                        var routeSeen = routed != null
                        var frames = 0
                        while (!Thread.currentThread().isInterrupted) {
                            val n = record.read(frame, 0, FRAME_SAMPLES)
                            if (n < 0) {
                                failed("Recording stopped: the microphone returned an error ($n).")
                                break
                            }
                            // The listener runs on the agent, so it can lag the reroute. Check every
                            // frame too, before it is handed on: no frame from another input reaches
                            // a file, and a route never reported fails closed (SC-007).
                            val cur = record.routedDevice
                            val verdict = frameRoute(pin, cur?.id, frames, routeSeen)
                            if (cur != null) routeSeen = true
                            if (verdict != FrameRoute.ALLOWED) {
                                Log.i(TAG, "frame check: $verdict routed id=${cur?.id}, pinned $pin, frame $frames")
                                reroute(if (verdict == FrameRoute.NEVER_CONFIRMED) ROUTE_UNCONFIRMED else SWITCHED_MIC)
                            }
                            if (rerouted.get()) break
                            if (n > 0) onFrame(frame.copyOf(n))
                            frames++
                        }
                    }
                } catch (e: Exception) {
                    failed("Recording stopped: ${e.javaClass.simpleName}.")
                } finally {
                    // A listener left behind could stop a later capture.
                    record.removeOnRoutingChangedListener(onRoute)
                    try { record.stop() } catch (_: Exception) {}
                    record.release()
                }
            }, "voice-capture")
            capture = PinnedCapture(pin, thread)
            thread.start()
            return capture
        }
    }

    /** [prepare]'s answer: a recorder ready to start, or why there is none ("the mic is unavailable"). */
    sealed interface Opening {
        data class Ready(val prepared: Prepared) : Opening
        data class Refused(val reason: String) : Opening
    }

    companion object {
        private const val TAG = "VoiceDevice"
        private const val REROUTE_GRACE_MS = 1_000L
        private const val SAMPLE_RATE = 16_000
        private const val FRAME_SAMPLES = 320 // 20 ms
        private const val SWITCHED_MIC = "Recording stopped: the phone switched to a different mic."
        private const val ROUTE_UNCONFIRMED = "Recording stopped: the phone never confirmed which mic it was using."

        /**
         * Pin to the external input when one is attached ([external]), else to the phone's own mic
         * (FR-017), and open a recorder for it. Agent thread.
         */
        fun prepare(context: Context, external: Boolean): Opening {
            val wanted = if (external) InputKind.EXTERNAL else InputKind.BUILT_IN
            val candidates = context.getSystemService(AudioManager::class.java)
                .getDevices(AudioManager.GET_DEVICES_INPUTS).filter { inputKind(it) == wanted }
            // The declaration names one external mic. With two plugged in there is no telling which
            // one it was, so record from neither.
            if (wanted == InputKind.EXTERNAL && candidates.size > 1) {
                Log.i(TAG, "pin: refused, ${candidates.size} external inputs present (ids=${candidates.map { it.id }})")
                return Opening.Refused("more than one external mic is plugged in. Unplug one")
            }
            val input = candidates.firstOrNull()
            Log.i(TAG, "pin: want=$wanted found id=${input?.id} type=${input?.type}")
            if (input == null) return Opening.Refused("the mic is unavailable")
            if (context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
                return Opening.Refused("the microphone permission is missing")
            }
            val minBuf = AudioRecord.getMinBufferSize(SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
            // A 2 s buffer, so a segment roll on the capture thread can't overrun the recorder.
            val record = try {
                AudioRecord(MediaRecorder.AudioSource.MIC, SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT, maxOf(minBuf, SAMPLE_RATE * 2 * 2))
            } catch (e: Exception) {
                return Opening.Refused("the microphone could not be opened (${e.javaClass.simpleName})")
            }
            if (record.state != AudioRecord.STATE_INITIALIZED) {
                record.release()
                return Opening.Refused("the microphone is unavailable")
            }
            return Opening.Ready(Prepared(record, input))
        }

        /** Only input devices are passed here (isSource). */
        fun inputKind(d: AudioDeviceInfo) = when (d.type) {
            AudioDeviceInfo.TYPE_WIRED_HEADSET, AudioDeviceInfo.TYPE_USB_HEADSET, AudioDeviceInfo.TYPE_USB_DEVICE -> InputKind.EXTERNAL
            AudioDeviceInfo.TYPE_BUILTIN_MIC -> InputKind.BUILT_IN
            else -> InputKind.OTHER
        }
    }
}
