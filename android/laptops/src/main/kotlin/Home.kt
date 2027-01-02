package io.github.nebezpechnoste.familymon

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card as Panel
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.layout.Measurable
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.dp

private val GAME_MINUTES = listOf(15, 30, 60)

/** Lets the four routines, and the two buttons of a task, stand in one row on most phones. */
private val TIGHT = PaddingValues(11.dp, 8.dp)

/** Prime Video's blue, darker: white text on the bright one is hard to read. */
private val GAMES_BLUE = Color(0xFF0073D1)

/** YouTube's darker red: white text on the bright one is hard to read. */
private val YOUTUBE_RED = Color(0xFFCC0000)

/**
 * `onBack`: set when this is a page of the host, with a way back to it and no way to add a laptop.
 * `reading` false: nobody reads the laptops, so the cards are grey and without a press.
 */
@Composable
internal fun App(
    model: AppModel,
    cards: List<Card>?,
    network: Network,
    title: String,
    top: (@Composable () -> Unit)?,
    foot: (@Composable () -> Unit)?,
    confirm: suspend (PressRequest) -> Boolean,
    at: Screen = model.screen,
    reading: Boolean = true,
    onBack: (() -> Unit)? = null,
    reachable: Boolean = network == Network.ALLOWED,
    offerNetwork: Boolean = true,
    onAllow: () -> Unit,
) {
    val gate = rememberGate(model.now, confirm)
    // The newest also for a question that has been open for a while.
    val latest by rememberUpdatedState(cards)
    fun card(id: String) = latest?.find { it.laptop.id == id }
    // Kept while another screen is open: what a press there came to is said on the laptop's card.
    val place = rememberLazyListState()
    when (at) {
        is Screen.Home -> Home(
            cards = cards,
            network = network,
            lost = model.lost,
            refreshing = model.refreshing,
            onAllow = onAllow,
            onRefresh = model::refresh,
            onPress = { id, press -> gate.pass({ card(id) }, press) { model.press(id, press) } },
            onNoticeSeen = model::forgetNotice,
            onAdd = model::add,
            onTimeline = { model.timeline(it, null) },
            onStudy = model::study,
            onAddTask = model::addTask,
            onChange = model::edit,
            onPairAgain = model::pairAgain,
            onLostSeen = model::forgetNoticeOfLoss,
            title = title,
            top = top,
            foot = foot,
            place = place,
            reading = reading,
            reachable = reachable,
            offerNetwork = offerNetwork,
            onBack = onBack,
        )
        is Screen.Timeline -> Timeline(
            at = at,
            card = card(at.id),
            onBack = model::home,
            onDay = { model.timeline(at.id, it) },
        )
        is Screen.Study -> Study(
            at = at,
            card = card(at.id),
            onBack = model::back,
            onLook = model::look,
            onTick = model::tick,
            onOpens = model::opens,
            onPreview = model::preview,
            onAdd = {
                val offer = at.offer
                if (offer != null) gate.pass({ card(at.id) }, offer) { model.pressStudy(at.id, offer) }
            },
            onRemove = { task ->
                val press = if (card(at.id)?.state?.todo?.taskButtons == true) {
                    Press.TaskRemove(task.id, task.title, at.day)
                } else Press.StudyRemove(task, at.day)
                gate.pass({ card(at.id) }, press) { model.pressStudy(at.id, press) }
            },
        )
        is Screen.AddTask -> AddTaskPage(
            at = at,
            card = card(at.id),
            onBack = model::back,
            onPreview = model::previewTask,
            onAdd = {
                val offer = at.offer
                if (offer != null) gate.pass({ card(at.id) }, offer) { model.pressTask(at.id, offer) }
            },
        )
        is Screen.Edit -> Edit(
            draft = at.draft,
            network = network,
            onAllow = onAllow,
            onBack = model::home,
            onEdit = model::change,
            onNext = {
                val id = at.draft.id
                if (id != null && model.changesLaptop()) {
                    gate.pass({ card(id) }, PressKind.CHANGE_LAPTOP, { true }) {
                        // Only what was on the screen when the host was asked.
                        if (model.screen == at) model.next()
                    }
                } else {
                    model.next()
                }
            },
            onPairAgain = { at.draft.id?.let(model::pairAgain) },
            onForget = { at.draft.id?.let(model::forget) },
        )
    }
}

