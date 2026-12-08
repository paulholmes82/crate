package app.crate.ui

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import app.crate.BuildConfig
import app.crate.data.Api
import app.crate.data.Prefs
import kotlinx.coroutines.launch

@Composable
fun SettingsScreen(prefs: Prefs, api: Api, onSaved: () -> Unit) {
    var url by remember { mutableStateOf(prefs.serverUrl.ifBlank { "http://" }) }
    var token by remember { mutableStateOf(prefs.token) }
    var status by remember { mutableStateOf<String?>(null) }
    var update by remember { mutableStateOf<String?>(null) }
    var apkUrl by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    val context = LocalContext.current

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text("Crate server", style = MaterialTheme.typography.titleMedium)
        Text("The address of Crate on your Mac, for example http://192.168.1.10:8689",
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.secondary)
        OutlinedTextField(url, { url = it }, label = { Text("Server address") }, singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri), modifier = Modifier.fillMaxWidth())
        OutlinedTextField(token, { token = it }, label = { Text("Token") }, singleLine = true,
            visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = {
                prefs.serverUrl = url; prefs.token = token
                status = "Checking…"
                scope.launch {
                    status = try { api.requests(); "Connected" } catch (e: Exception) { e.message }
                    if (status == "Connected") onSaved()
                }
            }) { Text("Save and test") }
        }
        status?.let { Text(it, color = if (it == "Connected") MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error) }

        HorizontalDivider(Modifier.padding(vertical = 8.dp))
        Text("App", style = MaterialTheme.typography.titleMedium)
        Text("Version ${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE})", style = MaterialTheme.typography.bodyMedium)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = {
                scope.launch {
                    update = try {
                        val r = api.latestRelease(BuildConfig.RELEASES_REPO)
                        apkUrl = r.apkUrl?.takeIf { r.build > BuildConfig.VERSION_CODE }
                        if (apkUrl != null) "Version ${r.versionName} (build ${r.build}) is available"
                        else "You have the latest version"
                    } catch (e: Exception) { e.message }
                }
            }) { Text("Check for update") }
            apkUrl?.let { link ->
                Button(onClick = { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(link))) }) { Text("Download") }
            }
        }
        update?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
    }
}
