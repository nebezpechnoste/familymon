package io.github.nebezpechnoste.familymon

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TimeInput
import androidx.compose.material3.TimePickerState
import androidx.compose.material3.rememberTimePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import java.time.LocalTime

/** The questions that are no routine: "games30", "no-games" and "open". */
const val GAMES = "games"
const val NO_GAMES = "no-games"
const val OPEN = "open"

/** Asks before a press. Every title names the laptop: with two of them, the wrong one is near. */
@Composable
fun Question(card: Card, question: String, onDismiss: () -> Unit, onPress: (Press) -> Unit) {
    val name = card.laptop.label
    when {
        question.startsWith(GAMES) -> {
            val minutes = question.removePrefix(GAMES).toIntOrNull() ?: return
            Ask(
                stringResource(R.string.ask_games, name, minutes),
                stringResource(R.string.give),
                onDismiss,
                { onPress(Press.Games(minutes)) },
            ) { Text(stringResource(R.string.ask_games_text)) }
        }
        question == NO_GAMES -> Ask(
            stringResource(R.string.ask_no_games, name),
            stringResource(R.string.switch_off),
            onDismiss,
            { onPress(Press.GamesToday(on = false)) },
        ) { Text(stringResource(R.string.ask_no_games_text)) }
        question == OPEN -> AskOpen(name, card.state?.limits?.openUntil, onDismiss, onPress)
        else -> AskRoutine(name, question, card.state, onDismiss, onPress)
    }
}

@Composable
private fun Ask(
    title: String,
    yes: String,
    onDismiss: () -> Unit,
    onYes: () -> Unit,
    content: @Composable () -> Unit,
) = AlertDialog(
    onDismissRequest = onDismiss,
    confirmButton = { TextButton(onYes) { Text(yes) } },
    dismissButton = { TextButton(onDismiss) { Text(stringResource(R.string.cancel)) } },
    title = { Text(title) },
    text = {
        Column(Modifier.verticalScroll(rememberScrollState()), Arrangement.spacedBy(12.dp)) {
            content()
        }
    },
)

@OptIn(ExperimentalMaterial3Api::class)
private fun TimePickerState.time() = LocalTime.of(hour, minute)

/** The next full half hour that is at least half an hour away; before midnight at the latest. */
private fun soon(): LocalTime {
    val now = LocalTime.now()
    val slot = (now.hour * 60 + now.minute) / 30 + 2
    return if (slot >= 48) LocalTime.of(23, 59) else LocalTime.of(slot / 2, slot % 2 * 30)
}

/** Midnight is no time a routine takes: the rest of the day is no time, a break needs one. */
private fun end(routine: String, picked: LocalTime): LocalTime? = when {
    picked != LocalTime.MIDNIGHT -> picked
    routine == BREAK -> LocalTime.of(23, 59)
    else -> null
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun AskRoutine(
    name: String,
    routine: String,
    state: State?,
    onDismiss: () -> Unit,
    onPress: (Press) -> Unit,
) {
    var timed by rememberSaveable { mutableStateOf(false) }
    val first = soon()
    val picked = rememberTimePickerState(first.hour, first.minute, is24Hour = true)
    Ask(
        stringResource(R.string.ask_routine, name, routineTitle(routine)),
        stringResource(R.string.start),
        onDismiss,
        { onPress(Press.Switch(routine, if (timed) end(routine, picked.time()) else null)) },
    ) {
        Text(
            stringResource(
                when (routine) {
                    SCHOOL -> R.string.ask_school
                    FREE -> R.string.ask_free
                    BEDTIME -> R.string.ask_bedtime
                    else -> R.string.ask_break
                }
            )
        )
        StaysClosed(routine, state)
        Column(Modifier.selectableGroup()) {
            Choice(
                if (routine == BREAK) {
                    stringResource(R.string.ask_for_minutes, state?.control?.breakMinutes ?: 30)
                } else {
                    stringResource(R.string.ask_for_day)
                },
                !timed,
            ) { timed = false }
            Choice(stringResource(R.string.ask_until), timed) { timed = true }
        }
        if (timed) TimeInput(picked)
    }
}

/** School time or free time is on, or about to be, and the laptop stays closed all the same. */
@Composable
fun StaysClosed(routine: String?, state: State?) {
    val why = state?.limits?.staysClosed ?: return
    if (routine != SCHOOL && routine != FREE) return
    // The laptop takes no closing time while a bedtime or a break by hand is on.
    val locked = state.routine?.active == BEDTIME || state.routine?.active == BREAK
    val text = when {
        why == TIME_USED_UP -> R.string.stays_closed_time
        why == CLOSED_TODAY && !locked -> R.string.stays_closed_today
        else -> R.string.stays_closed
    }
    Text(stringResource(text), fontWeight = FontWeight.SemiBold)
}

@Composable
private fun Choice(text: String, chosen: Boolean, onChoose: () -> Unit) = Row(
    Modifier.fillMaxWidth().heightIn(min = 48.dp)
        .selectable(chosen, role = Role.RadioButton, onClick = onChoose),
    Arrangement.spacedBy(12.dp),
    Alignment.CenterVertically,
) {
    RadioButton(chosen, onClick = null)
    Text(text)
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun AskOpen(
    name: String,
    closes: String?,
    onDismiss: () -> Unit,
    onPress: (Press) -> Unit,
) {
    val first = parseTime(closes)?.takeIf { it.hour < 23 }?.plusMinutes(30) ?: soon()
    val picked = rememberTimePickerState(first.hour, first.minute, is24Hour = true)
    Ask(
        stringResource(R.string.ask_open, name),
        stringResource(R.string.set),
        onDismiss,
        { onPress(Press.OpenUntil(picked.time())) },
    ) {
        if (closes != null) {
            Text(
                stringResource(
                    R.string.ask_open_now,
                    if (closes == "24:00") stringResource(R.string.midnight) else closes,
                )
            )
        }
        TimeInput(picked)
        Text(stringResource(R.string.ask_open_text))
    }
}