/** `top` and `foot` stand above and below the cards, as wide as they are. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun Home(
    cards: List<Card>?,
    network: Network,
    lost: Boolean = false,
    refreshing: Boolean = false,
    onAllow: () -> Unit = {},
    onRefresh: () -> Unit = {},
    onPress: (String, Press) -> Unit = { _, _ -> },
    onNoticeSeen: (String) -> Unit = {},
    onAdd: () -> Unit = {},
    onTimeline: (String) -> Unit = {},
    onStudy: (String) -> Unit = {},
    onAddTask: (String) -> Unit = {},
    onChange: (String) -> Unit = {},
    onPairAgain: (String) -> Unit = {},
    onLostSeen: () -> Unit = {},
    title: String = "",
    top: (@Composable () -> Unit)? = null,
    foot: (@Composable () -> Unit)? = null,
    place: LazyListState = rememberLazyListState(),
    reading: Boolean = true,
    onBack: (() -> Unit)? = null,
    reachable: Boolean = network == Network.ALLOWED,
    offerNetwork: Boolean = true,
) {
    // "<laptop id> <question>", as text so that a turned phone keeps the question open.
    var asking by rememberSaveable { mutableStateOf<String?>(null) }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(title) },
                navigationIcon = { if (onBack != null) BackIcon(onBack) },
                actions = {
                    if (onBack == null) IconButton(onAdd) {
                        Icon(painterResource(R.drawable.laptops_ic_add), stringResource(R.string.laptops_add_laptop))
                    }
                },
            )
        },
    ) { inside ->
        PullToRefreshBox(refreshing, onRefresh, Modifier.padding(inside).fillMaxSize(), enabled = reading && reachable) {
            LazyColumn(
                Modifier.fillMaxSize(),
                place,
                contentPadding = PaddingValues(12.dp, 4.dp, 12.dp, 24.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                if (lost) item {
                    Warning(stringResource(R.string.laptops_lost_text), Modifier.wide()) {
                        TextButton(onLostSeen) { Text(stringResource(R.string.laptops_close)) }
                    }
                }
                if (top != null) item { Box(Modifier.wide()) { top() } }
                if (offerNetwork && network != Network.ALLOWED && !cards.isNullOrEmpty()) item {
                    NetworkRequest(network, onAllow, Modifier.wide())
                }
                if (cards != null && cards.isEmpty()) item {
                    Column(
                        Modifier.wide().padding(24.dp, 48.dp),
                        Arrangement.spacedBy(12.dp),
                        Alignment.CenterHorizontally,
                    ) {
                        Text(
                            stringResource(R.string.laptops_empty_title),
                            style = MaterialTheme.typography.headlineSmall,
                        )
                        Text(stringResource(R.string.laptops_empty_text))
                        Button(onAdd) { Text(stringResource(R.string.laptops_add_laptop)) }
                    }
                }
                items(cards.orEmpty(), key = { it.laptop.id }) { card ->
                    LaptopCard(
                        card,
                        reading && reachable,
                        Modifier.wide(),
                        onAsk = { asking = "${card.laptop.id} $it" },
                        onPress = { onPress(card.laptop.id, it) },
                        onNoticeSeen = { onNoticeSeen(card.laptop.id) },
                        onTimeline = { onTimeline(card.laptop.id) },
                        onStudy = { onStudy(card.laptop.id) },
                        onAddTask = { onAddTask(card.laptop.id) },
                        onChange = { onChange(card.laptop.id) },
                        onPairAgain = { onPairAgain(card.laptop.id) },
                    )
                }
                if (foot != null) item { Box(Modifier.wide()) { foot() } }
            }
        }
    }

    val card = cards?.find { it.laptop.id == asking?.substringBefore(' ') }
    val question = asking?.substringAfter(' ')
    if (card != null && question != null) {
        Question(card, question, onDismiss = { asking = null }) {
            asking = null
            onPress(card.laptop.id, it)
        }
    }
}

@Composable
internal fun BackIcon(onBack: () -> Unit) = IconButton(onBack) {
    Icon(painterResource(R.drawable.laptops_ic_back), stringResource(R.string.laptops_back))
}

internal fun Modifier.wide() = widthIn(max = 640.dp).fillMaxWidth()

@Composable
internal fun NetworkRequest(network: Network, onAllow: () -> Unit, modifier: Modifier = Modifier) {
    val denied = network == Network.DENIED
    Surface(
        modifier,
        RoundedCornerShape(12.dp),
        MaterialTheme.colorScheme.primaryContainer,
        MaterialTheme.colorScheme.onPrimaryContainer,
    ) {
        Column(Modifier.padding(16.dp), Arrangement.spacedBy(8.dp)) {
            Text(
                stringResource(R.string.laptops_network_title),
                Modifier.semantics { heading() },
                style = MaterialTheme.typography.titleMedium,
            )
            Text(stringResource(if (denied) R.string.laptops_network_denied else R.string.laptops_network_text))
            if (denied) Text(stringResource(R.string.laptops_network_settings_hint))
            Button(onAllow) {
                Text(stringResource(if (denied) R.string.laptops_network_settings else R.string.laptops_network_allow))
            }
        }
    }
}

@Composable
internal fun Warning(
    text: String,
    modifier: Modifier = Modifier,
    title: String? = null,
    buttons: (@Composable () -> Unit)? = null,
) = Surface(
    modifier.fillMaxWidth(),
    RoundedCornerShape(8.dp),
    MaterialTheme.colorScheme.errorContainer,
    MaterialTheme.colorScheme.onErrorContainer,
) {
    Column(Modifier.padding(12.dp, 8.dp)) {
        if (title != null) Text(title, fontWeight = FontWeight.SemiBold)
        if (text.isNotEmpty()) Text(text)
        buttons?.invoke()
    }
}

@Composable
private fun LaptopCard(
    card: Card,
    network: Boolean,
    modifier: Modifier,
    onAsk: (String) -> Unit,
    onPress: (Press) -> Unit,
    onNoticeSeen: () -> Unit,
    onTimeline: () -> Unit,
    onStudy: () -> Unit,
    onAddTask: () -> Unit,
    onChange: () -> Unit,
    onPairAgain: () -> Unit,
) = Panel(
    modifier,
    RoundedCornerShape(16.dp),
    CardDefaults.cardColors(MaterialTheme.colorScheme.surfaceContainerLow),
    CardDefaults.cardElevation(1.dp),
) {
    val fresh = card.fresh && network
    Column(Modifier.padding(16.dp), Arrangement.spacedBy(10.dp)) {
        FlowRow(
            Modifier.fillMaxWidth(),
            Arrangement.SpaceBetween,
            itemVerticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                card.laptop.label,
                Modifier.semantics { heading() },
                style = MaterialTheme.typography.titleLarge,
                fontWeight = FontWeight.SemiBold,
            )
            if (card.readAt != null || card.away) {
                Column(horizontalAlignment = Alignment.End) {
                    if (card.readAt != null) {
                        Quiet(stringResource(R.string.laptops_as_of, card.readAt.toLocalTime().hhmm()))
                    }
                    if (card.away) Quiet(stringResource(R.string.laptops_answered_away))
                }
            }
        }
        if (card.trouble != null) TroubleBox(card, card.trouble, onChange, onPairAgain)
        if (card.state == null) {
            if (card.trouble == null && network) Quiet(stringResource(R.string.laptops_reading))
        } else {
            val known = Modifier.alpha(if (fresh) 1f else 0.55f)
            Column(known, Arrangement.spacedBy(10.dp)) {
                Now(card.state)
                TodoList(card, card.state, fresh, onPress, onStudy, onAddTask)
            }
            if (card.byList && (card.pressing || card.notice != null)) TodoAnswer(card, onNoticeSeen)
            Column(known, Arrangement.spacedBy(10.dp)) {
                Figures(card.state)
                Today(card.state)
            }
            if (card.trouble == null) Buttons(card, card.state, fresh, onAsk, onPress)
        }
        if (!card.byList) card.notice?.let { NoticeBox(it, onNoticeSeen) }
        FillRow {
            TextButton(onTimeline, enabled = network && card.trouble != Trouble.WRONG_PASSWORD) {
                Text(stringResource(R.string.laptops_timeline))
            }
            TextButton(onChange) { Text(stringResource(R.string.laptops_change)) }
        }
    }
}

@Composable
internal fun Quiet(text: String, modifier: Modifier = Modifier) = Text(
    text,
    modifier,
    MaterialTheme.colorScheme.onSurfaceVariant,
    style = MaterialTheme.typography.bodyMedium,
)

/** What stands in the way, in one sentence. */
@Composable
internal fun Card.troubleTitle(trouble: Trouble): String = when (trouble) {
    Trouble.NO_ANSWER ->
        stringResource(R.string.laptops_no_answer_since, troubleSince?.toLocalTime()?.hhmm().orEmpty())
    Trouble.WRONG_KEY -> stringResource(R.string.laptops_wrong_key)
    Trouble.WRONG_PASSWORD -> stringResource(R.string.laptops_wrong_password)
    Trouble.TOO_MANY_TRIES -> stringResource(R.string.laptops_too_many_tries)
    Trouble.TOO_OLD -> stringResource(R.string.laptops_too_old)
    Trouble.TOO_NEW -> stringResource(R.string.laptops_too_new)
    Trouble.ODD_ANSWER -> stringResource(R.string.laptops_odd_answer)
}

