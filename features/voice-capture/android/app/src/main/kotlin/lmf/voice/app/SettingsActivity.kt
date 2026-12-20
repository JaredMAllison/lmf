package lmf.voice.app

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.Switch
import android.widget.TextView
import lmf.voice.core.Quickhacks

/** Configuration and start/stop. Built in code: no layouts, no AndroidX. */
class SettingsActivity : Activity() {
    private lateinit var prefs: Prefs

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = Prefs(this)
        val url = EditText(this).apply { hint = "Base URL, e.g. http://192.0.2.8:7840"; setText(prefs.baseUrl) }
        val token = EditText(this).apply {
            hint = "Base token"
            setText(prefs.token)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
        }
        val cockpitUrl = EditText(this).apply { hint = "Cockpit URL for the day map, e.g. http://192.0.2.8:9100"; setText(prefs.cockpitUrl) }
        val cockpitUser = EditText(this).apply { hint = "Cockpit user"; setText(prefs.cockpitUser) }
        val cockpitPassword = EditText(this).apply {
            hint = "Cockpit password"
            setText(prefs.cockpitPassword)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
        }
        val slot = EditText(this).apply { hint = "Hold runs: " + Quickhacks.names.joinToString(", "); setText(prefs.holdSlot) }
        val passive = Switch(this).apply { text = "Passive enabled (consent obtained)"; isChecked = prefs.passiveEnabled }
        // Per-mic consent (FR-037): Passive runs only on a mic type consented here.
        val consentThroat = Switch(this).apply { text = "Passive allowed on the throat mic"; isChecked = prefs.consentThroat }
        val consentOpen = Switch(this).apply { text = "Passive allowed on an open mic (the phone's or another)"; isChecked = prefs.consentOpen }
        val active = Switch(this).apply { text = "Push-to-talk (spoken commands)"; isChecked = prefs.activeEnabled }
        val status = TextView(this)
        val save = Button(this).apply {
            text = "Save"
            setOnClickListener {
                prefs.baseUrl = url.text.toString()
                prefs.token = token.text.toString()
                prefs.passiveEnabled = passive.isChecked
                prefs.consentThroat = consentThroat.isChecked
                prefs.consentOpen = consentOpen.isChecked
                prefs.activeEnabled = active.isChecked
                prefs.cockpitUrl = cockpitUrl.text.toString()
                prefs.cockpitUser = cockpitUser.text.toString()
                prefs.cockpitPassword = cockpitPassword.text.toString()
                prefs.holdSlot = slot.text.toString()
                // A running agent claims or releases the headset button and shows or hides Speak now.
                if (CaptureService.current != null) CaptureService.send(this@SettingsActivity, CaptureService.ACTION_SETTINGS)
                // An unknown name falls back to map; say so rather than let it look accepted.
                status.text = "Saved. Hold runs: ${Quickhacks.resolve(prefs.holdSlot)}."
            }
        }
        val start = Button(this).apply {
            text = "Start agent"
            setOnClickListener { startAgent(status) }
        }
        val stop = Button(this).apply {
            text = "Stop agent"
            setOnClickListener { CaptureService.send(this@SettingsActivity, CaptureService.ACTION_STOP) }
        }
        setContentView(LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 96, 48, 48)
            listOf(url, token, passive, consentThroat, consentOpen, active, cockpitUrl, cockpitUser, cockpitPassword, slot, save, start, stop, status).forEach(::addView)
        })
    }

    private fun startAgent(status: TextView) {
        val wanted = buildList {
            add(Manifest.permission.RECORD_AUDIO)
            if (Build.VERSION.SDK_INT >= 33) add(Manifest.permission.POST_NOTIFICATIONS)
        }
        val needed = wanted.filter { checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED }
        if (needed.isNotEmpty()) {
            requestPermissions(needed.toTypedArray(), 1)
            status.text = "Grant the permissions, then press Start again."
            return
        }
        // Started from the foreground, as Android requires for a microphone service.
        startForegroundService(Intent(this, CaptureService::class.java).setAction(CaptureService.ACTION_START))
        status.text = "Agent started. It is Off until you toggle it."
    }
}
