package lmf.voice.app

import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import java.net.HttpURLConnection
import java.net.URL

/** Talks to the base. Blocking; call from a worker thread. */
class BaseClient(private val connectivity: ConnectivityManager, private val baseUrl: () -> String, private val token: () -> String) {

    data class Probe(val answered: Boolean, val viaVpn: Boolean, val network: String? = null)

    /**
     * GET /health on the network that is active right now, and report whether that network is a
     * VPN. The probe is bound to that network so the answer and the VPN flag describe the same
     * route (wearable-adr-010).
     */
    fun probe(): Probe {
        val network = connectivity.activeNetwork ?: return Probe(false, false, null)
        val id = network.toString() // the platform's network id: a new id means a different network
        val viaVpn = connectivity.getNetworkCapabilities(network)?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) ?: true
        val base = baseUrl().ifEmpty { return Probe(false, viaVpn, id) }
        return try {
            val conn = network.openConnection(URL("$base/health")) as HttpURLConnection
            conn.connectTimeout = 3_000
            conn.readTimeout = 3_000
            val ok = conn.responseCode == 200 && conn.inputStream.bufferedReader().readText().contains("\"ok\"")
            conn.disconnect()
            Probe(ok, viaVpn, id)
        } catch (e: Exception) {
            Probe(false, viaVpn, id)
        }
    }

    /** POST /liveness. Returns whether the base recorded it. */
    fun liveness(mode: String): Boolean {
        val base = baseUrl().ifEmpty { return false }
        return try {
            val conn = URL("$base/liveness").openConnection() as HttpURLConnection
            conn.requestMethod = "POST"
            conn.connectTimeout = 3_000
            conn.readTimeout = 3_000
            conn.doOutput = true
            conn.setRequestProperty("Authorization", "Bearer ${token()}")
            conn.setRequestProperty("Content-Type", "application/json")
            conn.outputStream.use { it.write("""{"agent": "phone", "mode": "$mode"}""".toByteArray()) }
            val ok = conn.responseCode == 200
            conn.disconnect()
            ok
        } catch (e: Exception) {
            false
        }
    }
}