@Composable
private fun TroubleBox(card: Card, trouble: Trouble, onChange: () -> Unit, onPairAgain: () -> Unit) {
    val text = when (trouble) {
        Trouble.NO_ANSWER -> stringResource(
            if (card.state != null) R.string.laptops_no_answer_text else R.string.laptops_no_answer_never
        )
        Trouble.WRONG_KEY -> stringResource(R.string.laptops_wrong_key_text)
        Trouble.WRONG_PASSWORD -> stringResource(R.string.laptops_wrong_password_text)
        Trouble.TOO_MANY_TRIES -> stringResource(R.string.laptops_too_many_tries_text)
        Trouble.TOO_OLD -> stringResource(R.string.laptops_too_old_text)
        Trouble.TOO_NEW -> stringResource(R.string.laptops_too_new_text)
        Trouble.ODD_ANSWER -> ""
    }
    Warning(text, title = card.troubleTitle(trouble), buttons = when (trouble) {
        Trouble.WRONG_KEY -> {
            { TextButton(onPairAgain) { Text(stringResource(R.string.laptops_pair_again)) } }
        }
        Trouble.WRONG_PASSWORD -> {
            { TextButton(onChange) { Text(stringResource(R.string.laptops_enter_password)) } }
        }
        else -> null
    })
}

