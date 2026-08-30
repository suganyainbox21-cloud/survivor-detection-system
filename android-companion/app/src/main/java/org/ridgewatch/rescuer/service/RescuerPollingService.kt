package org.ridgewatch.rescuer.service

import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.SharedPreferences
import android.os.Binder
import android.os.IBinder
import android.os.PowerManager
import android.util.Log
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.ridgewatch.rescuer.model.BridgeSyncRequest
import org.ridgewatch.rescuer.model.RescueCommand
import org.ridgewatch.rescuer.network.RidgeWatchApiClient
import org.ridgewatch.rescuer.notification.EmergencyNotificationManager
import java.util.UUID

/**
 * Android Foreground Service maintaining live heartbeat with RIDGEWATCH backend.
 * Polls for emergency rescue commands and triggers native notifications with strict idempotency.
 */
class RescuerPollingService : Service() {

    companion object {
        const val TAG = "RescuerService"
        const val PREFS_NAME = "ridgewatch_companion_prefs"
        const val KEY_POSTED_COMMANDS = "posted_command_ids"
        const val KEY_BACKEND_URL = "backend_url"
        const val KEY_TEAM_ID = "team_id"
        const val KEY_MEMBER_ID = "member_id"
        const val DEFAULT_BACKEND_URL = "http://192.168.43.17:8000"
        const val DEFAULT_TEAM_ID = "ALPHA"
        const val DEFAULT_MEMBER_ID = "ALPHA-M001"
        const val POLL_INTERVAL_MS = 4000L

        private val _serviceState = MutableStateFlow(ServiceStatus())
        val serviceState: StateFlow<ServiceStatus> = _serviceState.asStateFlow()

        fun startService(context: Context) {
            try {
                val intent = Intent(context, RescuerPollingService::class.java)
                if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.O) {
                    context.startForegroundService(intent)
                } else {
                    context.startService(intent)
                }
            } catch (e: Exception) {
                Log.e(TAG, "Failed to start RescuerPollingService: ${e.message}", e)
            }
        }

