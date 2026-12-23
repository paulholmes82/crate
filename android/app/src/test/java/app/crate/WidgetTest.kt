package app.crate

import android.graphics.Bitmap
import android.util.Base64
import androidx.glance.appwidget.testing.unit.runGlanceAppWidgetUnitTest
import androidx.glance.testing.unit.hasContentDescription
import androidx.glance.testing.unit.hasText
import androidx.glance.testing.unit.hasTextEqualTo
import androidx.test.core.app.ApplicationProvider
import app.crate.data.Api
import app.crate.data.Downloading
import app.crate.data.NowPlaying
import app.crate.data.PlexSession
import app.crate.data.Prefs
import app.crate.widget.WidgetContent
import app.crate.widget.WidgetData
import app.crate.widget.WidgetState
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.ByteArrayOutputStream
import java.util.concurrent.TimeUnit

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class WidgetTest {
    private val server = MockWebServer()

    @After
    fun stop() = server.shutdown()

    private val playing = PlexSession(id = "6", title = "Alliance", artist = "GLOK", album = "Alliance",
        state = "playing", player = "Desk", playerId = "desk")
    private val paused = playing.copy(id = "5", title = "No More Dying", state = "paused", player = "Kitchen", playerId = "pi")

    @Test
    fun showsTheTrackAndControlsAndDownloads() = runGlanceAppWidgetUnitTest {
        setContext(ApplicationProvider.getApplicationContext())
        provideComposable {
            WidgetContent(WidgetState(NowPlaying(enabled = true, sessions = listOf(playing),
                downloading = listOf(Downloading(3, "Hammock", "Universalis", 4, 10)))))
        }
        onNode(hasTextEqualTo("Alliance")).assertExists()
        onNode(hasTextEqualTo("GLOK")).assertExists()
        onNode(hasText("Alliance · on Desk")).assertExists()
        onNode(hasContentDescription("Previous track")).assertExists()
        onNode(hasContentDescription("Pause")).assertExists()       // it's playing, so the middle button pauses
        onNode(hasContentDescription("Next track")).assertExists()
        onNode(hasText("↓ Hammock – Universalis  4/10")).assertExists()
    }

    @Test
    fun withACoverItFillsTheWidgetAndTheControlsStay() = runGlanceAppWidgetUnitTest {
        setContext(ApplicationProvider.getApplicationContext())
        val cover = Bitmap.createBitmap(64, 64, Bitmap.Config.ARGB_8888)
        provideComposable {
            WidgetContent(WidgetState(NowPlaying(enabled = true, sessions = listOf(playing),
                downloading = listOf(Downloading(3, "Hammock", "Universalis", 4, 10))), covers = mapOf("6" to cover)))
        }
        onNode(hasContentDescription("Cover of Alliance")).assertExists()
        onNode(hasTextEqualTo("Alliance")).assertExists()
        onNode(hasTextEqualTo("GLOK")).assertExists()
        onNode(hasContentDescription("Previous track")).assertExists()
        onNode(hasContentDescription("Pause")).assertExists()
        onNode(hasContentDescription("Next track")).assertExists()
        onNode(hasText("↓ Hammock – Universalis  4/10")).assertExists()
    }

    @Test
    fun aPausedTrackOffersPlay() = runGlanceAppWidgetUnitTest {
        setContext(ApplicationProvider.getApplicationContext())
        provideComposable { WidgetContent(WidgetState(NowPlaying(enabled = true, sessions = listOf(paused)))) }
        onNode(hasContentDescription("Play")).assertExists()
        onNode(hasContentDescription("Pause")).assertDoesNotExist()
    }

    @Test
    fun saysWhyWhenThereIsNothingToShow() {
        runGlanceAppWidgetUnitTest {
        setContext(ApplicationProvider.getApplicationContext())
            provideComposable { WidgetContent(WidgetState(NowPlaying(enabled = true))) }
            onNode(hasText("Nothing playing on Plex")).assertExists()
        }
        runGlanceAppWidgetUnitTest {
        setContext(ApplicationProvider.getApplicationContext())
            provideComposable { WidgetContent(WidgetState(NowPlaying(enabled = false))) }
            onNode(hasText("Plex isn't set up on Crate's server")).assertExists()
        }
        runGlanceAppWidgetUnitTest {
        setContext(ApplicationProvider.getApplicationContext())
            provideComposable { WidgetContent(WidgetState(error = "Can't reach the Crate server (timeout)")) }
            onNode(hasText("Can't reach the Crate server (timeout)")).assertExists()
            onNode(hasText("Tap to try again")).assertExists()
        }
    }

    @Test
    fun refreshesOftenOnlyWhileMusicPlaysAndTheScreenIsOn() {
        val on = WidgetState(NowPlaying(enabled = true, sessions = listOf(playing)))
        assertEquals(30L, WidgetData.nextRefreshSeconds(on, screenOn = true))
        assertEquals(300L, WidgetData.nextRefreshSeconds(on, screenOn = false))
        assertEquals(900L, WidgetData.nextRefreshSeconds(WidgetState(NowPlaying(enabled = true, sessions = listOf(paused))), true))
        assertEquals(900L, WidgetData.nextRefreshSeconds(WidgetState(error = "x"), true))
    }

    @Test
    fun withPlexsWebhookLiveItBarelyChecksOnItsOwn() {
        val live = WidgetState(NowPlaying(enabled = true, sessions = listOf(playing), live = true))
        assertEquals(600L, WidgetData.nextRefreshSeconds(live, screenOn = true, pushed = true))
        assertEquals(30L, WidgetData.nextRefreshSeconds(live, screenOn = true, pushed = false))  // pushes don't reach it
        val notLive = WidgetState(NowPlaying(enabled = true, sessions = listOf(playing), live = false))
        assertEquals(30L, WidgetData.nextRefreshSeconds(notLive, screenOn = true, pushed = true))
    }

    @Test
    fun plexSettingsSayWhetherInstantUpdatesAreOn() {
        assertEquals("Instant updates are off: the widget checks every 30 seconds while music plays",
            app.crate.ui.plexWebhookLine(app.crate.data.PlexWebhook(enabled = true, registered = false)))
        assertEquals("Instant updates are on (waiting for Plex: play something)",
            app.crate.ui.plexWebhookLine(app.crate.data.PlexWebhook(enabled = true, registered = true)))
        assertEquals("Can't reach plex.tv to check instant updates",
            app.crate.ui.plexWebhookLine(app.crate.data.PlexWebhook(enabled = true, registered = null)))
    }

    @Test
    fun registersAsUnderstandingNowPlayingPushesAndFilesPlexChecksInTheirOwnChannel() {
        val sent = kotlinx.serialization.json.Json.encodeToString(app.crate.data.NewDevice.serializer(),
            app.crate.data.NewDevice("https://push.example/x", features = listOf("nowplaying")))
        assert(sent.contains("\"features\":[\"nowplaying\"]")) { sent }
        assertEquals(app.crate.push.Channel.PlexCheck, app.crate.push.Channel.of("plex_check"))
    }

    @Test
    fun decodesTheCoverFromItsDataUrl() {
        val png = ByteArrayOutputStream().also {
            Bitmap.createBitmap(4, 4, Bitmap.Config.ARGB_8888).compress(Bitmap.CompressFormat.PNG, 100, it)
        }.toByteArray()
        val bmp = WidgetData.decode("data:image/png;base64," + Base64.encodeToString(png, Base64.NO_WRAP))
        assertNotNull(bmp)
        assertEquals(4, bmp!!.width)
    }

    @Test
    fun talksToTheRightEndpoints() = runBlocking {
        server.enqueue(MockResponse().setBody("""{"enabled":true,"error":null,"sessions":[{"id":"6","title":"Alliance",
            "artist":"GLOK","album":"Alliance","duration_ms":300000,"offset_ms":1,"state":"playing","player":"Desk",
            "player_id":"desk","art":null}],"downloading":[{"id":3,"artist":"Hammock","album":"Universalis",
            "tracks_done":4,"tracks_total":10}]}"""))
        server.enqueue(MockResponse().setBody("""{"ok":true,"via":"plex"}"""))
        val api = Api(Prefs(ApplicationProvider.getApplicationContext()).apply {
            serverUrl = server.url("/").toString(); token = "t"
        })
        val np = api.nowPlaying()
        assertEquals("Alliance", np.sessions.single().title)
        assertEquals(10, np.downloading.single().tracksTotal)
        assertEquals("/nowplaying", server.takeRequest(1, TimeUnit.SECONDS)!!.requestUrl!!.encodedPath)
        api.playerCommand("desk", "next")
        val cmd = server.takeRequest(1, TimeUnit.SECONDS)!!
        assertEquals("POST", cmd.method)
        assertEquals("/nowplaying/desk/next", cmd.requestUrl!!.encodedPath)
    }
}