// --- what holds now ----------------------------------------------------------

@Composable
internal fun routineTitle(name: String, fallback: String = name): String = when (name) {
    SCHOOL -> stringResource(R.string.laptops_school)
    FREE -> stringResource(R.string.laptops_free)
    BEDTIME -> stringResource(R.string.laptops_bedtime)
    BREAK -> stringResource(R.string.laptops_take_break)
    else -> fallback
}

@Composable
private fun span(r: Routine): String =
    if (r.restOfDay) stringResource(R.string.laptops_rest_of_day)
    else stringResource(R.string.laptops_until, clock(r.end))

// The sentences of the card. A host's line of the laptop says the same ones (Laptops.kt).

@Composable
internal fun State.routineText(): String {
    val title = routine?.let { routineTitle(it.active, it.label) }.orEmpty()
    return when {
        routine == null -> stringResource(R.string.laptops_on_schedule)
        routine.pending ->
            stringResource(R.string.laptops_routine_pending, title, clock(routine.start), span(routine))
        else -> stringResource(R.string.laptops_routine_now, title, span(routine))
    }
}

@Composable
internal fun State.blockText(): String {
    val subject = block.subject?.takeIf { it.isNotBlank() }?.let(::childText)
    val until = block.until?.takeIf { it.isNotBlank() }
    return when {
        todo?.holds == true -> stringResource(R.string.laptops_block_todo)
        !block.up -> stringResource(R.string.laptops_block_down)
        subject != null && until != null ->
            stringResource(R.string.laptops_block_up_subject_until, subject, until)
        subject != null -> stringResource(R.string.laptops_block_up_subject, subject)
        until != null -> stringResource(R.string.laptops_block_up_until, until)
        else -> stringResource(R.string.laptops_block_up)
    }
}

/** `strong` stands out on the card. */
internal data class Sentence(val text: String, val strong: Boolean)

/** What is switched by hand for today, and why it is not in force. */
@Composable
internal fun State.byHand(): List<Sentence> = buildList {
    if (games?.off == true) {
        val from = clock(games.from.orEmpty())
        val text = if (from.isEmpty()) stringResource(R.string.laptops_no_games)
        else stringResource(R.string.laptops_no_games_from, from)
        add(Sentence(text, strong = true))
        if (games.failing) add(Sentence(stringResource(R.string.laptops_no_games_failing), strong = false))
    }
    when (youtube?.byHand) {
        BLOCK -> R.string.laptops_youtube_blocked
        ALLOW -> R.string.laptops_youtube_allowed
        else -> null
    }?.let { add(Sentence(stringResource(it), strong = true)) }
    if (youtube?.failing == true) add(Sentence(stringResource(R.string.laptops_youtube_failing), strong = false))
}

@Composable
private fun Now(state: State) = Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
    Text(state.routineText(), style = MaterialTheme.typography.titleMedium)
    state.routine?.then?.let {
        Text(stringResource(R.string.laptops_routine_then, routineTitle(it.active, it.label), span(it)))
    }
    Text(state.blockText())
    state.byHand().forEach { (text, strong) -> Text(text, fontWeight = if (strong) FontWeight.SemiBold else null) }
    state.schoolBreak?.let { Text(stringResource(R.string.laptops_school_break, it)) }
    state.newPrograms()?.let { Text(it, fontWeight = FontWeight.SemiBold) }
    if (state.records) Text(state.recordingText())
    state.recordingFaults().forEach { Warning(it) }
}

/** Only said: what a program is, the parent tells the agent. */
@Composable
internal fun State.newPrograms(): String? {
    if (programs.open.isEmpty()) return null
    val hidden = stringResource(R.string.laptops_programs_hidden)
    val names = programs.open.map { it.name?.let(::childText) ?: hidden }.distinct().joinToString()
    val all = if (programs.more > 0) stringResource(R.string.laptops_programs_more, names, programs.more) else names
    return stringResource(R.string.laptops_programs, all)
}

private val State.records get() = heartbeat?.status in setOf("ok", "idle", "never")

@Composable
private fun State.recordingText(): String = stringResource(
    when (heartbeat?.status) {
        "ok" -> R.string.laptops_capture_ok
        "idle" -> R.string.laptops_capture_idle
        "never" -> R.string.laptops_capture_never
        "stale" -> R.string.laptops_capture_stale
        "dead" -> R.string.laptops_capture_dead
        "watcher_down" -> R.string.laptops_capture_watcher
        else -> R.string.laptops_capture_unknown
    }
)

@Composable
private fun State.recordingFaults(): List<String> {
    val failed = captureProblems["capture_failed"] ?: 0
    return listOfNotNull(
        notRecording(),
        if (failed > 0) stringResource(R.string.laptops_capture_failed, failed) else null,
        forgedLists(),
    )
}

