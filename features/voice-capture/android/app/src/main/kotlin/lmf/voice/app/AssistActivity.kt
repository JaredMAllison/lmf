package lmf.voice.app

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.format.DateFormat
import lmf.voice.core.LiveLine
import lmf.voice.core.MapSpeech
import lmf.voice.core.Quickhacks
import lmf.voice.core.TimePhrasing
import java.time.LocalTime
import java.time.ZonedDateTime
import java.util.concurrent.Executors

/**
 * Runs the Quickhack in the hold slot. No screen. Launched by the side-button hold (as the
 * default digital assistant, ACTION_ASSIST) or by the slot tile. It stays open, invisibly, until
 * the answer and any "elaborate" window are over: Android only lets a foreground app use the mic.
 * A second press while it is speaking stops it at once and runs nothing (barge-in).
 */
class AssistActivity : Activity() {
    private val main = Handler(Looper.getMainLooper())
    private val net = Executors.newSingleThreadExecutor()
    private lateinit var prefs: Prefs
    private lateinit var speaker: Speaker
    private lateinit var window: ElaborateWindow
    private lateinit var cache: MapCache
    private var busy = false
    // However the answer ends (or fails to), the invisible activity never outlives 20 s without
    // progress. It measures stalls, not length: a long verbose map keeps re-arming it.
    private val deadline = Runnable { speaker.stop(); window.cancel(); done() }

    private fun rearm() {
        main.removeCallbacks(deadline)
        main.postDelayed(deadline, 20_000)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = Prefs(this)
        speaker = Speaker(this).also { it.onProgress = { if (busy) rearm() } }
        window = ElaborateWindow(this)
        cache = MapCache(this)
        run()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (busy) {
            speaker.stop()
            window.cancel()
            done()
        } else {
            run()
        }
    }

    override fun onDestroy() {
        busy = false // first: an in-flight fetch must not speak once we are gone
        main.removeCallbacksAndMessages(null)
        window.cancel()
        speaker.shutdown()
        net.shutdownNow()
        super.onDestroy()
    }

    private fun run() {
        busy = true
        rearm()
        val live = CaptureService.live(this)
        when (Quickhacks.resolve(prefs.holdSlot)) {
            "time" -> speaker.say(TimePhrasing.say(LocalTime.now(), DateFormat.is24HourFormat(this))) { done() }
            "status" -> speaker.say(LiveLine.status(live)) { done() }
            // The live line waits for the fetch, so a cached map's stamp can lead (MapSpeech).
            else -> map(verbose = false, live = LiveLine.text(live)) { listenForMore() }
        }
    }

    /** Fetch, cache on success, and speak fresh, aged or nothing. */
    private fun map(verbose: Boolean, live: String = "", then: () -> Unit) {
        val client = MapClient(prefs)
        net.execute {
            val r = client.get(verbose)
            if (r.map != null) cache.save(verbose, r.map)
            val words = MapSpeech.words(r.fetch, r.map, cache.load(verbose), ZonedDateTime.now(),
                DateFormat.is24HourFormat(this), verbose, live)
            main.post { if (busy) speaker.say(words) { then() } }
        }
    }

    private fun listenForMore() {
        rearm()
        window.listen(onElaborate = { map(verbose = true) { done() } }, onClosed = { done() })
    }

    private fun done() {
        main.removeCallbacks(deadline)
        busy = false
        finish()
    }
}
