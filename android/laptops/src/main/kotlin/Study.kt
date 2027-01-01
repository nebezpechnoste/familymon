package io.github.nebezpechnoste.familymon

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp

/** Adding tasks from the study app to a laptop's to-do list: tick, look at the preview, add. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun Study(
    at: Screen.Study,
    card: Card?,
    onBack: () -> Unit = {},
    onLook: () -> Unit = {},
    onTick: (String) -> Unit = {},
    onOpens: (Boolean) -> Unit = {},
    onPreview: () -> Unit = {},
    onAdd: () -> Unit = {},
    onRemove: (StudyTask) -> Unit = {},
) {
    val name = card?.laptop?.label.orEmpty()
    // Kept here, so that they are as they were when the parent comes back from the preview.
    var open by rememberSaveable { mutableStateOf(emptyList<String>()) }
    val place = rememberLazyListState()
    var removing by rememberSaveable { mutableStateOf<String?>(null) }

    // What went wrong stands at the top, and the parent may be at the foot.
    LaunchedEffect(at.refused, at.trouble) {
        if (at.refused != null || at.trouble != null) place.scrollToItem(0)
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = {
                    Text(
                        stringResource(
                            if (at.offer == null) R.string.laptops_study_title else R.string.laptops_study_ask,
                            name,
                        ),
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                },
                navigationIcon = {
                    IconButton(onBack) {
                        Icon(painterResource(R.drawable.laptops_ic_back), stringResource(R.string.laptops_back))
                    }
                },
            )
        },
        bottomBar = {
            if (at.offer == null && at.canPick) NextBar(at, onPreview)
        },
    ) { inside ->
        if (at.offer != null) {
            Offer(at.offer, card?.pressing == false, onAdd, onBack, Modifier.padding(inside))
            return@Scaffold
        }
        LazyColumn(
            Modifier.padding(inside).fillMaxSize(),
            place,
            PaddingValues(16.dp, 0.dp, 16.dp, 24.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            item { Head(at, onLook, Modifier.wide()) }
            val list = at.list ?: return@LazyColumn
            if (list.onList.isNotEmpty()) {
                item { Heading(stringResource(R.string.laptops_study_on_list), Modifier.wide()) }
                items(list.onList) { task ->
                    OnList(task, card?.pressing == false, Modifier.wide()) { removing = task.id }
                }
            }
            if (at.looking || list.weeks.isEmpty()) return@LazyColumn
            item { Heading(stringResource(R.string.laptops_study_choose), Modifier.wide()) }
            val subjects = list.weeks.map { it.subject }.distinct().size > 1
            items(list.weeks) { week ->
                val key = "${week.subject} ${week.title}"
                Week(at, week, subjects, key in open, onTick, Modifier.wide()) {
                    open = if (key in open) open - key else open + key
                }
            }
            if (at.canPick) item { WhoLooks(at, onOpens, Modifier.wide()) }
        }
    }

    val task = at.list?.onList?.find { it.id == removing }
    if (task != null) AskRemove(name, task, { removing = null }) {
        removing = null
        onRemove(task)
    }
}

/** Is there a list that can be added from? */
private val Screen.Study.canPick
    get() = !looking && list?.state == READY && list.picks.isNotEmpty() && trouble != Trouble.WRONG_PASSWORD