/** Null while it records, or has nothing to record. */
@Composable
internal fun State.notRecording(): String? {
    val age = heartbeat?.ageSeconds
    return when {
        records -> null
        age == null -> recordingText()
        else -> stringResource(R.string.laptops_capture_last, recordingText(), duration(age))
    }
}

@Composable
internal fun State.forgedLists(): String? =
    captureProblems["capture_tamper"]?.takeIf { it > 0 }?.let { stringResource(R.string.laptops_capture_tamper, it) }

@Composable
private fun Figure(name: String, value: String) = FlowRow(
    Modifier.fillMaxWidth().semantics(mergeDescendants = true) {},
    Arrangement.SpaceBetween,
    itemVerticalAlignment = Alignment.CenterVertically,
) {
    Quiet(name, Modifier.padding(end = 12.dp))
    Text(value, fontWeight = FontWeight.SemiBold)
}

@Composable
private fun timeName(hhmm: String) =
    if (hhmm == "24:00") stringResource(R.string.laptops_midnight) else hhmm

@Composable
private fun Figures(state: State) {
    val limits = state.limits ?: return Quiet(stringResource(R.string.laptops_limits_unknown))
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        state.figures(limits).forEach { (name, value) -> Figure(name, value) }
        if (!limits.openNow) {
            Figure(stringResource(R.string.laptops_laptop), stringResource(R.string.laptops_closed_now))
        }
    }
}

/** Names with their values. Not that it is closed: that is no figure. */
@Composable
internal fun State.figures(limits: Limits): List<Pair<String, String>> = buildList {
    val left = limits.gamesLeftSeconds
    val limit = limits.gamesLimitSeconds
    if (left != null && limit != null) add(
        stringResource(R.string.laptops_games_left) to
            if (left < 1) stringResource(R.string.laptops_games_none_left, duration(limit))
            else stringResource(R.string.laptops_games_left_value, duration(left), duration(limit))
    )
    limits.timeLeftSeconds?.let { add(stringResource(R.string.laptops_time_left) to duration(it)) }
    if (limits.openNow) limits.openUntil?.let { until ->
        val at = timeName(until)
        add(
            stringResource(R.string.laptops_open_until) to
                // During the notice of a break it closes earlier than the extra time says.
                if (extra.openUntil == until) stringResource(R.string.laptops_open_until_extra, at) else at
        )
    }
}

// --- the to-do list ----------------------------------------------------------

@Composable
private fun TodoList(
    card: Card,
    state: State,
    fresh: Boolean,
    onPress: (Press) -> Unit,
    onStudy: () -> Unit,
    onAddTask: () -> Unit,
) {
    val todo = state.todo ?: return
    if (todo.error != null) return Warning(todo.error, title = stringResource(R.string.laptops_todo))
    val buttons = card.trouble == null && state.control.enabled
    val addStudy = buttons && todo.studyTasks
    val taskButtons = buttons && todo.taskButtons
    val can = fresh && !card.pressing
    val other = todo.otherTasks.takeIf { taskButtons }.orEmpty()
    if (todo.tasks.isEmpty() && !addStudy && !taskButtons) return
    var removing by rememberSaveable(card.laptop.id, state.date) { mutableStateOf<String?>(null) }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Quiet(stringResource(R.string.laptops_todo))
        for (task in todo.tasks) {
            // So that a finger already on a button never presses that of the task that takes its place.
            key(state.date, task.id) {
                TaskRow(
                    task, state.date, buttons, can,
                    onApprove = { onPress(Press.Approve(task, state.date, it)) },
                    onRemove = if (taskButtons && task.removable) ({ removing = task.id }) else null,
                )
            }
        }
        if (other.isNotEmpty()) {
            Quiet(stringResource(R.string.laptops_task_other_days))
            for (task in other) key(state.date, task.id) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(childText(task.title))
                        task.start?.let { Quiet(taskDays(task.every, it)) }
                    }
                    TakeOffButton(task.title, can) { removing = task.id }
                }
            }
        }
        if (taskButtons || addStudy) FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            if (taskButtons) OutlinedButton(onAddTask, enabled = can) {
                Text(stringResource(R.string.laptops_task_add))
            }
            if (addStudy) OutlinedButton(onStudy, enabled = can) {
                Text(stringResource(R.string.laptops_study_add_tasks))
            }
        }
    }
    val task = (todo.tasks + other).firstOrNull { it.id == removing && it.removable }
    if (taskButtons && can && task != null) AskRemove(card.laptop.label, task.title, { removing = null }, days = task.start?.let { taskDays(task.every, it) }) {
        removing = null
        onPress(Press.TaskRemove(task.id, task.title, state.date))
    }
}

