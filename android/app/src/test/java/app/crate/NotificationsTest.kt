package app.crate

import app.crate.push.Push
import android.Manifest
import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import androidx.test.core.app.ApplicationProvider
import androidx.work.ListenableWorker
import androidx.work.testing.TestListenableWorkerBuilder
import androidx.work.testing.WorkManagerTestInitHelper
import app.crate.data.Job
import app.crate.data.Prefs
import app.crate.push.ActionReceiver
import app.crate.push.CheckWorker
import app.crate.push.CratePushService
import app.crate.push.Notify
import app.crate.push.PushEvent
import app.crate.push.changes
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowLooper
import org.unifiedpush.android.connector.data.PublicKeySet
import org.unifiedpush.android.connector.data.PushEndpoint
import org.unifiedpush.android.connector.data.PushMessage
import java.util.concurrent.TimeUnit

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class NotificationsTest {
    private val app: Application = ApplicationProvider.getApplicationContext()
    private val nm get() = app.getSystemService(NotificationManager::class.java)
    private val server = MockWebServer()
    private lateinit var prefs: Prefs

    @Before
    fun setUp() {
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        WorkManagerTestInitHelper.initializeTestWorkManager(app)
        prefs = Prefs(app).apply { serverUrl = server.url("/").toString(); token = "t" }
    }

    @After
    fun stop() = server.shutdown()

    private fun posted(): List<Pair<Int, Notification>> = shadowOf(nm).allNotifications.let { all ->
        all.map { n -> (shadowOf(nm).activeNotifications.first { it.notification == n }.id) to n }
    }

    private fun pushFromServer(json: String) =
        Robolectric.buildService(CratePushService::class.java).create().get()
            .onMessage(PushMessage(json.toByteArray(), true), "default")

    @Test
    fun aPushFromTheServerBecomesANotificationOnItsChannel_oneperAlbum() {
        pushFromServer("""{"v":1,"kind":"imported","title":"Got it: Hammock – Universalis",
            "body":"12 tracks checked, tagged and in your library.","id":7,"artist":"Hammock","album":"Universalis",
            "date":null,"something_new":1}""")
        val (id, n) = posted().single()
        assertEquals(7, id)
        assertEquals("in_library", n.channelId)
        assertEquals("Got it: Hammock – Universalis", n.extras.getString(Notification.EXTRA_TITLE))
        val open = shadowOf(n.contentIntent).savedIntent
        assertEquals("crate://request/7", open.dataString)
        assertEquals(MainActivity::class.java.name, open.component!!.className)

        // News about the same album replaces its notification rather than stacking up
        pushFromServer("""{"kind":"downloading","title":"Downloading: Hammock – Universalis","id":7}""")
        assertEquals(1, shadowOf(nm).activeNotifications.size)
        assertEquals("downloading", shadowOf(nm).activeNotifications.single().notification.channelId)
    }

    @Test
    fun newPicksOpenTheirIssue_andOnlyCrateLinksAreFollowed() {
        pushFromServer("""{"kind":"new_picks","title":"New from your artists: 2 albums","body":"Hammock – Undercurrents",
            "url":"crate://picks?week=2026-12-08&title=From%20your%20artists"}""")
        val n = shadowOf(nm).activeNotifications.single().notification
        assertEquals("new_picks", n.channelId)
        assertEquals("crate://picks?week=2026-12-08&title=From%20your%20artists",
            shadowOf(n.contentIntent).savedIntent.dataString)
        assertEquals("crate://requests", Notify.link(null, "https://example.com/phish"))
        assertEquals("crate://request/4", Notify.link(4, null))
    }

    @Test
    fun needsYouHasOpenAndUseBestSource_whichPicksIt() {
        pushFromServer("""{"kind":"needs_attention","title":"Needs a hand: A – B","body":"Best match scored only 0.6.",
            "id":3,"candidate":41}""")
        val n = shadowOf(nm).activeNotifications.single().notification
        assertEquals("needs_you", n.channelId)
        assertEquals(listOf("Open", "Use best source"), n.actions.map { it.title.toString() })

        server.enqueue(MockResponse().setBody("""{"id":3,"artist":"A","album":"B","status":"downloading"}"""))
        val use = shadowOf(n.actions[1].actionIntent).savedIntent
        ActionReceiver().onReceive(app, use)
        val req = server.takeRequest(5, TimeUnit.SECONDS)!!
        assertEquals("/requests/3/candidates/41/pick", req.requestUrl!!.encodedPath)
        repeat(50) { if (shadowOf(nm).activeNotifications.isNotEmpty()) { Thread.sleep(50); ShadowLooper.idleMainLooper() } }
        assertTrue(shadowOf(nm).activeNotifications.isEmpty()) // done with: the notification goes
    }

    @Test
    fun everyKindHasAChannel_andChannelsAreCreated() {
        Notify.ensureChannels(app)
        val ids = nm.notificationChannels.map { it.id }.toSet()
        assertEquals(setOf("in_library", "needs_you", "waiting", "gave_up", "downloading", "new_picks", "plex_check", "library", "weekly", "other"), ids)
        assertEquals(NotificationManager.IMPORTANCE_MIN, nm.getNotificationChannel("downloading").importance)
    }

    @Test
    fun aNowPlayingPushIsSilent_itOnlyWakesTheWidget() {
        pushFromServer("""{"v":1,"kind":"nowplaying","title":"","body":""}""")
        assertTrue(shadowOf(nm).activeNotifications.isEmpty())
    }

    @Test
    fun aPlexCheckOpensTheAlbumInPlex() {
        pushFromServer("""{"v":1,"kind":"plex_check","title":"Check in Plex: Hammock – Universalis",
            "body":"Plex shows 8 of its 10 tracks.","id":7,"url":"https://app.plex.tv/desktop/#!/server/M/details"}""")
        val n = shadowOf(nm).activeNotifications.single()
        assertEquals("plex_check", n.notification.channelId)
        val intent = shadowOf(n.notification.contentIntent).savedIntent
        assertEquals("https://app.plex.tv/desktop/#!/server/M/details", intent.dataString)
    }

    @Test
    fun nothingIsShownWithoutPermission() {
        shadowOf(app).denyPermissions(Manifest.permission.POST_NOTIFICATIONS)
        pushFromServer("""{"kind":"imported","title":"x","id":1}""")
        assertTrue(shadowOf(nm).activeNotifications.isEmpty())
    }

    @Test
    fun aNewEndpointIsSentToTheServer() {
        server.enqueue(MockResponse().setBody("""{"id":1,"devices":1}"""))
        Robolectric.buildService(CratePushService::class.java).create().get().onNewEndpoint(
            PushEndpoint("https://ntfy.sh/upABC?up=1", PublicKeySet("BPUB", "AUTH")), "default")
        val req = server.takeRequest(5, TimeUnit.SECONDS)!!
        assertEquals("/devices", req.requestUrl!!.encodedPath)
        val body = req.body.readUtf8()
        assertTrue(body, "\"endpoint\":\"https://ntfy.sh/upABC?up=1\"" in body && "\"p256dh\":\"BPUB\"" in body &&
            "\"auth\":\"AUTH\"" in body)
        repeat(100) { if (prefs.pushSentTo.isEmpty()) Thread.sleep(20) }
        assertEquals("https://ntfy.sh/upABC?up=1", prefs.pushSentTo)
    }

    private fun job(id: Int, status: String, reason: String? = null) =
        Job(id = id, artist = "A$id", album = "B$id", status = status, reason = reason)

    @Test
    fun theFallbackNotifiesOnlyAboutChanges() {
        val before = mapOf(1 to "downloading", 2 to "searching", 3 to "downloading", 4 to "waiting_retry")
        val now = listOf(job(1, "imported"), job(2, "needs_attention", "pick one"), job(3, "waiting_retry", "stalled"),
            job(4, "waiting_retry"), job(5, "not_released", "Not out until 11 Dec 2026"), job(6, "queued"))
        val e = changes(before, now, firstLook = false).associateBy { it.id }
        assertEquals(setOf(1, 2, 3, 5), e.keys)
        assertEquals("imported", e[1]!!.kind)
        assertEquals("needs_attention", e[2]!!.kind); assertEquals("pick one", e[2]!!.body)
        assertEquals("retrying", e[3]!!.kind)
        assertEquals("not_released", e[5]!!.kind)
        assertTrue(changes(emptyMap(), now, firstLook = true).isEmpty())
    }

    @Test
    fun theFallbackWorkerRemembersStatusesAndNotifiesNextTime() = runBlocking {
        val list = """[{"id":1,"artist":"Hammock","album":"Universalis","status":"%s"}]"""
        server.enqueue(MockResponse().setBody(list.format("downloading")))
        server.enqueue(MockResponse().setBody(list.format("imported")))
        val worker = TestListenableWorkerBuilder<CheckWorker>(app as Context).build()
        assertEquals(ListenableWorker.Result.success(), worker.doWork())
        assertTrue(shadowOf(nm).activeNotifications.isEmpty()) // first look: no flood
        assertEquals(mapOf(1 to "downloading"), prefs.seenStatuses)
        assertEquals(ListenableWorker.Result.success(), worker.doWork())
        val n = shadowOf(nm).activeNotifications.single()
        assertEquals("Got it: Hammock – Universalis", n.notification.extras.getString(Notification.EXTRA_TITLE))
    }

    @Test
    fun unreadablePushesAreIgnored() {
        assertNull(PushEvent.parse("not json".toByteArray()))
        pushFromServer("garbage")
        assertTrue(shadowOf(nm).activeNotifications.isEmpty())
    }

    @Test
    fun theFallbackAnnouncesTheFirstRequestEver() = runBlocking {
        server.enqueue(MockResponse().setBody("[]"))
        server.enqueue(MockResponse().setBody("""[{"id":1,"artist":"Hammock","album":"Universalis","status":"imported"}]"""))
        val worker = TestListenableWorkerBuilder<CheckWorker>(app as Context).build()
        worker.doWork()
        worker.doWork()
        assertEquals(1, shadowOf(nm).activeNotifications.size)
    }

    @Test
    fun theFallbackStartsAfreshAfterInstantNotificationsStop() = runBlocking {
        val list = """[{"id":1,"artist":"A","album":"One","status":"imported"},{"id":2,"artist":"B","album":"Two","status":"imported"}]"""
        prefs.seenStatuses = mapOf(1 to "queued")  // from before instant notifications worked, months ago
        server.enqueue(MockResponse().setBody("""{"id":1,"devices":1}"""))
        prefs.pushSentTo = ""
        prefs.pushEndpoint = "https://ntfy.example/x"
        Push.sendEndpoint(app as Context)
        val until = System.currentTimeMillis() + 5000
        while (prefs.pushSentTo.isBlank() && System.currentTimeMillis() < until) Thread.sleep(20)
        server.enqueue(MockResponse().setBody(list))
        TestListenableWorkerBuilder<CheckWorker>(app as Context).build().doWork()
        assertTrue(shadowOf(nm).activeNotifications.isEmpty())
    }

    @Test
    fun theSundaySummaryHasItsOwnChannelAndOpensTheRequests() {
        pushFromServer("""{"v":1,"kind":"weekly","title":"Your week: 2 new albums",
            "body":"Arrived: Hammock – Mysterium.\nNeeds you: Low – HEY WHAT.","url":"crate://requests"}""")
        val n = posted().single().second
        assertEquals("weekly", n.channelId)
        assertEquals("crate://requests", shadowOf(n.contentIntent).savedIntent.dataString)
    }
}
