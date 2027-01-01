package io.github.nebezpechnoste.familymon

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle

/** One day of one laptop, as the dashboard's timeline shows it. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun Timeline(
    at: Screen.Timeline,
    card: Card?,
    onBack: () -> Unit,
    onDay: (LocalDate?) -> Unit,
) = Scaffold(
    topBar = {
        TopAppBar(
            title = { Text(card?.laptop?.label.orEmpty(), maxLines = 1, overflow = TextOverflow.Ellipsis) },
            navigationIcon = {
                IconButton(onBack) {
                    Icon(painterResource(R.drawable.laptops_ic_back), stringResource(R.string.laptops_back))
                }
            },
        )
    },
) { inside ->
    // The laptop's day, not the phone's: around midnight they can differ.
    val today = card?.state?.date?.let(::parseDate) ?: LocalDate.now()
    LazyColumn(
        Modifier.padding(inside).fillMaxSize(),
        contentPadding = PaddingValues(16.dp, 0.dp, 16.dp, 24.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        item {
            Column(Modifier.widthIn(max = 640.dp).fillMaxWidth(), Arrangement.spacedBy(10.dp)) {
                Head(at, today, onDay)
            }
        }
        val day = at.day
        if (day != null) {
            items(day.blocks) { Entry(it, Modifier.widthIn(max = 640.dp).fillMaxWidth()) }
        }
    }
}

@Composable
private fun Head(at: Screen.Timeline, today: LocalDate, onDay: (LocalDate?) -> Unit) {
    val shown = at.date ?: today
    Text(
        shown.format(DateTimeFormatter.ofLocalizedDate(FormatStyle.FULL)),
        Modifier.semantics { heading() },
        style = MaterialTheme.typography.titleMedium,
    )
    FlowRow(Modifier.fillMaxWidth(), Arrangement.SpaceBetween) {
        TextButton({ onDay(shown.minusDays(1)) }) { Text(stringResource(R.string.laptops_day_before)) }
        TextButton({ onDay(shown.plusDays(1)) }, enabled = shown < today) {
            Text(stringResource(R.string.laptops_day_after))
        }
    }
    if (at.loading) {
        Text(stringResource(R.string.laptops_timeline_loading))
        LinearProgressIndicator(Modifier.fillMaxWidth())
        return
    }
    val day = at.day
    if (day == null) {
        Warning(troubleText(at.trouble)) {
            if (at.trouble != Trouble.WRONG_PASSWORD) {
                TextButton({ onDay(at.date) }) { Text(stringResource(R.string.laptops_try_again)) }
            }
        }
        return
    }
    day.schoolBreak?.let { Text(stringResource(R.string.laptops_school_break, it)) }
    if (day.routines.isNotEmpty()) {
        val spans = day.routines.map {
            it.label + " " + stringResource(R.string.laptops_time_span, clock(it.start), clock(it.end))
        }
        Text(stringResource(R.string.laptops_by_hand, spans.joinToString(", ")))
    }
    val totals = day.secondsPerCategory.filterValues { it > 0 }.toList().sortedByDescending { it.second }
    if (totals.isEmpty()) {
        Text(stringResource(R.string.laptops_timeline_empty))
    } else {
        Shares(totals)
        FlowRow(
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) { totals.forEach { (name, seconds) -> Pill(name, duration(seconds)) } }
    }
}

/** The trouble on a screen that is not the card, which has more room for it. */
@Composable
internal fun troubleText(trouble: Trouble?): String = stringResource(
    when (trouble) {
        Trouble.WRONG_KEY -> R.string.laptops_wrong_key_text
        Trouble.WRONG_PASSWORD -> R.string.laptops_wrong_password_text
        Trouble.TOO_MANY_TRIES -> R.string.laptops_too_many_tries_text
        Trouble.TOO_OLD -> R.string.laptops_too_old
        Trouble.NO_ANSWER -> R.string.laptops_day_no_answer
        else -> R.string.laptops_odd_answer
    }
)

@Composable
private fun Entry(block: TimeBlock, modifier: Modifier) =
    Column(modifier.semantics(mergeDescendants = true) {}, Arrangement.spacedBy(4.dp)) {
        HorizontalDivider()
        FlowRow(Modifier.fillMaxWidth(), Arrangement.SpaceBetween) {
            Text(
                stringResource(R.string.laptops_time_span, clock(block.start), clock(block.end)),
                fontWeight = FontWeight.SemiBold,
            )
            Text(duration(block.durationSeconds), color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        FlowRow(
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Pill(block.category)
            if (block.also.isNotEmpty()) {
                val names = block.also.map { categoryTitle(it) }
                Text(
                    stringResource(R.string.laptops_also, names.joinToString(", ")),
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
        block.conflictSubject?.let { Warning(stringResource(R.string.laptops_during_lesson, childText(it))) }
        if (block.personalTime) {
            Text(stringResource(R.string.laptops_personal_time), style = MaterialTheme.typography.bodyMedium)
        } else {
            block.app?.let(::childText)?.takeIf { it.isNotEmpty() }?.let {
                Text(it, style = MaterialTheme.typography.bodyMedium)
            }
            block.title?.let(::childText)?.takeIf { it.isNotEmpty() }?.let {
                Text(
                    it,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    style = MaterialTheme.typography.bodyMedium,
                    maxLines = 3,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
