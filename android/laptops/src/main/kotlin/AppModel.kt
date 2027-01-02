package io.github.nebezpechnoste.familymon

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import java.time.LocalDate
import java.time.LocalDateTime
import java.util.UUID
import kotlin.time.Duration.Companion.seconds
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.Job
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.mapLatest
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.HttpUrl

/** Why a card has nothing fresh to show. */
internal enum class Trouble { NO_ANSWER, WRONG_KEY, WRONG_PASSWORD, TOO_MANY_TRIES, TOO_OLD, TOO_NEW, ODD_ANSWER }

/** What became of the last press, for the card to say in words. */
internal sealed interface Notice {
    val good get() = false

    /** More may be heard of the press. */
    val isOpen get() = this is StillWorking || this == NotKnown

    data class Done(val press: Press) : Notice {
        override val good get() = true
    }

    data class Refused(val reason: String?) : Notice

    /** The answer follows as the laptop's last request, under the same `id`. */
    data class StillWorking(val press: Press, val id: String?) : Notice

    /** The laptop never took it, or it never left the phone. */
    data object NothingHappened : Notice

    /** It left the phone and no answer came. */
    data object NotKnown : Notice
}

/** One laptop on the home screen. `state` is the last one read, however old. */
internal data class Card(
    val laptop: Laptop,
    val state: State? = null,
    val readAt: LocalDateTime? = null,
    val trouble: Trouble? = null,
    val troubleSince: LocalDateTime? = null,
    /** A press of this phone is under way, and no other one is taken. */
    val pressing: Boolean = false,
    /** The number of the look at the laptop before it: nothing has left yet. */
    val looking: Int? = null,
    /** Its number once it is sent. */
    val sending: Int? = null,
    /** The last one sent from here: `sending` and `notice` are about it. */
    val press: Press? = null,
    val notice: Notice? = null,
    /** The number of a press that was sent and of which nobody knows yet what it did. It outlives `notice`. */
    val open: Int? = null,
    /** The last answer was over the line. */
    val away: Boolean = false,
) {
    val undecided get() = open != null
    val fresh get() = state != null && trouble == null

    /**
     * Has it just answered? Not when nobody has read for a while, as when the parent comes back to
     * the app. A time to come means that the phone's clock was set back.
     */
    fun answers(at: LocalDateTime): Boolean =
        fresh && readAt != null && at >= readAt && at <= readAt.plusSeconds(TWO_READS)

    /** The state, unless it may have changed since or is about to: also while a press is undecided. */
    fun known(at: LocalDateTime): State? = state.takeIf { answers(at) && !undecided }

    private companion object {
        const val TWO_READS = 25L // one every ten seconds, and the time for the answer
    }
}

internal sealed interface Screen {
    /** The laptop that it is about; null for all of them, and for one that is not paired yet. */
    val id: String? get() = null

    data object Home : Screen

    data class Timeline(
        override val id: String,
        val date: LocalDate?,
        val day: Day? = null,
        val trouble: Trouble? = null,
        val loading: Boolean = true,
    ) : Screen

    /** Adding tasks from the study app. `day` is the laptop's, as the parent saw it. */
    data class Study(
        override val id: String,
        val day: String,
        val list: StudyList? = null,
        val ticked: Set<String> = emptySet(),
        val opens: Boolean = true,
        /** Waiting for the study app. */
        val looking: Boolean = false,
        /** Waiting for the preview. */
        val trying: Boolean = false,
        /** What the parent is asked to add, and what that would do. */
        val offer: Press.StudyAdd? = null,
        val refused: Notice.Refused? = null,
        val trouble: Trouble? = null,
    ) : Screen {
        val busy get() = looking || trying
    }

    data class AddTask(
        override val id: String,
        val day: String,
        val trying: Boolean = false,
        val offer: Press.TaskAdd? = null,
        val refused: Notice.Refused? = null,
        val trouble: Trouble? = null,
    ) : Screen

    data class Edit(val draft: Draft) : Screen {
        override val id get() = draft.id
    }
}

