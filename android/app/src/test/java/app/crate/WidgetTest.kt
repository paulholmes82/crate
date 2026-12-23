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
        provideComposable { WidgetContent(WidgetState(NowPlaying(enabled = true, sessions = listOf(paused)))) }
        onNode(hasContentDescription("Play")).assertExists()
        onNode(hasContentDescription("Pause")).assertDoesNotExist()
    }

    @Test
    fun saysWhyWhenThereIsNothingToShow() {
        runGlanceAppWidgetUnitTest {
            provideComposable { WidgetContent(WidgetState(NowPlaying(enabled = true))) }
            onNode(hasText("Nothing playing on Plex")).assertExists()
        }
        runGlanceAppWidgetUnitTest {
            provideComposable { WidgetContent(WidgetState(NowPlaying(enabled = false))) }
            onNode(hasText("Plex isn't set up on Crate's server")).assertExists()
        }
        runGlanceAppWidgetUnitTest {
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
