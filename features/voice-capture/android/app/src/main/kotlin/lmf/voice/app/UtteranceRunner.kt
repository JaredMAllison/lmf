package lmf.voice.app

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.os.Handler
import android.text.format.DateFormat
import android.util.Log
import java.io.File
import java.time.LocalTime
import java.time.ZonedDateTime
import java.util.concurrent.Executors
import lmf.voice.core.AgentController
import lmf.voice.core.Followup
import lmf.voice.core.FrameTee
import lmf.voice.core.InboxLine
import lmf.voice.core.Levels
import lmf.voice.core.LiveLine
import lmf.voice.core.LossySubscriber
import lmf.voice.core.MapSpeech
import lmf.voice.core.Mode
import lmf.voice.core.ModeReply
import lmf.voice.core.NextUp
import lmf.voice.core.SendOutcome
import lmf.voice.core.TimePhrasing
import lmf.voice.core.UEffect
import lmf.voice.core.UEvent
import lmf.voice.core.UtteranceGate
import lmf.voice.core.UtteranceRecord
import lmf.voice.core.UtteranceReplies
import lmf.voice.core.UtteranceSession
import lmf.voice.core.Verb

/**
 * The Android side of push-to-talk (FR-014, FR-031): feeds [UtteranceSession] its events and
 * performs its effects. An utterance never changes the standing mode.
 *
 * Threads. Every method and field here belongs to the agent thread, except: the frame sink runs
 * on the frame thread (Passive's drain thread or the utterance's own capture thread), network
 * work runs on [queueNet] / [mapNet], speech on the main thread. Each of those posts back to the
 * agent, carrying the [Utter] it belongs to, and is dropped there if that utterance is no longer
 * the current one, so nothing from an abandoned utterance can act on a later one.
 */
class UtteranceRunner(private val host: Host) {

    /** What the runner needs from the capture service. Called on the agent thread unless noted. */
    interface Host {
        val context: Context
        val agent: Handler
        val main: Handler
        /** Main thread only. */
        val speaker: Speaker
        val prefs: Prefs
        val controller: AgentController
        fun now(): Long
        fun storageOk(): Boolean
        /** Passive's live feed, or null when Passive isn't capturing. */
        fun liveTee(): FrameTee?
        /** Select a mode for the operator; returns the refusal message if the controller refused. */
        fun select(mode: Mode): String?
        /** Keep the CPU awake while an utterance captures with no Passive running; false lets it go. */
        fun awake(on: Boolean)
        fun alert(text: String)
        fun keptAlert(text: String)
        /** The utterance is over: play the silence again, as its reply's speech may have taken the button. */
        fun reclaimButton()
        /** The queue changed: re-show the ongoing notification's backlog. */
        fun refreshOngoing()
    }

