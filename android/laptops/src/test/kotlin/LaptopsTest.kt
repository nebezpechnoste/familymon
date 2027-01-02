package io.github.nebezpechnoste.familymon

import android.app.Application
import android.content.pm.PackageManager
import android.os.SystemClock
import androidx.activity.ComponentActivity
import androidx.compose.material3.Text
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.junit4.v2.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.swipeDown
import androidx.lifecycle.Lifecycle
import java.io.File
import java.io.IOException
import java.time.LocalDateTime
import java.time.OffsetDateTime
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.launch
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

/** The laptops on a host's own screens: as lines, and one of them as a page. */
@RunWith(RobolectricTestRunner::class)
@Config(qualifiers = "w411dp-h2000dp")
class LaptopsTest {
    @get:Rule
    val screen = createAndroidComposeRule<ComponentActivity>()

    private val file = File.createTempFile("laptops", null).apply { delete(); deleteOnExit() }
    private val kid = FakeDashboard()
    private val sister = FakeDashboard()
    private val away = FakeDashboard()
    private var clock = LocalDateTime.of(2027, 1, 11, 16, 20)
    private var newKey: String? = null
    private val model by lazy {
        AppModel(
            testStore(file).apply { save(listOf(KID, SISTER)) },
            connect = { _, laptop -> if (laptop.id == SISTER.id) sister else kid },
            keyAt = { newKey },
            io = Dispatchers.Main,
            now = { clock },
            connectAway = { _, _, _ -> away },
        )
    }
    private lateinit var laptops: Laptops
    private var backs = 0

    @Before
    fun allow() = shadowOf(RuntimeEnvironment.getApplication() as Application)
        .grantPermissions("android.permission.ACCESS_LOCAL_NETWORK")

    private fun pause(seconds: Long) {
        clock = clock.plusSeconds(seconds)
        screen.mainClock.advanceTimeBy(seconds * 1000)
        screen.waitForIdle()
    }

    private val line get() = laptops.lines!!.first()

    private fun showLines(asking: Boolean = true, ways: LaptopWays = LaptopWays()) {
        screen.setContent { laptops = rememberLaptops(model, asking, ways) }
        screen.waitUntil { laptops.lines != null }
        screen.waitForIdle()
    }

    private fun answer(state: State) {
        kid.state = Reply.Ok(state)
        pause(10)
    }

    private fun showPage(key: String = KID.pin, confirm: suspend (PressRequest) -> Boolean = { true }) {
        screen.setContent { LaptopPage(model, key, true, "Laptop", { Text("above") }, confirm) { backs++ } }
        screen.waitForIdle()
    }

    private fun back() {
        screen.runOnUiThread { screen.activity.onBackPressedDispatcher.onBackPressed() }
        screen.waitForIdle()
    }

    @Test
    fun `a line says what the card says, and what matters first`() {
        showLines()
        assertEquals(
            LaptopLine(
                KID.pin, "Kid", listOf("On schedule"),
                listOf("Games left 25 min of 1 h 30 min", "Open until 21:00"), 0, 0, clock,
                LaptopReach.ANSWERS, null, emptyList(),
                LaptopFacts(
                    OffsetDateTime.parse(STATE.now), LaptopOpen.OPEN, LocalDateTime.of(2027, 1, 11, 21, 0), null,
                ),
            ),
            line,
        )
        val tasks = listOf(
            Task("a", "", CLAIMED), Task("b"), Task("c", counts = false), Task("d", "", APPROVED, counts = false),
        )
        answer(
            STATE.copy(
                block = Block(true, "To-do list"), todo = Todo(holds = true, tasks = tasks),
                games = Games(true, "2027-01-11T16:07:00", failing = true), youtube = YouTube(ALLOW),
                limits = null, schoolBreak = "Winter",
                programs = Programs(listOf(Program("sonic\u202e\nfine"), Program(null)), more = 2),
            )
        )
        assertEquals(
            listOf(
                "School time until the to-do list is approved", "No games today, from 16:07",
                "⚠ Not in force: the game time could not be taken away. The laptop tries again every minute.",
                "YouTube allowed today, also in school time", "School break: Winter",
                "New program: ${childText("sonic\u202e\nfine")}, one used in personal time and 2 more. " +
                    "Tell your agent whether it is a game or fine.",
            ),
            line.now,
        )
        assertEquals(listOf("Game time and closing time are not known right now."), line.figures)
        assertEquals(1 to 1, line.openTasks to line.claimedTasks)
        answer(
            STATE.copy(
                routine = Routine(BEDTIME, "Bedtime", restOfDay = true),
                limits = Limits(openNow = false, openUntil = "21:00"),
            )
        )
        assertEquals(listOf("Laptop: closed now", "Bedtime for the rest of the day"), line.now)
        assertTrue(line.figures.isEmpty())
        answer(STATE.copy(routine = Routine(SCHOOL, "School", end = "2027-01-11T17:00:00"), block = Block(true, "Maths")))
        assertEquals(listOf("School time until 17:00", "School block is up: Maths"), line.now)
    }

