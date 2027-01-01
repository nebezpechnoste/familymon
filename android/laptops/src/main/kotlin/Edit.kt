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
                            if (draft.id == null) R.string.laptops_step_address else R.string.laptops_step_pair_again
                        )
                        Step.CODE -> stringResource(R.string.laptops_step_code)
                        Step.LOGIN -> stringResource(R.string.laptops_step_login)
                        Step.CHANGE -> stringResource(R.string.laptops_step_change, draft.label)
                    },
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
                PasswordField(draft, stringResource(R.string.laptops_password_keep_hint), onEdit)
            }
        }
        draft.error?.let { Warning(stringResource(it.text())) }
        if (draft.busy) {
            Text(stringResource(R.string.laptops_busy))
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
                        Step.ADDRESS -> R.string.laptops_connect
                        Step.CODE -> R.string.laptops_code_same
                        Step.LOGIN -> R.string.laptops_log_in
                        Step.CHANGE -> R.string.laptops_save
                    }
                )
            )
        }
        if (draft.step == Step.CODE) {
            OutlinedButton(onBack, Modifier.fillMaxWidth()) { Text(stringResource(R.string.laptops_cancel)) }
        }
        if (draft.step == Step.CHANGE) {
            OutlinedButton(onPairAgain, Modifier.fillMaxWidth()) {
                Text(stringResource(R.string.laptops_pair_again))
            }
            Remove(draft.label, onForget)
        }
    }
}

private fun DraftError.text() = when (this) {
    DraftError.NO_LABEL -> R.string.laptops_err_no_label
    DraftError.BAD_ADDRESS -> R.string.laptops_err_bad_address
    DraftError.NO_ANSWER -> R.string.laptops_err_no_answer
    DraftError.ALREADY_PAIRED -> R.string.laptops_err_already_paired
    DraftError.NO_LOGIN -> R.string.laptops_err_no_login
    DraftError.WRONG_PASSWORD -> R.string.laptops_err_wrong_password
    DraftError.TOO_MANY_TRIES -> R.string.laptops_too_many_tries_text
    DraftError.TOO_OLD -> R.string.laptops_too_old
    DraftError.WRONG_KEY -> R.string.laptops_err_wrong_key
    DraftError.ODD_ANSWER -> R.string.laptops_odd_answer
}

@Composable
private fun Code(draft: Draft) {
    Text(stringResource(R.string.laptops_code_text))
    SelectionContainer {
        Text(
            phoneCode(draft.pin.orEmpty()),
            style = MaterialTheme.typography.headlineSmall,
            fontFamily = FontFamily.Monospace,
            fontWeight = FontWeight.Bold,
        )
    }
    Text(stringResource(R.string.laptops_code_compare))
    Text("sudo familymonctl dashboard-cert", fontFamily = FontFamily.Monospace)
    Text(stringResource(R.string.laptops_code_warning))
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
    draft, draft.label, stringResource(R.string.laptops_label), stringResource(R.string.laptops_label_hint),
    { text -> onEdit { it.copy(label = text, error = null) } },
)

@Composable
private fun AddressField(draft: Draft, onEdit: ((Draft) -> Draft) -> Unit) = Field(
    draft, draft.address, stringResource(R.string.laptops_address), stringResource(R.string.laptops_address_hint),
    { text -> onEdit { it.copy(address = text, error = null) } },
    KeyboardOptions(autoCorrectEnabled = false, keyboardType = KeyboardType.Uri, imeAction = ImeAction.Done),
)

@Composable
private fun UserField(draft: Draft, onEdit: ((Draft) -> Draft) -> Unit) = Field(
    draft, draft.user, stringResource(R.string.laptops_user), stringResource(R.string.laptops_user_hint),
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
        label = { Text(stringResource(R.string.laptops_password)) },
        supportingText = hint?.let { { Text(it) } },
    )
}

@Composable
private fun Remove(label: String, onForget: () -> Unit) {
    var asking by rememberSaveable { mutableStateOf(false) }
    TextButton({ asking = true }, Modifier.fillMaxWidth()) {
        Text(stringResource(R.string.laptops_remove), color = MaterialTheme.colorScheme.error)
    }
    if (asking) {
        AlertDialog(
            onDismissRequest = { asking = false },
            confirmButton = {
                TextButton(onForget) { Text(stringResource(R.string.laptops_remove_do)) }
            },
            dismissButton = {
                TextButton({ asking = false }) { Text(stringResource(R.string.laptops_cancel)) }
            },
            title = { Text(stringResource(R.string.laptops_remove_ask, label)) },
            text = { Text(stringResource(R.string.laptops_remove_text)) },
        )
    }
}