        fun stopService(context: Context) {
            try {
                val intent = Intent(context, RescuerPollingService::class.java)
                context.stopService(intent)
            } catch (e: Exception) {
                Log.e(TAG, "Failed to stop RescuerPollingService: ${e.message}", e)
            }
        }
    }

    data class ServiceStatus(
        val isRunning: Boolean = false,
        val isBackendConnected: Boolean = false,
        val lastSyncTimestamp: Long = 0,
        val lastCommand: RescueCommand? = null,
        val backendUrl: String = DEFAULT_BACKEND_URL,
        val teamId: String = DEFAULT_TEAM_ID,
        val memberId: String = DEFAULT_MEMBER_ID,
        val totalNotificationsPosted: Int = 0,
        val lastError: String? = null
    )

    inner class LocalBinder : Binder() {
        fun getService(): RescuerPollingService = this@RescuerPollingService
    }

    private val binder = LocalBinder()
    private val serviceScope = CoroutineScope(Dispatchers.IO + SupervisorJob())
    private var pollJob: Job? = null
    private var wakeLock: PowerManager.WakeLock? = null
    private lateinit var notificationManager: EmergencyNotificationManager
    private lateinit var apiClient: RidgeWatchApiClient
    private lateinit var prefs: SharedPreferences
    private lateinit var sessionId: String

    override fun onCreate() {
        super.onCreate()
        prefs = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        sessionId = "BRG-AND-" + UUID.randomUUID().toString().substring(0, 6).uppercase()

        val savedUrl = prefs.getString(KEY_BACKEND_URL, DEFAULT_BACKEND_URL) ?: DEFAULT_BACKEND_URL
        apiClient = RidgeWatchApiClient(savedUrl)
        notificationManager = EmergencyNotificationManager(this)

        val powerManager = getSystemService(Context.POWER_SERVICE) as PowerManager
        wakeLock = powerManager.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "RidgeWatch::RescuerPollingLock")

        // Start Foreground Notification
        val notif = notificationManager.buildServiceNotification("Connecting to $savedUrl...")
        startForeground(EmergencyNotificationManager.SERVICE_NOTIFICATION_ID, notif)

        _serviceState.value = _serviceState.value.copy(
            isRunning = true,
            backendUrl = savedUrl,
            teamId = prefs.getString(KEY_TEAM_ID, DEFAULT_TEAM_ID) ?: DEFAULT_TEAM_ID,
            memberId = prefs.getString(KEY_MEMBER_ID, DEFAULT_MEMBER_ID) ?: DEFAULT_MEMBER_ID
        )

        startPollingLoop()
        Log.i(TAG, "[ANDROID_COMPANION] Service started. Session: $sessionId | Backend: $savedUrl")
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        return START_STICKY
    }

    override fun onBind(intent: Intent?): IBinder = binder

    override fun onDestroy() {
        pollJob?.cancel()
        serviceScope.cancel()
        wakeLock?.let { if (it.isHeld) it.release() }
        _serviceState.value = _serviceState.value.copy(isRunning = false, isBackendConnected = false)
        Log.i(TAG, "[ANDROID_COMPANION] Service stopped.")
        super.onDestroy()
    }

    /**
     * Continuous polling loop executing periodic heartbeats against RIDGEWATCH backend.
     */
    private fun startPollingLoop() {
        pollJob?.cancel()
        pollJob = serviceScope.launch {
            while (isActive) {
                val currentUrl = prefs.getString(KEY_BACKEND_URL, DEFAULT_BACKEND_URL) ?: DEFAULT_BACKEND_URL
                val currentTeam = prefs.getString(KEY_TEAM_ID, DEFAULT_TEAM_ID) ?: DEFAULT_TEAM_ID
                val currentMember = prefs.getString(KEY_MEMBER_ID, DEFAULT_MEMBER_ID) ?: DEFAULT_MEMBER_ID

                if (apiClient.getBaseUrl() != currentUrl) {
                    apiClient = RidgeWatchApiClient(currentUrl)
                }

                val request = BridgeSyncRequest(
                    sessionId = sessionId,
                    teamId = currentTeam,
                    memberId = currentMember,
                    deviceName = "RidgeWatch Native Android Companion",
                    watchDeviceId = "DEV-WEARABLE-CALLPLUS",
                    watchMac = "CB:4E:FD:EE:7F:1B",
                    watchModel = "Wave Call Plus",
                    bluetoothState = "ENABLED",
                    gpsAvailable = true,
                    status = "ONLINE",
                    watchConnected = false,
                    notes = "Native Android Companion (Polling active: $currentMember)"
                )

                val result = apiClient.sendHeartbeat(request)

                if (result.isSuccess) {
                    val resp = result.getOrNull()
                    Log.i(TAG, "[ANDROID_COMPANION] BACKEND_CONNECTED ($currentUrl)")

                    _serviceState.value = _serviceState.value.copy(
                        isBackendConnected = true,
                        lastSyncTimestamp = System.currentTimeMillis(),
                        backendUrl = currentUrl,
                        teamId = currentTeam,
                        memberId = currentMember,
                        lastError = null
                    )

                    // Handle incoming command with strict idempotency
                    resp?.activeCommand?.let { cmd ->
                        handleIncomingCommand(cmd)
                    }
                } else {
                    val err = result.exceptionOrNull()?.message ?: "Connection error"
                    Log.w(TAG, "[ANDROID_COMPANION] Backend disconnected: $err")
                    _serviceState.value = _serviceState.value.copy(
                        isBackendConnected = false,
                        lastError = err
                    )
                }

                delay(POLL_INTERVAL_MS)
            }
        }
    }

    /**
     * Processes incoming rescue command. Ensures duplicate commands do not re-post notifications.
     */
    private suspend fun handleIncomingCommand(command: RescueCommand) {
        val postedSet = getPostedCommandIds()

        if (postedSet.contains(command.commandId)) {
            // Already posted honestly
            return
        }

        Log.i(TAG, "[ANDROID_COMPANION] COMMAND_RECEIVED command_id=${command.commandId}")

        // 1. Post native Android notification (High Importance)
        val notifResult = notificationManager.postEmergencyNotification(command)

        if (notifResult is EmergencyNotificationManager.NotificationResult.Success) {
            // 2. Persist in idempotency ledger
            markCommandPosted(command.commandId)

            // 3. Report state back to backend honestly
            apiClient.reportCommandStatus(command.commandId, "PHONE_NOTIFICATION_POSTED")

            _serviceState.value = _serviceState.value.copy(
                lastCommand = command,
                totalNotificationsPosted = _serviceState.value.totalNotificationsPosted + 1
            )
        }
    }

    private fun getPostedCommandIds(): Set<String> {
        val raw = prefs.getStringSet(KEY_POSTED_COMMANDS, emptySet()) ?: emptySet()
        return raw.toSet()
    }

    private fun markCommandPosted(commandId: String) {
        val current = getPostedCommandIds().toMutableSet()
        current.add(commandId)
        prefs.edit().putStringSet(KEY_POSTED_COMMANDS, current).apply()
    }
}