/** The last press was about the to-do list, and there is still a place for it on the card. */
private val Card.byList
    get() = when (press) {
        is Press.Approve, is Press.StudyAdd, is Press.StudyRemove, is Press.TaskAdd, is Press.TaskRemove ->
            state?.todo?.let { it.tasks.isNotEmpty() || it.studyTasks || it.taskButtons } == true
        else -> false
    }

/** What a press in the to-do list comes to, right under it: the end of the card is far away. */
@Composable
private fun TodoAnswer(card: Card, onSeen: () -> Unit) {
    val place = remember { BringIntoViewRequester() }
    var waiting by remember { mutableStateOf(false) }
    LaunchedEffect(card.pressing) {
        // Not for an old notice that the parent scrolls past.
        val show = card.pressing || waiting
        waiting = card.pressing
        if (show) {
            withFrameNanos {} // until it has its new size
            place.bringIntoView()
        }
    }
    Column(Modifier.bringIntoViewRequester(place), Arrangement.spacedBy(4.dp)) {
        if (card.pressing) Pressing()
        card.notice?.let { NoticeBox(it, onSeen) }
    }
}

/** One task. Send back undoes Approve, so nothing is asked. */
@Composable
private fun TaskRow(
    task: Task,
    day: String,
    buttons: Boolean,
    can: Boolean,
    onApprove: (Boolean) -> Unit,
    onRemove: (() -> Unit)?,
) = FlowRow(
    Modifier.fillMaxWidth(),
    Arrangement.SpaceBetween,
    itemVerticalAlignment = Alignment.CenterVertically,
) {
    val title = childText(task.title)
    val claimed = task.state == CLAIMED
    val approved = task.state == APPROVED
    Column(Modifier.padding(end = 12.dp).semantics(mergeDescendants = true) {}) {
        Text(title, fontWeight = if (claimed) FontWeight.SemiBold else null)
        task.study?.let { questions(it.closed, it.total, it.right) }?.let { Quiet(it) }
        when {
            claimed -> Text(
                stringResource(
                    // The study app said so, not the child.
                    if (task.study?.finished == true) R.string.laptops_todo_finished else R.string.laptops_todo_claimed
                ),
                color = MaterialTheme.colorScheme.primary,
                fontWeight = FontWeight.SemiBold,
            )
            approved -> Quiet(stringResource(R.string.laptops_todo_approved))
            else -> Quiet(stringResource(R.string.laptops_todo_open))
        }
        if (!approved && !task.counts) {
            Quiet(
                stringResource(
                    if (task.staysAfter(day)) R.string.laptops_todo_tomorrow else R.string.laptops_todo_not_today
                )
            )
        }
    }
    if (buttons) FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        val approve = stringResource(R.string.laptops_approve_spoken, title)
        val sendBack = stringResource(R.string.laptops_send_back_spoken, title)
        val approveHow = Modifier.semantics { contentDescription = approve }
        val sendBackHow = Modifier.semantics { contentDescription = sendBack }
        if (claimed) {
            Button({ onApprove(true) }, approveHow, can, contentPadding = TIGHT) {
                Text(stringResource(R.string.laptops_approve))
            }
            OutlinedButton({ onApprove(false) }, sendBackHow, can, contentPadding = TIGHT) {
                Text(stringResource(R.string.laptops_send_back))
            }
        } else if (approved) {
            TextButton({ onApprove(false) }, sendBackHow, can, contentPadding = TIGHT) {
                Text(stringResource(R.string.laptops_send_back))
            }
        } else {
            OutlinedButton({ onApprove(true) }, approveHow, can, contentPadding = TIGHT) {
                Text(stringResource(R.string.laptops_approve))
            }
        }
        if (onRemove != null) TakeOffButton(task.title, can, onRemove)
    }
}

// --- today -------------------------------------------------------------------

@Composable
private fun Today(state: State) = Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
    val all = state.secondsPerCategory.filterValues { it > 0 }.toList().sortedByDescending { it.second }
    if (all.isEmpty()) {
        Quiet(stringResource(R.string.laptops_nothing_today))
    } else {
        Shares(all)
        val rest = all.drop(MOST_PILLS)
        FlowRow(
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
            itemVerticalAlignment = Alignment.CenterVertically,
        ) {
            all.take(MOST_PILLS).forEach { (name, seconds) -> Pill(name, duration(seconds)) }
            if (rest.isNotEmpty()) {
                Quiet(
                    stringResource(R.string.laptops_other_categories) + " " +
                        duration(rest.sumOf { it.second })
                )
            }
        }
    }
    if (state.conflicts.isNotEmpty()) {
        Warning(
            pluralStringResource(R.plurals.laptops_conflicts, state.conflicts.size, state.conflicts.size)
        )
    }
}

private const val MOST_PILLS = 5

