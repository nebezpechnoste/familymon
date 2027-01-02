package io.github.nebezpechnoste.familymon

import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import java.time.LocalDateTime
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/** What a press does. Every button that changes something on the laptop has one. */
enum class PressKind {
    SCHOOL_TIME, FREE_TIME, BREAK, BEDTIME, BACK_TO_SCHEDULE, END_BREAK,
    MORE_GAMES, NO_GAMES, GAMES_AGAIN,
    YOUTUBE_BLOCK, YOUTUBE_ALLOW, YOUTUBE_AS_USUAL,

    /** A new closing time for today. */
    OPEN_UNTIL,

    /** Of a task on the to-do list. */
    APPROVE, SEND_BACK,

    /** Of tasks on the to-do list, including study tasks. */
    ADD_TASKS, REMOVE_TASK,

    /**
     * Another name or address for the laptop, on this phone only. At a wrong address it looks like
     * one that is off, and under another name like another one.
     */
    CHANGE_LAPTOP,
}

/**
 * A press that waits for a yes. `laptop` is the name that the parent gave it.
 *
 * `mayGiveMore`: it could leave the child with more than now. That hangs on more than the kind: a
 * break gives nothing, unless it takes the place of a longer one. False only where that is sure
 * from the kind or from what the laptop said a moment ago; whatever ends something switched on by
 * hand counts as true, and so does [PressKind.CHANGE_LAPTOP].
 */
data class PressRequest(val laptop: String, val kind: PressKind, val mayGiveMore: Boolean)

/** Null for a press that changes nothing: it only asks the laptop something. */
internal fun Press.kind(): PressKind? = when (this) {
    is Press.Switch -> requireNotNull(routineKind(routine)) { "a routine without a kind: $routine" }
    is Press.Games -> PressKind.MORE_GAMES
    is Press.GamesToday -> if (on) PressKind.GAMES_AGAIN else PressKind.NO_GAMES
    is Press.YouTubeToday -> when (to) {
        BLOCK -> PressKind.YOUTUBE_BLOCK
        ALLOW -> PressKind.YOUTUBE_ALLOW
        else -> PressKind.YOUTUBE_AS_USUAL
    }
    is Press.OpenUntil -> PressKind.OPEN_UNTIL
    is Press.Approve -> if (on) PressKind.APPROVE else PressKind.SEND_BACK
    is Press.StudyAdd, is Press.TaskAdd -> PressKind.ADD_TASKS
    is Press.StudyRemove, is Press.TaskRemove -> PressKind.REMOVE_TASK
    Press.StudyLook, is Press.StudyTry, is Press.TaskTry -> null
}

/** `routine` as the contract has it; null for one that it does not know yet. */
internal fun routineKind(routine: String): PressKind? = when (routine) {
    SCHOOL -> PressKind.SCHOOL_TIME
    FREE -> PressKind.FREE_TIME
    BREAK -> PressKind.BREAK
    BEDTIME -> PressKind.BEDTIME
    SCHEDULE -> PressKind.BACK_TO_SCHEDULE
    END_BREAK -> PressKind.END_BREAK
    else -> null
}

/** See [PressRequest.mayGiveMore]. `now`: the laptop's state, null when it is not surely known. */
internal fun Press.mayGiveMore(now: State?): Boolean = when (kind()) {
    null, PressKind.NO_GAMES, PressKind.YOUTUBE_BLOCK, PressKind.SEND_BACK, PressKind.ADD_TASKS -> false
    // They take the place of what is switched on, which may be stricter or last longer.
    PressKind.BREAK, PressKind.BEDTIME -> now == null || now.routine != null
    // Also school time: it opens a closed laptop, and the state does not surely say that it is open
    // and stays so. That can be old, or the rest of hours that were taken back.
    else -> true
}

/**
 * Stands between the buttons and the laptops: a press that changes something goes on only after
 * the host's yes. It waits for one answer at a time, and taps meanwhile do nothing. When the
 * press has come to mean more while the question was open, it asks again.
 */
internal class Gate(
    private val scope: CoroutineScope,
    private val now: () -> LocalDateTime,
    private val confirm: suspend (PressRequest) -> Boolean,
) {
    private var waiting = false

    /** `card`: as it is when called, null once the laptop is gone. */
    fun pass(card: () -> Card?, press: Press, send: () -> Unit) {
        val kind = press.kind() ?: return send()
        pass(card, kind, { press.mayGiveMore(it.known(now())) }, send)
    }

    fun pass(card: () -> Card?, kind: PressKind, more: (Card) -> Boolean, send: () -> Unit) {
        if (waiting) return
        waiting = true
        // At once, so that a yes without a question leaves no time for a second tap.
        scope.launch(start = CoroutineStart.UNDISPATCHED) {
            val yes = try {
                ask(card, kind, more)
            } finally {
                waiting = false
            }
            // A host's prompt that cannot be cancelled may say yes after the screen has gone.
            if (yes && isActive) send()
        }
    }

    private suspend fun ask(card: () -> Card?, kind: PressKind, more: (Card) -> Boolean): Boolean {
        while (true) {
            val before = card() ?: return false
            val gives = more(before)
            if (!confirm(PressRequest(before.laptop.label, kind, gives))) return false
            if (gives || !more(card() ?: return false)) return true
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
