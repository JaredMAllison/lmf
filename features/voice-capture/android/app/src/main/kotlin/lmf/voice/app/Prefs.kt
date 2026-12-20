package lmf.voice.app

import android.content.Context
import lmf.voice.core.Config
import lmf.voice.core.MicType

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

    /** Push-to-talk spoken commands (FR-014, FR-016): off until the operator turns it on. */
    var activeEnabled: Boolean
        get() = p.getBoolean("active_enabled", false)
        set(v) = p.edit().putBoolean("active_enabled", v).apply()

    /** The cockpit serving the day map, e.g. http://192.0.2.8:9100, and its basic-auth login. */
    var cockpitUrl: String
        get() = p.getString("cockpit_url", "") ?: ""
        set(v) = p.edit().putString("cockpit_url", v.trim().trimEnd('/')).apply()

    var cockpitUser: String
        get() = p.getString("cockpit_user", "") ?: ""
        set(v) = p.edit().putString("cockpit_user", v.trim()).apply()

    var cockpitPassword: String
        get() = p.getString("cockpit_password", "") ?: ""
        set(v) = p.edit().putString("cockpit_password", v).apply()

    /** Which Quickhack the side-button hold runs (see core Quickhacks). */
    var holdSlot: String
        get() = p.getString("hold_slot", "map") ?: "map"
        set(v) = p.edit().putString("hold_slot", v.trim().lowercase()).apply()

    /** Per-mic consent: which mic types Passive may run on (FR-037). */
    var consentThroat: Boolean
        get() = p.getBoolean("consent_throat", false)
        set(v) = p.edit().putBoolean("consent_throat", v).apply()

    var consentOpen: Boolean
        get() = p.getBoolean("consent_open", false)
        set(v) = p.edit().putBoolean("consent_open", v).apply()

    fun config() = Config(
        passiveEnabled = passiveEnabled,
        activeEnabled = activeEnabled,
        consentedMics = buildSet {
            if (consentThroat) add(MicType.THROAT)
            if (consentOpen) add(MicType.OPEN)
        },
    )
}
