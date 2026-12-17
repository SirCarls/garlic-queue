package com.garlicqueue.consoleoracle

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.graphics.Color
import android.graphics.Typeface
import android.os.BatteryManager
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

class MainActivity : Activity() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private val timeFmt = SimpleDateFormat("HH:mm:ss", Locale.US)
    private val logLines = ArrayDeque<String>(200)

    private lateinit var headerView: TextView
    private lateinit var statusView: TextView
    private lateinit var logView: TextView
    private lateinit var logScroll: ScrollView
    private lateinit var scanBtn: Button
    private lateinit var bgBtn: Button

    private var scanning = false
    private var serviceRunning = false
    private var pollJob: Job? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        // Keep AMOLED screen awake while plugged into a console via USB
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.BLACK)
            setPadding(24, 24, 24, 24)
        }

        val title = TextView(this).apply {
            text = "CONSOLE ORACLE  //  PS4 · PS3 · XBOX · X360 · LOCAL LLMS"
            setTextColor(Color.parseColor("#8BE9FD"))
            typeface = Typeface.MONOSPACE
            textSize = 13f
        }
        root.addView(title)

        headerView = TextView(this).apply {
            setTextColor(Color.parseColor("#8B949E"))
            typeface = Typeface.MONOSPACE
            textSize = 11f
            setPadding(0, 8, 0, 12)
        }
        root.addView(headerView)

        val controls = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, 0, 0, 12)
        }

        scanBtn = makeDarkButton("SCAN") {
            scope.launch { runScan(manual = true) }
        }
        bgBtn = makeDarkButton("BG: OFF") {
            toggleBackgroundService()
        }
        val keyBtn = makeDarkButton("API KEY") {
            promptApiKey()
        }
        val clearBtn = makeDarkButton("CLEAR") {
            logLines.clear()
            logView.text = ""
        }

        controls.addView(scanBtn)
        controls.addView(bgBtn)
        controls.addView(keyBtn)
        controls.addView(clearBtn)
        root.addView(controls)

        statusView = TextView(this).apply {
            setBackgroundColor(Color.parseColor("#0D1117"))
            setTextColor(Color.parseColor("#50FA7B"))
            typeface = Typeface.MONOSPACE
            textSize = 12f
            setPadding(16, 12, 16, 12)
            text = "Waiting for first scan..."
        }
        root.addView(
            statusView,
            LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = 12 }
        )

        logView = TextView(this).apply {
            setTextColor(Color.parseColor("#C9D1D9"))
            typeface = Typeface.MONOSPACE
            textSize = 11f
        }

        logScroll = ScrollView(this).apply {
            setBackgroundColor(Color.parseColor("#0A0D10"))
            setPadding(16, 12, 16, 12)
            addView(logView)
        }
        root.addView(
            logScroll,
            LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                0,
                1f
            )
        )

        setContentView(root)

        appendLog("Console Oracle started (AMOLED dark mode, screen keep-awake ON).")
        startAutoRefresh()
    }

    override fun onDestroy() {
        pollJob?.cancel()
        scope.cancel()
        super.onDestroy()
    }

    private fun makeDarkButton(label: String, onClick: () -> Unit): Button {
        return Button(this).apply {
            text = label
            typeface = Typeface.MONOSPACE
            textSize = 11f
            setTextColor(Color.parseColor("#E6EDF3"))
            setBackgroundColor(Color.parseColor("#161B22"))
            setPadding(16, 8, 16, 8)
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { rightMargin = 10 }
            setOnClickListener { onClick() }
        }
    }

    private fun promptApiKey() {
        val prefs = getSharedPreferences(OracleService.PREFS_NAME, Context.MODE_PRIVATE)
        val input = EditText(this).apply {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            hint = "Optional Console Oracle X-API-Key"
            setText(prefs.getString(OracleService.KEY_ORACLE_API, ""))
        }
        AlertDialog.Builder(this)
            .setTitle("Console Oracle API Key")
            .setMessage("Optional: enables authenticated /api/status details on PS3/Xbox 360 Oracles. Leave blank for safe unauthenticated discovery.")
            .setView(input)
            .setPositiveButton("Save") { _, _ ->
                val value = input.text.toString().trim()
                prefs.edit().putString(OracleService.KEY_ORACLE_API, value).apply()
                appendLog(if (value.isEmpty()) "Oracle API key cleared." else "Oracle API key saved locally.")
                scope.launch { runScan(manual = true) }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun toggleBackgroundService() {
        val intent = Intent(this, OracleService::class.java)
        serviceRunning = !serviceRunning
        if (serviceRunning) {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                startForegroundService(intent)
            } else {
                startService(intent)
            }
            bgBtn.text = "BG: ON"
            appendLog("Background service started.")
        } else {
            stopService(intent)
            bgBtn.text = "BG: OFF"
            appendLog("Background service stopped.")
        }
    }

    private fun startAutoRefresh() {
        pollJob?.cancel()
        pollJob = scope.launch {
            while (isActive) {
                runScan(manual = false)
                delay(15_000L)
            }
        }
    }

    private suspend fun runScan(manual: Boolean) {
        if (scanning) return
        scanning = true
        scanBtn.isEnabled = false
        scanBtn.text = "SCANNING..."
        updateHeader()

        val apiKey = getSharedPreferences(OracleService.PREFS_NAME, Context.MODE_PRIVATE)
            .getString(OracleService.KEY_ORACLE_API, null)
        val subnets = ConsoleDiscovery.localSubnetPrefixes()
        if (subnets.isEmpty()) {
            statusView.setTextColor(Color.parseColor("#FFB86C"))
            statusView.text = "NO ACTIVE NETWORK (connect Wi-Fi or USB tether)"
            if (manual) appendLog("No active IPv4 subnet found.")
        } else {
            val found = ConsoleDiscovery.scanLan(subnets, oracleApiKey = apiKey)
            if (found.isEmpty()) {
                statusView.setTextColor(Color.parseColor("#FFB86C"))
                statusView.text = "0 nodes online on ${subnets.joinToString(", ")}"
                if (manual) appendLog("Scan finished: 0 nodes responded.")
            } else {
                statusView.setTextColor(Color.parseColor("#50FA7B"))
                statusView.text = found.joinToString("\n") { node ->
                    "● [${node.kind.label}] ${node.host}:${node.port} — ${node.detail}"
                }
                appendLog("Online (${found.size}): " + found.joinToString(" | ") { "${it.kind.label} ${it.host}:${it.port}" })
            }
        }

        scanBtn.isEnabled = true
        scanBtn.text = "SCAN"
        scanning = false
    }

    private fun updateHeader() {
        val battery = registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val plugged = battery?.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) ?: 0
        val level = battery?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val powerStr = when {
            (plugged and BatteryManager.BATTERY_PLUGGED_USB) != 0 -> "USB POWER ($level%)"
            (plugged and BatteryManager.BATTERY_PLUGGED_AC) != 0 -> "AC POWER ($level%)"
            else -> "BATTERY ($level%)"
        }
        val ifaces = ConsoleDiscovery.activeInterfacesSummary()
        headerView.text = "$powerStr  |  IFACE: $ifaces"
    }

    private fun appendLog(msg: String) {
        val line = "[${timeFmt.format(Date())}] $msg"
        if (logLines.size >= 200) {
            logLines.removeFirst()
        }
        logLines.addLast(line)
        logView.text = logLines.joinToString("\n")
        logScroll.post { logScroll.fullScroll(View.FOCUS_DOWN) }
    }
}
