package io.github.nebezpechnoste.familymon

import androidx.compose.runtime.Immutable
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.temporal.ChronoUnit
import kotlinx.coroutines.Deferred

// For a host that presses on a laptop from a screen of its own. Only the button and the question are
// the host's: the press, the rule what may give more, and the card that shows it are the same.

/** What a host can press. Every time is one of the laptop's clock: see [LaptopFacts.clock]. */
sealed interface LaptopPress {
    /**
     * `until`: later on the laptop's day; midnight becomes 23:59, its latest end. It opens a closed
     * laptop, and moves a closing time that is earlier. A break or a bedtime by hand ends, for good.
     */
    data class SchoolTime(val until: LocalDateTime) : LaptopPress

    /** `until` as above. The laptop shortens it to its closing time, and then stays closed. */
    data class Break(val until: LocalDateTime) : LaptopPress

    data object EndBreak : LaptopPress

    /** During a break it ends only the break. */
    data object BackToSchedule : LaptopPress
}

/** Is the laptop open? */
enum class LaptopOpen {
    OPEN,

    /** Only by a bedtime or a break that was switched on by hand. An older laptop says [CLOSED] then too. */
    CLOSED_BY_HAND,

    /**
     * By its hours: for today, or until it opens by itself. School time opens it, but not without
     * [LaptopFacts.opensForSchool]. A break is refused.
     */
    CLOSED,

    /** The total time of today is used up. School time does not open it. */
    TIME_USED_UP,

    /** The laptop answers, but it cannot say. */
    NOT_KNOWN,
}

/** Switched on by a parent. */
@Immutable
data class ByHand(
    /**
     * [PressKind.SCHOOL_TIME], [PressKind.FREE_TIME], [PressKind.BREAK] or [PressKind.BEDTIME];
     * null for one that this app does not know. A break and a bedtime count from their notice on.
     */
    val kind: PressKind?,
    /** Midnight when it is for the rest of the day. */
    val until: LocalDateTime?,
    /** What goes on after a break. */
    val then: ByHand? = null,
)

/** What a host has to know before a press, as the laptop has just said it. */
@Immutable
data class LaptopFacts(
    /** The laptop's own clock, at [LaptopLine.asOf]. */
    val clock: OffsetDateTime,
    val open: LaptopOpen,
    /** When it closes today. Null unless it is [LaptopOpen.OPEN]; in the notice of a break it is the lock. */
    val openUntil: LocalDateTime?,
    val byHand: ByHand?,
    /** False: it takes no press from here now, and [whyNot] is its own sentence about that, if it gave one. */
    val takesPresses: Boolean = true,
    val whyNot: String? = null,
    /** School time opens a closed laptop. An older familymon says "done" and leaves it closed. */
    val opensForSchool: Boolean = true,
)

/** What became of a press, as far as this phone knows. */
sealed interface PressResult {
    data object Done : PressResult

    /** Not done. `reason` is the laptop's own sentence, null if it gave none. */
    data class Refused(val reason: String?) : PressResult

    /** Nothing was changed: it never left the phone, or the laptop did not take it. */
    data object NothingHappened : PressResult

    /**
     * Not sent: the laptop or the time is no longer as it was when the press was planned, so it could
     * give more than the yes was for. Show the new state and ask again.
     */
    data object Changed : PressResult

    /** It left the phone and no answer came. Show what the laptop says now; never send it again by itself. */
    data object NotKnown : PressResult

    /** The laptop has taken it and was not ready in time. Its card says later what came of it. */
    data object StillWorking : PressResult
}