/** How the list stands, and what went wrong. */
@Composable
private fun Head(at: Screen.Study, onLook: () -> Unit, modifier: Modifier) =
    Column(modifier, Arrangement.spacedBy(8.dp)) {
        if (at.looking) {
            Quiet(
                stringResource(R.string.laptops_study_asking),
                Modifier.semantics { liveRegion = LiveRegionMode.Polite },
            )
            LinearProgressIndicator(Modifier.fillMaxWidth())
            return@Column
        }
        val spoken = Modifier.semantics { liveRegion = LiveRegionMode.Assertive }
        val nothing = stringResource(R.string.laptops_study_nothing)
        val list = at.list
        when {
            at.refused != null -> Warning(at.refused.text(), spoken)
            at.trouble != null -> Warning(troubleText(at.trouble), spoken, nothing)
            // The laptop has had its time to ask by now.
            list != null && list.state != READY && list.state != "old" -> {
                // The laptop's own text says already that nothing was changed.
                val fault = list.fault?.let(::childText)
                if (fault != null) Warning(fault, spoken)
                else Warning(stringResource(R.string.laptops_study_no_answer), spoken, nothing)
            }
        }
        val time = seen(list?.at.orEmpty(), at.day)
        FlowRow(
            Modifier.fillMaxWidth(),
            Arrangement.SpaceBetween,
            itemVerticalAlignment = Alignment.CenterVertically,
        ) {
            if (list != null && time.isNotEmpty()) {
                Quiet(
                    stringResource(
                        if (list.state == READY) R.string.laptops_study_as_of else R.string.laptops_study_old,
                        time,
                    )
                )
            }
            // Another wrong password would bring the laptop closer to shutting this phone out.
            if (at.trouble != Trouble.WRONG_PASSWORD) {
                TextButton(onLook, enabled = !at.busy) { Text(stringResource(R.string.laptops_study_look)) }
            }
        }
        if (list?.state == READY) {
            if (list.weeks.isEmpty()) Text(stringResource(R.string.laptops_study_empty))
            if (list.missing == null) Quiet(stringResource(R.string.laptops_study_missing_unknown))
            else if (list.missing > 0) {
                Quiet(pluralStringResource(R.plurals.laptops_study_missing, list.missing, list.missing))
            }
        }
    }

@Composable
private fun Heading(text: String, modifier: Modifier) = Text(
    text,
    modifier.padding(top = 8.dp).semantics { heading() },
    style = MaterialTheme.typography.titleMedium,
)

/** "10 of 28 questions, 8 right"; null while there are no numbers. */
@Composable
internal fun questions(closed: Int?, total: Int?, right: Int?): String? =
    if (closed == null || total == null || right == null) null
    else stringResource(R.string.laptops_study_questions, closed, total, right)

@Composable
private fun OnList(task: StudyTask, can: Boolean, modifier: Modifier, onRemove: () -> Unit) =
    Row(modifier, Arrangement.spacedBy(12.dp), Alignment.CenterVertically) {
        val title = childText(task.title)
        val spoken = stringResource(R.string.laptops_study_remove_spoken, title)
        Column(Modifier.weight(1f).semantics(mergeDescendants = true) {}) {
            Text(title)
            questions(task.closed, task.total, task.right)?.let { Quiet(it) }
        }
        TextButton(onRemove, Modifier.semantics { contentDescription = spoken }, can) {
            Text(stringResource(R.string.laptops_remove_do))
        }
    }

@Composable
private fun Week(
    at: Screen.Study,
    week: StudyWeek,
    subjects: Boolean,
    open: Boolean,
    onTick: (String) -> Unit,
    modifier: Modifier,
    onOpen: () -> Unit,
) = Column(modifier) {
    HorizontalDivider()
    val title = childText(week.title)
    val ticked = week.pick != null && week.pick in at.ticked
    Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(8.dp), Alignment.CenterVertically) {
        Pickable(
            at, if (subjects) "$title · ${childText(week.subject)}" else title,
            week.closed, week.total, week.right, week.pick, week.whyNot, onTick,
            Modifier.weight(1f), FontWeight.SemiBold,
        )
        if (week.themes.isNotEmpty()) {
            val spoken = stringResource(
                if (open) R.string.laptops_study_hide_spoken else R.string.laptops_study_themes_spoken, title,
            )
            TextButton(onOpen, Modifier.semantics { contentDescription = spoken }) {
                Text(stringResource(if (open) R.string.laptops_study_hide else R.string.laptops_study_themes))
            }
        }
    }
    if (open) for (theme in week.themes) {
        Pickable(
            at, childText(theme.title), theme.closed, theme.total, theme.right, theme.pick, theme.whyNot,
            onTick, Modifier.fillMaxWidth().padding(start = 24.dp), within = ticked,
        )
    }
}

