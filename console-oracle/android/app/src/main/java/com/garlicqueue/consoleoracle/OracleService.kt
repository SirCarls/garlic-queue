package com.garlicqueue.consoleoracle

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

class OracleService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
        val initial = buildNotification("Scanning LAN for consoles & local LLMs...")
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(NOTIFICATION_ID, initial, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        } else {
            startForeground(NOTIFICATION_ID, initial)
        }
        scope.launch {
            while (isActive) {
                val apiKey = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                    .getString(KEY_ORACLE_API, null)
                val found = ConsoleDiscovery.scanLan(oracleApiKey = apiKey)
                val summary = if (found.isEmpty()) {
                    "0 nodes online"
                } else {
                    "${found.size} online: " + found.take(3).joinToString(", ") { "${it.kind.label} (${it.host})" }
                }
                notificationManager()?.notify(NOTIFICATION_ID, buildNotification(summary))
                delay(30_000L)
            }
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        return START_STICKY
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun notificationManager(): NotificationManager? {
        return getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                "Console Oracle Service",
                NotificationManager.IMPORTANCE_LOW
            )
            notificationManager()?.createNotificationChannel(channel)
        }
    }

    private fun buildNotification(text: String): Notification {
        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(this, CHANNEL_ID)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(this)
        }
        return builder
            .setContentTitle("Console Oracle")
            .setContentText(text)
            .setSmallIcon(android.R.drawable.stat_sys_data_bluetooth)
            .build()
    }

    companion object {
        const val PREFS_NAME = "console_oracle_prefs"
        const val KEY_ORACLE_API = "oracle_api_key"
        private const val CHANNEL_ID = "console_oracle_channel"
        private const val NOTIFICATION_ID = 1
    }
}
