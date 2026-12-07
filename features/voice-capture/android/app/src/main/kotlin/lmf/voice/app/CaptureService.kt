package lmf.voice.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioAttributes
import android.media.AudioDeviceCallback
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioTrack
import android.media.session.MediaSession
import android.media.session.PlaybackState
import android.net.ConnectivityManager
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.service.quicksettings.TileService
import android.util.Log
import android.view.KeyEvent
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.io.File
import lmf.voice.core.AgentController
import lmf.voice.core.BaseWatch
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
        /** The ongoing notification's Speak: one push-to-talk press (FR-014). */
        const val ACTION_UTTER = "lmf.voice.UTTER"
        /** Settings were saved: re-read what push-to-talk claims (FR-016) and refresh the notification. */
        const val ACTION_SETTINGS = "lmf.voice.SETTINGS"
        private const val NOTE_ONGOING = 1
        private const val NOTE_ALERT = 2
        private const val NOTE_KEPT = 3 // its own slot, so other alerts can't overwrite it
        private const val NOTE_DECLARE = 4
        private const val TAG = "VoiceDevice"
        private const val PTT = "VoicePtt" // push-to-talk presses, logged for the device check (plan 7, Task 7)
        private const val TICK_MS = 5_000L
        private const val PROBE_MS = 10_000L
        private const val LIVENESS_MS = 60_000L
        private const val SYNC_MS = 30_000L
        private const val MIN_FREE_BYTES = 200L * 1024 * 1024
        private const val WAKE_LEASE_MS = 10 * 60_000L
        private const val TEARDOWN_WAIT_MS = 2_000L
        private const val SILENCE_MS = 200 // the silent track that makes this the media-button session
        // A media flip seen this soon after our own silent track may be that track: don't count it.
        private const val OWN_TRACK_QUIET_MS = 1_500L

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
    private var tee: FrameTee? = null // agent thread only: Passive's live feed
    private var capture: PinnedCapture? = null // agent thread only: Passive's capture, pinned to one input
    // Agent thread only: the controller's last refusal, read back by a mode change spoken as a command.
    private var refusal: String? = null
    private val main = Handler(Looper.getMainLooper())
    private lateinit var speaker: Speaker // main thread only
    private val baseWatch = BaseWatch() // agent thread only
    private lateinit var mediaSession: MediaSession // main thread only
    private var silentTrack: AudioTrack? = null // main thread only
    private var buttonReleased = false // main thread only: the MediaSession is gone (teardown)
    @Volatile private var lastClaimMs = 0L // written on main, read by the agent's tick
    private var mediaPlaying = false // agent thread only: another app playing, as of the last counted tick
    private lateinit var utterances: UtteranceRunner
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
        speaker = Speaker(this)
        utterances = UtteranceRunner(utteranceHost)
        speaker.onProgress = { agent.post { utterances.progress() } } // each spoken item re-arms the reply's stall clock
        mediaSession = headsetButton()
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
                syncHeadsetButton()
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
            ACTION_SETTINGS -> if (started) {
                syncHeadsetButton()
                agent.post { controller.let { stateChanged(it.state, it.atHome(now())) } } // the Speak action follows the switch
            } else {
                stopSelf()
            }
            ACTION_UTTER -> if (started) {
                Log.i(PTT, "press: notification Speak")
                utter()
            } else {
                Log.i(PTT, "press ignored: agent not started")
                stopSelf()
            }
            ACTION_STOP -> agent.post {
                // Set first: a toggle or declare queued behind this must not start capture on a
                // service that is going away.
                stopping = true
                utterances.cancel()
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
            utterances.cancel() // an utterance in progress: segment sealed, recognizer gone, focus given back
            stopCapture()
            done.countDown()
        }
        if (!posted || !done.await(TEARDOWN_WAIT_MS, TimeUnit.MILLISECONDS)) {
            Log.w(TAG, "teardown: agent did not finish within $TEARDOWN_WAIT_MS ms")
        }
        buttonReleased = true
        mediaSession.release()
        silentTrack?.release()
        silentTrack = null
        utterances.mainTeardown()
        speaker.shutdown()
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
            val pin = capture?.pin
            val pinnedGone = pin != null && removed.any { it.id == pin }
            utterances.devicesRemoved(removed.map { it.id })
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
            utterances.observeMedia(playing)
            mediaFlip(playing)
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
                agent.post {
                    controller.probeResult(p.answered, p.viaVpn, at)
                    // One line in the ear when the base stops answering on the same network, one when
                    // it's back. Only while a mode is on: Off may mean the earpiece is out, and the
                    // hosts' text alert still covers that case.
                    baseWatch.observe(p.answered, p.network, p.viaVpn, at)?.let { line ->
                        if (controller.state.mode != Mode.OFF) main.post { speaker.say(line) } // Speaker is main-thread only
                    }
                }
            }
            agent.postDelayed(this, PROBE_MS)
        }
    }

    private val syncLoop = object : Runnable {
        override fun run() {
            net.execute { sync.runOnce { id, reason -> agent.post { keptAlert("Segment $id kept on the phone: $reason") } } }
            utterances.retryQueue()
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
            is Effect.Refused -> {
                refusal = effect.message
                alert(effect.message)
            }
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

    /** " · 3 waiting to sync · 1 utterance waiting to send · 1 kept aside", so kept segments stay visible, not just alerted once. */
    private fun backlog(): String {
        val waiting = sync.pendingCount()
        val utterancesWaiting = utterances.queue.pendingCount()
        val kept = keptAsideIn(File(filesDir, "segments"))
        return (if (waiting > 0) " · $waiting waiting to sync" else "") +
            (if (utterancesWaiting > 0) " · $utterancesWaiting ${if (utterancesWaiting == 1) "utterance" else "utterances"} waiting to send" else "") +
            (if (kept > 0) " · $kept kept aside" else "")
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
     * Audio is kept only while it is routed to that same device, by id (SC-007; PinnedCapture).
     */
    private fun startCapture(mic: MicType): Boolean {
        val state = controller.state
        utterances.yieldMic() // an utterance's own capture gives the input up first: one capture per input
        val prepared = when (val o = PinnedCapture.prepare(this, state.externalAttached)) {
            is PinnedCapture.Opening.Refused -> {
                alert("Can't record: ${o.reason}. Recording is Off.")
                return false
            }
            is PinnedCapture.Opening.Ready -> o.prepared
        }
        Log.i(TAG, "capture: mic=$mic mode=${state.mode}")
        try {
            writer.open(mic, state.mode, declared = false)
        } catch (e: Exception) {
            prepared.release()
            alert("Can't record: this phone has no usable Opus encoder (${e.javaClass.simpleName}). Recording is Off.")
            return false
        }
        val t = FrameTee(writer::write)
        tee = t
        wakeLock.acquire(WAKE_LEASE_MS)
        // Any failure turns recording Off, rather than letting the display claim it (SC-003).
        capture = prepared.start(agent, onFrame = t::push, onFailed = ::captureFailed)
        return true
    }

    private fun inputKind(d: AudioDeviceInfo) = PinnedCapture.inputKind(d)

    private fun stopCapture() {
        utterances.liveFeedClosing() // first: an utterance drawing on this feed stops listening, keeping what it has
        tee?.close()
        tee = null
        capture?.stop()
        capture = null
        if (wakeLock.isHeld) wakeLock.release()
    }

    // --- Push-to-talk (FR-014) ----------------------------------------------------------------------

    /** Either trigger: one press, on the agent thread. A press with no agent running is dropped. */
    private fun utter() {
        if (!started) {
            Log.i(PTT, "press ignored: agent not started")
            return
        }
        agent.post { if (!stopping) utterances.press() }
    }

    /**
     * The headset button (FR-014). Android gives media buttons to the session that most recently
     * played audio, so this claims "playing" and [claimMediaButtons] plays a moment of silence.
     * Created inactive: it claims the button only while push-to-talk is enabled ([syncHeadsetButton]).
     * ⚠️ Delivery on the phone is unverified (plan 7, Task 7): every button event is logged under `VoicePtt`.
     */
    private fun headsetButton() = MediaSession(this, "lmf.voice.ptt").apply {
        setCallback(object : MediaSession.Callback() {
            override fun onMediaButtonEvent(mediaButtonIntent: Intent): Boolean {
                val key = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    mediaButtonIntent.getParcelableExtra(Intent.EXTRA_KEY_EVENT, KeyEvent::class.java)
                } else {
                    @Suppress("DEPRECATION") mediaButtonIntent.getParcelableExtra(Intent.EXTRA_KEY_EVENT)
                }
                Log.i(PTT, "media button: key=${key?.keyCode} action=${key?.action} repeat=${key?.repeatCount}")
                if (key == null || (key.keyCode != KeyEvent.KEYCODE_HEADSETHOOK && key.keyCode != KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE)) {
                    return super.onMediaButtonEvent(mediaButtonIntent)
                }
                // A press is down then up: act once, on the up of a plain press (T0). Consume both.
                if (key.action == KeyEvent.ACTION_UP && key.repeatCount == 0) {
                    Log.i(PTT, "press: headset button")
                    utter()
                }
                return true
            }
        }, main)
        setPlaybackState(PlaybackState.Builder()
            .setState(PlaybackState.STATE_PLAYING, 0, 1f)
            .setActions(PlaybackState.ACTION_PLAY_PAUSE)
            .build())
        isActive = false
    }

    /**
     * Main thread. The button is claimed only while the agent runs with push-to-talk enabled
     * (FR-016): turning it on activates the session and plays the silence, turning it off
     * deactivates it, so the button goes back to whatever media app had it.
     */
    private fun syncHeadsetButton() {
        val on = started && prefs.activeEnabled
        if (on == mediaSession.isActive) return
        mediaSession.isActive = on
        Log.i(PTT, "media session: ${if (on) "active" else "inactive"}")
        if (on) claimMediaButtons("enabled")
    }

    /**
     * Agent thread, from the 5 s tick. Android gives the button to the app that most recently
     * STARTED playing, so another app's media starting (or stopping, after it took the button)
     * means re-claiming. A flip right after our own silent track is ignored: it may be ours.
     */
    private fun mediaFlip(playing: Boolean) {
        if (playing == mediaPlaying) return
        if (now() - lastClaimMs < OWN_TRACK_QUIET_MS) return
        mediaPlaying = playing
        main.post { claimMediaButtons(if (playing) "other media started" else "other media stopped") }
    }

    /**
     * Main thread: a moment of silent playback, so this becomes the media-button session again.
     * Only while the session is active (agent running, push-to-talk enabled: FR-016). Logged
     * under `VoicePtt` with [reason], for the device check.
     */
    private fun claimMediaButtons(reason: String) {
        if (buttonReleased || !mediaSession.isActive) return
        silentTrack?.release()
        silentTrack = null
        lastClaimMs = now()
        try {
            val samples = 16_000 * SILENCE_MS / 1000
            val track = AudioTrack.Builder()
                .setAudioAttributes(AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build())
                .setAudioFormat(AudioFormat.Builder()
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setSampleRate(16_000)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                    .build())
                .setTransferMode(AudioTrack.MODE_STATIC)
                .setBufferSizeInBytes(samples * 2)
                .build()
            track.write(ShortArray(samples), 0, samples)
            track.play()
            silentTrack = track
            main.postDelayed({ if (silentTrack === track) { track.release(); silentTrack = null } }, 2L * SILENCE_MS + 500)
            Log.i(PTT, "media session: claimed ($reason)")
        } catch (e: Exception) {
            Log.w(PTT, "media session: silent track failed (${e.javaClass.simpleName})")
        }
    }

    /** What the utterance runner uses of this service. Agent thread unless the runner's KDoc says otherwise. */
    private val utteranceHost = object : UtteranceRunner.Host {
        override val context: Context get() = this@CaptureService
        override val agent: Handler get() = this@CaptureService.agent
        override val main: Handler get() = this@CaptureService.main
        override val speaker: Speaker get() = this@CaptureService.speaker
        override val prefs: Prefs get() = this@CaptureService.prefs
        override val controller: AgentController get() = this@CaptureService.controller
        override fun now() = this@CaptureService.now()
        override fun storageOk() = filesDir.usableSpace > MIN_FREE_BYTES
        override fun liveTee(): FrameTee? = tee
        override fun select(mode: Mode): String? {
            refusal = null
            controller.select(mode, now())
            return refusal.also { refusal = null }
        }
        override fun awake(on: Boolean) {
            if (on) wakeLock.acquire(WAKE_LEASE_MS)
            else if (controller.state.mode == Mode.OFF && wakeLock.isHeld) wakeLock.release() // Passive keeps its own lease
        }
        override fun alert(text: String) = this@CaptureService.alert(text)
        override fun keptAlert(text: String) = this@CaptureService.keptAlert(text)
        override fun reclaimButton() { main.post { claimMediaButtons("utterance done") } }
        override fun refreshOngoing() = controller.let { stateChanged(it.state, it.atHome(now())) }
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
        if (prefs.activeEnabled) {
            val speak = PendingIntent.getService(this, 2,
                Intent(this, CaptureService::class.java).setAction(ACTION_UTTER), PendingIntent.FLAG_IMMUTABLE)
            builder.addAction(Notification.Action.Builder(null, "Speak", speak).build())
        }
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
