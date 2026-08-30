package org.ridgewatch.rescuer.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.ridgewatch.rescuer.service.RescuerPollingService
import org.ridgewatch.rescuer.ui.theme.*
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun RidgeWatchDashboard(
    status: RescuerPollingService.ServiceStatus,
    hasNotificationPermission: Boolean,
    testStatus: String? = null,
    onRequestPermission: () -> Unit,
    onStartService: () -> Unit,
    onStopService: () -> Unit,
    onTestNotification: () -> Unit,
    onSaveSettings: (url: String, team: String, member: String) -> Unit
) {
    val scrollState = rememberScrollState()
    var showSettingsDialog by remember { mutableStateOf(false) }

    Scaffold(
        topBar = {
            TopAppBar(
                title = {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text("🚨 RidgeWatch Rescuer", fontWeight = FontWeight.Bold, color = RescueText)
                        Spacer(modifier = Modifier.width(8.dp))
                        Badge(
                            containerColor = if (status.isBackendConnected) RescueGreen else RescueRed
                        ) {
                            Text(
                                if (status.isBackendConnected) "ONLINE" else "OFFLINE",
                                color = Color.White,
                                modifier = Modifier.padding(horizontal = 4.dp, vertical = 2.dp)
                            )
                        }
                    }
                },
                actions = {
                    IconButton(onClick = { showSettingsDialog = true }) {
                        Text("⚙️", fontSize = 20.sp)
                    }
                },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = RescueSurface)
            )
        },
        containerColor = RescueDark
    ) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .padding(16.dp)
                .verticalScroll(scrollState),
            verticalArrangement = Arrangement.spacedBy(16.dp)
        ) {
            // 1. Notification Permission Warning (if not granted)
            if (!hasNotificationPermission) {
                Card(
                    colors = CardDefaults.cardColors(containerColor = RescueYellow.copy(alpha = 0.2f)),
                    shape = RoundedCornerShape(12.dp)
                ) {
                    Column(modifier = Modifier.padding(16.dp)) {
                        Text("⚠️ Notification Permission Required", fontWeight = FontWeight.Bold, color = RescueYellow)
                        Spacer(modifier = Modifier.height(4.dp))
                        Text("Android 13+ requires explicit permission to post emergency alerts for smartwatch mirroring.", color = RescueText, fontSize = 13.sp)
                        Spacer(modifier = Modifier.height(8.dp))
                        Button(
                            onClick = onRequestPermission,
                            colors = ButtonDefaults.buttonColors(containerColor = RescueYellow)
                        ) {
                            Text("Grant Permission", color = Color.Black, fontWeight = FontWeight.Bold)
                        }
                    }
                }
            }

            // 2. Backend & Gateway Status Card
            Card(
                colors = CardDefaults.cardColors(containerColor = RescueSurface),
                shape = RoundedCornerShape(12.dp)
            ) {
                Column(modifier = Modifier.padding(16.dp)) {
                    Text("📡 Backend Connection", fontWeight = FontWeight.Bold, color = RescueText, fontSize = 16.sp)
                    Spacer(modifier = Modifier.height(8.dp))
                    Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text("Backend URL:", color = RescueSubText, fontSize = 13.sp)
                        Text(status.backendUrl, color = RescueText, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                    }
                    Spacer(modifier = Modifier.height(4.dp))
                    Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text("Status:", color = RescueSubText, fontSize = 13.sp)
                        Text(
                            if (status.isBackendConnected) "● CONNECTED (200 OK)" else "○ DISCONNECTED",
                            color = if (status.isBackendConnected) RescueGreen else RescueRed,
                            fontSize = 13.sp,
                            fontWeight = FontWeight.Bold
                        )
                    }
                    Spacer(modifier = Modifier.height(4.dp))
                    Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text("Last Sync:", color = RescueSubText, fontSize = 13.sp)
                        val timeStr = if (status.lastSyncTimestamp > 0) {
                            SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date(status.lastSyncTimestamp))
                        } else "Never"
                        Text(timeStr, color = RescueText, fontSize = 13.sp)
                    }
                    Spacer(modifier = Modifier.height(4.dp))
                    Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text("Rescuer Target:", color = RescueSubText, fontSize = 13.sp)
                        Text("${status.teamId} / ${status.memberId}", color = RescueBlue, fontSize = 13.sp, fontWeight = FontWeight.Bold)
                    }
                }
            }

            // 3. Active Emergency Mission Card
            Card(
                colors = CardDefaults.cardColors(containerColor = if (status.lastCommand != null) RescueRed.copy(alpha = 0.2f) else RescueSurface),
                shape = RoundedCornerShape(12.dp)
            ) {
                Column(modifier = Modifier.padding(16.dp)) {
                    Text("🚨 Active Rescue Command", fontWeight = FontWeight.Bold, color = RescueText, fontSize = 16.sp)
                    Spacer(modifier = Modifier.height(8.dp))
                    if (status.lastCommand != null) {
                        val cmd = status.lastCommand
                        Text(cmd.title, fontWeight = FontWeight.Bold, color = RescueRed, fontSize = 18.sp)
                        Spacer(modifier = Modifier.height(4.dp))
                        Text("Command ID: ${cmd.commandId}", color = RescueSubText, fontSize = 13.sp)
                        Text("Target: ${cmd.targetId}", color = RescueText, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                        Text("Sector: ${cmd.locationLabel}", color = RescueText, fontSize = 14.sp)
                        cmd.distanceM?.let { dist ->
                            Text("Distance: ${Math.round(dist)} m", color = RescueYellow, fontSize = 14.sp, fontWeight = FontWeight.Bold)
                        }
                        Spacer(modifier = Modifier.height(8.dp))
                        Badge(containerColor = RescueGreen) {
                            Text("ANDROID_NOTIFICATION_POSTED", color = Color.White, modifier = Modifier.padding(4.dp))
                        }
                    } else {
                        Text("No active rescue commands. Standing by...", color = RescueSubText, fontSize = 14.sp)
                    }
                }
            }

            // 4. Test Notification Button & Truthful Test Result
            Card(
                colors = CardDefaults.cardColors(containerColor = RescueSurface),
                shape = RoundedCornerShape(12.dp)
            ) {
                Column(modifier = Modifier.padding(16.dp)) {
                    Button(
                        onClick = onTestNotification,
                        modifier = Modifier.fillMaxWidth(),
                        colors = ButtonDefaults.buttonColors(containerColor = RescueRed),
                        shape = RoundedCornerShape(10.dp)
                    ) {
                        Text("🚨 Send Test RidgeWatch Notification", fontWeight = FontWeight.Bold, fontSize = 15.sp)
                    }

                    if (testStatus != null) {
                        Spacer(modifier = Modifier.height(10.dp))
                        val isSuccess = testStatus.startsWith("TEST_NOTIFICATION_POSTED") || testStatus.startsWith("NOTIFICATION_PERMISSION_GRANTED")
                        val isDenied = testStatus.contains("DENIED")
                        val badgeColor = when {
                            isSuccess -> RescueGreen
                            isDenied -> RescueYellow
                            else -> RescueRed
                        }
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier
                                .fillMaxWidth()
                                .background(badgeColor.copy(alpha = 0.15f), RoundedCornerShape(8.dp))
                                .padding(8.dp)
                        ) {
                            Text(
                                text = "Result: $testStatus",
                                color = badgeColor,
                                fontSize = 12.sp,
                                fontWeight = FontWeight.SemiBold
                            )
                        }
                    }
                }
            }

            // 5. Background Service Control
            Card(
                colors = CardDefaults.cardColors(containerColor = RescueSurface),
                shape = RoundedCornerShape(12.dp)
            ) {
                Column(modifier = Modifier.padding(16.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Column {
                            Text("Background Rescuer Service", fontWeight = FontWeight.Bold, color = RescueText, fontSize = 15.sp)
                            Text(
                                if (status.isRunning) "Actively polling backend" else "Service stopped",
                                color = RescueSubText,
                                fontSize = 12.sp
                            )
                        }
                        Switch(
                            checked = status.isRunning,
                            onCheckedChange = { if (it) onStartService() else onStopService() }
                        )
                    }
                }
            }

            // 6. boAt Crest Smartwatch Mirroring Guide
            Card(
                colors = CardDefaults.cardColors(containerColor = RescueCard),
                shape = RoundedCornerShape(12.dp)
            ) {
                Column(modifier = Modifier.padding(16.dp)) {
                    Text("⌚ boAt Wave Call Plus Mirroring Guide", fontWeight = FontWeight.Bold, color = RescueText, fontSize = 15.sp)
                    Spacer(modifier = Modifier.height(6.dp))
                    Text("1. Open boAt Crest app on your phone.", color = RescueSubText, fontSize = 13.sp)
                    Text("2. Go to Device -> App Alerts / Notifications.", color = RescueSubText, fontSize = 13.sp)
                    Text("3. Enable toggle for 'RidgeWatch Companion' (or 'Others').", color = RescueSubText, fontSize = 13.sp)
                    Text("4. Tap 'Send Test RidgeWatch Notification' above to observe watch vibration & display!", color = RescueText, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                }
            }
        }
    }

    // Settings Dialog
    if (showSettingsDialog) {
        var tempUrl by remember { mutableStateOf(status.backendUrl) }
        var tempTeam by remember { mutableStateOf(status.teamId) }
        var tempMember by remember { mutableStateOf(status.memberId) }

        AlertDialog(
            onDismissRequest = { showSettingsDialog = false },
            title = { Text("⚙️ Rescuer Settings", fontWeight = FontWeight.Bold) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    OutlinedTextField(
                        value = tempUrl,
                        onValueChange = { tempUrl = it },
                        label = { Text("Backend URL") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth()
                    )
                    OutlinedTextField(
                        value = tempTeam,
                        onValueChange = { tempTeam = it },
                        label = { Text("Team ID (e.g. ALPHA)") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth()
                    )
                    OutlinedTextField(
                        value = tempMember,
                        onValueChange = { tempMember = it },
                        label = { Text("Member ID (e.g. ALPHA-M001)") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth()
                    )
                }
            },
            confirmButton = {
                Button(
                    onClick = {
                        onSaveSettings(tempUrl, tempTeam, tempMember)
                        showSettingsDialog = false
                    },
                    colors = ButtonDefaults.buttonColors(containerColor = RescueRed)
                ) {
                    Text("Save", color = Color.White, fontWeight = FontWeight.Bold)
                }
            },
            dismissButton = {
                TextButton(onClick = { showSettingsDialog = false }) {
                    Text("Cancel", color = RescueSubText)
                }
            },
            containerColor = RescueSurface
        )
    }
}
