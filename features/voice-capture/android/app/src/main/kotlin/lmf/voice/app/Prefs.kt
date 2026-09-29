package lmf.voice.app

import android.content.Context
import lmf.voice.core.Config

/** Instance configuration on the phone. Everything is off until the operator turns it on (FR-016). */
class Prefs(context: Context) {
    private val p = context.getSharedPreferences("voice", Context.MODE_PRIVATE)

    var baseUrl: String
        get() = p.getString("base_url", "") ?: ""
        set(v) = p.edit().putString("base_url", v.trim().trimEnd('/')).apply()

    var token: String
        get() = p.getString("token", "") ?: ""
        set(v) = p.edit().putString("token", v.trim()).apply()

    var passiveEnabled: Boolean
        get() = p.getBoolean("passive_enabled", false)
        set(v) = p.edit().putBoolean("passive_enabled", v).apply()

    fun config() = Config(passiveEnabled = passiveEnabled, activeEnabled = false)
}
