package io.github.nebezpechnoste.familymon

import androidx.annotation.StringRes
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalLocale
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import java.time.DayOfWeek
import java.time.format.TextStyle
import java.util.Locale

private enum class Repeat(val field: String, @StringRes val label: Int) {
    ONCE("", R.string.laptops_task_once),
    DAILY("daily", R.string.laptops_task_daily),
    WEEKDAYS("weekdays", R.string.laptops_task_weekdays),
    WEEKENDS("weekends", R.string.laptops_task_weekends),
    CHOSEN("", R.string.laptops_task_chosen),
}

private enum class Start(@StringRes val label: Int) {
    TODAY(R.string.laptops_task_today),
    TOMORROW(R.string.laptops_task_tomorrow),
    DATE(R.string.laptops_task_date),
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun AddTaskPage(
    at: Screen.AddTask,
    card: Card?,
    onBack: () -> Unit,
    onPreview: (String, String, String) -> Unit,
    onAdd: () -> Unit,
) {
    var title by rememberSaveable(at.id, at.day) { mutableStateOf("") }
    var repeat by rememberSaveable(at.id, at.day) { mutableStateOf(Repeat.ONCE) }
    var days by rememberSaveable(at.id, at.day) { mutableStateOf(emptyList<String>()) }
    var start by rememberSaveable(at.id, at.day) { mutableStateOf(Start.TODAY) }
    var date by rememberSaveable(at.id, at.day) { mutableStateOf("") }
    val today = parseDate(at.day) ?: return
    val begins = when (start) {
        Start.TODAY -> today
        Start.TOMORROW -> today.plusDays(1)
        Start.DATE -> parseDate(date)?.takeIf { it >= today && it.year <= 9999 }
    }
    val can = card?.pressing == false && card.fresh && card.state?.todo?.taskButtons == true
    val offer = at.offer
    val scroll = rememberScrollState()
    val locale = LocalLocale.current.platformLocale
    Scaffold(
        topBar = {
            TopAppBar(
                title = {
                    Text(
                        stringResource(R.string.laptops_task_title, card?.laptop?.label.orEmpty()),
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                },
                navigationIcon = { BackIcon(onBack) },
            )
        },
    ) { inside ->
        Column(
            Modifier.padding(inside).fillMaxSize().imePadding().verticalScroll(scroll).padding(16.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Column(Modifier.wide(), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                if (offer != null) {
                    TaskOffer(offer)
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(onAdd, enabled = can) { Text(stringResource(R.string.laptops_task_save)) }
                        TextButton(onBack) { Text(stringResource(R.string.laptops_task_change)) }
                    }
                } else {
                    if (at.trying) LinearProgressIndicator(Modifier.fillMaxWidth())
                    at.refused?.let { Warning(it.text()) }
                    at.trouble?.let { Warning(troubleText(it)) }
                    OutlinedTextField(
                        title, { title = it }, Modifier.fillMaxWidth(),
                        label = { Text(stringResource(R.string.laptops_task_words)) },
                        supportingText = { Text(stringResource(R.string.laptops_task_length)) },
                        singleLine = true,
                        enabled = !at.trying,
                    )
                    Text(stringResource(R.string.laptops_task_days), style = MaterialTheme.typography.titleMedium)
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        for (choice in Repeat.entries) {
                            FilterChip(repeat == choice, { repeat = choice }, { Text(stringResource(choice.label)) }, enabled = !at.trying)
                        }
                    }
                    if (repeat == Repeat.CHOSEN) FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        for (day in DayOfWeek.entries) {
                            val value = day.name.lowercase(Locale.ROOT)
                            FilterChip(
                                value in days, { days = if (value in days) days - value else days + value },
                                { Text(day.getDisplayName(TextStyle.SHORT, locale)) },
                                enabled = !at.trying,
                            )
                        }
                    }
                    Text(stringResource(R.string.laptops_task_start), style = MaterialTheme.typography.titleMedium)
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        for (choice in Start.entries) {
                            FilterChip(start == choice, { start = choice }, { Text(stringResource(choice.label)) }, enabled = !at.trying)
                        }
                    }
                    if (start == Start.DATE) OutlinedTextField(
                        date, { date = it }, Modifier.fillMaxWidth(),
                        label = { Text(stringResource(R.string.laptops_task_date_format)) },
                        singleLine = true,
                        enabled = !at.trying,
                    )
                    Button(
                        onClick = {
                            val every = if (repeat == Repeat.CHOSEN) days.joinToString(",") else repeat.field
                            begins?.let { onPreview(title, every, it.toString()) }
                        },
                        enabled = can && !at.trying && title.isNotBlank() && begins != null &&
                            (repeat != Repeat.CHOSEN || days.isNotEmpty()),
                    ) { Text(stringResource(R.string.laptops_task_preview)) }
                }
            }
        }
    }
}

@Composable
private fun TaskOffer(offer: Press.TaskAdd) {
    val preview = offer.preview
    val today = offer.tried.day
    val tomorrow = parseDate(today)?.plusDays(1)?.toString()
    val locale = LocalLocale.current.platformLocale
    Text(childText(preview.title), style = MaterialTheme.typography.titleLarge)
    val days = preview.every?.mapNotNull { name ->
        DayOfWeek.entries.firstOrNull { it.name.equals(name, ignoreCase = true) }
            ?.getDisplayName(TextStyle.FULL, locale)
    }
    Text(
        if (days.isNullOrEmpty()) stringResource(R.string.laptops_task_once_from, preview.start)
        else stringResource(R.string.laptops_task_every_from, days.joinToString(", "), preview.start)
    )
    if (!preview.enforced) {
        Warning(stringResource(R.string.laptops_task_switched_off))
        return
    }
    if (preview.firstCount == today) {
        Text(stringResource(R.string.laptops_task_counts_today))
    } else {
        Text(stringResource(
            if (preview.start == today && preview.holdsFrom != today) R.string.laptops_task_day_open
            else R.string.laptops_task_not_today
        ))
        Text(when (preview.firstCount) {
            null -> stringResource(R.string.laptops_task_no_date)
            tomorrow -> stringResource(R.string.laptops_task_counts_tomorrow)
            else -> stringResource(R.string.laptops_task_counts_on, preview.firstCount)
        })
    }
    Text(stringResource(R.string.laptops_task_stays_school))
}

@Composable
internal fun TakeOffButton(title: String, enabled: Boolean, onClick: () -> Unit) {
    val spoken = stringResource(R.string.laptops_task_take_off_spoken, childText(title))
    TextButton(onClick, Modifier.semantics { contentDescription = spoken }, enabled) {
        Text(stringResource(R.string.laptops_task_take_off))
    }
}
