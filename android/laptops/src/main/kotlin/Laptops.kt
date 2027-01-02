package io.github.nebezpechnoste.familymon

import androidx.activity.compose.BackHandler
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.repeatOnLifecycle
import java.io.File
import java.time.LocalDateTime
import kotlin.time.Duration.Companion.seconds
import kotlinx.coroutines.delay

// For a host that shows the laptops on its own screens too, beside the tab.

/** How a laptop answers right now. */
enum class LaptopReach {
    /** Nobody has asked it for a while, or its answer is not there yet. */
    NOT_KNOWN,

    /** It has answered within the last 25 seconds. */
    ANSWERS,

    /** Off, asleep, in another network, or the phone is. The app cannot tell which. */
    NO_ANSWER,

    /** Something is wrong between the app and the laptop, for example the password. `faults` says what. */
    FAULT,
}

/**
 * One laptop, in the words of its card. Only with [LaptopReach.ANSWERS] do they hold now; else
 * they are from [asOf], and empty if the laptop has not answered since the app was started.
 */
@Immutable
data class LaptopLine(
    /**
     * The SHA-256 of its public key, in hex, as `onPasswordAccepted` gives it. A laptop with a new
     * key is another one.
     */
    val key: String,
    /** The name that the parent typed. It proves nothing: go by [key]. */
    val name: String,
    /**
     * A sentence each, what matters most first: that it is closed, the routine, the school block,
     * what is switched by hand for today, a school break. "On schedule" is there only if there is
     * neither a routine nor a block, and that there is no block is not said.
     */
    val now: List<String>,
    /** A sentence each: game time, time left, closing time. */
    val figures: List<String>,
    /** Tasks that today waits for and that nobody says are done. */
    val openTasks: Int,
    /** Tasks that are said to be done and wait for the parent. */
    val claimedTasks: Int,
    /** When it last answered. */
    val asOf: LocalDateTime?,
    val reach: LaptopReach,
    /**
     * Since when there is no answer or a fault, by the phone's clock; else null. With
     * [LaptopReach.NO_ANSWER] and no [asOf] it is only when the app first asked.
     */
    val since: LocalDateTime?,
    /**
     * What a parent has to look at, a sentence each: the fault of [LaptopReach.FAULT], and what
     * is wrong with recording and the to-do list while the laptop answers. Pictures that failed
     * are not here: one is enough for a number that stays all day.
     */
    val faults: List<String>,
    /** For a press of the host's own; only with [LaptopReach.ANSWERS]. */
    val facts: LaptopFacts? = null,
    /** Its last answer came over the away line. */
    val away: Boolean = false,
)

/** Everything here is for the main thread. */
@Immutable
class Laptops internal constructor(
    /** In the order in which they were added; null until they are read from the file. */
    val lines: List<LaptopLine>?,
    val network: Network,
    /** Asks for the home network, or opens Android's settings when it is [Network.DENIED]. */
    val allow: () -> Unit,
    private val model: AppModel,
) {
    /**
     * Looks what `press` would do on the laptop with this [LaptopLine.key]. It asks nobody and sends
     * nothing. Call it when the parent presses the host's button, with what is then on the screen,
     * and ask for a yes to its [PlannedPress.request]. One question may cover several laptops.
     *
     * Null when it cannot be sent now: the laptop is not at [LaptopReach.ANSWERS] or takes no presses
     * ([LaptopFacts.takesPresses]), or the end is not later on its day.
     */
    fun plan(key: String, press: LaptopPress): PlannedPress? =
        model.cards.value?.find { it.laptop.pin == key }?.plan(press, model.now())

    /**
     * Sends it, after the parent's yes, and waits for what became of it: a second as a rule.
     * The laptop is read once more before. If the press could then give
     * more than the yes was for, it is not sent ([PressResult.Changed]).
     *
     * The laptop's card shows it like a press of its own, and its buttons are off meanwhile. It goes
     * on when the caller is cancelled, as long as the model lives. Called again with the same
     * `planned`, it sends nothing and gives the same answer.
     */
    suspend fun send(planned: PlannedPress): PressResult = model.send(planned).await()
}

/**
 * The paired laptops: what they say, and presses of the host's own. While this is on the screen and
 * `asking`, each is asked every ten seconds. `asking` false asks nobody.
 *
 * @param file the same as for [LaptopsTab], and so is the `LocalViewModelStoreOwner`: then they
 *   share one model, and no laptop is asked twice.
 * @param ways how to reach them, as for [LaptopsTab].
 */
@Composable
fun rememberLaptops(file: File, asking: Boolean, ways: LaptopWays = HOME_WAYS): Laptops =
    rememberLaptops(laptopsModel(file), asking, ways)

@Composable
internal fun rememberLaptops(model: AppModel, asking: Boolean, ways: LaptopWays = HOME_WAYS): Laptops {
    val home = homeNetwork(model, asking, ways)
    val cards by model.cards.collectAsStateWithLifecycle()
    // An answer grows old also when no other one comes.
    var looks by remember { mutableIntStateOf(0) }
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    LaunchedEffect(lifecycle) {
        lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            while (true) {
                looks++
                delay(5.seconds)
            }
        }
    }
    val now = remember(cards, looks) { model.now() }
    return Laptops(cards?.map { it.line(now) }, home.network, home.allow, model)
}

