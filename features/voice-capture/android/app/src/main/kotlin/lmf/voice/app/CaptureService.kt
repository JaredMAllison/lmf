package lmf.voice.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioDeviceCallback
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
import android.util.Log
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.io.File
import lmf.voice.core.AgentController
import lmf.voice.core.Effect
import lmf.voice.core.EffectSink
import lmf.voice.core.FrameRoute
import lmf.voice.core.FrameTee
import lmf.voice.core.HomeTracker
import lmf.voice.core.InputKind
import lmf.voice.core.MicType
import lmf.voice.core.LiveStatus
import lmf.voice.core.Mode
import lmf.voice.core.ModeDisplay
import lmf.voice.core.ModeState
import lmf.voice.core.frameRoute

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
        const val ACTION_DECLARE = "lmf.voice.DECLARE"
        const val ACTION_PROMPT_DECLARE = "lmf.voice.PROMPT_DECLARE"
        private const val NOTE_ONGOING = 1
        private const val NOTE_ALERT = 2
        private const val NOTE_KEPT = 3 // its own slot, so other alerts can't overwrite it
        private const val NOTE_DECLARE = 4
        private const val TAG = "VoiceDevice"
        private const val REROUTE_GRACE_MS = 1_000L
        private const val TICK_MS = 5_000L
        private const val PROBE_MS = 10_000L
        private const val LIVENESS_MS = 60_000L
        private const val SYNC_MS = 30_000L
        private const val SAMPLE_RATE = 16_000
        private const val FRAME_SAMPLES = 320 // 20 ms
        private const val MIN_FREE_BYTES = 200L * 1024 * 1024
        private const val WAKE_LEASE_MS = 10 * 60_000L
        private const val TEARDOWN_WAIT_MS = 2_000L
        private const val SWITCHED_MIC = "Recording stopped: the phone switched to a different mic."
        private const val ROUTE_UNCONFIRMED = "Recording stopped: the phone never confirmed which mic it was using."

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
    private var captureGen = 0 // agent thread only: which capture a delayed reroute check belongs to
    private var pinnedId: Int? = null // agent thread only: the input the live capture is pinned to
    // Agent thread only. Set by ACTION_STOP and by teardown: no toggle, declare or capture start after it.
    private var stopping = false
    // Agent thread only: the declare prompt is showing, so the same attach doesn't post it twice.
    private var declarePrompted = false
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
        agent.post {
            val external = externalInputPresent()
            Log.i(TAG, "boot: external input present=$external")
            controller = AgentController({ prefs.config() }, HomeTracker(), this, now(), externalAttachedAtBoot = external)
        }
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
                // An input already plugged in at start still needs declaring (FR-017, FR-019). Read
                // from the controller, the one place that knows it is undeclared; the flag stops a
                // second prompt if the device callback's first attach lands too.
                agent.post { controller.state.let { if (it.externalAttached && it.mic == MicType.UNKNOWN) promptDeclare() } }
                // Registered here on the main thread, as onDestroy unregisters, so a registration
                // can't land after the unregister. Callbacks run on the agent. Android calls
                // onAudioDevicesAdded once with every current device; a repeat attach is ignored.
                getSystemService(AudioManager::class.java).registerAudioDeviceCallback(deviceWatch, agent)
            }
            // A button left over from an earlier run must not raise a mode without the foreground
            // service: ignore it and stop again, as for a stale declare.
            ACTION_TOGGLE -> if (started) agent.post { if (!stopping) controller.toggle(now()) } else {
                Log.i(TAG, "toggle ignored: agent not started")
                stopSelf()
            }
            ACTION_DECLARE -> if (started) intent?.let(::declareFrom) else {
                // A prompt left over from an earlier run: the agent isn't running, so declaring
                // here would record without the foreground service. Drop it and stop again.
                Log.i(TAG, "declare ignored: agent not started")
                getSystemService(NotificationManager::class.java).cancel(NOTE_DECLARE)
                stopSelf()
            }
            // The ongoing notification's "Declare mic", for a prompt that was dismissed.
            ACTION_PROMPT_DECLARE -> if (started) agent.post {
                val s = controller.state
                if (!stopping && s.externalAttached && s.mic == MicType.UNKNOWN) promptDeclare(force = true)
            } else {
                Log.i(TAG, "declare prompt ignored: agent not started")
                stopSelf()
            }
            ACTION_STOP -> agent.post {
                // Set first: a toggle or declare queued behind this must not start capture on a
                // service that is going away.
                stopping = true
                if (controller.state.mode != Mode.OFF) controller.select(Mode.OFF, now())
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
            }
        }
        // Not STICKY: if the system kills the agent it must not come back recording (FR-012).
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        getSystemService(AudioManager::class.java).unregisterAudioDeviceCallback(deviceWatch)
        agent.removeCallbacksAndMessages(null)
        getSystemService(NotificationManager::class.java).cancel(NOTE_DECLARE) // nothing left to answer it
        // Capture state belongs to the agent thread, so tear it down there, and mark it stopping
        // so nothing queued can start a capture after this. Bounded, so a stuck agent can't hang
        // the main thread; stopCapture's own join is 1 s.
        val done = CountDownLatch(1)
        val posted = agent.post {
            stopping = true
            stopCapture()
            done.countDown()
        }
        if (!posted || !done.await(TEARDOWN_WAIT_MS, TimeUnit.MILLISECONDS)) {
            Log.w(TAG, "teardown: agent did not finish within $TEARDOWN_WAIT_MS ms")
        }
        if (wakeLock.isHeld) wakeLock.release()
        current = null
        TileService.requestListeningState(this, android.content.ComponentName(this, ModeTileService::class.java))
        thread.quitSafely()
        net.shutdownNow()
        probeNet.shutdownNow()
        super.onDestroy()
    }

    private fun now() = SystemClock.elapsedRealtime() // monotonic, per HomeTracker's contract

    // --- Device watch (US4): runs on the agent thread ---------------------------------------------

    private val deviceWatch = object : AudioDeviceCallback() {
        override fun onAudioDevicesAdded(added: Array<out AudioDeviceInfo>) {
            val inputs = added.filter { it.isSource }
            inputs.forEach { Log.i(TAG, "added: type=${it.type} kind=${inputKind(it)}") }
            if (inputs.any { inputKind(it) == InputKind.EXTERNAL }) controller.attached(now())
        }

        override fun onAudioDevicesRemoved(removed: Array<out AudioDeviceInfo>) {
            removed.filter { it.isSource }.forEach { Log.i(TAG, "removed: id=${it.id} type=${it.type} kind=${inputKind(it)}") }
            val external = externalInputPresent()
            val pinnedGone = pinnedId != null && removed.any { it.id == pinnedId }
            Log.i(TAG, "removed: external still present=$external pinned removed=$pinnedGone")
            // FR-018: the pinned input going counts even if another external input remains.
            // A no-op in the controller if no external input was attached.
            if (pinnedGone || !external) controller.detached(now())
        }
    }

    private fun inputs() = getSystemService(AudioManager::class.java).getDevices(AudioManager.GET_DEVICES_INPUTS)

    private fun externalInputPresent() = inputs().any { inputKind(it) == InputKind.EXTERNAL }

    /** A tap on the declare prompt (FR-019). Only this app can send it: the service is not exported. */
    private fun declareFrom(intent: Intent) {
        val mic = MicType.entries.firstOrNull { it.name == intent.getStringExtra("mic") }
        if (mic == null || mic == MicType.UNKNOWN) return
        val passive = intent.getBooleanExtra("passive", false)
        agent.post {
            if (stopping) return@post
            // The core ignores a declaration while recording. Say so, and keep the prompt so it
            // can be answered after switching Off, rather than dropping the tap silently.
            if (controller.state.mode != Mode.OFF) {
                Log.i(TAG, "declare refused: mode=${controller.state.mode} is running")
                alert("Switch Off first, then declare.")
                return@post
            }
            Log.i(TAG, "declare: mic=$mic passive=$passive")
            controller.declare(mic, passive, now())
            cancelDeclarePrompt()
        }
    }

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
            is Effect.StartCapture -> when {
                // The service is going away: open nothing. Its state goes with it.
                stopping -> Log.i(TAG, "start ignored: stopping")
                !startCapture(effect.mic) -> agent.post { controller.captureFailed(now()) }
            }
            Effect.StopCapture -> stopCapture()
            Effect.SealSegment -> writer.seal() // always after StopCapture, so the capture thread is gone
            Effect.PromptDeclare -> promptDeclare()
            Effect.RevokeIdentity -> cancelDeclarePrompt()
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
        val undeclared = state.externalAttached && state.mic == MicType.UNKNOWN
        nm.notify(NOTE_ONGOING, ongoing(ModeDisplay.title(state), ModeDisplay.detail(state, atHome) + backlog(), declareAction = undeclared))
        TileService.requestListeningState(this, android.content.ComponentName(this, ModeTileService::class.java))
    }

    /** " · 3 waiting to sync · 1 kept aside", so kept segments stay visible, not just alerted once. */
    private fun backlog(): String {
        val waiting = sync.pendingCount()
        val kept = keptAsideIn(File(filesDir, "segments"))
        return (if (waiting > 0) " · $waiting waiting to sync" else "") + (if (kept > 0) " · $kept kept aside" else "")
    }

    /**
     * Capture failed after it started: say so, and go Off so the display matches reality (SC-003).
     * The display's Off says "recording failed"; this alert says why. A no-op in the core if Off.
     */
    private fun captureFailed(message: String) {
        alert(message)
        controller.captureFailed(now())
    }

    // --- Capture --------------------------------------------------------------------------------

    /**
     * Open the mic and start the capture thread. False if the mic could not be opened.
     *
     * Capture follows the declared state (FR-017): pinned to the external input while one is
     * attached, else to the phone's own mic, and the segment is labelled with the declared [mic].
     * Audio is kept only while it is routed to that same device, by id (SC-007).
     */
    private fun startCapture(mic: MicType): Boolean {
        val state = controller.state
        val wanted = if (state.externalAttached) InputKind.EXTERNAL else InputKind.BUILT_IN
        val candidates = inputs().filter { inputKind(it) == wanted }
        // The declaration names one external mic. With two plugged in there is no telling which
        // one it was, so record from neither.
        if (wanted == InputKind.EXTERNAL && candidates.size > 1) {
            Log.i(TAG, "pin: refused, ${candidates.size} external inputs present (ids=${candidates.map { it.id }})")
            alert("Can't record: more than one external mic is plugged in. Unplug one.")
            return false
        }
        val input = candidates.firstOrNull()
        Log.i(TAG, "pin: want=$wanted found id=${input?.id} type=${input?.type} mic=$mic mode=${state.mode}")
        if (input == null) {
            alert("Can't record: the mic is unavailable. Recording is Off.")
            return false
        }
        try {
            writer.open(mic, state.mode, declared = false)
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
        val pin = input.id
        pinnedId = pin
        val gen = ++captureGen
        // Unplugging reroutes a live recording to another mic without asking. The flag stops
        // frames reaching the file at once. The device callback's detach normally follows and
        // turns capture Off with the spec's reason (FR-018); if it hasn't within a second, this
        // capture fails on its own with [message]. Whichever path (listener or frame check) sees
        // it first sets the flag; the delayed check is scheduled once.
        val rerouted = java.util.concurrent.atomic.AtomicBoolean(false)
        val reroute = { message: String ->
            if (rerouted.compareAndSet(false, true)) {
                agent.postDelayed({
                    if (captureGen == gen && captureThread != null) {
                        Log.i(TAG, "reroute: capture still live after ${REROUTE_GRACE_MS} ms, failing it")
                        captureFailed(message)
                    }
                }, REROUTE_GRACE_MS)
            }
        }
        val onRoute = android.media.AudioRouting.OnRoutingChangedListener { r ->
            val routed = r.routedDevice ?: return@OnRoutingChangedListener
            val allowed = routed.id == pin
            Log.i(TAG, "route: id=${routed.id} type=${routed.type} kind=${inputKind(routed)} pinned=$pin allowed=$allowed")
            if (!allowed) reroute(SWITCHED_MIC)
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
                if (frameRoute(pin, routed?.id, framesSoFar = 0, routeSeen = false) != FrameRoute.ALLOWED) {
                    rerouted.set(true)
                    Log.i(TAG, "route at start: id=${routed.id} type=${routed.type} kind=${inputKind(routed)} not pinned $pin")
                    agent.post { captureFailed("Recording stopped: the phone would not route to that mic.") }
                } else if (record.recordingState != AudioRecord.RECORDSTATE_RECORDING) {
                    agent.post { captureFailed("Recording stopped: the microphone would not start.") }
                } else {
                    val frame = ShortArray(FRAME_SAMPLES)
                    var routeSeen = routed != null
                    var frames = 0
                    while (!Thread.currentThread().isInterrupted) {
                        val n = record.read(frame, 0, FRAME_SAMPLES)
                        if (n < 0) {
                            agent.post { captureFailed("Recording stopped: the microphone returned an error ($n).") }
                            break
                        }
                        // The listener runs on the agent, so it can lag the reroute. Check every
                        // frame too, before it is written: no frame from another input reaches
                        // the file, and a route never reported fails closed (SC-007).
                        val cur = record.routedDevice
                        val verdict = frameRoute(pin, cur?.id, frames, routeSeen)
                        if (cur != null) routeSeen = true
                        if (verdict != FrameRoute.ALLOWED) {
                            Log.i(TAG, "frame check: $verdict routed id=${cur?.id}, pinned $pin, frame $frames")
                            reroute(if (verdict == FrameRoute.NEVER_CONFIRMED) ROUTE_UNCONFIRMED else SWITCHED_MIC)
                        }
                        if (rerouted.get()) break
                        if (n > 0) t.push(frame.copyOf(n))
                        frames++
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

    /** Only input devices are passed here (isSource). */
    private fun inputKind(d: AudioDeviceInfo) = when (d.type) {
        AudioDeviceInfo.TYPE_WIRED_HEADSET, AudioDeviceInfo.TYPE_USB_HEADSET, AudioDeviceInfo.TYPE_USB_DEVICE -> InputKind.EXTERNAL
        AudioDeviceInfo.TYPE_BUILTIN_MIC -> InputKind.BUILT_IN
        else -> InputKind.OTHER
    }

    private fun stopCapture() {
        pinnedId = null
        tee?.close()
        tee = null
        captureThread?.interrupt()
        captureThread?.join(1_000)
        captureThread = null
        if (wakeLock.isHeld) wakeLock.release()
    }

    // --- Notifications ----------------------------------------------------------------------------

    /** [declareAction]: an external mic is attached but undeclared, so offer to show the prompt again. */
    private fun ongoing(title: String, text: String, declareAction: Boolean = false): Notification {
        val toggle = PendingIntent.getService(this, 0,
            Intent(this, CaptureService::class.java).setAction(ACTION_TOGGLE), PendingIntent.FLAG_IMMUTABLE)
        val open = PendingIntent.getActivity(this, 0,
            Intent(this, SettingsActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        val builder = Notification.Builder(this, "mode")
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle(title)
            .setContentText(text)
            .setOngoing(true)
            .setVisibility(Notification.VISIBILITY_PUBLIC) // visible on the lock screen (FR-003)
            .setContentIntent(open)
            .addAction(Notification.Action.Builder(null, "Toggle", toggle).build())
        if (declareAction) {
            val prompt = PendingIntent.getService(this, 1,
                Intent(this, CaptureService::class.java).setAction(ACTION_PROMPT_DECLARE), PendingIntent.FLAG_IMMUTABLE)
            builder.addAction(Notification.Action.Builder(null, "Declare mic", prompt).build())
        }
        return builder.build()
    }

    /**
     * "What is it?" for a newly plugged-in input. Recording stays Off until it is answered (FR-019).
     * Agent thread. Posted once per attach unless [force]d by the "Declare mic" action.
     */
    private fun promptDeclare(force: Boolean = false) {
        if (declarePrompted && !force) {
            Log.i(TAG, "prompt: declare already showing")
            return
        }
        declarePrompted = true
        Log.i(TAG, "prompt: declare")
        fun answer(label: String, mic: MicType, passive: Boolean, requestCode: Int): Notification.Action {
            val pi = PendingIntent.getService(this, requestCode,
                Intent(this, CaptureService::class.java).setAction(ACTION_DECLARE)
                    .putExtra("mic", mic.name).putExtra("passive", passive),
                PendingIntent.FLAG_IMMUTABLE)
            return Notification.Action.Builder(null, label, pi).build()
        }
        getSystemService(NotificationManager::class.java).notify(NOTE_DECLARE,
            Notification.Builder(this, "alerts")
                .setSmallIcon(android.R.drawable.ic_btn_speak_now)
                .setContentTitle("Mic plugged in")
                .setContentText("What is it? Recording stays Off until you say.")
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .addAction(answer("Throat mic + Passive", MicType.THROAT, true, 11))
                .addAction(answer("Throat mic", MicType.THROAT, false, 12))
                .addAction(answer("Open mic", MicType.OPEN, false, 13))
                .build())
    }

    /** Agent thread: the prompt is answered or its mic is gone. */
    private fun cancelDeclarePrompt() {
        declarePrompted = false
        getSystemService(NotificationManager::class.java).cancel(NOTE_DECLARE)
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
