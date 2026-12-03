package lmf.voice.toggle

import android.app.Activity
import android.content.ComponentName
import android.content.Intent
import android.os.Bundle
import android.widget.Toast

/** No screen: forwards one launch to the main app's toggle, then closes. */
class ForwardActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        try {
            startActivity(Intent().setComponent(ComponentName("lmf.voice.app", "lmf.voice.app.ToggleActivity")))
        } catch (e: Exception) {
            Toast.makeText(this, "Voice capture isn't installed.", Toast.LENGTH_SHORT).show()
        }
        finish()
    }
}
