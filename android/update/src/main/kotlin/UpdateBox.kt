package io.github.nebezpechnoste.familymon.update

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp

/**
 * Offers the release in `update`; without one there is nothing to show. `app`: the app's name.
 * `note` ends the text, for example with what the update leaves as it is.
 */
@Composable
fun UpdateBox(
    update: UpdateState,
    app: String,
    onUpdate: () -> Unit,
    modifier: Modifier = Modifier,
    note: String? = null,
) {
    val release = update.release ?: return
    Surface(
        modifier.fillMaxWidth(),
        RoundedCornerShape(12.dp),
        MaterialTheme.colorScheme.primaryContainer,
        MaterialTheme.colorScheme.onPrimaryContainer,
    ) {
        Column(Modifier.padding(16.dp), Arrangement.spacedBy(8.dp)) {
            Text(
                stringResource(R.string.update_title, release.versionName),
                Modifier.semantics { heading() },
                style = MaterialTheme.typography.titleMedium,
            )
            Text(listOfNotNull(stringResource(R.string.update_text, app), note).joinToString(" "))
            if (update.note == UpdateNote.FAILED) Text(stringResource(R.string.update_failed))
            if (update.progress == null) {
                Button(onUpdate) { Text(stringResource(R.string.update_install)) }
            } else {
                LinearProgressIndicator({ update.progress }, Modifier.fillMaxWidth())
            }
        }
    }
}

/** Which version runs, and the button that looks for a newer one. */
@Composable
fun VersionLine(update: UpdateState, onCheck: () -> Unit, modifier: Modifier = Modifier) = FlowRow(
    modifier.fillMaxWidth(),
    Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally),
    itemVerticalAlignment = Alignment.CenterVertically,
) {
    Text(
        when (update.note) {
            UpdateNote.NEWEST -> stringResource(R.string.update_version_newest, update.version)
            UpdateNote.NO_ANSWER -> stringResource(R.string.update_version_no_answer, update.version)
            else -> stringResource(R.string.update_version, update.version)
        },
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        style = MaterialTheme.typography.bodyMedium,
    )
    if (update.enabled && update.release == null) {
        TextButton(onCheck, enabled = !update.checking) { Text(stringResource(R.string.update_check)) }
    }
}
