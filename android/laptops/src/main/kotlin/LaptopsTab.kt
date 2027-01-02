package io.github.nebezpechnoste.familymon

import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.SystemClock
import android.provider.Settings
import androidx.activity.compose.BackHandler
import androidx.activity.compose.LocalActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts.RequestPermission
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import java.io.File

/** Whether the app may talk to the home network, and if not, how to get there. */
enum class Network {
    /** Always so before Android 17. */
    ALLOWED,

    /** Android has a question for it. */
    ASK,

    /** Android asks no more. Only its settings help. */
    DENIED,
}

private const val PERMISSION = "android.permission.ACCESS_LOCAL_NETWORK"

/**
 * Everything about the laptops: their cards, adding and changing one, the timeline, study tasks.
 * It fills the place it is given, has its own title bar and takes the back key while one of its
 * inner screens is open. It reads the laptops only while it is on the screen.
 *
 * Its model lives in the `LocalViewModelStoreOwner`. That has to outlive a change of tabs (the
 * activity does), or a press on its way is cut off and nobody learns whether it worked. The
 * activity needs `windowSoftInputMode="adjustResize"`, or the keyboard covers the password field.
 *
 * @param file where the paired laptops are kept, encrypted with a key that never leaves the phone.
 *   It belongs into `noBackupFilesDir`.
 * @param title stands in the title bar of the home screen.
 * @param top stands above the cards, for example an update; null when there is nothing to say.
 * @param foot stands below the cards.
 * @param confirm is asked before each press that changes something on a laptop, on the main thread.
 *   Only after `true` is it sent. When the tab leaves the screen or the phone is turned, the
 *   question is cancelled and nothing is sent, not even after a late yes. Wait for a prompt with
 *   `suspendCancellableCoroutine` and close it in `invokeOnCancellation`, or it stays open.
 *   On this phone only a new name or address of a laptop asks ([PressKind.CHANGE_LAPTOP]). Reading,
 *   pairing, typing its password again and removing it do not.
 * @param onPasswordAccepted a laptop has just taken a password that was typed here, not the stored
 *   one. It gets the laptop's key, a SHA-256 in hex. Anybody can pair a computer of their own and
 *   knows its password, so it proves something only for a key that the host knew before. It is not
 *   called when the laptop does not answer at once or the tab has left the screen meanwhile.
 * @param ways how to reach paired laptops. Give the same ways to the tab, page and host's lines.
 */
@Composable
fun LaptopsTab(
    file: File,
    title: String,
    top: (@Composable () -> Unit)?,
    foot: (@Composable () -> Unit)?,
    confirm: suspend (PressRequest) -> Boolean,
    ways: LaptopWays = HOME_WAYS,
    onPasswordAccepted: (laptopKey: String) -> Unit = {},
) = LaptopsTab(laptopsModel(file), title, top, foot, confirm, onPasswordAccepted, ways)

/** Keeps calls with a positional password callback. */
@Composable
fun LaptopsTab(
    file: File,
    title: String,
    top: (@Composable () -> Unit)?,
    foot: (@Composable () -> Unit)?,
    confirm: suspend (PressRequest) -> Boolean,
    onPasswordAccepted: (laptopKey: String) -> Unit,
) = LaptopsTab(file, title, top, foot, confirm, ways = HOME_WAYS, onPasswordAccepted = onPasswordAccepted)

/** One for each file in the `LocalViewModelStoreOwner`, whatever of this module asks for it. */
@Composable
internal fun laptopsModel(file: File): AppModel =
    viewModel(key = "laptops ${file.path}") { AppModel(Store(file)) }

@Composable
internal fun LaptopsTab(
    model: AppModel,
    title: String,
    top: (@Composable () -> Unit)?,
    foot: (@Composable () -> Unit)?,
    confirm: suspend (PressRequest) -> Boolean,
    onPasswordAccepted: (laptopKey: String) -> Unit = {},
    ways: LaptopWays = HOME_WAYS,
) {
    val home = homeNetwork(model, ways = ways)
    Accepted(model, onPasswordAccepted)
    val cards by model.cards.collectAsStateWithLifecycle()
    BackHandler(model.screen != Screen.Home) { model.back() }
    App(
        model = model,
        cards = cards,
        network = home.network,
        title = title,
        top = top,
        foot = foot,
        confirm = confirm,
        reachable = home.reachable,
        offerNetwork = ways.home,
        onAllow = home.allow,
    )
}

@Composable
internal fun Accepted(model: AppModel, onPasswordAccepted: (laptopKey: String) -> Unit) {
    val accepted by rememberUpdatedState(onPasswordAccepted)
    LaunchedEffect(model) { model.accepted.collect { accepted(it) } }
}

internal class HomeNetwork(val network: Network, val reachable: Boolean, val allow: () -> Unit)

/** Reads the laptops while this is on the screen and `asking`, if the app may. */
@Composable
internal fun homeNetwork(model: AppModel, asking: Boolean = true, ways: LaptopWays): HomeNetwork {
    val context = LocalContext.current
    val activity = LocalActivity.current
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    LaunchedEffect(model, ways) { model.useWays(ways) }
    LaunchedEffect(model, lifecycle, asking) {
        lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            model.allowHome(context.mayUseNetwork()) // it may have changed in the settings
            if (asking) model.poll()
        }
    }
    val allowed by model.networkAllowed.collectAsStateWithLifecycle()
    val explains = { activity?.shouldShowRequestPermissionRationale(PERMISSION) == true }
    val asked = remember { Asked() }
    val ask = rememberLauncherForActivityResult(RequestPermission()) {
        model.allowHome(it)
        // Android stops asking after the second no, and from then on only the settings help. It does
        // not say so, and a question that was only closed looks the same. But `explains` is true
        // between the first no and the second, and a no without a question comes at once.
        val atOnce = SystemClock.elapsedRealtime() - asked.at < AT_ONCE
        model.networkRefused = !it && !explains() && (asked.explained || atOnce)
    }
    val network = when {
        allowed ?: context.mayUseNetwork() -> Network.ALLOWED
        model.networkRefused -> Network.DENIED
        else -> Network.ASK
    }
    return HomeNetwork(network, ways.away != null || ways.home && network == Network.ALLOWED) {
        if (model.networkRefused) {
            context.openSettings()
        } else {
            asked.at = SystemClock.elapsedRealtime()
            asked.explained = explains()
            ask.launch(PERMISSION)
        }
    }
}

/** How it was when the parent was last asked. */
private class Asked(var at: Long = 0, var explained: Boolean = false)

/** In milliseconds. Nobody reads a question and answers it so fast. */
private const val AT_ONCE = 500

/** Before Android 17 every app may, and the permission does not exist. */
private fun Context.mayUseNetwork() = Build.VERSION.SDK_INT < Build.VERSION_CODES.CINNAMON_BUN ||
    checkSelfPermission(PERMISSION) == PackageManager.PERMISSION_GRANTED

private fun Context.openSettings() = startActivity(
    Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null))
)
