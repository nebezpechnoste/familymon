package io.github.nebezpechnoste.familymon

import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.BackHandler
import androidx.activity.compose.LocalActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts.RequestPermission
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import java.io.File
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.collectLatest

/** Whether the app may talk to the home network, and if not, how to get there. */
internal enum class Network { ALLOWED, ASK, DENIED }

private const val PERMISSION = "android.permission.ACCESS_LOCAL_NETWORK"

/**
 * Everything about the laptops: their cards, adding and changing one, the timeline, study tasks.
 * It fills the place it is given, has its own title bar and takes the back key while one of its
 * inner screens is open. It reads the laptops only while it is on the screen.
 *
 * @param file where the paired laptops are kept, encrypted with a key that never leaves the phone.
 *   It belongs into `noBackupFilesDir`.
 * @param title stands in the title bar of the home screen.
 * @param top stands above the cards, for example an update; null when there is nothing to say.
 * @param foot stands below the cards.
 * @param confirm is asked before each press that changes something on a laptop, on the main thread.
 *   Only after `true` is it sent. When the tab leaves the screen or the phone is turned, the
 *   question is cancelled and nothing is sent.
 *   Reading, pairing, changing and removing a laptop on this phone do not ask.
 */
@Composable
fun LaptopsTab(
    file: File,
    title: String,
    top: (@Composable () -> Unit)?,
    foot: (@Composable () -> Unit)?,
    confirm: suspend (PressRequest) -> Boolean,
) = LaptopsTab(viewModel(key = "laptops ${file.path}") { AppModel(Store(file)) }, title, top, foot, confirm)

@Composable
internal fun LaptopsTab(
    model: AppModel,
    title: String,
    top: (@Composable () -> Unit)?,
    foot: (@Composable () -> Unit)?,
    confirm: suspend (PressRequest) -> Boolean,
) {
    val context = LocalContext.current
    val activity = LocalActivity.current
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    val allowed = remember { MutableStateFlow(context.mayUseNetwork()) }
    LaunchedEffect(model, lifecycle) {
        lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            allowed.value = context.mayUseNetwork() // it may have changed in the settings
            allowed.collectLatest { if (it) model.poll() }
        }
    }
    val cards by model.cards.collectAsStateWithLifecycle()
    val mayUse by allowed.collectAsStateWithLifecycle()
    var refused by rememberSaveable { mutableStateOf(false) }
    val ask = rememberLauncherForActivityResult(RequestPermission()) {
        allowed.value = it
        // Android stops asking after the second no; from then on only the settings help.
        refused = !it && activity?.shouldShowRequestPermissionRationale(PERMISSION) != true
    }
    BackHandler(model.screen != Screen.Home) { model.back() }
    App(
        model = model,
        cards = cards,
        network = when {
            mayUse -> Network.ALLOWED
            refused -> Network.DENIED
            else -> Network.ASK
        },
        title = title,
        top = top,
        foot = foot,
        confirm = confirm,
        onAllow = { if (refused) context.openSettings() else ask.launch(PERMISSION) },
    )
}

/** Before Android 17 every app may, and the permission does not exist. */
private fun Context.mayUseNetwork() = Build.VERSION.SDK_INT < Build.VERSION_CODES.CINNAMON_BUN ||
    checkSelfPermission(PERMISSION) == PackageManager.PERMISSION_GRANTED

private fun Context.openSettings() = startActivity(
    Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null))
)
