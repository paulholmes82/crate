package app.crate.push

import android.app.Activity
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import android.util.Log
import androidx.core.app.NotificationManagerCompat
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import app.crate.data.Api
import app.crate.data.NewDevice
import app.crate.data.Prefs
import app.crate.widget.WidgetRefresh
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import org.unifiedpush.android.connector.FailedReason
import org.unifiedpush.android.connector.PushService
import org.unifiedpush.android.connector.UnifiedPush
import org.unifiedpush.android.connector.data.PushEndpoint
import org.unifiedpush.android.connector.data.PushMessage
import java.util.concurrent.TimeUnit

private const val TAG = "CratePush"

/** How notifications reach this phone. */
enum class Delivery { Instant, Checking, Off }

object Push {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private const val CHECK = "crate-check"

    /**
     * Called when the app starts (once the server is set up): use the ntfy app for instant notifications if it's
     * installed, else check every 15 minutes. Re-sends the endpoint to the server each time, which is harmless.
     */
    fun start(activity: Activity) {
        val prefs = Prefs(activity)
        Notify.ensureChannels(activity)
        UnifiedPush.tryUseCurrentOrDefaultDistributor(activity) { ok ->
            if (ok) {
                UnifiedPush.register(activity, messageForDistributor = "Crate: album requests")
                if (prefs.pushEndpoint.isNotBlank()) sendEndpoint(activity)
            } else {
                prefs.pushProblem = "Install the ntfy app for instant notifications."
                useFallback(activity)
            }
        }
    }

    fun delivery(context: Context): Delivery {
        val prefs = Prefs(context)
        return when {
            !Notify.allowed(context) -> Delivery.Off
            prefs.pushEndpoint.isNotBlank() && prefs.pushSentTo == prefs.pushEndpoint -> Delivery.Instant
            else -> Delivery.Checking
        }
    }

    fun distributor(context: Context): String? = UnifiedPush.getAckDistributor(context)

    /** Pushes reach this phone (whether or not notifications are allowed: the widget's wake-ups are silent). */
    fun instant(context: Context): Boolean {
        val prefs = Prefs(context)
        return prefs.pushEndpoint.isNotBlank() && prefs.pushSentTo == prefs.pushEndpoint
    }

    internal fun onEndpoint(context: Context, url: String, p256dh: String?, auth: String?) {
        val prefs = Prefs(context)
        prefs.pushEndpoint = url
        prefs.pushP256dh = p256dh.orEmpty()
        prefs.pushAuth = auth.orEmpty()
        sendEndpoint(context)
    }

    /** Tells the server where to push. Until it has accepted, the 15-minute check stays on. */
    fun sendEndpoint(context: Context) {
        val app = context.applicationContext
        val prefs = Prefs(app)
        if (prefs.pushEndpoint.isBlank() || !prefs.configured) return
        scope.launch {
            try {
                Api(prefs).registerDevice(NewDevice(prefs.pushEndpoint, prefs.pushP256dh.ifBlank { null },
                    prefs.pushAuth.ifBlank { null }, "${Build.MANUFACTURER} ${Build.MODEL}".trim(),
                    features = listOf("nowplaying")))
                prefs.pushSentTo = prefs.pushEndpoint
                prefs.pushProblem = ""
                work(app)?.cancelUniqueWork(CHECK)
                prefs.seenStatuses = null  // if the check is ever needed again, it starts from how things are then
            } catch (e: Exception) {
                Log.w(TAG, "couldn't register with the server", e)
                prefs.pushProblem = "Couldn't tell Crate where to send notifications (${e.message}). Checking every 15 minutes."
                useFallback(app)
            }
        }
    }

    internal fun onGone(context: Context, why: String) {
        val prefs = Prefs(context)
        val old = prefs.pushEndpoint
        prefs.pushEndpoint = ""; prefs.pushSentTo = ""; prefs.pushProblem = why
        useFallback(context)
        if (old.isNotBlank() && prefs.configured) scope.launch { runCatching { Api(prefs).unregisterDevice(old) } }
    }

    fun useFallback(context: Context) {
        val req = PeriodicWorkRequestBuilder<CheckWorker>(15, TimeUnit.MINUTES)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .build()
        work(context)?.enqueueUniquePeriodicWork(CHECK, ExistingPeriodicWorkPolicy.KEEP, req)
    }

    private fun work(context: Context): WorkManager? =
        runCatching { WorkManager.getInstance(context.applicationContext) }
            .onFailure { Log.w(TAG, "WorkManager unavailable", it) }.getOrNull()
}

/** Receives Crate's events from the ntfy app (UnifiedPush). */
class CratePushService : PushService() {
    override fun onNewEndpoint(endpoint: PushEndpoint, instance: String) {
        Log.i(TAG, "new endpoint")
        Push.onEndpoint(this, endpoint.url, endpoint.pubKeySet?.pubKey, endpoint.pubKeySet?.auth)
    }

    override fun onMessage(message: PushMessage, instance: String) {
        val e = PushEvent.parse(message.content)
        when {
            e == null -> Log.w(TAG, "unreadable push (decrypted=${message.decrypted})")
            e.kind == "nowplaying" -> WidgetRefresh.now(this)  // silent: Plex's playback changed
            else -> Notify.show(this, e)
        }
    }

    override fun onRegistrationFailed(reason: FailedReason, instance: String) {
        Log.w(TAG, "registration failed: $reason")
        Push.onGone(this, "The ntfy app couldn't register Crate ($reason). Checking every 15 minutes.")
    }

    override fun onUnregistered(instance: String) {
        Push.onGone(this, "The ntfy app stopped sending Crate notifications. Checking every 15 minutes.")
    }
}

/** The fallback: every 15 minutes, compare request statuses with last time and notify about changes. */
class CheckWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val prefs = Prefs(applicationContext)
        if (!prefs.configured) return Result.success()
        val jobs = try { Api(prefs).requests() } catch (e: Exception) { return Result.retry() }
        val seen = prefs.seenStatuses
        changes(seen.orEmpty(), jobs, firstLook = seen == null).forEach { Notify.show(applicationContext, it) }
        prefs.seenStatuses = jobs.associate { it.id to it.status }
        return Result.success()
    }
}

/** "Use best source" on a Needs you notification. */
class ActionReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Notify.ACTION_USE_BEST) return
        val id = intent.getIntExtra(Notify.EXTRA_ID, -1)
        val candidate = intent.getIntExtra(Notify.EXTRA_CANDIDATE, -1)
        if (id < 0 || candidate < 0) return
        val pending: PendingResult? = goAsync() // null only when called directly, as in tests
        CoroutineScope(Dispatchers.IO).launch {
            val app = context.applicationContext
            val result = try {
                Api(Prefs(app)).pick(id, candidate)
                PushEvent(kind = "downloading", title = "Downloading from the best source", body = "Crate is on it.", id = id)
            } catch (e: Exception) {
                PushEvent(kind = "needs_attention", title = "Couldn't pick the source", body = e.message.orEmpty(), id = id)
            }
            NotificationManagerCompat.from(app).cancel(id)
            if (result.kind == "needs_attention") Notify.show(app, result)
            pending?.finish()
        }
    }
}
