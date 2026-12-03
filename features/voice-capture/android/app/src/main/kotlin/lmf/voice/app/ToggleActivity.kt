package lmf.voice.app

import android.app.Activity
import android.content.Intent
import android.os.Bundle

/** No screen: one launch = one toggle. Bind the Samsung side key's double press to this (FR-002). */
class ToggleActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (CaptureService.current == null) {
            startActivity(Intent(this, SettingsActivity::class.java))
        } else {
            CaptureService.send(this, CaptureService.ACTION_TOGGLE)
        }
        finish()
    }
}
