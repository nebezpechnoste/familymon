package io.github.nebezpechnoste.familymon

import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import java.time.LocalDateTime
import java.time.LocalTime
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/** What a press does on the laptop. Every button that changes something there has one. */
enum class PressKind {
    SCHOOL_TIME, FREE_TIME, BREAK, BEDTIME, BACK_TO_SCHEDULE, END_BREAK,
    MORE_GAMES, NO_GAMES, GAMES_AGAIN,
    YOUTUBE_BLOCK, YOUTUBE_ALLOW, YOUTUBE_AS_USUAL,

    /** A new closing time for today. */
    OPEN_UNTIL,

    /** Of a task on the to-do list. */
    APPROVE, SEND_BACK,

    /** Of tasks from the study app. */
    ADD_TASKS, REMOVE_TASK,
}

/**
 * A press that waits for a yes. `laptop` is the name that the parent gave it.
 *
 * `mayGiveMore`: it could leave the child with more than now. That hangs on more than the kind: a
 * break gives nothing, unless it takes the place of a longer one. False only where that is sure
 * from the kind or from what the laptop said a moment ago; whatever ends something switched on by
 * hand counts as true.
 */
data class PressRequest(val laptop: String, val kind: PressKind, val mayGiveMore: Boolean)

/** Null for a press that changes nothing: it only asks the laptop something. */
internal fun Press.kind(): PressKind? = when (this) {
    is Press.Switch -> when (routine) {
        SCHOOL -> PressKind.SCHOOL_TIME
        FREE -> PressKind.FREE_TIME
        BREAK -> PressKind.BREAK
        BEDTIME -> PressKind.BEDTIME
        SCHEDULE -> PressKind.BACK_TO_SCHEDULE
        END_BREAK -> PressKind.END_BREAK
        else -> throw IllegalArgumentException("a routine without a kind: $routine")
    }
    is Press.Games -> PressKind.MORE_GAMES
    is Press.GamesToday -> if (on) PressKind.GAMES_AGAIN else PressKind.NO_GAMES
    is Press.YouTubeToday -> when (to) {
        BLOCK -> PressKind.YOUTUBE_BLOCK
        ALLOW -> PressKind.YOUTUBE_ALLOW
        else -> PressKind.YOUTUBE_AS_USUAL
    }
    is Press.OpenUntil -> PressKind.OPEN_UNTIL
    is Press.Approve -> if (on) PressKind.APPROVE else PressKind.SEND_BACK
    is Press.StudyAdd -> PressKind.ADD_TASKS
    is Press.StudyRemove -> PressKind.REMOVE_TASK
    Press.StudyLook, is Press.StudyTry -> null
}

/** See [PressRequest.mayGiveMore]. `now`: the laptop's state, null when it is not surely known. */
internal fun Press.mayGiveMore(now: State?, at: LocalDateTime): Boolean = when (kind()) {
    null, PressKind.NO_GAMES, PressKind.YOUTUBE_BLOCK, PressKind.SEND_BACK, PressKind.ADD_TASKS -> false
    // They take the place of what is switched on, which may be stricter or last longer.
    PressKind.BREAK, PressKind.BEDTIME -> now == null || now.routine != null
    // It opens a closed laptop, and with an end it can move the closing time.
    PressKind.SCHOOL_TIME ->
        now == null || now.routine != null || now.limits?.staysOpen(at) != true ||
            (this as Press.Switch).until != null
    else -> true
}

/** Open now and not about to close: what the laptop says of it can be a minute old. */
private fun Limits.staysOpen(at: LocalDateTime): Boolean {
    val soon = at.plusMinutes(1)
    if (!openNow || soon.toLocalDate() != at.toLocalDate()) return false
    return openUntil == "24:00" || parseTime(openUntil)?.let { it == LocalTime.MIDNIGHT || soon.toLocalTime() < it } == true
}

/**
 * Stands between the buttons and the laptops: a press that changes something goes on only after
 * the host's yes. It waits for one answer at a time, and taps meanwhile do nothing.
 */
internal class Gate(
    private val scope: CoroutineScope,
    private val now: () -> LocalDateTime,
    private val confirm: suspend (PressRequest) -> Boolean,
) {
    private var waiting = false

    fun pass(card: Card, press: Press, send: () -> Unit) {
        val kind = press.kind() ?: return send()
        if (waiting) return
        waiting = true
        // At once, so that a yes without a question leaves no time for a second tap.
        scope.launch(start = CoroutineStart.UNDISPATCHED) {
            val yes = try {
                val at = now()
                confirm(PressRequest(card.laptop.label, kind, press.mayGiveMore(card.known(at), at)))
            } finally {
                waiting = false
            }
            // A host's prompt that cannot be cancelled may say yes after the screen has gone.
            if (yes && isActive) send()
        }
    }
}

/** It goes with the screen: a question that is open then is a no. */
@Composable
internal fun rememberGate(now: () -> LocalDateTime, confirm: suspend (PressRequest) -> Boolean): Gate {
    val scope = rememberCoroutineScope()
    val ask by rememberUpdatedState(confirm)
    return remember(scope, now) { Gate(scope, now) { ask(it) } }
}
