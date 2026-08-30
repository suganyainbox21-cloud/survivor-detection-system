package org.ridgewatch.rescuer.ui

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.util.Log
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import org.ridgewatch.rescuer.model.RescueCommand
import org.ridgewatch.rescuer.notification.EmergencyNotificationManager
import org.ridgewatch.rescuer.service.RescuerPollingService
import org.ridgewatch.rescuer.ui.theme.RidgeWatchCompanionTheme
import java.util.UUID

class MainActivity : ComponentActivity() {

    companion object {
        private const val DIAGNOSTIC_TAG = "RIDGEWATCH_TEST"
    }

    private var hasNotificationPermissionState = mutableStateOf(false)
    private var testNotificationStatusState = mutableStateOf<String?>(null)

    private val requestNotificationPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { isGranted: Boolean ->
        hasNotificationPermissionState.value = isGranted
        Log.d(DIAGNOSTIC_TAG, "POST_NOTIFICATIONS permission result: isGranted=$isGranted")
        if (isGranted) {
            testNotificationStatusState.value = "NOTIFICATION_PERMISSION_GRANTED"
            Toast.makeText(this, "✅ Notification permission granted!", Toast.LENGTH_SHORT).show()
            RescuerPollingService.startService(this)
        } else {
            testNotificationStatusState.value = "NOTIFICATION_PERMISSION_DENIED"
            Toast.makeText(this, "⚠️ Notification permission denied. Emergency alerts cannot be displayed.", Toast.LENGTH_LONG).show()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        checkNotificationPermission()

        // Automatically start polling service if permission granted
        if (hasNotificationPermissionState.value) {
            RescuerPollingService.startService(this)
        }

        setContent {
            val status by RescuerPollingService.serviceState.collectAsState()
            val hasPermission by hasNotificationPermissionState
            val testStatus by testNotificationStatusState

            RidgeWatchCompanionTheme {
                Surface(
                    modifier = Modifier.fillMaxSize(),
                    color = MaterialTheme.colorScheme.background
                ) {
                    RidgeWatchDashboard(
                        status = status,
                        hasNotificationPermission = hasPermission,
                        testStatus = testStatus,
                        onRequestPermission = { requestNotificationPermission() },
                        onStartService = { RescuerPollingService.startService(this) },
                        onStopService = { RescuerPollingService.stopService(this) },
                        onTestNotification = { triggerTestNotification() },
                        onSaveSettings = { url, team, member -> saveSettings(url, team, member) }
                    )
                }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        checkNotificationPermission()
    }

    private fun checkNotificationPermission() {
        val granted = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            ContextCompat.checkSelfPermission(
                this,
                Manifest.permission.POST_NOTIFICATIONS
            ) == PackageManager.PERMISSION_GRANTED && NotificationManagerCompat.from(this).areNotificationsEnabled()
        } else {
            NotificationManagerCompat.from(this).areNotificationsEnabled()
        }
        hasNotificationPermissionState.value = granted
        Log.d(DIAGNOSTIC_TAG, "checkNotificationPermission: granted=$granted (SDK=${Build.VERSION.SDK_INT})")
    }

    private fun requestNotificationPermission() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            Log.d(DIAGNOSTIC_TAG, "Requesting POST_NOTIFICATIONS runtime permission...")
            requestNotificationPermissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
        } else {
            Toast.makeText(this, "Notification permission is managed in system settings", Toast.LENGTH_SHORT).show()
        }
    }

    private fun triggerTestNotification() {
        Log.d(DIAGNOSTIC_TAG, "TEST BUTTON CLICKED")
        testNotificationStatusState.value = "TEST_NOTIFICATION_REQUESTED"

        // 1. Verify runtime notification permission
        checkNotificationPermission()
        if (!hasNotificationPermissionState.value) {
            Log.w(DIAGNOSTIC_TAG, "POST_ABORTED: Notification permission not granted")
            testNotificationStatusState.value = "NOTIFICATION_PERMISSION_DENIED"
            Toast.makeText(
                this,
                "⚠️ Notification permission required!\nRequesting permission now...",
                Toast.LENGTH_LONG
            ).show()
            requestNotificationPermission()
            return
        }

        // 2. Build local test emergency command (100% independent of backend/service)
        val prefs = getSharedPreferences(RescuerPollingService.PREFS_NAME, Context.MODE_PRIVATE)
        val notifManager = EmergencyNotificationManager(this)
        val testCmdId = "TEST-ALERT-" + UUID.randomUUID().toString().substring(0, 6).uppercase()

        val testCmd = RescueCommand(
            commandId = testCmdId,
            teamId = prefs.getString(RescuerPollingService.KEY_TEAM_ID, RescuerPollingService.DEFAULT_TEAM_ID) ?: RescuerPollingService.DEFAULT_TEAM_ID,
            memberId = prefs.getString(RescuerPollingService.KEY_MEMBER_ID, RescuerPollingService.DEFAULT_MEMBER_ID) ?: RescuerPollingService.DEFAULT_MEMBER_ID,
            commandType = "TEST",
            targetId = "Survivor (Simulation)",
            locationLabel = "Test Sector Alpha",
            distanceM = 45.0,
            title = "🚨 RIDGEWATCH — TEST ALERT",
            body = "Survivor detected [Test Alert]\nSector: Test Sector Alpha\nTesting boAt Wave Call Plus Mirroring"
        )

        // 3. Post emergency notification and handle result truthfully
        val result = notifManager.postEmergencyNotification(testCmd)

        when (result) {
            is EmergencyNotificationManager.NotificationResult.Success -> {
                Log.d(DIAGNOSTIC_TAG, "POST_SUCCESS: commandId=${result.commandId} notificationId=${result.notificationId}")
                testNotificationStatusState.value = "TEST_NOTIFICATION_POSTED (ID: ${result.commandId})"
                Toast.makeText(
                    this,
                    "🚨 Test Emergency Alert Posted!\nCheck Notification Shade & boAt Watch",
                    Toast.LENGTH_SHORT
                ).show()
            }
            is EmergencyNotificationManager.NotificationResult.PermissionDenied -> {
                Log.w(DIAGNOSTIC_TAG, "POST_FAILED PermissionDenied: ${result.reason}")
                testNotificationStatusState.value = "NOTIFICATION_PERMISSION_DENIED"
                hasNotificationPermissionState.value = false
                Toast.makeText(
                    this,
                    "⚠️ Permission Denied: ${result.reason}",
                    Toast.LENGTH_LONG
                ).show()
                requestNotificationPermission()
            }
            is EmergencyNotificationManager.NotificationResult.Failed -> {
                Log.e(DIAGNOSTIC_TAG, "POST_FAILED Error: ${result.error}")
                testNotificationStatusState.value = "NOTIFICATION_POST_FAILED: ${result.error}"
                Toast.makeText(
                    this,
                    "❌ Notification Post Failed: ${result.error}",
                    Toast.LENGTH_LONG
                ).show()
            }
        }
    }

    private fun saveSettings(url: String, team: String, member: String) {
        val prefs = getSharedPreferences(RescuerPollingService.PREFS_NAME, Context.MODE_PRIVATE)
        prefs.edit()
            .putString(RescuerPollingService.KEY_BACKEND_URL, url)
            .putString(RescuerPollingService.KEY_TEAM_ID, team)
            .putString(RescuerPollingService.KEY_MEMBER_ID, member)
            .apply()

        // Restart service with new settings
        RescuerPollingService.stopService(this)
        RescuerPollingService.startService(this)
    }
}