internal enum class Step { ADDRESS, CODE, LOGIN, CHANGE }

internal enum class DraftError {
    NO_LABEL, BAD_ADDRESS, NO_ANSWER, ALREADY_PAIRED, NO_LOGIN,
    WRONG_PASSWORD, TOO_MANY_TRIES, TOO_OLD, WRONG_KEY, ODD_ANSWER,
}

/** A laptop being added or changed. Nothing of it is stored before the end. */
internal data class Draft(
    val id: String? = null,
    val label: String = "",
    val address: String = "",
    val user: String = "",
    val password: String = "",
    val pin: String? = null,
    val step: Step = Step.ADDRESS,
    val busy: Boolean = false,
    val error: DraftError? = null,
) {
    override fun toString() = "Draft($id, $step)"
}

private fun Reply<*>.trouble(): Trouble? = when (this) {
    is Reply.Ok -> null
    is Reply.NoAnswer -> Trouble.NO_ANSWER
    is Reply.Refused -> Trouble.ODD_ANSWER
    Reply.WrongKey -> Trouble.WRONG_KEY
    Reply.WrongPassword -> Trouble.WRONG_PASSWORD
    Reply.TooManyTries -> Trouble.TOO_MANY_TRIES
    Reply.TooOld -> Trouble.TOO_OLD
}

