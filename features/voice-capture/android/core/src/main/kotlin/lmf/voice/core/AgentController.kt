package lmf.voice.core

/** Where the controller's effects go. The Android service implements this. */
interface EffectSink {
    fun perform(effect: Effect)

    /** Called after every step, so the notification and tile always show the current state. */
    fun stateChanged(state: ModeState, atHome: Boolean)
}

/**
 * Drives the mode machine from the platform's events. Pure: no clock, no threads, no Android.
 *
 * Not thread-safe by design. The service calls it from one thread only, and posts probe
 * results and button presses onto that thread.
 */
class AgentController(
    private val config: () -> Config,
    private val home: HomeTracker,
    private val sink: EffectSink,
    nowMs: Long,
    externalAttachedAtBoot: Boolean = false,
) {
    var state: ModeState = ModeMachine.boot(nowMs, externalAttachedAtBoot)
        private set
    private var storageOk = true

    fun toggle(nowMs: Long) = apply(Input.Toggle(nowMs), nowMs)

    fun select(mode: Mode, nowMs: Long) = apply(Input.Select(mode, nowMs), nowMs)

    /** An external audio input appeared (FR-017). */
    fun attached(nowMs: Long) = apply(Input.Attached(nowMs), nowMs)

    /** The external audio input went away (FR-018). */
    fun detached(nowMs: Long) = apply(Input.Detached(nowMs), nowMs)

    /** The operator says what the attached input is, optionally starting Passive in the same action (FR-019). */
    fun declare(mic: MicType, andPassive: Boolean, nowMs: Long) = apply(Input.Declare(mic, andPassive, nowMs), nowMs)

    /** The platform could not open or keep the mic (SC-003); it has already alerted why. */
    fun captureFailed(nowMs: Long) = apply(Input.CaptureFailed(nowMs), nowMs)

    /** The periodic guard check. The service calls it every 5 s. */
    fun tick(nowMs: Long, storageOk: Boolean) {
        this.storageOk = storageOk
        apply(Input.Tick(nowMs), nowMs)
    }

    /** A probe of the base finished. Only an answer over a non-VPN network counts as home. */
    fun probeResult(answered: Boolean, viaVpn: Boolean, atMs: Long) {
        if (answered) home.baseAnswered(atMs, viaVpn)
    }

    fun atHome(nowMs: Long) = home.atHome(nowMs)

    private fun apply(input: Input, nowMs: Long) {
        val atHome = home.atHome(nowMs)
        val t = ModeMachine.step(state, input, Conditions(atHome, storageOk), config())
        state = t.state
        t.effects.forEach(sink::perform)
        sink.stateChanged(state, atHome)
    }
}
