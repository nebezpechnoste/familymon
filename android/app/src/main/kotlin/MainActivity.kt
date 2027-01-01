package io.github.nebezpechnoste.familymon

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import io.github.nebezpechnoste.familymon.app.BuildConfig
import io.github.nebezpechnoste.familymon.app.R
import io.github.nebezpechnoste.familymon.update.PhoneInstaller
import io.github.nebezpechnoste.familymon.update.UpdateBox
import io.github.nebezpechnoste.familymon.update.UpdateModel
import io.github.nebezpechnoste.familymon.update.Updates
import io.github.nebezpechnoste.familymon.update.VersionLine
import java.io.File
import kotlinx.coroutines.launch

/**
 * The laptops, and the app's own updates around them. The icons of installed phones start this
 * class by its full name, so it keeps it, though the module has another namespace.
 */
class MainActivity : ComponentActivity() {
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

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) { updates.check() }
        }
        // Installed phones have their laptops in this file.
        val file = File(noBackupFilesDir, "laptops")
        setContent {
            FamilymonTheme {
                val name = stringResource(R.string.app_name)
                val update = updates.state
                LaptopsTab(
                    file = file,
                    title = name,
                    top = if (update.release == null) null else {
                        { UpdateBox(update, name, updates::install, note = stringResource(R.string.stay_paired)) }
                    },
                    foot = { VersionLine(update, { updates.check(asked = true) }) },
                    // This app has no lock of its own: whoever holds the open phone may press.
                    confirm = { true },
                )
            }
        }
    }
}
