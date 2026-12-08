package app.crate.data

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlinx.coroutines.delay

/** The request list, shared by every screen (Requests tab and its badge). Polled while the app is open. */
class Jobs(private val api: Api) {
    var list by mutableStateOf<List<Job>?>(null)
        private set
    var error by mutableStateOf<String?>(null)
        private set

    val needsYou get() = list.orEmpty().count { it.status == "needs_attention" }

    suspend fun refresh() {
        try {
            list = api.requests().filter { it.status != "cancelled" }
            error = null
        } catch (e: Exception) {
            error = e.message
        }
    }

    /** Runs until cancelled, e.g. by the app going to the background. */
    suspend fun poll(everyMs: Long = 5_000) {
        while (true) { refresh(); delay(everyMs) }
    }
}
