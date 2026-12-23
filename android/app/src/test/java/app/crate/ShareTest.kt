package app.crate

import android.content.Intent
import androidx.test.core.app.ApplicationProvider
import app.crate.data.Api
import app.crate.data.Prefs
import app.crate.data.ShareResult
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.util.concurrent.TimeUnit

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class ShareTest {
    private val server = MockWebServer()

    @After
    fun stop() = server.shutdown()

    private fun shared(text: String) = parse(Intent(Intent.ACTION_SEND).putExtra(Intent.EXTRA_TEXT, text))

    @Test
    fun aSharedLinkGoesToTheServerWithTheWordsKeptToSearchFor() {
        assertEquals(Incoming.Share("Universalis by Hammock https://open.spotify.com/album/1abc", "Universalis by Hammock"),
            shared("Universalis by Hammock https://open.spotify.com/album/1abc"))
        assertEquals(Incoming.Search("Hammock Universalis"), shared("Hammock   Universalis"))  // no link: just search
        assertEquals(null, shared("   "))
    }

    @Test
    fun theAlbumsPageWhenFound_elseASearch() {
        assertEquals("album?id=rg-1&artist=Hammock&title=Universalis",
            shareDestination(ShareResult(true, "Hammock", "Universalis", id = "rg-1"), "x"))
        assertEquals("album?id=&artist=Hammock&title=Universalis",  // the album page looks it up by name
            shareDestination(ShareResult(true, "Hammock", "Universalis"), "x"))
        assertEquals("search?q=Rick%20Astley%20Never%20Gonna", shareDestination(
            ShareResult(true, "Rick Astley", null, track = "Never Gonna"), "x"))
        assertEquals("search?q=Universalis%20by%20Hammock", shareDestination(ShareResult(false), "Universalis by Hammock"))
        assertEquals("search?q=Universalis", shareDestination(null, "Universalis"))  // server unreachable
        assertEquals(null, shareDestination(ShareResult(false), ""))
    }

    @Test
    fun postsTheSharedText() = runBlocking {
        server.enqueue(MockResponse().setBody("""{"found":true,"artist":"Hammock","album":"Universalis",
            "track":null,"source":"spotify","id":"rg-1"}"""))
        val api = Api(Prefs(ApplicationProvider.getApplicationContext()).apply {
            serverUrl = server.url("/").toString(); token = "t"
        })
        assertEquals("rg-1", api.share("https://open.spotify.com/album/1abc").id)
        val req = server.takeRequest(1, TimeUnit.SECONDS)!!
        assertEquals("/share", req.requestUrl!!.encodedPath)
        assertTrue(req.body.readUtf8().contains("open.spotify.com/album/1abc"))
    }
}
