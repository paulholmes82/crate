package app.crate

import androidx.test.core.app.ApplicationProvider
import app.crate.data.Api
import app.crate.data.ApiException
import app.crate.data.Prefs
import app.crate.data.Route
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
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.util.concurrent.TimeUnit

/** Home first, Cloudflare as the fallback, and the service token only ever sent to Cloudflare. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class ApiRoutingTest {
    private val home = MockWebServer()
    private val remote = MockWebServer()
    private lateinit var prefs: Prefs
    private val nobody = "http://127.0.0.1:9" // nothing listens there: connection refused

    @Before
    fun setUp() {
        home.start(); remote.start()
        prefs = Prefs(ApplicationProvider.getApplicationContext())
        prefs.token = "tok"
        prefs.accessId = "CF-Access-Client-Id: abc.access" // pasted with the header name
        prefs.accessSecret = "s3cret"
    }

    @After
    fun tearDown() { home.shutdown(); remote.shutdown() }

    private fun ok(body: String = "[]") = MockResponse().setBody(body).setHeader("Content-Type", "application/json")

    @Test
    fun usesHomeWhenItAnswers_andNeverSendsTheServiceTokenThere() = runBlocking {
        prefs.serverUrl = home.url("/").toString(); prefs.remoteUrl = remote.url("/").toString()
        home.enqueue(ok())
        val api = Api(prefs)
        assertEquals(0, api.requests().size)
        assertEquals(Route.Home, api.route)
        val req = home.takeRequest(1, TimeUnit.SECONDS)!!
        assertEquals("Bearer tok", req.getHeader("Authorization"))
        assertNull(req.getHeader("CF-Access-Client-Id"))
        assertNull(req.getHeader("CF-Access-Client-Secret"))
        assertEquals(0, remote.requestCount)
    }

    @Test
    fun fallsBackToCloudflareWhenHomeCantBeReached_thenGoesThereFirst() = runBlocking {
        prefs.serverUrl = nobody; prefs.remoteUrl = remote.url("/").toString()
        remote.enqueue(ok()); remote.enqueue(ok())
        val api = Api(prefs)
        api.requests()
        assertEquals(Route.Remote, api.route)
        val req = remote.takeRequest(1, TimeUnit.SECONDS)!!
        assertEquals("abc.access", req.getHeader("CF-Access-Client-Id")) // header name stripped
        assertEquals("s3cret", req.getHeader("CF-Access-Client-Secret"))
        assertEquals("Bearer tok", req.getHeader("Authorization"))
        api.requests() // remembered: straight to Cloudflare
        assertEquals(2, remote.requestCount)
    }

    @Test
    fun anErrorFromHomeIsFinal_noFallback() = runBlocking {
        prefs.serverUrl = home.url("/").toString(); prefs.remoteUrl = remote.url("/").toString()
        home.enqueue(MockResponse().setResponseCode(401))
        val e = runCatching { Api(prefs).requests() }.exceptionOrNull()
        assertTrue(e is ApiException && "token" in e.message!!)
        assertEquals(0, remote.requestCount)
    }

    @Test
    fun saysSoWhenCloudflareRefusesTheServiceToken() = runBlocking {
        prefs.serverUrl = ""; prefs.remoteUrl = remote.url("/").toString()
        remote.enqueue(MockResponse().setResponseCode(302)
            .setHeader("Location", "https://team.cloudflareaccess.com/cdn-cgi/access/login/crate"))
        remote.enqueue(MockResponse().setBody("<html>Sign in</html>").setHeader("Content-Type", "text/html"))
        remote.enqueue(MockResponse().setResponseCode(403).setBody("<html>Error ・ Cloudflare Access</html>")
            .setHeader("Content-Type", "text/html;charset=UTF-8"))
        val api = Api(prefs)
        repeat(3) {
            val e = runCatching { api.requests() }.exceptionOrNull()
            assertTrue(e?.message, e is ApiException && "Cloudflare didn't accept the service token" in e.message!!)
        }
    }

    @Test
    fun saysWhenNeitherAddressCanBeReached() = runBlocking {
        prefs.serverUrl = nobody; prefs.remoteUrl = "http://127.0.0.1:10"
        val e = runCatching { Api(prefs).requests() }.exceptionOrNull()
        assertTrue(e?.message, e is ApiException && "at home or through Cloudflare" in e.message!!)
    }

    @Test
    fun testChecksOneAddressOnly() = runBlocking {
        prefs.serverUrl = nobody; prefs.remoteUrl = remote.url("/").toString()
        remote.enqueue(ok())
        val api = Api(prefs)
        assertTrue(api.test(Route.Home) != null)  // home is down: an error message
        assertNull(api.test(Route.Remote))         // Cloudflare works
        assertEquals(1, remote.requestCount)
    }
}
