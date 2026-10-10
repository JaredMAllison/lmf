package lmf.voice.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaRecorder
import android.net.ConnectivityManager
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.PowerManager
import android.os.SystemClock
import android.service.quicksettings.TileService
import java.util.concurrent.Executors
import java.io.File
import lmf.voice.core.AgentController
import lmf.voice.core.Effect
import lmf.voice.core.EffectSink
import lmf.voice.core.FrameTee
import lmf.voice.core.HomeTracker
import lmf.voice.core.InputKind
import lmf.voice.core.MicType
import lmf.voice.core.LiveStatus
import lmf.voice.core.Mode
import lmf.voice.core.ModeDisplay
import lmf.voice.core.ModeState
import lmf.voice.core.consentedInput
import lmf.voice.core.mayRecordFrom

/**
 * The capture agent. A microphone-type foreground service that owns the mode machine on one
 * thread. It runs while Off too, so liveness and the mode display keep working, but it only
 * opens the mic while a mode is recording.
 */
class CaptureService : Service(), EffectSink {

    companion object {
        const val ACTION_START = "lmf.voice.START"
        const val ACTION_TOGGLE = "lmf.voice.TOGGLE"
        const val ACTION_STOP = "lmf.voice.STOP"
        private const val NOTE_ONGOING = 1
        private const val NOTE_ALERT = 2
        private const val NOTE_KEPT = 3 // its own slot, so other alerts can't overwrite it
        private const val TICK_MS = 5_000L
        private const val PROBE_MS = 10_000L
        private const val LIVENESS_MS = 60_000L
        private const val SYNC_MS = 30_000L
        private const val SAMPLE_RATE = 16_000
        private const val FRAME_SAMPLES = 320 // 20 ms
        private const val MIN_FREE_BYTES = 200L * 1024 * 1024
        private const val WAKE_LEASE_MS = 10 * 60_000L

        /** Whether the phone is home, as of the last state change. Written on the agent thread. */
        @Volatile private var atHome = false

        /**
         * What the spoken live line reads (AssistActivity). The mode and place are the agent's;
         * the counts are read from disk now, so they are never staler than the files.
         */
        fun live(context: Context): LiveStatus {
            val dir = File(context.filesDir, "segments")
            return LiveStatus(current, atHome, SegmentSync.pendingIn(dir), keptAsideIn(dir))
        }

        private fun keptAsideIn(dir: File) = listOf("quarantine", "orphans").sumOf { File(dir, it).list()?.size ?: 0 }

        /** What the tile shows. Written on the agent thread, read by the tile. */
        @Volatile var current: ModeState? = null
            private set

        fun send(context: Context, action: String) {
            context.startService(Intent(context, CaptureService::class.java).setAction(action))
        }
    }