/** A press that waits for a yes, from [Laptops.plan]. It is good for one yes and is sent once at most. */
class PlannedPress internal constructor(
    internal val laptop: Laptop,
    private val wish: LaptopPress,
    internal val press: Press.Switch,
    /** What to ask the parent, the same as the card would ask the host. */
    val request: PressRequest,
    private val seen: List<Any?>,
    private val open: Int?,
) {
    internal var result: Deferred<PressResult>? = null

    /** Does the yes still cover it? `card` has just been read. */
    internal fun holds(card: Card, at: LocalDateTime): Boolean {
        val now = card.state ?: return false
        return when {
            wish.on(now) != press -> false // its end or the day is over
            card.undecided && card.open != open -> false // it may still change what this one ends
            request.mayGiveMore -> press.seen(now) == seen
            else -> !press.mayGiveMore(card.known(at))
        }
    }
}

/** Null when nobody can plan it now: see [Laptops.plan]. */
internal fun Card.plan(wish: LaptopPress, at: LocalDateTime): PlannedPress? {
    val now = state?.takeIf { answers(at) && it.control.enabled } ?: return null
    val press = wish.on(now) ?: return null
    val request = PressRequest(laptop.label, press.kind()!!, press.mayGiveMore(known(at)))
    return PlannedPress(laptop, wish, press, request, press.seen(now), open)
}

/** What a yes to giving more hangs on: what the press ends, and what it opens. */
private fun Press.Switch.seen(now: State): List<Any?> = listOf(
    now.routine?.copy(pending = false),
    now.limits?.takeIf { routine == SCHOOL }?.let { listOf(it.openNow, it.openUntil, it.staysClosed) },
)

private fun LaptopPress.on(now: State): Press.Switch? = when (this) {
    is LaptopPress.SchoolTime -> now.until(until)?.let { Press.Switch(SCHOOL, it) }
    is LaptopPress.Break -> now.until(until)?.let { Press.Switch(BREAK, it) }
    LaptopPress.EndBreak -> Press.Switch(END_BREAK)
    LaptopPress.BackToSchedule -> Press.Switch(SCHEDULE)
}

/** The laptop takes only a time, would take it for one of its own day, and does not know midnight. */
private fun State.until(end: LocalDateTime) = clock()?.toLocalDateTime()?.let { now ->
    val midnight = now.toLocalDate().midnight()
    val last = end.truncatedTo(ChronoUnit.MINUTES).takeIf { it <= midnight }?.coerceAtMost(midnight.minusMinutes(1))
    last?.takeIf { it > now }?.toLocalTime()
}

private fun LocalDate.midnight() = plusDays(1).atStartOfDay()

internal fun State.facts(): LaptopFacts? {
    val clock = clock() ?: return null
    val day = clock.toLocalDate()
    return LaptopFacts(
        clock = clock,
        open = when {
            limits == null -> LaptopOpen.NOT_KNOWN
            limits.staysClosed == TIME_USED_UP -> LaptopOpen.TIME_USED_UP
            limits.openNow -> LaptopOpen.OPEN
            limits.staysClosed != null -> LaptopOpen.CLOSED
            // An older laptop never says so, and may be closed by its hours as well.
            !control.opensLaptop -> LaptopOpen.CLOSED
            routine?.active in setOf(BREAK, BEDTIME) -> LaptopOpen.CLOSED_BY_HAND
            // Its figures can be a minute old: they are still from a break that is over.
            else -> LaptopOpen.NOT_KNOWN
        },
        openUntil = limits?.takeIf { it.openNow }?.openUntil
            ?.let { if (it == "24:00") day.midnight() else parseTime(it)?.let(day::atTime) },
        byHand = routine?.byHand(),
        takesPresses = control.enabled,
        whyNot = control.whyNot,
        opensForSchool = control.opensLaptop,
    )
}

private fun Routine.byHand(): ByHand = ByHand(routineKind(active), parseStamp(end), then?.byHand())

internal fun Notice.result(): PressResult = when (this) {
    is Notice.Done -> PressResult.Done
    is Notice.Refused -> PressResult.Refused(reason)
    is Notice.StillWorking -> PressResult.StillWorking
    Notice.NothingHappened -> PressResult.NothingHappened
    Notice.NotKnown -> PressResult.NotKnown
}