/** The day as one bar. Said in words by the pills under it, so silent to a screen reader. */
@Composable
internal fun Shares(all: List<Pair<String, Double>>) = Row(
    Modifier.fillMaxWidth().height(14.dp).clip(RoundedCornerShape(7.dp)),
    Arrangement.spacedBy(2.dp),
) {
    val total = all.sumOf { it.second }
    all.forEach { (name, seconds) ->
        val share = (seconds / total).toFloat()
        if (share > 0.005f) {
            val c = Category.of(name) ?: Category.UNKNOWN
            Box(Modifier.weight(share).fillMaxHeight().background(c.bar))
        }
    }
}

@Composable
internal fun Pill(category: String, detail: String? = null) {
    val c = Category.of(category) ?: Category.UNKNOWN
    Text(
        listOfNotNull(categoryTitle(category), detail).joinToString(" · "),
        Modifier.background(c.fill, RoundedCornerShape(50)).padding(10.dp, 3.dp),
        c.text,
        style = MaterialTheme.typography.labelLarge,
    )
}

// --- buttons -----------------------------------------------------------------

@Composable
private fun Buttons(
    card: Card,
    state: State,
    fresh: Boolean,
    onAsk: (String) -> Unit,
    onPress: (Press) -> Unit,
) {
    HorizontalDivider()
    if (!state.control.enabled) {
        state.control.whyNot?.let { Quiet(it) }
        return
    }
    val can = fresh && !card.pressing
    val active = state.routine?.active
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        if (state.limits?.staysClosed == TIME_USED_UP) {
            Text(stringResource(R.string.laptops_time_used_up), fontWeight = FontWeight.SemiBold)
        }
        FillRow {
            for (name in listOf(SCHOOL, FREE, BREAK, BEDTIME)) {
                val on = active == name
                val how = Modifier.semantics { selected = on }
                if (on) Button({ onAsk(name) }, how, can, contentPadding = TIGHT) { Text(routineTitle(name)) }
                else FilledTonalButton({ onAsk(name) }, how, can, contentPadding = TIGHT) { Text(routineTitle(name)) }
            }
            if (active == BREAK) {
                OutlinedButton({ onPress(Press.Switch(END_BREAK)) }, enabled = can) {
                    Text(stringResource(R.string.laptops_end_break))
                }
            } else if (active != null) {
                OutlinedButton({ onPress(Press.Switch(SCHEDULE)) }, enabled = can) {
                    Text(stringResource(R.string.laptops_back_to_schedule))
                }
            }
        }
        // With no budget there is nothing to add to. Not known is not the same as none.
        val budget = state.limits == null || state.limits.gamesLimitSeconds != null
        // A day without a limit has a budget too, only no end to it.
        val limited = budget || state.limits?.gamesLimited == true
        val gamesColors = ButtonDefaults.buttonColors(GAMES_BLUE, Color.White)
        FillRow {
            if (state.games?.off == true) {
                Button({ onPress(Press.GamesToday(on = true)) }, enabled = can, colors = gamesColors) {
                    Text(stringResource(R.string.laptops_games_again))
                }
            } else if (limited && state.games != null) {
                Button({ onAsk(NO_GAMES) }, enabled = can, colors = gamesColors) {
                    Text(stringResource(R.string.laptops_no_games))
                }
            }
            state.youtube?.let { YouTubeButton(it, can, onPress) }
        }
        if (budget && state.games?.off != true) {
            Quiet(stringResource(R.string.laptops_extra_games))
            FillRow {
                val room = state.extra.gamesMinutesMax - state.extra.gamesMinutesGiven
                for (minutes in GAME_MINUTES) {
                    val spoken = stringResource(R.string.laptops_plus_minutes_spoken, minutes)
                    OutlinedButton(
                        { onAsk("$GAMES$minutes") },
                        Modifier.semantics { contentDescription = spoken },
                        can && minutes <= room,
                    ) { Text(stringResource(R.string.laptops_plus_minutes, minutes)) }
                }
            }
            if (state.extra.gamesMinutesGiven > 0) {
                Quiet(
                    stringResource(
                        R.string.laptops_extra_given,
                        state.extra.gamesMinutesGiven,
                        state.extra.gamesMinutesMax,
                    )
                )
            }
        }
        FillRow {
            OutlinedButton({ onAsk(OPEN) }, enabled = can) {
                Text(stringResource(R.string.laptops_open_later))
            }
        }
        if (card.pressing && !card.byList) Pressing()
    }
}

@Composable
private fun Pressing() {
    Quiet(
        stringResource(R.string.laptops_pressing),
        Modifier.semantics { liveRegion = LiveRegionMode.Polite },
    )
    LinearProgressIndicator(Modifier.fillMaxWidth())
}

/**
 * Buttons side by side that fill the whole width: as many in a line as fit, all as wide as each
 * other when their texts allow it.
 */