    private val segments = File(host.context.filesDir, "segments")
    private val writer = OpusSegmentWriter(segments, onFailure = { msg -> host.agent.post { u?.let { inputLost(it, msg) } } })
    val queue = UtteranceSync(File(host.context.filesDir, "utterances"), File(segments, "quarantine"),
        { host.prefs.baseUrl }, { host.prefs.token })
    // Queue writes and sends on one thread, so an immediate send and a retry pass never race
    // over one file. Map fetches on their own, so a slow retry can't hold up a spoken answer.
    private val queueNet = Executors.newSingleThreadExecutor()
    private val mapNet = Executors.newSingleThreadExecutor()
    private val cache = MapCache(host.context)
    private val audio = host.context.getSystemService(AudioManager::class.java)
    // Media pauses for the utterance and its reply (US6 scenario 5). Passive itself never takes focus (FR-025).
    private val focus = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
        .setAudioAttributes(AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_ASSISTANT)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
            .build())
        .build()

    private var session = UtteranceSession()
    private val followup = Followup()
    private var u: Utter? = null
    private var focusHeld = false
    private var ticking = false
    /** The recognizer most recently closed, so service teardown can finish it on the main thread. */
    @Volatile private var lastRecognizer: UtteranceRecognizer? = null

    /** One utterance's resources. Agent thread, except the recognizer's own threads. */
    private inner class Utter(val id: String, val atWallMs: Long) {
        val rec = UtteranceRecognizer(host.context, host.main) { text -> host.agent.post { heard(this, text) } }
        var inputOpen = false
        /** Set when Off: the utterance's own pinned capture. */
        var capture: PinnedCapture? = null
        /** Set when Passive is running: the live feed and the thread draining it. */
        var tee: FrameTee? = null
        var sub: LossySubscriber? = null
        var drain: Thread? = null
    }

    // --- Entry points (agent thread) --------------------------------------------------------------

    /** A press of the headset button or the notification's Speak (FR-014). */
    fun press() {
        val now = host.now()
        // Barge-in and the second press that ends listening always reach the session, untouched;
        // only a press that would start an utterance is gated, and ticks the controller.
        if (session.phase == UtteranceSession.Phase.IDLE) {
            val storageOk = host.storageOk()
            UtteranceGate.refusal(host.prefs.config(), storageOk)?.let { refusal ->
                Log.i(TAG, "press refused: $refusal")
                host.main.post { host.speaker.say(refusal) }
                return
            }
            // FR-036: a press at home resumes a pending suspension. First, so an utterance opened
            // now draws on the restored Passive rather than opening the mic a second time.
            host.controller.tick(now, storageOk)
        }
        feed(UEvent.Press(now))
    }

    /** Passive's feed is about to close (Off, guard, detach, failure): an utterance drawing on it stops listening. */
    fun liveFeedClosing() {
        u?.takeIf { it.inputOpen && it.tee != null }?.let { inputLost(it, null) }
    }

    /** Passive is about to open the mic: an utterance's own capture gives it up first (one capture per input). */
    fun yieldMic() {
        u?.takeIf { it.inputOpen && it.capture != null }?.let { inputLost(it, null) }
    }

    /** Input devices went away: an utterance pinned to one of them stops listening. */
    fun devicesRemoved(ids: List<Int>) {
        u?.takeIf { it.inputOpen && it.capture?.pin in ids }?.let { inputLost(it, null) }
    }

    /** Stop, teardown: cancel whatever is in progress. Its segment is sealed; nothing is spoken. */
    fun cancel() = abort(say = null)

    /** Main thread, at service teardown, after [cancel] ran on the agent. */
    fun mainTeardown() {
        lastRecognizer?.teardown()
        queueNet.shutdownNow()
        mapNet.shutdownNow()
    }

    /** Main → agent: a spoken item started, so the reply is still moving (re-arms the 20 s stall). */
    fun progress() {
        if (session.phase == UtteranceSession.Phase.RESPONDING) feed(UEvent.Progress(host.now()))
    }

    /** The guard tick: label the utterance segment's media spans (FR-024), as Passive's are. */
    fun observeMedia(playing: Boolean) = writer.observeMedia(playing)

    /** The 30 s sync tick: retry the queue. */
    fun retryQueue() {
        queueNet.execute {
            queue.runOnce(::quarantined)
            host.agent.post { host.refreshOngoing() }
        }
    }

    // --- The session ------------------------------------------------------------------------------

    private fun feed(e: UEvent) {
        for (fx in session.on(e)) {
            val failure = perform(fx)
            if (failure != null) {
                abort(say = failure)
                return
            }
        }
        if (session.phase == UtteranceSession.Phase.IDLE) settle() else ensureTicking()
    }

    /** Returns null, or what to say if the effect could not be performed (only OpenInput can fail). */
    private fun perform(fx: UEffect): String? {
        when (fx) {
            UEffect.OpenInput -> return openInput()
            UEffect.StartRecognizer -> u?.rec?.start()
            UEffect.CloseInput -> closeInput()
            UEffect.FinishRecognizer -> u?.rec?.finish()
            UEffect.CancelRecognizer -> u?.rec?.let(::closeRecognizer)
            is UEffect.Act -> u?.let { act(it, fx.verb) }
            UEffect.Unrecognized -> u?.let(::unrecognized)
            UEffect.StopSpeaking -> host.main.post { host.speaker.stop() }
        }
        return null
    }

    private val tick = object : Runnable {
        override fun run() {
            ticking = false
            if (session.phase != UtteranceSession.Phase.IDLE) feed(UEvent.Tick(host.now()))
        }
    }

    private fun ensureTicking() {
        if (ticking) return
        ticking = true
        host.agent.postDelayed(tick, TICK_MS)
    }

    /**
     * The session is IDLE again: release everything the utterance held. [reclaim]: re-take the
     * headset button after an utterance that ran (not on Stop or teardown, nor when none opened).
     */
    private fun settle(reclaim: Boolean = true) {
        val ran = u != null
        u?.let {
            closeInput()
            closeRecognizer(it.rec)
        }
        u = null
        host.agent.removeCallbacks(tick)
        ticking = false
        if (focusHeld) {
            audio.abandonAudioFocusRequest(focus)
            focusHeld = false
        }
        host.awake(false)
        if (reclaim && ran) host.reclaimButton()
    }

    /** Give up on the utterance now: its audio so far is sealed and kept, nothing more is said but [say]. */
    private fun abort(say: String?) {
        if (session.phase == UtteranceSession.Phase.RESPONDING) host.main.post { host.speaker.stop() }
        session = UtteranceSession()
        settle(reclaim = false)
        if (say != null) host.main.post { host.speaker.say(say) }
    }

    private fun closeRecognizer(rec: UtteranceRecognizer) {
        lastRecognizer = rec
        rec.close()
    }

    // --- Input ------------------------------------------------------------------------------------

    /** OpenInput: a segment of its own (mode Active, declared), fed from Passive or from a pinned capture. */
    private fun openInput(): String? {
        val wall = System.currentTimeMillis()
        val state = host.controller.state
        val tee = host.liveTee()
        // Off: open a capture for the utterance only, pinned exactly as Passive pins (SC-007).
        val prepared = if (tee != null) null else when (val o = PinnedCapture.prepare(host.context, state.externalAttached)) {
            is PinnedCapture.Opening.Refused -> return "Can't listen: ${o.reason}."
            is PinnedCapture.Opening.Ready -> o.prepared
        }
        val id = try {
            writer.open(state.mic, Mode.ACTIVE, declared = true, startWallMs = wall)
        } catch (e: Exception) {
            prepared?.release()
            Log.w(TAG, "utterance: segment could not open (${e.javaClass.simpleName})")
            return "Can't listen: this phone has no usable Opus encoder."
        }
        val utter = Utter(id, wall)
        u = utter
        utter.inputOpen = true
        if (!focusHeld) {
            val granted = audio.requestAudioFocus(focus)
            focusHeld = true
            Log.i(TAG, "focus: requested, result=$granted")
        }
        val sink = sink(utter)
        if (tee != null) {
            val sub = tee.subscribe(TEE_CAPACITY)
            utter.tee = tee
            utter.sub = sub
            utter.drain = Thread({
                try {
                    while (!Thread.currentThread().isInterrupted) {
                        val f = sub.poll()
                        if (f == null) Thread.sleep(DRAIN_IDLE_MS) else sink(f)
                    }
                } catch (_: InterruptedException) {
                }
                // What arrived before the stop still belongs to the utterance.
                while (true) sink(sub.poll() ?: break)
            }, "voice-utterance").also { it.start() }
            Log.i(TAG, "utterance ${utter.id}: listening on Passive's feed")
        } else {
            utter.capture = prepared!!.start(host.agent, sink) { msg -> inputLost(utter, msg) }
            host.awake(true)
            Log.i(TAG, "utterance ${utter.id}: listening on its own capture, pinned ${utter.capture?.pin}")
        }
        return null
    }

    /** Frame thread: every frame goes to the utterance's segment, the session's level, and the recognizer. */
    private fun sink(utter: Utter): (ShortArray) -> Unit = { f ->
        writer.write(f)
        utter.rec.offer(f)
        val db = Levels.dbfs(f)
        val at = host.now()
        host.agent.post { if (utter === u && utter.inputOpen) feed(UEvent.Level(db, at)) }
    }

    /** CloseInput: stop drawing frames and seal the utterance's segment, so it syncs like any other. */
    private fun closeInput() {
        val utter = u ?: return
        if (!utter.inputOpen) return
        utter.inputOpen = false
        utter.capture?.stop()
        utter.drain?.let {
            it.interrupt()
            it.join(1_000)
        }
        utter.sub?.let { sub ->
            utter.tee?.unsubscribe(sub)
            if (sub.dropped > 0) Log.w(TAG, "utterance ${utter.id}: ${sub.dropped} frames lost from Passive's feed")
        }
        try {
            writer.seal()
        } catch (e: Exception) {
            Log.w(TAG, "utterance ${utter.id}: seal failed (${e.javaClass.simpleName})")
            host.keptAlert("Push-to-talk audio ${utter.id} could not be saved: ${e.javaClass.simpleName}.")
        }
        Log.i(TAG, "utterance ${utter.id}: input closed")
    }

    /**
     * The input stopped under the utterance (capture failure, reroute, detach, Passive going Off,
     * Passive starting). What was captured is kept; listening ends as if pressed, so what was
     * heard is still recognized. [message], if any, is alerted.
     */
    private fun inputLost(utter: Utter, message: String?) {
        if (utter !== u || !utter.inputOpen) return
        Log.i(TAG, "utterance ${utter.id}: input lost (${message ?: "feed closed"})")
        if (message != null) host.alert(message)
        if (session.phase == UtteranceSession.Phase.LISTENING) feed(UEvent.Press(host.now())) else closeInput()
    }

    private fun heard(utter: Utter, text: String?) {
        if (utter === u) feed(UEvent.Heard(text, host.now()))
    }

    // --- Replies ----------------------------------------------------------------------------------

    private fun act(utter: Utter, verb: Verb) {
        val now = host.now()
        Log.i(TAG, "utterance ${utter.id}: verb ${verb.javaClass.simpleName}")
        if (verb != Verb.Elaborate) followup.note(verb, now) // any other verb clears what elaborate would expand
        when (verb) {
            is Verb.Capture, is Verb.Query, is Verb.Unmatched -> {
                val line = InboxLine.forVerb(verb, utter.id)
                if (line == null || line.second.isBlank()) return unrecognized(utter)
                val (wire, text) = line
                immediately {
                    val outcome = queueAndSend(utter, wire, text)
                    reply(utter, if (outcome == null) COULD_NOT_QUEUE else UtteranceReplies.afterSend(wire, outcome))
                }
            }
            Verb.Status -> reply(utter, LiveLine.status(CaptureService.live(host.context)))
            Verb.Time -> reply(utter, TimePhrasing.say(LocalTime.now(), DateFormat.is24HourFormat(host.context)))
            Verb.Map -> map(utter, verbose = false)
            Verb.Task -> nextUp(utter, verbose = false)
            Verb.Elaborate -> when (followup.target(now)) {
                Verb.Map -> { followup.note(Verb.Map, now); map(utter, verbose = true) }
                Verb.Task -> { followup.note(Verb.Task, now); nextUp(utter, verbose = true) }
                else -> reply(utter, UtteranceReplies.NOTHING_TO_ELABORATE)
            }
            is Verb.SetMode -> {
                val refusal = host.select(verb.mode)
                // Posted: a capture failure the select caused is queued on the agent already, and
                // the reply must describe the state after it.
                host.agent.post { reply(utter, ModeReply.say(verb.mode, host.controller.state, refusal)) }
            }
        }
    }

    /** Unrecognized: the audio is kept and an inbox line still goes, so the operator can find it. */
    private fun unrecognized(utter: Utter) {
        immediately { queueAndSend(utter, "unrecognized", "") }
        reply(utter, UtteranceReplies.UNRECOGNIZED)
    }

    /** Run [work] on the queue thread ahead of any retry pass: the pass yields between files while it waits. */
    private fun immediately(work: () -> Unit) {
        queue.immediateWaiting.incrementAndGet()
        try {
            queueNet.execute {
                try { work() } finally { queue.immediateWaiting.decrementAndGet() }
            }
        } catch (e: java.util.concurrent.RejectedExecutionException) {
            queue.immediateWaiting.decrementAndGet() // shut down at teardown: the file was never written
        }
    }

    /** Queue thread: written to the queue first (FR-030), then one immediate attempt. Null if it couldn't be queued. */
    private fun queueAndSend(utter: Utter, verb: String, text: String): SendOutcome? {
        val record: UtteranceRecord
        val file = try {
            record = UtteranceRecord(utter.id, utter.atWallMs, verb, text)
            queue.enqueue(record)
        } catch (e: Exception) {
            Log.w(TAG, "utterance ${utter.id}: could not queue (${e.javaClass.simpleName})")
            host.agent.post { host.keptAlert("Utterance ${utter.id} could not be saved for the inbox.") }
            return null
        }
        val outcome = queue.send(file, ::quarantined)
        Log.i(TAG, "utterance ${record.id}: ${record.verb} sent, $outcome")
        host.agent.post { host.refreshOngoing() }
        return outcome
    }

    private fun quarantined(id: String, reason: String) {
        host.agent.post { host.keptAlert("Utterance $id kept aside on the phone: $reason") }
    }

    /** The brief or verbose map, exactly as the side-button hold speaks it (AssistActivity). */
    private fun map(utter: Utter, verbose: Boolean) {
        val live = if (verbose) "" else LiveLine.text(CaptureService.live(host.context))
        val client = MapClient(host.prefs)
        mapNet.execute {
            val r = client.get(verbose)
            if (r.map != null) cache.save(verbose, r.map)
            reply(utter, MapSpeech.words(r.fetch, r.map, cache.load(verbose), ZonedDateTime.now(),
                DateFormat.is24HourFormat(host.context), verbose, live))
        }
    }

    /** The `next_up` section of the same `/api/map` response. */
    private fun nextUp(utter: Utter, verbose: Boolean) {
        val client = MapClient(host.prefs)
        mapNet.execute {
            val r = client.get(verbose)
            if (r.map != null) cache.save(verbose, r.map)
            reply(utter, NextUp.words(r.fetch, r.sections))
        }
    }

    /**
     * Any thread: speak [words] if [utter] is still the one responding, then tell the session.
     * The check runs on the agent and the speech is posted to main after it, so a barge-in's
     * stop (posted later) always lands after this say and silences it.
     */
    private fun reply(utter: Utter, words: String) {
        host.agent.post {
            if (utter !== u || session.phase != UtteranceSession.Phase.RESPONDING) return@post
            host.main.post {
                host.speaker.say(words) { host.agent.post { if (utter === u) feed(UEvent.Spoken(host.now())) } }
            }
        }
    }

    private companion object {
        const val TAG = "VoicePtt"
        const val TICK_MS = 250L
        const val TEE_CAPACITY = 1_600 // frames: more than the 30 s cap
        const val DRAIN_IDLE_MS = 10L
        const val COULD_NOT_QUEUE = "Couldn't save that on the phone."
    }
}
