package io.github.nebezpechnoste.familymon

import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithText
import androidx.test.core.app.ActivityScenario
import io.github.nebezpechnoste.familymon.app.BuildConfig
import java.io.File
import java.io.IOException
import java.net.InetSocketAddress
import java.net.Proxy
import java.net.ProxySelector
import java.net.SocketAddress
import java.net.URI
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment

/**
 * What installed phones hang on, and that the parts are put together. A release is tested with its
 * own version and address (scripts/release-app.sh), so nothing here may count on the defaults.
 */
@RunWith(RobolectricTestRunner::class)
class MainActivityTest {
    @get:Rule
    val screen = createEmptyComposeRule()

    private val proxies = ProxySelector.getDefault()

    /** A build with an address looks for updates at the start: no test may reach that server. */
    @Before
    fun offline() = ProxySelector.setDefault(object : ProxySelector() {
        override fun select(uri: URI) = listOf(Proxy(Proxy.Type.HTTP, InetSocketAddress("127.0.0.1", 1)))

        override fun connectFailed(uri: URI, at: SocketAddress, why: IOException) = Unit
    })

    @After
    fun online() = ProxySelector.setDefault(proxies)

    @Test
    fun `it opens with its name, the laptops and its version`() {
        ActivityScenario.launch(MainActivity::class.java).use {
            for (text in listOf("familymon", "No laptop yet", "Version ${BuildConfig.VERSION_NAME}")) {
                screen.onNodeWithText(text).assertIsDisplayed()
            }
            screen.onAllNodesWithText("Check for updates")
                .assertCountEquals(if (BuildConfig.UPDATE_URL.isEmpty()) 0 else 1)
        }
    }

    @Test
    fun `the laptops are in the file that they have always been in`() {
        File(RuntimeEnvironment.getApplication().noBackupFilesDir, "laptops").writeText("not to be read without its key")
        ActivityScenario.launch(MainActivity::class.java).use {
            screen.onNodeWithText("The saved laptops cannot be read any more", substring = true).assertIsDisplayed()
        }
    }

    @Test
    fun `the class has the name that the icons of installed phones start`() =
        assertEquals("io.github.nebezpechnoste.familymon.MainActivity", MainActivity::class.java.name)
}
