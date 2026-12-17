package com.garlicqueue.consoleoracle

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.Inet4Address
import java.net.InetSocketAddress
import java.net.NetworkInterface
import java.net.Socket
import java.net.URL

enum class TargetKind(val label: String) {
    PS4("PS4"),
    PS3("PS3"),
    XBOX("Xbox"),
    XBOX360("Xbox 360"),
    LOCAL_LLM("Local LLM")
}

data class DiscoveredNode(
    val host: String,
    val port: Int,
    val kind: TargetKind,
    val detail: String,
    val online: Boolean = true
)

object ConsoleDiscovery {
    private val probePorts = listOf(
        8080,  // PS4 Garlic-LLM / llama.cpp / PS3 & X360 Console Oracle
        8081,  // Secondary Console Oracle
        9931,  // llama-server default port
        1234,  // LM Studio
        11434, // Ollama
        8000,  // vLLM / OpenAI-compat
        80,    // PS3 webMAN MOD (/cpursx.ps3) / Original Xbox HTTP
        2121,  // PS4 GoldHEN FTP
        9999,  // Xbox 360 Aurora Nova HTTP
        21     // Console FTP (PS3 / Xbox / Xbox 360)
    )

    fun localSubnetPrefixes(): List<String> {
        val prefixes = linkedSetOf<String>()
        val interfaces = NetworkInterface.getNetworkInterfaces() ?: return emptyList()
        for (iface in interfaces) {
            if (!iface.isUp || iface.isLoopback) continue
            for (addr in iface.inetAddresses) {
                if (addr is Inet4Address && !addr.isLoopbackAddress) {
                    val parts = addr.hostAddress?.split(".") ?: continue
                    if (parts.size == 4) {
                        prefixes.add("${parts[0]}.${parts[1]}.${parts[2]}")
                    }
                }
            }
        }
        return prefixes.toList()
    }

    fun activeInterfacesSummary(): String {
        val out = mutableListOf<String>()
        val interfaces = NetworkInterface.getNetworkInterfaces() ?: return "none"
        for (iface in interfaces) {
            if (!iface.isUp || iface.isLoopback) continue
            for (addr in iface.inetAddresses) {
                if (addr is Inet4Address && !addr.isLoopbackAddress) {
                    out.add("${iface.name}=${addr.hostAddress}")
                }
            }
        }
        return if (out.isEmpty()) "none" else out.joinToString(", ")
    }

    suspend fun scanLan(
        subnetPrefixes: List<String> = localSubnetPrefixes(),
        oracleApiKey: String? = null,
        timeoutMs: Int = 220
    ): List<DiscoveredNode> = withContext(Dispatchers.IO) {
        if (subnetPrefixes.isEmpty()) return@withContext emptyList()
        val semaphore = Semaphore(48)
        coroutineScope {
            val jobs = subnetPrefixes.flatMap { prefix ->
                (1..254).map { lastOctet ->
                    async {
                        semaphore.withPermit {
                            probeHost("$prefix.$lastOctet", oracleApiKey, timeoutMs)
                        }
                    }
                }
            }
            jobs.awaitAll().flatten().sortedWith(compareBy({ it.kind.ordinal }, { it.host }, { it.port }))
        }
    }

    fun probeHost(host: String, oracleApiKey: String? = null, timeoutMs: Int = 250): List<DiscoveredNode> {
        val openPorts = probePorts.filter { isPortOpen(host, it, timeoutMs) }
        if (openPorts.isEmpty()) return emptyList()
        val hasPs4Ftp = 2121 in openPorts
        return openPorts.map { port ->
            val (kind, detail) = identifyService(host, port, hasPs4Ftp, oracleApiKey, timeoutMs)
            DiscoveredNode(host = host, port = port, kind = kind, detail = detail)
        }
    }

    private fun isPortOpen(host: String, port: Int, timeoutMs: Int): Boolean {
        return try {
            Socket().use { socket ->
                socket.connect(InetSocketAddress(host, port), timeoutMs)
                true
            }
        } catch (_: Exception) {
            false
        }
    }