    @Test
    fun `no answer is no fault, and the old words keep their time`() {
        showLines()
        val seen = clock
        kid.state = Reply.NoAnswer(false)
        pause(10)
        assertEquals(LaptopReach.NO_ANSWER, line.reach)
        assertEquals(seen to seen, line.since to line.asOf)
        assertNull("for a press only what holds now", line.facts)
        assertEquals("On schedule", line.now.first())
        assertTrue(line.faults.isEmpty())
        assertEquals(LaptopReach.ANSWERS, laptops.lines!![1].reach)
        answer(STATE)
        assertEquals(LaptopReach.ANSWERS, line.reach)
        assertNull(line.since)
    }

    @Test
    fun `a stranger at its address is no fault for the host while its line is silent`() {
        val ways = LaptopWays(away = { error("not opened here") })
        showLines(ways = ways)
        val seen = clock
        kid.state = Reply.WrongKey
        away.state = Reply.NoAnswer(false)
        pause(10)
        assertEquals(Trouble.WRONG_KEY, model.cards.value!!.first().trouble) // the card offers to pair again
        assertEquals(LaptopReach.NO_ANSWER, line.reach)
        assertEquals(seen to seen, line.since to line.asOf)
        assertTrue(line.faults.isEmpty())
    }

    @Test
    fun `what a parent has to look at is a fault`() {
        kid.state = Reply.WrongPassword
        showLines()
        assertEquals(LaptopReach.FAULT, line.reach)
        assertEquals(listOf("The password is refused"), line.faults)
        assertEquals(clock, line.since)
        assertTrue(line.now.isEmpty())
        assertNull(line.asOf)
        sister.state = Reply.Ok(
            STATE.copy(
                heartbeat = Heartbeat("dead", null, 900.0),
                captureProblems = mapOf("capture_tamper" to 2, "capture_failed" to 3),
                todo = Todo(error = "line 3"),
            )
        )
        pause(10)
        val other = laptops.lines!![1]
        assertEquals(LaptopReach.ANSWERS, other.reach)
        assertEquals(
            listOf("✕ Not recording. Last record 15 min ago.", "⚠ Forged window lists rejected today: 2", "To-do list: line 3"),
            other.faults,
        )
        sister.state = Reply.Ok(STATE.copy(captureProblems = mapOf("capture_failed" to 1)))
        pause(10)
        assertEquals("it records, and there is nothing to do", emptyList<String>(), laptops.lines!![1].faults)
    }

    @Test
    fun `nobody is asked without asking, and an old answer is not the present`() {
        var asking by mutableStateOf(false)
        screen.setContent { laptops = rememberLaptops(model, asking) }
        screen.waitUntil { laptops.lines != null }
        pause(60)
        assertEquals(0, kid.reads)
        assertEquals(LaptopReach.NOT_KNOWN, line.reach)
        assertNull(line.asOf)
        asking = true
        screen.waitForIdle()
        assertEquals(1, kid.reads)
        assertEquals(LaptopReach.ANSWERS, line.reach)
        kid.state = Reply.Ok(STATE.copy(heartbeat = Heartbeat("dead")))
        pause(10)
        assertEquals(1, line.faults.size)
        asking = false
        pause(60)
        assertEquals(2, kid.reads)
        assertEquals(LaptopReach.NOT_KNOWN, line.reach)
        assertNull(line.facts)
        assertNull(laptops.plan(KID.pin, LaptopPress.EndBreak))
        assertTrue(line.faults.isEmpty())
        assertEquals("On schedule", line.now.first())
    }

    @Test
    fun `not in the background, and back again nothing old looks new`() {
        showLines()
        screen.activityRule.scenario.moveToState(Lifecycle.State.CREATED)
        clock = clock.plusHours(1)
        screen.mainClock.advanceTimeBy(3_600_000)
        assertEquals(1, kid.reads)
        kid.onState = { awaitCancellation() }
        screen.activityRule.scenario.moveToState(Lifecycle.State.RESUMED)
        screen.waitForIdle()
        assertEquals(2, kid.reads)
        assertEquals(LaptopReach.NOT_KNOWN, line.reach)
    }

    @Test
    fun `one file has one model`() {
        val models = mutableListOf<AppModel>()
        screen.setContent { repeat(2) { models += laptopsModel(file) } }
        screen.waitForIdle()
        assertSame(models[0], models[1])
    }

