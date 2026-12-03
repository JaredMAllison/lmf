package lmf.voice.app

import android.annotation.SuppressLint
import android.app.PendingIntent
import android.content.Intent
import android.os.Build
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import lmf.voice.core.Mode
import lmf.voice.core.ModeDisplay

/** Quick-settings tile: one tap toggles Off <-> Passive (FR-002), and it shows the mode (FR-003). */
class ModeTileService : TileService() {
    override fun onStartListening() = refresh()

    // Below API 34 the Intent overload is the only way to open the app from a tile, and
    // wearable-adr-009 keeps minSdk 31. The PendingIntent overload is used wherever it exists.
    @SuppressLint("StartActivityAndCollapseDeprecated")
    override fun onClick() {
        if (CaptureService.current == null) {
            // Not running: open the app to start it. A microphone service can't start from here.
            val intent = Intent(this, SettingsActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            if (Build.VERSION.SDK_INT >= 34) {
                startActivityAndCollapse(PendingIntent.getActivity(this, 0, intent, PendingIntent.FLAG_IMMUTABLE))
            } else {
                @Suppress("DEPRECATION")
                startActivityAndCollapse(intent)
            }
            return
        }
        CaptureService.send(this, CaptureService.ACTION_TOGGLE)
    }

    private fun refresh() {
        val tile = qsTile ?: return
        val s = CaptureService.current
        tile.state = when {
            s == null -> Tile.STATE_UNAVAILABLE
            s.mode == Mode.OFF -> Tile.STATE_INACTIVE
            else -> Tile.STATE_ACTIVE
        }
        tile.label = if (s == null) "Voice: not running" else ModeDisplay.title(s)
        tile.updateTile()
    }
}