    private lateinit var thread: HandlerThread
    private lateinit var agent: Handler
    private val net = Executors.newSingleThreadExecutor() // sync: may block for a long time
    // The home probe and liveness get their own thread, so a slow sync can't make home look stale
    // and force a false Off.
    private val probeNet = Executors.newSingleThreadExecutor()
    private var started = false // main thread only (onStartCommand)
    private lateinit var controller: AgentController
    private lateinit var prefs: Prefs
    private lateinit var client: BaseClient
    private lateinit var wakeLock: PowerManager.WakeLock
    private var tee: FrameTee? = null
    private var captureThread: Thread? = null
    private lateinit var writer: OpusSegmentWriter
    private lateinit var sync: SegmentSync

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        prefs = Prefs(this)
        client = BaseClient(getSystemService(ConnectivityManager::class.java), { prefs.baseUrl }, { prefs.token })
        val segments = File(filesDir, "segments")
        writer = OpusSegmentWriter(segments, onFailure = { msg -> agent.post { captureFailed(msg) } })
        sync = SegmentSync(segments, { prefs.baseUrl }, { prefs.token })
        wakeLock = getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "lmf.voice:capture")
            .apply { setReferenceCounted(false) }
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel("mode", "Recording mode", NotificationManager.IMPORTANCE_LOW))
        nm.createNotificationChannel(NotificationChannel("alerts", "Mode changes", NotificationManager.IMPORTANCE_HIGH))
        thread = HandlerThread("voice-agent").also { it.start() }
        agent = Handler(thread.looper)
        agent.post { controller = AgentController({ prefs.config() }, HomeTracker(), this, now()) }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_START -> {
                startForeground(NOTE_ONGOING, ongoing("Voice: Off", "Starting."),
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
                agent.post { controller.let { stateChanged(it.state, it.atHome(now())) } }
                // Pressing Start again while running must only refresh the display: re-running
                // the orphan sweep would take the live segment, and the loops would double.
                if (started) return START_NOT_STICKY
                started = true
                agent.post {
                    val n = writer.recoverOrphans()
                    if (n > 0) keptAlert("$n unfinished segment file(s) from an earlier crash were kept aside on the phone.")
                }
                agent.post(tickLoop)
                agent.post(probeLoop)
                agent.post(livenessLoop)
                agent.post(syncLoop)
            }
            ACTION_TOGGLE -> agent.post { controller.toggle(now()) }
            ACTION_STOP -> agent.post {
                if (controller.state.mode != Mode.OFF) controller.select(Mode.OFF, now())
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
            }
        }
        // Not STICKY: if the system kills the agent it must not come back recording (FR-012).
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        agent.removeCallbacksAndMessages(null)
        stopCapture()
        if (wakeLock.isHeld) wakeLock.release()
        current = null
        TileService.requestListeningState(this, android.content.ComponentName(this, ModeTileService::class.java))
        thread.quitSafely()
        net.shutdownNow()
        probeNet.shutdownNow()
        super.onDestroy()
    }

    private fun now() = SystemClock.elapsedRealtime() // monotonic, per HomeTracker's contract

    private val tickLoop = object : Runnable {
        override fun run() {
            controller.tick(now(), storageOk = filesDir.usableSpace > MIN_FREE_BYTES)
            val playing = getSystemService(AudioManager::class.java).activePlaybackConfigurations.isNotEmpty()
            writer.observeMedia(playing) // FR-024, polled: Passive never takes audio focus (FR-025)
            // While recording, keep the CPU awake on a renewed lease rather than an open-ended
            // hold, so a crash can't pin it awake forever.
            if (controller.state.mode != Mode.OFF) wakeLock.acquire(WAKE_LEASE_MS)
            agent.postDelayed(this, TICK_MS)
        }
    }

    private val probeLoop = object : Runnable {
        override fun run() {
            probeNet.execute {
                val p = client.probe()
                val at = now()
                agent.post { controller.probeResult(p.answered, p.viaVpn, at) }
            }
            agent.postDelayed(this, PROBE_MS)
        }
    }

    private val syncLoop = object : Runnable {
        override fun run() {
            net.execute { sync.runOnce { id, reason -> agent.post { keptAlert("Segment $id kept on the phone: $reason") } } }
            agent.postDelayed(this, SYNC_MS)
        }
    }

    private val livenessLoop = object : Runnable {
        override fun run() {
            val mode = controller.state.mode.name.lowercase()
            probeNet.execute { client.liveness(mode) }
            agent.postDelayed(this, LIVENESS_MS)
        }
    }

    // --- EffectSink: runs on the agent thread -------------------------------------------------

    override fun perform(effect: Effect) {
        when (effect) {
            // If the mic can't open, the mode must not keep claiming to record (SC-003). Posted,
            // not called, because we are inside the controller's effect loop.
            is Effect.StartCapture -> if (!startCapture()) agent.post { controller.select(Mode.OFF, now()) }
            Effect.StopCapture -> stopCapture()
            Effect.SealSegment -> writer.seal() // always after StopCapture, so the capture thread is gone
            Effect.RevokeIdentity, Effect.PromptDeclare -> {} // plan 5: device watch
            is Effect.Announce -> alert(effect.cause.message)
            is Effect.Refused -> alert(effect.message)
            // lmf-adr-031 rule 7: a restore is always disclosed — what came back, chosen when, paused by what.
            is Effect.Restored -> alert(effect.message)
        }
    }

    override fun stateChanged(state: ModeState, atHome: Boolean) {
        current = state
        Companion.atHome = atHome
        val nm = getSystemService(NotificationManager::class.java)
        nm.notify(NOTE_ONGOING, ongoing(ModeDisplay.title(state), ModeDisplay.detail(state, atHome) + backlog()))
        TileService.requestListeningState(this, android.content.ComponentName(this, ModeTileService::class.java))
    }

    /** " · 3 waiting to sync · 1 kept aside", so kept segments stay visible, not just alerted once. */
    private fun backlog(): String {
        val waiting = sync.pendingCount()
        val kept = keptAsideIn(File(filesDir, "segments"))
        return (if (waiting > 0) " · $waiting waiting to sync" else "") + (if (kept > 0) " · $kept kept aside" else "")
    }

    /** Capture failed after it started: say so, and go Off so the display matches reality (SC-003). */
    private fun captureFailed(message: String) {
        alert(message)
        if (controller.state.mode != Mode.OFF) controller.select(Mode.OFF, now())
    }

    // --- Capture --------------------------------------------------------------------------------

    /** Open the mic and start the capture thread. False if the mic could not be opened. */
    private fun startCapture(): Boolean {
        val state = controller.state
        // Throat mic or nothing (core CaptureInput): find the wired headset before opening anything.
        val inputs = getSystemService(AudioManager::class.java).getDevices(AudioManager.GET_DEVICES_INPUTS)
        val input = consentedInput(inputs.map { inputKind(it) })?.let { inputs[it] }
        if (input == null) {
            alert("Can't record: the throat mic isn't plugged in, and the phone's own mic isn't allowed. Recording is Off.")
            return false
        }
        try {
            // Labelled THROAT because the input is pinned to the wired headset, not declared (plan 5).
            writer.open(MicType.THROAT, state.mode, declared = false)
        } catch (e: Exception) {
            alert("Can't record: this phone has no usable Opus encoder (${e.javaClass.simpleName}). Recording is Off.")
            return false
        }
        val t = FrameTee(writer::write)
        val minBuf = AudioRecord.getMinBufferSize(SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        if (checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            writer.seal()
            alert("Can't record: the microphone permission is missing. Recording is Off.")
            return false
        }
        // A 2 s buffer, so a segment roll on the capture thread can't overrun the recorder.
        val record = try {
            AudioRecord(MediaRecorder.AudioSource.MIC, SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT, maxOf(minBuf, SAMPLE_RATE * 2 * 2))
        } catch (e: Exception) {
            writer.seal()
            alert("Can't record: the microphone could not be opened (${e.javaClass.simpleName}). Recording is Off.")
            return false
        }
        if (record.state != AudioRecord.STATE_INITIALIZED) {
            record.release()
            writer.seal()
            alert("Can't record: the microphone is unavailable. Recording is Off.")
            return false
        }
        record.setPreferredDevice(input)
        // Unplugging the jack reroutes a live recording to the phone's mic without asking.
        // The flag stops frames reaching the file at once; captureFailed then turns it Off.
        val rerouted = java.util.concurrent.atomic.AtomicBoolean(false)
        val onRoute = android.media.AudioRouting.OnRoutingChangedListener { r ->
            val now = r.routedDevice ?: return@OnRoutingChangedListener
            if (!mayRecordFrom(inputKind(now)) && rerouted.compareAndSet(false, true)) {
                captureFailed("Recording stopped: the throat mic was unplugged.")
            }
        }
        record.addOnRoutingChangedListener(onRoute, agent)
        tee = t
        wakeLock.acquire(WAKE_LEASE_MS)
        captureThread = Thread({
            // Any failure here reports back and turns recording Off, rather than spinning on
            // errors or killing the process while the display still says Recording (SC-003).
            try {
                record.startRecording()
                val routed = record.routedDevice
                if (routed != null && !mayRecordFrom(inputKind(routed))) {
                    rerouted.set(true)
                    agent.post { captureFailed("Recording stopped: the phone would not route to the throat mic.") }
                } else if (record.recordingState != AudioRecord.RECORDSTATE_RECORDING) {
                    agent.post { captureFailed("Recording stopped: the microphone would not start.") }
                } else {
                    val frame = ShortArray(FRAME_SAMPLES)
                    while (!Thread.currentThread().isInterrupted) {
                        val n = record.read(frame, 0, FRAME_SAMPLES)
                        if (n < 0) {
                            agent.post { captureFailed("Recording stopped: the microphone returned an error ($n).") }
                            break
                        }
                        if (rerouted.get()) break
                        if (n > 0) t.push(frame.copyOf(n))
                    }
                }
            } catch (e: Exception) {
                agent.post { captureFailed("Recording stopped: ${e.javaClass.simpleName}.") }
            } finally {
                // A listener left behind could turn a later capture Off.
                record.removeOnRoutingChangedListener(onRoute)
                try { record.stop() } catch (_: Exception) {}
                record.release()
            }
        }, "voice-capture").also { it.start() }
        return true
    }

    private fun inputKind(d: AudioDeviceInfo) = when (d.type) {
        AudioDeviceInfo.TYPE_BUILTIN_MIC -> InputKind.BUILT_IN
        AudioDeviceInfo.TYPE_WIRED_HEADSET -> InputKind.WIRED_HEADSET
        else -> InputKind.OTHER
    }

    private fun stopCapture() {
        tee?.close()
        tee = null
        captureThread?.interrupt()
        captureThread?.join(1_000)
        captureThread = null
        if (wakeLock.isHeld) wakeLock.release()
    }

    // --- Notifications ----------------------------------------------------------------------------

    private fun ongoing(title: String, text: String): Notification {
        val toggle = PendingIntent.getService(this, 0,
            Intent(this, CaptureService::class.java).setAction(ACTION_TOGGLE), PendingIntent.FLAG_IMMUTABLE)
        val open = PendingIntent.getActivity(this, 0,
            Intent(this, SettingsActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, "mode")
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle(title)
            .setContentText(text)
            .setOngoing(true)
            .setVisibility(Notification.VISIBILITY_PUBLIC) // visible on the lock screen (FR-003)
            .setContentIntent(open)
            .addAction(Notification.Action.Builder(null, "Toggle", toggle).build())
            .build()
    }

    private fun keptAlert(text: String) = alert(text, NOTE_KEPT)

    private fun alert(text: String, id: Int = NOTE_ALERT) {
        getSystemService(NotificationManager::class.java).notify(id,
            Notification.Builder(this, "alerts")
                .setSmallIcon(android.R.drawable.ic_dialog_alert)
                .setContentTitle("Voice")
                .setContentText(text)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .setAutoCancel(true)
                .build())
    }
}