    @Test
    fun `lines, page and tab at once ask only once`() {
        var page by mutableStateOf(true)
        screen.setContent {
            laptops = rememberLaptops(model, true)
            if (page) LaptopPage(model, KID.pin, true, "", null, { true }) {}
            LaptopsTab(model, "", null, null, { true })
        }
        screen.waitUntil { laptops.lines != null }
        pause(30)
        assertEquals(4, kid.reads)
        page = false
        pause(10)
        assertEquals(5, kid.reads)
    }

    @Test
    fun `without the permission no laptop is asked, and the host can ask for it`() {
        shadowOf(RuntimeEnvironment.getApplication() as Application).denyPermissions("android.permission.ACCESS_LOCAL_NETWORK")
        showLines()
        pause(30)
        assertEquals(Network.ASK, laptops.network)
        assertEquals(0, kid.reads)
        screen.runOnUiThread { laptops.allow() }
        val asked = shadowOf(screen.activity).lastRequestedPermission
        assertEquals(listOf("android.permission.ACCESS_LOCAL_NETWORK"), asked.requestedPermissions.toList())
    }

    @Test
    fun `the shared card and line work away with home permission denied`() {
        shadowOf(RuntimeEnvironment.getApplication() as Application).denyPermissions("android.permission.ACCESS_LOCAL_NETWORK")
        val line = AwayLine { throw IOException() }
        var ways by mutableStateOf(LaptopWays())
        var asking by mutableStateOf(false)
        screen.setContent {
            laptops = rememberLaptops(model, asking, ways)
            LaptopPage(model, KID.pin, asking, "", null, { true }, ways = ways) {}
        }
        screen.waitUntil { laptops.lines != null }
        ways = LaptopWays(away = line)
        pause(10)
        assertEquals(0, away.reads)
        asking = true
        screen.waitForIdle()
        assertEquals(Network.ASK, laptops.network)
        assertEquals(LaptopReach.ANSWERS, this.line.reach)
        assertTrue(this.line.away)
        assertEquals(0, kid.reads)
        assertEquals(2, away.reads) // one read of each laptop, from two screens
        screen.onNodeWithText("Over the internet").assertIsDisplayed()
        screen.onNodeWithText("Bedtime").assertIsEnabled()

        ways = LaptopWays()
        pause(10)
        assertEquals(2, away.reads)
        screen.onNodeWithText("Bedtime").assertIsNotEnabled()
    }

    @Test
    fun `a new home way asks at once even when home was the only way before`() {
        var ways by mutableStateOf(LaptopWays())
        screen.setContent { laptops = rememberLaptops(model, true, ways) }
        screen.waitUntil { kid.reads == 1 }
        ways = LaptopWays()
        screen.waitForIdle()
        assertEquals(2, kid.reads)
    }

    /** The parent answers Android's question in one of two places; what both say then. */
    @Suppress("DEPRECATION") // the way in which Android itself gives the answer
    private fun bothAfter(result: Int, millis: Long): List<Network> {
        shadowOf(RuntimeEnvironment.getApplication() as Application).denyPermissions("android.permission.ACCESS_LOCAL_NETWORK")
        lateinit var other: Laptops
        screen.setContent {
            laptops = rememberLaptops(model, true)
            other = rememberLaptops(model, true)
        }
        screen.waitUntil { laptops.lines != null }
        screen.runOnUiThread {
            other.allow()
            val asked = shadowOf(screen.activity).lastRequestedPermission
            SystemClock.sleep(millis)
            screen.activity.onRequestPermissionsResult(asked.requestCode, asked.requestedPermissions, intArrayOf(result))
        }
        pause(1)
        return listOf(laptops.network, other.network)
    }

    @Test
    fun `a yes to the home network in one place holds for all`() {
        assertEquals(listOf(Network.ALLOWED, Network.ALLOWED), bothAfter(PackageManager.PERMISSION_GRANTED, 2000))
        assertEquals(1, kid.reads)
    }

    @Test
    fun `a no for which Android showed no question holds for all`() {
        assertEquals(listOf(Network.DENIED, Network.DENIED), bothAfter(PackageManager.PERMISSION_DENIED, 100))
        assertEquals(0, kid.reads)
    }

    @Test
    fun `a question that was closed without an answer can be asked again`() {
        assertEquals(listOf(Network.ASK, Network.ASK), bothAfter(PackageManager.PERMISSION_DENIED, 2000))
    }

    @Test
    fun `the page has one laptop and everything that its card leads to`() {
        val asked = mutableListOf<PressRequest>()
        showPage { asked += it; true }
        for (text in listOf("Laptop", "above", "Kid", "On schedule")) screen.onNodeWithText(text).assertIsDisplayed()
        screen.onNodeWithText("Sister").assertDoesNotExist()
        screen.onNodeWithContentDescription("Add a laptop").assertDoesNotExist()
        screen.onNodeWithText("Bedtime").performClick()
        screen.onNodeWithText("Start").performClick()
        screen.waitForIdle()
        assertEquals(listOf(PressRequest("Kid", PressKind.BEDTIME, mayGiveMore = false)), asked)
        assertEquals(listOf<Press>(Press.Switch(BEDTIME)), kid.presses)
        screen.onNodeWithText("Timeline").performClick()
        screen.onNodeWithText("Previous day").assertIsDisplayed()
        back()
        screen.onNodeWithText("On schedule").assertIsDisplayed()
        assertEquals(0, backs)
        back()
        screen.onNodeWithContentDescription("Back").performClick()
        assertEquals(2, backs)
    }