@OptIn(ExperimentalCoroutinesApi::class)
internal class AppModel(
    private val store: Store,
    private val connect: (HttpUrl, Laptop) -> Dashboard = { address, laptop -> LaptopClient(address, laptop) },
    private val keyAt: suspend (HttpUrl) -> String? = ::readKey,
    private val io: CoroutineDispatcher = Dispatchers.IO,
    val now: () -> LocalDateTime = LocalDateTime::now,
    private val connectAway: (HttpUrl, Laptop, AwayLine) -> Dashboard = ::LaptopClient,
) : ViewModel() {
    private val _cards = MutableStateFlow<List<Card>?>(null)

    /** Null until the stored laptops are read. */
    val cards: StateFlow<List<Card>?> = _cards

    private val _networkAllowed = MutableStateFlow<Boolean?>(null)

    /** May the app talk to the home network? Null until somebody has looked. One for the whole module. */
    val networkAllowed: StateFlow<Boolean?> = _networkAllowed

    /** As far as known, Android does not ask any more and only its settings help. */
    var networkRefused by mutableStateOf(false)

    var screen by mutableStateOf<Screen>(Screen.Home)
        private set

    /** The stored laptops could not be read back, so they have to be paired again. */
    var lost by mutableStateOf(false)
        private set

    var refreshing by mutableStateOf(false)
        private set

    private val _accepted = MutableSharedFlow<String>(extraBufferCapacity = 1)

    /**
     * The key (`pin`) of a laptop that has just taken a password typed here. It is not kept for
     * later: an old proof must not count as a new one.
     */
    val accepted: SharedFlow<String> = _accepted

    private class Ways(val fromHost: LaptopWays, val home: Boolean)

    private val available = MutableStateFlow(Ways(HOME_WAYS, home = true))

    fun useWays(ways: LaptopWays) {
        if (ways !== available.value.fromHost) {
            available.value = Ways(ways, ways.home && networkAllowed.value != false)
        }
    }

    fun allowHome(allowed: Boolean) {
        _networkAllowed.value = allowed
        val via = available.value
        val home = via.fromHost.home && allowed
        if (home != via.home) available.value = Ways(via.fromHost, home)
    }

    private class Dashboards(
        val laptop: Laptop,
        val ways: Ways,
        val home: Dashboard?,
        val away: Dashboard?,
        var homeAt: LocalDateTime? = null,
    )

    private val dashboards = mutableMapOf<String, Dashboards>()
    private val reading = mutableMapOf<String, Mutex>()
    private var numbers = 0
    private var timelineJob: Job? = null
    private var studyJob: Job? = null
    private var taskJob: Job? = null
    private var draftJob: Job? = null

    init {
        viewModelScope.launch {
            val stored = withContext(io) { store.load() }
            lost = stored == null
            _cards.value = stored.orEmpty().map { Card(it) }
        }
    }

    private fun card(id: String) = _cards.value?.find { it.laptop.id == id }

    private fun change(id: String, how: (Card) -> Card) =
        _cards.update { all -> all?.map { if (it.laptop.id == id) how(it) else it } }

    private fun dashboards(laptop: Laptop, via: Ways): Dashboards {
        val known = dashboards[laptop.id]
        if (known != null && known.laptop == laptop && known.ways == via) return known
        val address = parseAddress(laptop.address)
        return Dashboards(
            laptop,
            via,
            address?.takeIf { via.home }?.let { connect(it, laptop) },
            address?.let { at -> via.fromHost.away?.let { connectAway(at, laptop, it) } },
        ).also { dashboards[laptop.id] = it }
    }

    private fun Reply<*>.answered() = this !is Reply.NoAnswer && this != Reply.WrongKey

    private fun heard(laptop: Laptop, away: Boolean, reply: Reply<*>) {
        if (reply.answered()) change(laptop.id) { if (it.laptop == laptop) it.copy(away = away) else it }
    }

    private suspend fun checkWays(via: Ways) {
        currentCoroutineContext().ensureActive()
        if (via !== available.value) throw CancellationException("ways changed")
    }

    private suspend fun <T> look(laptop: Laptop, via: Ways, ask: suspend Dashboard.() -> Reply<T>): Reply<T> {
        checkWays(via)
        val paths = dashboards(laptop, via)
        val home = paths.home
        val away = paths.away
        val at = now()
        val homeDue = paths.homeAt?.let { at < it || at >= it.plusSeconds(HOME_AGAIN) } ?: true
        val tryHome = home != null && (away == null || card(laptop.id)?.away != true || homeDue)
        suspend fun askHome(): Reply<T> {
            paths.homeAt = at
            val reply = home!!.ask()
            checkWays(via)
            heard(laptop, away = false, reply)
            return reply
        }
        val first = if (tryHome) askHome() else null
        if (first != null && (away == null || first.answered() || first == Reply.NoAnswer(sent = true))) return first
        val remote = away?.ask() ?: Reply.NoAnswer(sent = false)
        checkWays(via)
        heard(laptop, away = true, remote)
        if (remote.answered() || home == null) return remote
        // The line is gone. Home may have been left out because the line answered last.
        val near = first ?: askHome()
        // Another key at home: perhaps the laptop has a new one, and only this lets a parent pair again.
        return if (near.answered() || near == Reply.WrongKey || remote == Reply.WrongKey) near else remote
    }

    private suspend fun <T> look(laptop: Laptop, ask: suspend Dashboard.() -> Reply<T>): Reply<T> =
        available.mapLatest { look(laptop, it, ask) }.first()

    /** One way for a press, even when nothing comes back. */
    private suspend fun push(laptop: Laptop, press: Press): Reply<Outcome> {
        val via = available.value
        val paths = dashboards(laptop, via)
        val away = card(laptop.id)?.away == true
        val path = if (away) paths.away else paths.home
        val reply = path?.press(press) ?: Reply.NoAnswer(sent = false)
        currentCoroutineContext().ensureActive()
        heard(laptop, away, reply)
        return reply
    }

    // --- reading -------------------------------------------------------------

    private val polling = Mutex()

    /**
     * Reads every laptop again and again, each at its own pace, until cancelled. Whoever calls it
     * while another one does waits for its turn: two would ask with a wrong password twice as often.
     */
    suspend fun poll() = polling.withLock {
        val ids = _cards.map { all -> all?.map { it.laptop.id } }.distinctUntilChanged()
        ids.combine(available, ::Pair).collectLatest { (laptops, via) ->
            if (via.home || via.fromHost.away != null) {
                coroutineScope {
                    laptops?.forEach { id ->
                        launch {
                            while (true) {
                                if (card(id)?.pressing != true) read(id, via)
                                delay(POLL)
                            }
                        }
                    }
                }
            }
        }
    }

    fun refresh() {
        if (refreshing) return
        refreshing = true
        viewModelScope.launch {
            try {
                coroutineScope { _cards.value?.forEach { launch { read(it.laptop.id) } } }
            } finally {
                refreshing = false
            }
        }
    }

    /** The laptop as it was asked, if it gave an answer to that login; else null. */
    private suspend fun read(id: String): Laptop? = available.mapLatest { read(id, it) }.first()

    private suspend fun read(id: String, via: Ways): Laptop? = reading.getOrPut(id, ::Mutex).withLock {
        val card = card(id) ?: return@withLock null
        // Ten wrong passwords shut the phone out, so one is where asking stops.
        if (card.trouble == Trouble.WRONG_PASSWORD) return@withLock null
        if (card.trouble == Trouble.TOO_MANY_TRIES &&
            card.troubleSince?.plusSeconds(WAIT_SECONDS)?.isAfter(now()) == true
        ) return@withLock null
        if (!via.home && via.fromHost.away == null) return@withLock null
        val reply = look(card.laptop, via) { state() }
        change(id) { c ->
            if (c.laptop != card.laptop) return@change c // edited meanwhile
            if (reply is Reply.Ok && reply.value.api <= API_VERSION) {
                c.copy(state = reply.value, readAt = now(), trouble = null, troubleSince = null).settled()
            } else {
                val trouble = reply.trouble() ?: Trouble.TOO_NEW
                val since = when (trouble) {
                    c.trouble if trouble != Trouble.TOO_MANY_TRIES -> c.troubleSince
                    Trouble.NO_ANSWER -> c.readAt ?: now()
                    else -> now()
                }
                c.copy(trouble = trouble, troubleSince = since)
            }
        }
        val settled = card(id)?.notice
        if (card.notice?.isOpen == true && settled?.good == true) {
            viewModelScope.launch { fade(id, settled) }
        }
        card.laptop.takeIf { reply is Reply.Ok }
    }

    /** The laptop does one press after the other, so one that it has done ends the doubt. */
    private fun Card.openAfter(number: Int, notice: Notice) = when {
        notice.isOpen -> number
        notice.good -> null
        else -> open
    }

    /** Any other id is an earlier press, or one from another phone, and answers nothing here. */
    private fun Card.settled(): Card {
        if (notice?.isOpen != true) return this
        val waiting = notice as? Notice.StillWorking
        val last = state?.lastRequest
        if (waiting != null && last?.id != null && last.id == waiting.id) {
            return copy(
                notice = if (last.ok) Notice.Done(waiting.press) else Notice.Refused(last.error),
                open = null,
            )
        }
        // The reply itself may be lost, including the request id. Look at the task
        // from the preview, or at the same day's list after taking one off.
        val todo = state?.todo?.takeIf { fresh && it.taskButtons && it.error == null } ?: return this
        val tasks = todo.tasks + todo.otherTasks
        val sent = press ?: return this
        val done = when (sent) {
            is Press.TaskAdd -> tasks.any { it.id == sent.preview.id }
            is Press.TaskRemove -> state.date == sent.day && tasks.none { it.id == sent.id }
            else -> false
        }
        return if (done) copy(notice = Notice.Done(sent), open = null) else this
    }

    // --- the buttons ---------------------------------------------------------

    /** Sends one press, once. Goes on when the parent leaves the app meanwhile. */
    fun press(id: String, press: Press) {
        val card = card(id) ?: return
        if (card.pressing) return
        val number = starts(id, press)
        viewModelScope.launch { carryOut(card.laptop, press, number) }
    }

    private fun starts(id: String, press: Press): Int = (++numbers).also { number ->
        change(id) { it.copy(pressing = true, looking = null, sending = number, press = press, notice = null) }
    }

    /** `tell` gets what the card says of it, as soon as it does. */
    private suspend fun carryOut(laptop: Laptop, press: Press, number: Int, tell: (Notice) -> Unit = {}) {
        val id = laptop.id
        val reply = push(laptop, press)
        val notice = reply.notice(press)
        cardTrouble(id, reply)
        read(id)
        change(id) {
            it.copy(pressing = false, sending = null, notice = notice, open = it.openAfter(number, notice)).settled()
        }
        val shown = card(id)?.notice ?: notice
        tell(shown)
        if (shown.good) {
            // The lesson block follows a few seconds after the answer.
            delay(4.seconds)
            read(id)
            fade(id, shown)
        }
    }

    /**
     * The same for a host that has the parent's yes already. The laptop is read first, and when the
     * yes does not cover the press any more, it is not sent.
     */
    fun send(planned: PlannedPress): Deferred<PressResult> {
        planned.result?.let { return it }
        val told = CompletableDeferred<PressResult>().also { planned.result = it }
        val laptop = planned.laptop
        val id = laptop.id
        var known: PressResult = PressResult.NothingHappened
        val card = card(id)
        if (card?.laptop != laptop || card.pressing) return told.apply { complete(known) }
        // Until something is sent, the card is still about the press before, and may hear of it.
        val look = ++numbers
        change(id) { it.copy(pressing = true, looking = look) }
        viewModelScope.launch {
            read(id)
            val read = card(id)?.takeIf { it.looking == look } ?: return@launch // typed anew meanwhile
            if (read.laptop != laptop || !read.answers(now())) {
                change(id) {
                    if (it.notice?.isOpen == true) it.copy(pressing = false, looking = null)
                    else it.copy(pressing = false, looking = null, press = planned.press, notice = Notice.NothingHappened)
                }
            } else if (planned.holds(read, now())) {
                known = PressResult.NotKnown // until there is an answer
                carryOut(laptop, planned.press, starts(id, planned.press)) { told.complete(it.result()) }
            } else {
                known = PressResult.Changed // the host says so
                change(id) { it.copy(pressing = false, looking = null) }
            }
        }.invokeOnCompletion { told.complete(known) } // also when the model is cleared
        return told
    }

    private fun Reply<Outcome>.notice(press: Press): Notice = when (this) {
        is Reply.Ok -> when (value.outcome) {
            "ok" -> Notice.Done(press)
            "refused" -> Notice.Refused(value.error)
            "timeout" -> Notice.NothingHappened
            "pending" -> Notice.StillWorking(press, value.id)
            else -> Notice.NotKnown
        }
        is Reply.NoAnswer -> if (sent) Notice.NotKnown else Notice.NothingHappened
        is Reply.Refused -> Notice.Refused(reason)
        else -> Notice.NothingHappened
    }

    /** What stands in the way of every request is shown on the card, and stops its reading. */
    private fun cardTrouble(id: String, reply: Reply<*>) {
        if (reply is Reply.Ok || reply is Reply.NoAnswer || reply is Reply.Refused) return
        change(id) { it.copy(trouble = reply.trouble(), troubleSince = now()) }
    }

    private suspend fun fade(id: String, notice: Notice) {
        delay(12.seconds)
        change(id) { if (it.notice === notice) it.copy(notice = null) else it }
    }

    fun forgetNotice(id: String) = change(id) { it.copy(notice = null) }

    // --- screens -------------------------------------------------------------

    fun home() {
        timelineJob?.cancel()
        studyJob?.cancel()
        taskJob?.cancel()
        draftJob?.cancel()
        screen = Screen.Home
    }

    fun back() {
        when (val at = screen) {
            is Screen.Study -> if (at.offer != null) screen = at.copy(offer = null) else home()
            is Screen.AddTask -> if (at.offer != null) screen = at.copy(offer = null) else home()
            else -> home()
        }
    }

    /** `date` null: today, as the laptop has it. */
    fun timeline(id: String, date: LocalDate?) {
        val laptop = card(id)?.laptop ?: return
        timelineJob?.cancel()
        screen = Screen.Timeline(id, date)
        timelineJob = viewModelScope.launch {
            val reply = look(laptop) { day(date) }
            if (reply is Reply.WrongPassword) {
                change(id) { it.copy(trouble = Trouble.WRONG_PASSWORD, troubleSince = now()) }
            }
            val day = (reply as? Reply.Ok)?.value
            screen = Screen.Timeline(
                id,
                date ?: day?.date?.let(::parseDate),
                day,
                reply.trouble(),
                loading = false,
            )
        }
    }

    // --- tasks from the study app --------------------------------------------

    fun study(id: String) {
        screen = Screen.Study(id, card(id)?.state?.date ?: return)
        look()
    }

    private fun onStudy(how: (Screen.Study) -> Screen.Study) {
        screen = how(screen as? Screen.Study ?: return)
    }

    /** Has the laptop ask the study app, once, and then reads until the list is there. */
    fun look() {
        val at = screen as? Screen.Study ?: return
        val card = card(at.id) ?: return
        if (at.busy) return
        screen = at.copy(
            day = card.state?.date ?: at.day, looking = true, offer = null, refused = null, trouble = null,
        )
        studyJob = viewModelScope.launch {
            val reply = push(card.laptop, Press.StudyLook)
            val notice = reply.notice(Press.StudyLook)
            when {
                notice is Notice.Refused -> onStudy { it.copy(refused = notice) }
                notice == Notice.NothingHappened -> studyTrouble(at.id, reply)
            }
            if (notice != Notice.NothingHappened) withTimeoutOrNull(STUDY_WAIT) {
                // Until the laptop has begun, it still tells of the time before.
                if (!notice.good && notice !is Notice.Refused) delay(STUDY_POLL)
                while (readStudy(card.laptop) && notice !is Notice.Refused) delay(STUDY_POLL)
            }
            onStudy { it.copy(looking = false) }
        }
    }

    /** Is there more to wait for? */
    private suspend fun readStudy(laptop: Laptop): Boolean {
        val reply = look(laptop) { study() }
        if (reply !is Reply.Ok) {
            studyTrouble(laptop.id, reply)
            return false
        }
        val list = reply.value
        onStudy { it.copy(list = list, ticked = it.ticked intersect list.picks.toSet()) }
        return list.state != READY && list.state != FAULT
    }

    private fun studyTrouble(id: String, reply: Reply<*>) {
        cardTrouble(id, reply)
        onStudy { it.copy(trouble = reply.trouble() ?: Trouble.NO_ANSWER) }
    }

    fun tick(pick: String) = onStudy {
        if (it.busy || it.offer != null || it.list == null) it
        else it.copy(ticked = it.list.tick(it.ticked, pick))
    }

    fun opens(on: Boolean) = onStudy { if (it.busy || it.offer != null) it else it.copy(opens = on) }

    /** Asks the laptop what adding would do. It changes nothing there. */
    fun preview() {
        val at = screen as? Screen.Study ?: return
        val laptop = card(at.id)?.laptop ?: return
        val list = at.list?.at ?: return
        if (at.busy || at.offer != null || at.ticked.isEmpty()) return
        val press = Press.StudyTry(at.day, list, at.ticked.toList(), at.opens)
        screen = at.copy(trying = true, refused = null, trouble = null)
        studyJob = viewModelScope.launch {
            val reply = push(laptop, press)
            val notice = reply.notice(press)
            val preview = (reply as? Reply.Ok)?.value?.preview
            when {
                notice is Notice.Refused -> onStudy { it.copy(refused = notice) }
                !notice.good -> studyTrouble(at.id, reply)
                preview == null -> onStudy { it.copy(trouble = Trouble.ODD_ANSWER) }
                else -> onStudy { it.copy(offer = Press.StudyAdd(press, preview)) }
            }
            onStudy { it.copy(trying = false) }
        }
    }

    /**
     * Sends what the parent was asked on the screen of the study tasks, if it still shows that,
     * and goes home, where the card says what came of it.
     */
    fun pressStudy(id: String, press: Press) {
        val at = screen as? Screen.Study ?: return
        if (at.id != id || press is Press.StudyAdd && press != at.offer) return
        if (card(id)?.pressing != false) return
        press(id, press)
        home()
    }

    fun addTask(id: String) {
        val state = card(id)?.state ?: return
        if (state.todo?.taskButtons != true || !state.control.enabled) return
        screen = Screen.AddTask(id, state.date)
    }

    fun previewTask(title: String, every: String, start: String) {
        val at = screen as? Screen.AddTask ?: return
        val card = card(at.id) ?: return
        val state = card.state ?: return
        if (at.trying || at.offer != null || card.pressing || state.todo?.taskButtons != true) return
        // The day may have changed while the parent was typing.
        val press = Press.TaskTry(state.date, title, every, start)
        val asked = at.copy(day = state.date, refused = null, trouble = null)
        screen = asked.copy(trying = true)
        taskJob = viewModelScope.launch {
            val reply = push(card.laptop, press)
            val notice = reply.notice(press)
            val preview = (reply as? Reply.Ok)?.value?.taskPreview
            if ((screen as? Screen.AddTask)?.id != at.id) return@launch
            screen = when {
                notice is Notice.Refused -> asked.copy(refused = notice)
                !notice.good -> asked.copy(trouble = reply.trouble() ?: Trouble.NO_ANSWER)
                preview == null -> asked.copy(trouble = Trouble.ODD_ANSWER)
                else -> asked.copy(offer = Press.TaskAdd(press, preview))
            }
        }
    }

    fun pressTask(id: String, offer: Press.TaskAdd) {
        val at = screen as? Screen.AddTask ?: return
        if (at.id != id || at.offer != offer || card(id)?.pressing != false) return
        press(id, offer)
        home()
    }

    fun add() {
        screen = Screen.Edit(Draft())
    }

    fun edit(id: String) {
        val l = card(id)?.laptop ?: return
        screen = Screen.Edit(
            Draft(l.id, l.label, l.address, l.user, pin = l.pin, step = Step.CHANGE)
        )
    }

    fun change(how: (Draft) -> Draft) {
        val at = screen as? Screen.Edit ?: return
        screen = Screen.Edit(how(at.draft))
    }

    fun forget(id: String) {
        _cards.update { all -> all?.filterNot { it.laptop.id == id } }
        dashboards -= id
        persist()
        home()
    }

    fun forgetNoticeOfLoss() {
        lost = false
    }

    /** Pairs an already known laptop again: a new key, so the password is asked for again too. */
    fun pairAgain(id: String) {
        val l = card(id)?.laptop ?: return
        screen = Screen.Edit(Draft(l.id, l.label, l.address, l.user))
    }

    /** The one button at the foot of each step. */
    fun next() {
        val draft = (screen as? Screen.Edit)?.draft ?: return
        if (draft.busy) return
        when (draft.step) {
            Step.ADDRESS -> readCode(draft)
            Step.CODE -> change { it.copy(step = Step.LOGIN, error = null) }
            Step.LOGIN -> logIn(draft)
            Step.CHANGE -> saveChange(draft)
        }
    }

    private fun flaw(draft: Draft): DraftError? = when {
        draft.label.isBlank() -> DraftError.NO_LABEL
        parseAddress(draft.address) == null -> DraftError.BAD_ADDRESS
        else -> null
    }

    /** Would "Save" give a paired laptop another name or address? Then the host is asked first. */
    fun changesLaptop(): Boolean {
        val draft = (screen as? Screen.Edit)?.draft ?: return false
        val laptop = draft.id?.let { card(it) }?.laptop ?: return false
        return draft.step == Step.CHANGE && flaw(draft) == null &&
            (draft.label.trim() != laptop.label || draft.address.trim() != laptop.address)
    }

    private fun work(job: suspend () -> Unit) {
        change { it.copy(busy = true, error = null) }
        draftJob = viewModelScope.launch {
            job()
            change { it.copy(busy = false) }
        }
    }

    private fun fail(error: DraftError) = change { it.copy(error = error) }

    private fun readCode(draft: Draft) {
        flaw(draft)?.let { return fail(it) }
        if (!available.value.home) return fail(DraftError.NO_ANSWER)
        work {
            val pin = keyAt(parseAddress(draft.address)!!)
            when {
                pin == null -> fail(DraftError.NO_ANSWER)
                _cards.value.orEmpty().any { it.laptop.pin == pin && it.laptop.id != draft.id } ->
                    fail(DraftError.ALREADY_PAIRED)
                else -> change { it.copy(pin = pin, step = Step.CODE) }
            }
        }
    }

    private fun logIn(draft: Draft) {
        if (!available.value.home) return fail(DraftError.NO_ANSWER)
        if (draft.user.isBlank() || draft.password.isEmpty()) return fail(DraftError.NO_LOGIN)
        val laptop = Laptop(
            id = draft.id ?: UUID.randomUUID().toString(),
            label = draft.label.trim(),
            address = draft.address.trim(),
            pin = draft.pin ?: return,
            user = draft.user.trim(),
            password = draft.password,
        )
        work {
            when (val reply = connect(parseAddress(laptop.address)!!, laptop).state()) {
                is Reply.Ok -> {
                    keep(laptop, reply.value.takeIf { it.api <= API_VERSION })
                    _accepted.tryEmit(laptop.pin)
                    screen = Screen.Home
                }
                is Reply.NoAnswer -> fail(DraftError.NO_ANSWER)
                is Reply.Refused -> fail(DraftError.ODD_ANSWER)
                Reply.WrongPassword -> fail(DraftError.WRONG_PASSWORD)
                Reply.TooManyTries -> fail(DraftError.TOO_MANY_TRIES)
                Reply.WrongKey -> fail(DraftError.WRONG_KEY)
                Reply.TooOld -> fail(DraftError.TOO_OLD)
            }
        }
    }

    /** Saved without asking the laptop, which may be off; its card says what is wrong. */
    private fun saveChange(draft: Draft) {
        flaw(draft)?.let { return fail(it) }
        if (draft.user.isBlank()) return fail(DraftError.NO_LOGIN)
        val old = draft.id?.let { card(it) }?.laptop ?: return
        val laptop = old.copy(
            label = draft.label.trim(),
            address = draft.address.trim(),
            user = draft.user.trim(),
            password = draft.password.ifEmpty { old.password },
        )
        // Typed again counts too: the laptop may take the same password now.
        val connectAgain = draft.password.isNotEmpty() || laptop != old.copy(label = laptop.label)
        if (connectAgain) keep(laptop, null)
        else change(old.id) { it.copy(laptop = laptop) }
        persist()
        screen = Screen.Home
        if (connectAgain) viewModelScope.launch {
            if (read(laptop.id) == laptop && draft.password.isNotEmpty()) _accepted.tryEmit(laptop.pin)
        }
    }

    private fun keep(laptop: Laptop, state: State?) {
        val fresh = Card(laptop, state, if (state != null) now() else null)
        _cards.update { all ->
            val known = all.orEmpty()
            if (known.any { it.laptop.id == laptop.id }) {
                known.map {
                    // A press on its way is still that, whatever is typed here meanwhile.
                    if (it.laptop.id == laptop.id) fresh.copy(open = it.sending ?: it.open) else it
                }
            } else {
                known + fresh
            }
        }
        persist()
    }

    private val saving = Mutex()

    private fun persist() {
        viewModelScope.launch {
            saving.withLock {
                val laptops = _cards.value.orEmpty().map { it.laptop }
                withContext(io) { store.save(laptops) }
            }
        }
    }

    private companion object {
        val POLL = 10.seconds
        val STUDY_POLL = 2.seconds
        val STUDY_WAIT = 60.seconds
        const val WAIT_SECONDS = 60L
        const val HOME_AGAIN = 60L
    }
}
