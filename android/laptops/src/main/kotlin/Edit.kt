package io.github.nebezpechnoste.familymon

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.input.TextFieldState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedSecureTextField
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.flow.drop

/** Adding a laptop in three steps, or changing one. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun Edit(
    draft: Draft,
    network: Network,
    onAllow: () -> Unit = {},
    onBack: () -> Unit = {},
    onEdit: ((Draft) -> Draft) -> Unit = {},
    onNext: () -> Unit = {},
    onPairAgain: () -> Unit = {},
    onForget: () -> Unit = {},
) = Scaffold(
    topBar = {
        TopAppBar(
            title = {
                Text(
                    when (draft.step) {
                        Step.ADDRESS -> stringResource(
                            if (draft.id == null) R.string.step_address else R.string.step_pair_again
                        )
                        Step.CODE -> stringResource(R.string.step_code)
                        Step.LOGIN -> stringResource(R.string.step_login)
                        Step.CHANGE -> stringResource(R.string.step_change, draft.label)
                    },
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            },
            navigationIcon = {
                IconButton(onBack) {
                    Icon(painterResource(R.drawable.ic_back), stringResource(R.string.back))
                }
            },
        )
    },
) { inside ->
    Column(
        Modifier.padding(inside).fillMaxSize().imePadding().verticalScroll(rememberScrollState())
            .padding(16.dp).widthIn(max = 640.dp),
        Arrangement.spacedBy(16.dp),
    ) {
        if (network != Network.ALLOWED && draft.step != Step.CHANGE) {
            NetworkRequest(network, onAllow, Modifier.fillMaxWidth())
        }
        when (draft.step) {
            Step.ADDRESS -> {
                LabelField(draft, onEdit)
                AddressField(draft, onEdit)
            }
            Step.CODE -> Code(draft)
            Step.LOGIN -> {
                UserField(draft, onEdit)
                PasswordField(draft, null, onEdit)
            }
            Step.CHANGE -> {
                LabelField(draft, onEdit)
                AddressField(draft, onEdit)
                UserField(draft, onEdit)
                PasswordField(draft, stringResource(R.string.password_keep_hint), onEdit)
            }
        }
        draft.error?.let { Warning(stringResource(it.text())) }
        if (draft.busy) {
            Text(stringResource(R.string.busy))
            LinearProgressIndicator(Modifier.fillMaxWidth())
        }
        Button(
            onNext,
            Modifier.fillMaxWidth(),
            enabled = !draft.busy && (network == Network.ALLOWED || draft.step == Step.CHANGE),
        ) {
            Text(
                stringResource(
                    when (draft.step) {
                        Step.ADDRESS -> R.string.connect
                        Step.CODE -> R.string.code_same
                        Step.LOGIN -> R.string.log_in
                        Step.CHANGE -> R.string.save
                    }
                )
            )
        }
        if (draft.step == Step.CODE) {
            OutlinedButton(onBack, Modifier.fillMaxWidth()) { Text(stringResource(R.string.cancel)) }
        }
        if (draft.step == Step.CHANGE) {
            OutlinedButton(onPairAgain, Modifier.fillMaxWidth()) {
                Text(stringResource(R.string.pair_again))
            }
            Remove(draft.label, onForget)
        }
    }
}

private fun DraftError.text() = when (this) {
    DraftError.NO_LABEL -> R.string.err_no_label
    DraftError.BAD_ADDRESS -> R.string.err_bad_address
    DraftError.NO_ANSWER -> R.string.err_no_answer
    DraftError.ALREADY_PAIRED -> R.string.err_already_paired
    DraftError.NO_LOGIN -> R.string.err_no_login
    DraftError.WRONG_PASSWORD -> R.string.err_wrong_password
    DraftError.TOO_MANY_TRIES -> R.string.too_many_tries_text
    DraftError.TOO_OLD -> R.string.too_old
    DraftError.WRONG_KEY -> R.string.err_wrong_key
    DraftError.ODD_ANSWER -> R.string.odd_answer
}

@Composable
private fun Code(draft: Draft) {
    Text(stringResource(R.string.code_text))
    SelectionContainer {
        Text(
            phoneCode(draft.pin.orEmpty()),
            style = MaterialTheme.typography.headlineSmall,
            fontFamily = FontFamily.Monospace,
            fontWeight = FontWeight.Bold,
        )
    }
    Text(stringResource(R.string.code_compare))
    Text("sudo familymonctl dashboard-cert", fontFamily = FontFamily.Monospace)
    Text(stringResource(R.string.code_warning))
}

@Composable
private fun Field(
    draft: Draft,
    value: String,
    label: String,
    hint: String?,
    onChange: (String) -> Unit,
    keyboard: KeyboardOptions = KeyboardOptions(imeAction = ImeAction.Next),
) = OutlinedTextField(
    value,
    onChange,
    Modifier.fillMaxWidth(),
    enabled = !draft.busy,
    label = { Text(label) },
    supportingText = hint?.let { { Text(it) } },
    keyboardOptions = keyboard,
    singleLine = true,
)

@Composable
private fun LabelField(draft: Draft, onEdit: ((Draft) -> Draft) -> Unit) = Field(
    draft, draft.label, stringResource(R.string.label), stringResource(R.string.label_hint),
    { text -> onEdit { it.copy(label = text, error = null) } },
)

@Composable
private fun AddressField(draft: Draft, onEdit: ((Draft) -> Draft) -> Unit) = Field(
    draft, draft.address, stringResource(R.string.address), stringResource(R.string.address_hint),
    { text -> onEdit { it.copy(address = text, error = null) } },
    KeyboardOptions(autoCorrectEnabled = false, keyboardType = KeyboardType.Uri, imeAction = ImeAction.Done),
)

@Composable
private fun UserField(draft: Draft, onEdit: ((Draft) -> Draft) -> Unit) = Field(
    draft, draft.user, stringResource(R.string.user), stringResource(R.string.user_hint),
    { text -> onEdit { it.copy(user = text, error = null) } },
    KeyboardOptions(autoCorrectEnabled = false, imeAction = ImeAction.Next),
)

@Composable
private fun PasswordField(draft: Draft, hint: String?, onEdit: ((Draft) -> Draft) -> Unit) {
    // Not rememberTextFieldState(): that one would write the password into the saved state.
    val typed = remember { TextFieldState(draft.password) }
    LaunchedEffect(typed) {
        snapshotFlow { typed.text.toString() }.drop(1).collect { text ->
            onEdit { it.copy(password = text, error = null) }
        }
    }
    OutlinedSecureTextField(
        typed,
        Modifier.fillMaxWidth(),
        enabled = !draft.busy,
        label = { Text(stringResource(R.string.password)) },
        supportingText = hint?.let { { Text(it) } },
    )
}

@Composable
private fun Remove(label: String, onForget: () -> Unit) {
    var asking by rememberSaveable { mutableStateOf(false) }
    TextButton({ asking = true }, Modifier.fillMaxWidth()) {
        Text(stringResource(R.string.remove), color = MaterialTheme.colorScheme.error)
    }
    if (asking) {
        AlertDialog(
            onDismissRequest = { asking = false },
            confirmButton = {
                TextButton(onForget) { Text(stringResource(R.string.remove_do)) }
            },
            dismissButton = {
                TextButton({ asking = false }) { Text(stringResource(R.string.cancel)) }
            },
            title = { Text(stringResource(R.string.remove_ask, label)) },
            text = { Text(stringResource(R.string.remove_text)) },
        )
    }
}