    @Test
    fun `the page does not show what was open in the tab about another laptop`() {
        var page by mutableStateOf(false)
        screen.setContent {
            if (page) LaptopPage(model, KID.pin, true, "", null, { true }) {} else LaptopsTab(model, "", null, null, { true })
        }
        screen.waitUntil { model.cards.value != null }
        for (open in listOf({ model.edit(SISTER.id) }, model::add)) {
            page = false
            open()
            screen.waitForIdle()
            page = true
            screen.waitForIdle()
            screen.onNodeWithText("On schedule").assertIsDisplayed()
            assertEquals(Screen.Home, model.screen)
        }
    }

    @Test
    fun `without asking the page is grey, and does not say that it asks`() {
        var asking by mutableStateOf(false)
        screen.setContent { LaptopPage(model, KID.pin, asking, "", null, { true }) {} }
        screen.waitUntil { model.cards.value != null }
        pause(30)
        screen.onNodeWithText("Kid").assertIsDisplayed()
        screen.onNodeWithText("Asking the laptop…").assertDoesNotExist()
        asking = true
        screen.waitForIdle()
        screen.onNodeWithText("Bedtime").assertIsEnabled()
        asking = false
        screen.waitForIdle()
        screen.onNodeWithText("Bedtime").assertIsNotEnabled()
        assertEquals(1, kid.reads)
        fun pull() {
            screen.onNodeWithText("Kid").performTouchInput { swipeDown(0f, 1000f) }
            screen.waitForIdle()
        }
        pull()
        assertEquals("nor does pulling the page ask", 1 to 1, kid.reads to sister.reads)
        asking = true
        screen.waitForIdle()
        assertEquals(2, kid.reads)
        pull()
        assertEquals(3, kid.reads)
    }

    @Test
    fun `the card shows a press of the host, and its buttons are off meanwhile`() {
        val answer = CompletableDeferred<Reply<Outcome>>()
        kid.onPress = { answer.await() }
        screen.setContent {
            laptops = rememberLaptops(model, true)
            LaptopPage(model, KID.pin, true, "", null, { true }) {}
        }
        screen.waitUntil { line.reach == LaptopReach.ANSWERS }
        val planned = laptops.plan(KID.pin, LaptopPress.Break(LocalDateTime.of(2027, 1, 11, 17, 0)))!!
        val results = mutableListOf<PressResult>()
        screen.runOnUiThread { CoroutineScope(Dispatchers.Main).launch { results += laptops.send(planned) } }
        screen.waitForIdle()
        screen.onNodeWithText("Sending to the laptop…").assertIsDisplayed()
        screen.onNodeWithText("Bedtime").assertIsNotEnabled()
        answer.complete(Reply.Ok(Outcome("refused", "by the rules the laptop is closed")))
        screen.waitForIdle()
        screen.onNodeWithText("Not done: by the rules the laptop is closed").assertIsDisplayed()
        screen.onNodeWithText("Bedtime").assertIsEnabled()
        assertEquals(listOf<PressResult>(PressResult.Refused("by the rules the laptop is closed")), results)
    }

    @Test
    fun `a laptop that is not paired has no page`() {
        showPage("ef".repeat(32))
        assertEquals(1, backs)
    }

    @Test
    fun `removed on the page, it goes back`() {
        showPage()
        screen.onNodeWithText("Change").performClick()
        model.forget(KID.id)
        screen.waitForIdle()
        assertEquals(1, backs)
        screen.onNodeWithText("Kid").assertDoesNotExist()
    }

    @Test
    fun `with a new key it stays on the page, and the host hears of it`() {
        val keys = mutableListOf<String>()
        kid.state = Reply.WrongKey
        screen.setContent { LaptopPage(model, KID.pin, true, "", null, { true }, { keys += it }) { backs++ } }
        screen.waitForIdle()
        newKey = "ef".repeat(32)
        kid.state = Reply.Ok(STATE)
        screen.onNodeWithText("Pair again").performClick()
        model.next()
        screen.waitForIdle()
        model.next()
        model.change { it.copy(password = "secret") }
        model.next()
        screen.waitForIdle()
        screen.onNodeWithText("On schedule").assertIsDisplayed()
        assertEquals(listOf(newKey), keys)
        assertEquals(0, backs)
    }
}
