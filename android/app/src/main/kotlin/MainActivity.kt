package io.github.nebezpechnoste.familymon

import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts.RequestPermission
import androidx.activity.viewModels
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import java.io.File
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch

/** Whether the app may talk to the home network, and if not, how to get there. */
enum class Network { ALLOWED, ASK, DENIED }

class MainActivity : ComponentActivity() {
    private val model: AppModel by viewModels {
        val file = File(noBackupFilesDir, "laptops")
        viewModelFactory { initializer { AppModel(Store(file)) } }
    }
    private val updates: UpdateModel by viewModels {
        val here = applicationContext
        viewModelFactory {
            initializer {
                UpdateModel(
                    Updates(BuildConfig.UPDATE_URL),
                    PhoneInstaller(here),
                    BuildConfig.VERSION_CODE,
                    BuildConfig.VERSION_NAME,
                )
            }
        }
    }
    private val allowed = MutableStateFlow(false)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        allowed.value = mayUseNetwork()
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                updates.check()
                allowed.value = mayUseNetwork() // it may have changed in the settings
                allowed.collectLatest { if (it) model.poll() }
            }
        }
        setContent {
            val cards by model.cards.collectAsStateWithLifecycle()
            val mayUse by allowed.collectAsStateWithLifecycle()
            var refused by rememberSaveable { mutableStateOf(false) }
            val ask = rememberLauncherForActivityResult(RequestPermission()) {
                allowed.value = it
                // Android stops asking after the second no; from then on only the settings help.
                refused = !it && !shouldShowRequestPermissionRationale(PERMISSION)
            }
            BackHandler(model.screen != Screen.Home) { model.back() }
            FamilymonTheme {
                App(
                    model = model,
                    cards = cards,
                    title = stringResource(R.string.app_name),
                    top = if (updates.state.release == null) null else {
                        { UpdateBox(updates.state, stringResource(R.string.app_name), updates::install) }
                    },
                    foot = { VersionLine(updates.state, { updates.check(asked = true) }) },
                    network = when {
                        mayUse -> Network.ALLOWED
                        refused -> Network.DENIED
                        else -> Network.ASK
                    },
                    onAllow = { if (refused) openSettings() else ask.launch(PERMISSION) },
                )
            }
        }
    }

    /** Before Android 17 every app may, and the permission does not exist. */
    private fun mayUseNetwork() = Build.VERSION.SDK_INT < Build.VERSION_CODES.CINNAMON_BUN ||
        checkSelfPermission(PERMISSION) == PackageManager.PERMISSION_GRANTED

    private fun openSettings() = startActivity(
        Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null))
    )

    private companion object {
        const val PERMISSION = "android.permission.ACCESS_LOCAL_NETWORK"
    }
}