    private fun identifyService(
        host: String,
        port: Int,
        hasPs4Ftp: Boolean,
        oracleApiKey: String?,
        timeoutMs: Int
    ): Pair<TargetKind, String> {
        when (port) {
            8080, 8081 -> {
                // Probe unauthenticated GET / first so we NEVER trigger 401/429 auth lockout on Console Oracle
                val root = httpGet("http://$host:$port/", timeoutMs)
                if (root != null && root.contains("Oracle", ignoreCase = true)) {
                    val key = oracleApiKey?.trim().orEmpty()
                    if (key.isNotEmpty()) {
                        val statusJson = httpGet("http://$host:$port/api/status", timeoutMs, mapOf("X-API-Key" to key))
                        if (statusJson != null) {
                            return parseOracleStatus(statusJson)
                        }
                    }
                    val kind = when {
                        root.contains("Xbox 360", ignoreCase = true) || root.contains("x360", ignoreCase = true) -> TargetKind.XBOX360
                        else -> TargetKind.PS3
                    }
                    return kind to "Console Oracle (unauth)"
                }
                val model = fetchFirstModelName(host, port, timeoutMs)
                if (model != null) {
                    val kind = if (port == 8080 && hasPs4Ftp) TargetKind.PS4 else TargetKind.LOCAL_LLM
                    return kind to "LLM: $model"
                }
                val health = httpGet("http://$host:$port/health", timeoutMs)
                if (health != null) {
                    val kind = if (port == 8080 && hasPs4Ftp) TargetKind.PS4 else TargetKind.LOCAL_LLM
                    return kind to "LLM /health OK"
                }
                return TargetKind.LOCAL_LLM to "HTTP :$port"
            }
            9931, 1234, 11434, 8000 -> {
                val model = fetchFirstModelName(host, port, timeoutMs)
                val label = when (port) {
                    9931 -> "llama-server"
                    1234 -> "LM Studio"
                    11434 -> "Ollama"
                    else -> "OpenAI API"
                }
                return TargetKind.LOCAL_LLM to if (model != null) "$label ($model)" else label
            }
            80 -> {
                val cpursx = httpGet("http://$host/cpursx.ps3", timeoutMs)
                if (cpursx != null && (cpursx.contains("CPU", ignoreCase = true) || cpursx.contains("RSX", ignoreCase = true))) {
                    val temps = extractPs3Temps(cpursx)
                    return TargetKind.PS3 to if (temps != null) "webMAN MOD ($temps)" else "webMAN MOD"
                }
                val root = httpGet("http://$host/", timeoutMs)
                if (root != null) {
                    if (root.contains("webMAN", ignoreCase = true) || root.contains("PS3", ignoreCase = true)) {
                        return TargetKind.PS3 to "webMAN MOD"
                    }
                    if (root.contains("Xbox", ignoreCase = true) || root.contains("XBMC", ignoreCase = true)) {
                        return TargetKind.XBOX to "Xbox HTTP"
                    }
                }
                return TargetKind.PS3 to "HTTP :80"
            }
            2121 -> return TargetKind.PS4 to "GoldHEN FTP"
            9999 -> return TargetKind.XBOX360 to "Aurora Nova HTTP"
            21 -> return TargetKind.XBOX360 to "Console FTP (PS3/Xbox/X360)"
            else -> return TargetKind.LOCAL_LLM to "Open port $port"
        }
    }

    private fun parseOracleStatus(rawJson: String): Pair<TargetKind, String> {
        return try {
            val obj = JSONObject(rawJson)
            val oracle = obj.optJSONObject("oracle")
            val target = oracle?.optString("target", "").orEmpty().lowercase()
            val kind = if ("x360" in target || "xbox" in target) TargetKind.XBOX360 else TargetKind.PS3
            val reqs = obj.optInt("requests", 0)
            val last = obj.optString("last_status", "").ifBlank { "ready" }
            kind to "Oracle ($reqs reqs, $last)"
        } catch (_: Exception) {
            TargetKind.PS3 to "Console Oracle"
        }
    }

    private fun fetchFirstModelName(host: String, port: Int, timeoutMs: Int): String? {
        val body = httpGet("http://$host:$port/v1/models", timeoutMs) ?: return null
        return try {
            val data = JSONObject(body).optJSONArray("data") ?: return null
            if (data.length() > 0) data.getJSONObject(0).optString("id").ifBlank { null } else null
        } catch (_: Exception) {
            null
        }
    }

    private fun extractPs3Temps(html: String): String? {
        val cpuMatch = Regex("CPU[:\\s]+(\\d+°?C)", RegexOption.IGNORE_CASE).find(html)
        val rsxMatch = Regex("RSX[:\\s]+(\\d+°?C)", RegexOption.IGNORE_CASE).find(html)
        val parts = listOfNotNull(
            cpuMatch?.groupValues?.getOrNull(1)?.let { "CPU $it" },
            rsxMatch?.groupValues?.getOrNull(1)?.let { "RSX $it" }
        )
        return if (parts.isEmpty()) null else parts.joinToString(" / ")
    }

    private fun httpGet(
        urlStr: String,
        timeoutMs: Int,
        headers: Map<String, String> = emptyMap()
    ): String? {
        var conn: HttpURLConnection? = null
        return try {
            conn = (URL(urlStr).openConnection() as HttpURLConnection).apply {
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
                requestMethod = "GET"
                for ((k, v) in headers) {
                    setRequestProperty(k, v)
                }
            }
            if (conn.responseCode in 200..299) {
                conn.inputStream.bufferedReader().use { it.readText() }
            } else {
                null
            }
        } catch (_: Exception) {
            null
        } finally {
            conn?.disconnect()
        }
    }
}
