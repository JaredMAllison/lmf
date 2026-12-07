package lmf.voice.core

/**
 * Decides when to say, out loud, that the base stopped answering, and when it is back.
 *
 * The base alone can't tell "base down" from "I left the house" (see ModeMachine), so this only
 * speaks when the phone stayed on the network it last heard the base from, not via a VPN. Leaving
 * that network, or any VPN probe, forgets everything silently: that is "away", not "down".
 *
 * Feed every probe in time order from one thread. Returns the line to speak, or null.
 */
class BaseWatch(
    private val downAfterMs: Long = 180_000,
    private val downLine: String = DOWN,
    private val backLine: String = BACK,
) {
    private var homeNetwork: String? = null // network of the last answer
    private var failingSince: Long? = null
    private var spoken = false

    fun observe(answered: Boolean, network: String?, viaVpn: Boolean, atMs: Long): String? {
        if (viaVpn || network == null) return forget()
        if (answered) {
            val line = if (spoken && network == homeNetwork) backLine else null
            homeNetwork = network
            failingSince = null
            spoken = false
            return line
        }
        if (homeNetwork == null) return null
        if (network != homeNetwork) return forget()
        val since = failingSince ?: atMs.also { failingSince = it }
        if (!spoken && atMs - since >= downAfterMs) {
            spoken = true
            return downLine
        }
        return null
    }

    private fun forget(): String? {
        homeNetwork = null
        failingSince = null
        spoken = false
        return null
    }

    companion object {
        const val DOWN = "The base isn't answering."
        const val BACK = "The base is back."
    }
}
