package lmf.voice.app

import android.util.Base64
import lmf.voice.core.Fetch
import lmf.voice.core.MapText
import org.json.JSONException
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/** Fetches the day map from the cockpit's /api/map. Blocking; call from a worker thread. */
class MapClient(private val prefs: Prefs) {
    data class Result(val fetch: Fetch, val map: MapText?)

    fun get(verbose: Boolean): Result {
        val base = prefs.cockpitUrl.ifEmpty { return Result(Fetch.UNCONFIGURED, null) }
        val conn = try {
            URL("$base/api/map?detail=${if (verbose) "verbose" else "brief"}").openConnection() as HttpURLConnection
        } catch (e: IOException) {
            return Result(Fetch.UNREACHABLE, null)
        }
        return try {
            conn.connectTimeout = 5_000
            conn.readTimeout = 5_000
            // The login travels only to the configured cockpit, never to wherever it redirects.
            conn.instanceFollowRedirects = false
            if (prefs.cockpitUser.isNotEmpty()) {
                val pair = "${prefs.cockpitUser}:${prefs.cockpitPassword}".toByteArray()
                conn.setRequestProperty("Authorization", "Basic " + Base64.encodeToString(pair, Base64.NO_WRAP))
            }
            when (conn.responseCode) {
                200 -> {
                    val o = JSONObject(conn.inputStream.bufferedReader().readText())
                    Result(Fetch.OK, MapText(o.getString("text"), o.getString("generated_at")))
                }
                401 -> Result(Fetch.REFUSED, null)
                else -> Result(Fetch.UNREACHABLE, null)
            }
        } catch (e: IOException) {
            Result(Fetch.UNREACHABLE, null)
        } catch (e: JSONException) {
            Result(Fetch.UNREACHABLE, null)
        } finally {
            conn.disconnect()
        }
    }
}
