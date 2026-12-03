package lmf.voice.app

import android.content.Context
import lmf.voice.core.MapText

/** The last good brief and verbose map, each with the time the cockpit built it. App-private. */
class MapCache(context: Context) {
    private val p = context.getSharedPreferences("daymap", Context.MODE_PRIVATE)

    fun save(verbose: Boolean, map: MapText) {
        val k = key(verbose)
        p.edit().putString("${k}_text", map.text).putString("${k}_at", map.generatedAt).apply()
    }

    fun load(verbose: Boolean): MapText? {
        val k = key(verbose)
        val text = p.getString("${k}_text", null) ?: return null
        return MapText(text, p.getString("${k}_at", null) ?: "")
    }

    private fun key(verbose: Boolean) = if (verbose) "verbose" else "brief"
}
