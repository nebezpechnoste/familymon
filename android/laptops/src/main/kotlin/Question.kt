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
internal const val GAMES = "games"
internal const val NO_GAMES = "no-games"
internal const val OPEN = "open"

/** Asks before a press. Every title names the laptop: with two of them, the wrong one is near. */
@Composable
internal fun Question(card: Card, question: String, onDismiss: () -> Unit, onPress: (Press) -> Unit) {
    val name = card.laptop.label
    when {
        question.startsWith(GAMES) -> {
            val minutes = question.removePrefix(GAMES).toIntOrNull() ?: return
            Ask(
                stringResource(R.string.laptops_ask_games, name, minutes),
                stringResource(R.string.laptops_give),
                onDismiss,
                { onPress(Press.Games(minutes)) },
            ) { Text(stringResource(R.string.laptops_ask_games_text)) }
        }
        question == NO_GAMES -> Ask(
            stringResource(R.string.laptops_ask_no_games, name),
            stringResource(R.string.laptops_switch_off),
            onDismiss,
            { onPress(Press.GamesToday(on = false)) },
        ) { Text(stringResource(R.string.laptops_ask_no_games_text)) }
        question == OPEN -> AskOpen(name, card.state?.limits?.openUntil, onDismiss, onPress)
        else -> AskRoutine(name, question, card.state, onDismiss, onPress)
    }
}

/** Asks before a task goes off the list. */
@Composable
internal fun AskRemove(
    name: String,
    title: String,
    onDismiss: () -> Unit,
    general: Boolean = true,
    days: String? = null,
    onYes: () -> Unit,
) = Ask(
    stringResource(
        if (general) R.string.laptops_ask_task_remove else R.string.laptops_ask_study_remove,
        name, childText(title),
    ),
    stringResource(if (general) R.string.laptops_task_take_off else R.string.laptops_remove_do),
    onDismiss,
    onYes,
) { Text(listOfNotNull(days, stringResource(R.string.laptops_ask_study_remove_text)).joinToString("\n\n")) }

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
    dismissButton = { TextButton(onDismiss) { Text(stringResource(R.string.laptops_cancel)) } },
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

/**
 * Midnight is no time a routine takes. For a bedtime that is the rest of the day. School time and
 * free time need an end to keep the laptop open that long, and a break needs one anyway.
 */
private fun end(routine: String, picked: LocalTime): LocalTime? = when {
    picked != LocalTime.MIDNIGHT -> picked
    routine == BEDTIME -> null
    else -> LocalTime.of(23, 59)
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
    val opens = routine == SCHOOL || routine == FREE
    // They open a closed laptop, and hardly ever is that meant for the whole night.
    val closed = state?.limits?.staysClosed.let { it != null && it != TIME_USED_UP }
    var timed by rememberSaveable { mutableStateOf(opens && closed && state?.control?.opensLaptop == true) }
    val first = soon()
    val picked = rememberTimePickerState(first.hour, first.minute, is24Hour = true)
    Ask(
        stringResource(R.string.laptops_ask_routine, name, routineTitle(routine)),
        stringResource(R.string.laptops_start),
        onDismiss,
        { onPress(Press.Switch(routine, if (timed) end(routine, picked.time()) else null)) },
    ) {
        Text(
            stringResource(
                when (routine) {
                    SCHOOL -> R.string.laptops_ask_school
                    FREE -> R.string.laptops_ask_free
                    BEDTIME -> R.string.laptops_ask_bedtime
                    else -> R.string.laptops_ask_break
                }
            )
        )
        if (opens) Opens(state, if (timed) end(routine, picked.time()) else null)
        Column(Modifier.selectableGroup()) {
            Choice(
                if (routine == BREAK) {
                    stringResource(R.string.laptops_ask_for_minutes, state?.control?.breakMinutes ?: 30)
                } else {
                    stringResource(R.string.laptops_ask_for_day)
                },
                !timed,
            ) { timed = false }
            Choice(stringResource(R.string.laptops_ask_until), timed) { timed = true }
        }
        if (timed) TimeInput(picked)
    }
}

/**
 * What school time or free time does to a laptop that is closed, or that closes before [end]. It
 * opens at any time, except when the day's total time is used up.
 */
@Composable
private fun Opens(state: State?, end: LocalTime?) {
    val limits = state?.limits ?: return
    val closes = parseTime(limits.openUntil)
    val text = when {
        limits.staysClosed == TIME_USED_UP -> stringResource(R.string.laptops_time_used_up)
        !state.control.opensLaptop ->
            if (limits.staysClosed != null) stringResource(R.string.laptops_opens_not) else return
        limits.staysClosed == CLOSED_TODAY && end == null -> stringResource(R.string.laptops_opens_till_midnight)
        limits.staysClosed == CLOSED_TODAY -> stringResource(R.string.laptops_opens_until)
        limits.staysClosed != null && end != null -> stringResource(R.string.laptops_opens_until_morning)
        limits.staysClosed != null -> stringResource(R.string.laptops_opens_all_night)
        closes != null && end != null && end > closes ->
            stringResource(R.string.laptops_opens_longer, limits.openUntil.orEmpty())
        else -> return
    }
    Text(text, fontWeight = FontWeight.SemiBold)
}

@Composable
internal fun Choice(text: String, chosen: Boolean, onChoose: () -> Unit) = Row(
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
        stringResource(R.string.laptops_ask_open, name),
        stringResource(R.string.laptops_set),
        onDismiss,
        { onPress(Press.OpenUntil(picked.time())) },
    ) {
        if (closes != null) {
            Text(
                stringResource(
                    R.string.laptops_ask_open_now,
                    if (closes == "24:00") stringResource(R.string.laptops_midnight) else closes,
                )
            )
        }
        TimeInput(picked)
        Text(stringResource(R.string.laptops_ask_open_text))
    }
}