@Composable
private fun FillRow(content: @Composable () -> Unit) =
    Layout(content, Modifier.fillMaxWidth()) { buttons, limits ->
        val width = limits.maxWidth
        val gap = 8.dp.roundToPx()
        val lines = mutableListOf<MutableList<Pair<Measurable, Int>>>()
        for (button in buttons) {
            val wanted = button.maxIntrinsicWidth(Constraints.Infinity).coerceAtMost(width)
            val line = lines.lastOrNull()
            if (line != null && line.sumOf { it.second + gap } + wanted <= width) line += button to wanted
            else lines += mutableListOf(button to wanted)
        }
        val placed = lines.map { line ->
            val free = width - gap * (line.size - 1)
            val equal = line.all { it.second <= free / line.size }
            val spare = free - line.sumOf { it.second }
            line.mapIndexed { i, (button, wanted) ->
                // What the division leaves over goes to the first ones, a pixel each.
                val total = if (equal) free else spare
                val share = total / line.size + if (i < total % line.size) 1 else 0
                button.measure(Constraints.fixedWidth(if (equal) share else wanted + share))
            }
        }
        val between = 4.dp.roundToPx()
        val heights = placed.map { line -> line.maxOf { it.height } }
        layout(width, heights.sum() + between * (lines.size - 1).coerceAtLeast(0)) {
            var y = 0
            placed.forEachIndexed { n, line ->
                var x = 0
                for (button in line) {
                    button.placeRelative(x, y + (heights[n] - button.height) / 2)
                    x += button.width + gap
                }
                y += heights[n] + between
            }
        }
    }

/** One button. The second press takes the first one back, so nothing is asked. */
@Composable
private fun YouTubeButton(now: YouTube, can: Boolean, onPress: (Press) -> Unit) = Button(
    { onPress(Press.YouTubeToday(now.next)) },
    enabled = can,
    colors = ButtonDefaults.buttonColors(YOUTUBE_RED, Color.White),
) {
    Text(
        stringResource(
            when (now.next) {
                BLOCK -> R.string.laptops_youtube_block
                ALLOW -> R.string.laptops_youtube_allow
                else -> R.string.laptops_youtube_usual
            }
        )
    )
}

@Composable
internal fun Notice.Refused.text(): String =
    reason?.let { stringResource(R.string.laptops_refused, it) } ?: stringResource(R.string.laptops_refused_no_reason)

@Composable
private fun NoticeBox(notice: Notice, onSeen: () -> Unit) {
    val text = when (notice) {
        is Notice.Done -> when (val p = notice.press) {
            is Press.Games -> stringResource(R.string.laptops_done_games, p.minutes)
            is Press.GamesToday ->
                stringResource(if (p.on) R.string.laptops_done_games_on else R.string.laptops_done_games_off)
            is Press.YouTubeToday -> stringResource(
                when (p.to) {
                    BLOCK -> R.string.laptops_done_youtube_block
                    ALLOW -> R.string.laptops_done_youtube_allow
                    else -> R.string.laptops_done_youtube_usual
                }
            )
            is Press.Approve -> stringResource(
                if (p.on) R.string.laptops_done_approve else R.string.laptops_done_send_back,
                childText(p.task.title),
            )
            is Press.StudyAdd -> p.preview.tasks.let { tasks ->
                if (tasks.size == 1) stringResource(R.string.laptops_done_study_add, childText(tasks[0].title))
                else stringResource(R.string.laptops_done_study_adds, tasks.size)
            }
            is Press.StudyRemove -> stringResource(R.string.laptops_done_study_remove, childText(p.task.title))
            is Press.TaskAdd -> stringResource(R.string.laptops_done_study_add, childText(p.preview.title))
            is Press.TaskRemove -> stringResource(R.string.laptops_done_task_remove, childText(p.title))
            Press.StudyLook, is Press.StudyTry, is Press.TaskTry -> return // these have a screen of their own
            is Press.OpenUntil -> stringResource(
                R.string.laptops_done_open,
                if (p.until.hhmm() == "00:00") stringResource(R.string.laptops_midnight) else p.until.hhmm(),
            )
            is Press.Switch -> stringResource(
                when (p.routine) {
                    SCHOOL -> R.string.laptops_done_school
                    FREE -> R.string.laptops_done_free
                    END_BREAK -> R.string.laptops_done_end_break
                    SCHEDULE -> R.string.laptops_done_schedule
                    else -> R.string.laptops_done_locking
                }
            )
        }
        is Notice.Refused -> notice.text()
        is Notice.StillWorking -> stringResource(R.string.laptops_still_working)
        Notice.NothingHappened -> stringResource(R.string.laptops_nothing_happened)
        Notice.NotKnown -> stringResource(R.string.laptops_not_known)
    }
    val spoken = Modifier.semantics { liveRegion = LiveRegionMode.Assertive }
    if (notice.good || notice is Notice.StillWorking) {
        Surface(
            spoken.fillMaxWidth(),
            RoundedCornerShape(8.dp),
            MaterialTheme.colorScheme.primaryContainer,
        ) { Text(if (notice.good) "✓ $text" else text, Modifier.padding(12.dp, 8.dp)) }
    } else {
        Warning(text, spoken) {
            TextButton(onSeen) { Text(stringResource(R.string.laptops_close)) }
        }
    }
}
