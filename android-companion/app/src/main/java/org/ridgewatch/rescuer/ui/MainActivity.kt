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
import org.ridgewatch.rescuer.sms.EmergencySmsManager
import org.ridgewatch.rescuer.sms.SmsResult
import org.ridgewatch.rescuer.ui.theme.RidgeWatchCompanionTheme
import java.util.UUID

class MainActivity : ComponentActivity() {

    companion object {
        private const val DIAGNOSTIC_TAG = "RIDGEWATCH_COMPANION"
    }

    private var hasNotificationPermissionState = mutableStateOf(false)
    private var hasSmsPermissionState = mutableStateOf(false)
    private var testNotificationStatusState = mutableStateOf<String?>(null)
    private var testSmsStatusState = mutableStateOf<String?>(null)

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

    private val requestSmsPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { isGranted: Boolean ->
        hasSmsPermissionState.value = isGranted
        Log.d(DIAGNOSTIC_TAG, "SEND_SMS permission result: isGranted=$isGranted")
        if (isGranted) {
            testSmsStatusState.value = "SMS_PERMISSION_GRANTED"
            Toast.makeText(this, "✅ SMS permission granted!", Toast.LENGTH_SHORT).show()
            updateSmsStateInService()
        } else {
            testSmsStatusState.value = "SMS_PERMISSION_DENIED"
            Toast.makeText(this, "⚠️ SMS permission denied. Emergency SMS alerts cannot be sent.", Toast.LENGTH_LONG).show()
            updateSmsStateInService()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        checkNotificationPermission()
        checkSmsPermission()

        // Automatically start polling service if notification permission granted
        if (hasNotificationPermissionState.value) {
            RescuerPollingService.startService(this)
        }

        setContent {
            val status by RescuerPollingService.serviceState.collectAsState()
            val hasNotifPerm by hasNotificationPermissionState
            val hasSmsPerm by hasSmsPermissionState
            val testNotifStatus by testNotificationStatusState
            val testSmsStatus by testSmsStatusState

            RidgeWatchCompanionTheme {
                Surface(
                    modifier = Modifier.fillMaxSize(),
                    color = MaterialTheme.colorScheme.background
                ) {
                    RidgeWatchDashboard(
                        status = status,
                        hasNotificationPermission = hasNotifPerm,
                        hasSmsPermission = hasSmsPerm,
                        testStatus = testNotifStatus,
                        testSmsStatus = testSmsStatus,
                        onRequestNotificationPermission = { requestNotificationPermission() },
                        onRequestSmsPermission = { requestSmsPermission() },
                        onStartService = { RescuerPollingService.startService(this) },
                        onStopService = { RescuerPollingService.stopService(this) },
                        onTestNotification = { triggerTestNotification() },
                        onTestSms = { recipient -> triggerTestSms(recipient) },
                        onSaveSettings = { url, team, member, smsEnabled, emergencyContact ->
                            saveSettings(url, team, member, smsEnabled, emergencyContact)
                        }
                    )
                }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        checkNotificationPermission()
        checkSmsPermission()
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
    }

    private fun checkSmsPermission() {
        val granted = ContextCompat.checkSelfPermission(
            this,
            Manifest.permission.SEND_SMS
        ) == PackageManager.PERMISSION_GRANTED
        hasSmsPermissionState.value = granted
    }

    private fun requestNotificationPermission() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            Log.d(DIAGNOSTIC_TAG, "Requesting POST_NOTIFICATIONS runtime permission...")
            requestNotificationPermissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
        } else {
            Toast.makeText(this, "Notification permission is managed in system settings", Toast.LENGTH_SHORT).show()
        }
    }

    private fun requestSmsPermission() {
        Log.d(DIAGNOSTIC_TAG, "Requesting SEND_SMS runtime permission...")
        requestSmsPermissionLauncher.launch(Manifest.permission.SEND_SMS)
    }

    private fun updateSmsStateInService() {
        val prefs = getSharedPreferences(RescuerPollingService.PREFS_NAME, Context.MODE_PRIVATE)
        val enabled = prefs.getBoolean(RescuerPollingService.KEY_SMS_ENABLED, RescuerPollingService.DEFAULT_SMS_ENABLED)
        val contact = prefs.getString(RescuerPollingService.KEY_EMERGENCY_CONTACT, RescuerPollingService.DEFAULT_EMERGENCY_CONTACT) ?: ""
        RescuerPollingService.updateServiceStateSms(enabled, contact)
    }

    private fun triggerTestNotification() {
        Log.d(DIAGNOSTIC_TAG, "TEST NOTIFICATION BUTTON CLICKED")
        testNotificationStatusState.value = "TEST_NOTIFICATION_REQUESTED"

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

    private fun triggerTestSms(recipientOverride: String? = null) {
        Log.d(DIAGNOSTIC_TAG, "TEST SMS BUTTON CLICKED")
        testSmsStatusState.value = "TEST_SMS_REQUESTED"

        checkSmsPermission()
        if (!hasSmsPermissionState.value) {
            Log.w(DIAGNOSTIC_TAG, "SMS_ABORTED: SEND_SMS permission not granted")
            testSmsStatusState.value = "SMS_PERMISSION_DENIED"
            Toast.makeText(
                this,
                "⚠️ SMS Permission required to send emergency SMS alerts.\nRequesting permission now...",
                Toast.LENGTH_LONG
            ).show()
            requestSmsPermission()
            return
        }

        val prefs = getSharedPreferences(RescuerPollingService.PREFS_NAME, Context.MODE_PRIVATE)
        val targetContact = if (!recipientOverride.isNullOrBlank()) {
            recipientOverride
        } else {
            prefs.getString(RescuerPollingService.KEY_EMERGENCY_CONTACT, "") ?: ""
        }

        if (targetContact.isBlank()) {
            testSmsStatusState.value = "SMS_FAILED (No contact configured)"
            Toast.makeText(
                this,
                "⚠️ Please set an Emergency Contact phone number in Settings (⚙️)",
                Toast.LENGTH_LONG
            ).show()
            return
        }

        val smsManager = EmergencySmsManager(this)
        val result = smsManager.sendTestSms(targetContact)

        when (result) {
            is SmsResult.Success -> {
                Log.d(DIAGNOSTIC_TAG, "SMS_SUCCESS to=${result.recipient}")
                testSmsStatusState.value = "SMS_SENT to ${result.recipient}"
                Toast.makeText(
                    this,
                    "📱 Test Emergency SMS sent to ${result.recipient}!",
                    Toast.LENGTH_SHORT
                ).show()
                updateSmsStateInService()
            }
            is SmsResult.PermissionDenied -> {
                Log.w(DIAGNOSTIC_TAG, "SMS_PERMISSION_DENIED: ${result.reason}")
                testSmsStatusState.value = "SMS_PERMISSION_DENIED"
                hasSmsPermissionState.value = false
                Toast.makeText(
                    this,
                    "⚠️ SMS Permission Denied: ${result.reason}",
                    Toast.LENGTH_LONG
                ).show()
                requestSmsPermission()
            }
            is SmsResult.InvalidRecipient -> {
                Log.w(DIAGNOSTIC_TAG, "SMS_INVALID_RECIPIENT: ${result.reason}")
                testSmsStatusState.value = "SMS_INVALID_RECIPIENT: ${result.reason}"
                Toast.makeText(
                    this,
                    "❌ Invalid phone number: ${result.reason}",
                    Toast.LENGTH_LONG
                ).show()
            }
            is SmsResult.Disabled -> {
                testSmsStatusState.value = "SMS_DISABLED: ${result.reason}"
                Toast.makeText(this, "ℹ️ ${result.reason}", Toast.LENGTH_SHORT).show()
            }
            is SmsResult.Failed -> {
                Log.e(DIAGNOSTIC_TAG, "SMS_FAILED: ${result.error}")
                testSmsStatusState.value = "SMS_FAILED: ${result.error}"
                Toast.makeText(
                    this,
                    "❌ SMS Dispatch Failed: ${result.error}",
                    Toast.LENGTH_LONG
                ).show()
            }
        }
    }

    private fun saveSettings(
        url: String,
        team: String,
        member: String,
        smsEnabled: Boolean,
        emergencyContact: String
    ) {
        val prefs = getSharedPreferences(RescuerPollingService.PREFS_NAME, Context.MODE_PRIVATE)
        prefs.edit()
            .putString(RescuerPollingService.KEY_BACKEND_URL, url)
            .putString(RescuerPollingService.KEY_TEAM_ID, team)
            .putString(RescuerPollingService.KEY_MEMBER_ID, member)
            .putBoolean(RescuerPollingService.KEY_SMS_ENABLED, smsEnabled)
            .putString(RescuerPollingService.KEY_EMERGENCY_CONTACT, emergencyContact.trim())
            .apply()

        // Check if SMS permission is needed when enabling SMS
        if (smsEnabled && !hasSmsPermissionState.value) {
            requestSmsPermission()
        }

        // Restart service with new settings
        RescuerPollingService.stopService(this)
        RescuerPollingService.startService(this)
        Toast.makeText(this, "⚙️ Settings saved successfully!", Toast.LENGTH_SHORT).show()
    }
}