@Composable
private fun Card.line(at: LocalDateTime): LaptopLine {
    val tasks = state?.todo?.tasks.orEmpty()
    return LaptopLine(
        key = laptop.pin,
        name = laptop.label,
        now = state?.sentences().orEmpty(),
        figures = state?.figureSentences().orEmpty(),
        openTasks = tasks.count { it.counts && it.state != CLAIMED && it.state != APPROVED },
        claimedTasks = tasks.count { it.state == CLAIMED },
        asOf = readAt,
        reach = when {
            trouble == Trouble.NO_ANSWER -> LaptopReach.NO_ANSWER
            trouble != null -> LaptopReach.FAULT
            answers(at) -> LaptopReach.ANSWERS
            else -> LaptopReach.NOT_KNOWN
        },
        since = troubleSince,
        faults = when {
            trouble == Trouble.NO_ANSWER -> emptyList()
            trouble != null -> listOf(troubleTitle(trouble))
            answers(at) -> state?.faults().orEmpty()
            else -> emptyList()
        },
        facts = state?.takeIf { answers(at) }?.facts(),
        away = away,
    )
}

@Composable
private fun State.sentences(): List<String> = buildList {
    if (limits?.openNow == false) add(named(R.string.laptops_laptop, stringResource(R.string.laptops_closed_now)))
    val blocks = block.up || todo?.holds == true
    if (routine != null || !blocks) add(routineText())
    if (blocks) add(blockText())
    byHand().forEach { add(it.text) }
    schoolBreak?.let { add(stringResource(R.string.laptops_school_break, it)) }
}

@Composable
private fun State.figureSentences(): List<String> =
    limits?.let { figures(it) }?.map { (name, value) -> "$name $value" }
        ?: listOf(stringResource(R.string.laptops_limits_unknown))

@Composable
private fun State.faults(): List<String> =
    listOfNotNull(notRecording(), forgedLists(), todo?.error?.let { named(R.string.laptops_todo, it) })

@Composable
private fun named(name: Int, value: String) = "${stringResource(name)}: $value"

/**
 * The card of one laptop, the same as in [LaptopsTab], with everything that its buttons lead to:
 * timeline, study tasks, changing it. It fills the place it is given and has its own title bar.
 *
 * `file`, `asking`, `ways` and the `LocalViewModelStoreOwner` are as for [rememberLaptops]; without
 * `asking` the card is grey and its buttons are off. `title`, `top`, `confirm`,
 * `onPasswordAccepted` and what the activity needs are as for [LaptopsTab]. What was open in the
 * tab about another laptop is closed, also one that is being added.
 *
 * @param laptopKey as in [LaptopLine.key]. A laptop that gets a new key here stays on the page.
 * @param onBack the way out: from the arrow and the back key on the card, and when the laptop is
 *   not or no longer paired.
 */
@Composable
fun LaptopPage(
    file: File,
    laptopKey: String,
    asking: Boolean,
    title: String,
    top: (@Composable () -> Unit)?,
    confirm: suspend (PressRequest) -> Boolean,
    onPasswordAccepted: (laptopKey: String) -> Unit = {},
    ways: LaptopWays = HOME_WAYS,
    onBack: () -> Unit,
) = LaptopPage(laptopsModel(file), laptopKey, asking, title, top, confirm, onPasswordAccepted, ways, onBack)

/** Keeps calls with a positional back callback. */
@Composable
fun LaptopPage(
    file: File,
    laptopKey: String,
    asking: Boolean,
    title: String,
    top: (@Composable () -> Unit)?,
    confirm: suspend (PressRequest) -> Boolean,
    onPasswordAccepted: (laptopKey: String) -> Unit = {},
    onBack: () -> Unit,
) = LaptopPage(file, laptopKey, asking, title, top, confirm, onPasswordAccepted, ways = HOME_WAYS, onBack = onBack)

@Composable
internal fun LaptopPage(
    model: AppModel,
    laptopKey: String,
    asking: Boolean,
    title: String,
    top: (@Composable () -> Unit)?,
    confirm: suspend (PressRequest) -> Boolean,
    onPasswordAccepted: (laptopKey: String) -> Unit = {},
    ways: LaptopWays = HOME_WAYS,
    onBack: () -> Unit,
) {
    val home = homeNetwork(model, asking, ways)
    Accepted(model, onPasswordAccepted)
    val all by model.cards.collectAsStateWithLifecycle()
    val cards = all ?: return
    val id = rememberSaveable(laptopKey) { cards.find { it.laptop.pin == laptopKey }?.laptop?.id.orEmpty() }
    val card = cards.find { it.laptop.id == id }
    LaunchedEffect(card == null) { if (card == null) onBack() }
    if (card == null) return
    LaunchedEffect(model, id) { if (model.screen.id != id) model.home() }
    val at = model.screen.takeIf { it.id == id } ?: Screen.Home
    BackHandler { if (at == Screen.Home) onBack() else model.back() }
    App(
        model = model,
        cards = listOf(card),
        network = home.network,
        title = title,
        top = top,
        foot = null,
        confirm = confirm,
        at = at,
        reading = asking,
        reachable = home.reachable,
        offerNetwork = ways.home,
        onBack = onBack,
        onAllow = home.allow,
    )
}
