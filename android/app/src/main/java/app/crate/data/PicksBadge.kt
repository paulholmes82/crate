package app.crate.data

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlinx.coroutines.delay

/** The Picks tab's badge: issues (a newsletter, or new releases from your artists) you haven't opened yet. */
class PicksBadge(private val api: Api, private val prefs: Prefs) {
    var issues by mutableStateOf<List<PicksIssue>>(emptyList())
        private set
    private var seen by mutableStateOf(prefs.seenIssues.orEmpty())

    val unseen get() = issues.count { it.count > 0 && it.key !in seen }

    suspend fun refresh() {
        val list = try { api.pickIssues() } catch (e: Exception) { return }
        issues = list
        // The first time, everything already there counts as seen: the badge is for what arrives next.
        if (prefs.seenIssues == null) seen(list.map { it.key })
    }

    fun seen(keys: Collection<String>) {
        val current = issues.map { it.key }.toSet()
        seen = seen.filter { current.isEmpty() || it in current }.toSet() + keys  // forget deleted issues
        prefs.seenIssues = seen
    }

    suspend fun poll(everyMs: Long = 10 * 60_000L) {
        while (true) { refresh(); delay(everyMs) }
    }
}