/** A week or a theme. `within`: its whole week is ticked, and it with it. */
@Composable
private fun Pickable(
    at: Screen.Study,
    title: String,
    closed: Int,
    total: Int,
    right: Int,
    pick: String?,
    whyNot: String?,
    onTick: (String) -> Unit,
    modifier: Modifier,
    weight: FontWeight? = null,
    within: Boolean = false,
) {
    val ticked = pick != null && (within || pick in at.ticked)
    val can = pick != null && at.canPick && !at.busy && !within &&
        at.list?.tick(at.ticked, pick) != at.ticked
    val how = if (pick == null || !at.canPick) Modifier.semantics(mergeDescendants = true) {}
    else Modifier.toggleable(ticked, can, Role.Checkbox) { onTick(pick) }
    Row(
        modifier.heightIn(min = 48.dp).then(how).padding(vertical = 6.dp),
        Arrangement.spacedBy(12.dp),
        Alignment.CenterVertically,
    ) {
        if (pick != null && at.canPick) Checkbox(ticked, null, enabled = can)
        Column(Modifier.weight(1f)) {
            Text(title, fontWeight = weight)
            // "finished, 12 of 14 right" says it already.
            if (whyNot == null || closed < total) questions(closed, total, right)?.let { Quiet(it) }
            whyNot?.let { Quiet(childText(it)) }
        }
    }
}

@Composable
private fun WhoLooks(at: Screen.Study, onOpens: (Boolean) -> Unit, modifier: Modifier) = Column(modifier) {
    HorizontalDivider()
    Heading(stringResource(R.string.laptops_study_when_done), Modifier)
    Column(Modifier.selectableGroup()) {
        Choice(stringResource(R.string.laptops_study_opens), at.opens) { onOpens(true) }
        Choice(stringResource(R.string.laptops_study_i_look), !at.opens) { onOpens(false) }
    }
}

@Composable
private fun NextBar(at: Screen.Study, onPreview: () -> Unit) = Surface(
    Modifier.fillMaxWidth(),
    color = MaterialTheme.colorScheme.surfaceContainerLow,
) {
    Column(Modifier.navigationBarsPadding().padding(16.dp, 8.dp), Arrangement.spacedBy(4.dp)) {
        val count = at.ticked.size
        if (at.trying) LinearProgressIndicator(Modifier.fillMaxWidth())
        if (count >= MOST_PICKS) Quiet(stringResource(R.string.laptops_study_most, MOST_PICKS))
        Button(onPreview, Modifier.fillMaxWidth(), enabled = count > 0 && !at.busy) {
            Text(
                when {
                    at.trying -> stringResource(R.string.laptops_study_trying)
                    count == 0 -> stringResource(R.string.laptops_study_tick)
                    else -> pluralStringResource(R.plurals.laptops_study_next, count, count)
                }
            )
        }
    }
}

/**
 * What would be added, and what that does. "Add" is not where the button before it was, so that a
 * second tap on that one adds nothing unseen.
 */
@Composable
private fun Offer(
    offer: Press.StudyAdd,
    can: Boolean,
    onAdd: () -> Unit,
    onBack: () -> Unit,
    modifier: Modifier,
) = Column(
    modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp, 0.dp, 16.dp, 24.dp),
    Arrangement.spacedBy(12.dp),
    Alignment.CenterHorizontally,
) {
    val preview = offer.preview
    for (task in preview.tasks) {
        Column(Modifier.wide().semantics(mergeDescendants = true) {}) {
            Text(childText(task.title), style = MaterialTheme.typography.titleMedium)
            Quiet(pluralStringResource(R.plurals.laptops_study_theme_count, task.themes, task.themes))
            Quiet(stringResource(R.string.laptops_study_left, task.left, task.total, task.right))
        }
    }
    HorizontalDivider(Modifier.wide())
    if (preview.enforced) {
        Text(
            stringResource(
                if (preview.countsFrom == offer.tried.day) R.string.laptops_study_counts_today
                else R.string.laptops_study_counts_tomorrow
            ),
            Modifier.wide(),
        )
    } else {
        Warning(stringResource(R.string.laptops_study_not_enforced), Modifier.wide())
    }
    Text(
        if (preview.opens) stringResource(R.string.laptops_study_opens_text, preview.minRight)
        else stringResource(R.string.laptops_study_i_look_text),
        Modifier.wide(),
    )
    if (preview.blocked) Warning(stringResource(R.string.laptops_study_blocked), Modifier.wide())
    if (preview.missing == null) {
        Warning(stringResource(R.string.laptops_study_add_missing_unknown), Modifier.wide())
    } else if (preview.missing > 0) {
        Warning(
            pluralStringResource(R.plurals.laptops_study_add_missing, preview.missing, preview.missing),
            Modifier.wide(),
        )
    }
    Button(onAdd, Modifier.wide(), enabled = can) { Text(stringResource(R.string.laptops_study_add)) }
    TextButton(onBack) { Text(stringResource(R.string.laptops_study_back)) }
}
