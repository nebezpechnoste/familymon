// Used from other builds too, by its folder alone: nothing here may come from this build's root
// except the names in the version catalogue (android/README.md, "Use the modules in another app").
plugins {
    alias(libs.plugins.android.library)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.kotlin.serialization)
}

android {
    namespace = "io.github.nebezpechnoste.familymon.update"
    compileSdk {
        version = release(37) { minorApiLevel = 1 }
    }
    buildToolsVersion = "36.0.0"
    defaultConfig { minSdk = 26 }
    // An app's text silently wins over one of the same name here. Lint refuses names without this.
    resourcePrefix = "update_"

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures { compose = true }
    lint { targetSdk = 37 }

    testOptions.targetSdk = 37
    testOptions.unitTests {
        isIncludeAndroidResources = true
        all {
            // Robolectric reaches into the JDK.
            it.jvmArgs(
                "--add-opens=java.base/java.lang=ALL-UNNAMED",
                "--add-opens=java.base/java.lang.reflect=ALL-UNNAMED",
                "--add-opens=java.base/java.util=ALL-UNNAMED",
                "--add-opens=java.base/java.io=ALL-UNNAMED",
                "--add-opens=java.base/java.net=ALL-UNNAMED",
                "--add-opens=java.base/java.security=ALL-UNNAMED",
                "--add-opens=java.base/java.text=ALL-UNNAMED",
                "--add-opens=java.base/java.nio=ALL-UNNAMED",
                "--add-opens=java.desktop/java.awt.font=ALL-UNNAMED",
            )
        }
    }
}

dependencies {
    implementation(platform(libs.compose.bom))
    implementation(libs.compose.ui)
    implementation(libs.compose.material3)
    // Material brings one anyway, but the oldest that it can live with.
    implementation(libs.activity.compose)
    // In the public interface: UpdateModel is a ViewModel, and Release can be serialized.
    api(libs.lifecycle.viewmodel.compose)
    api(libs.serialization.json)
    implementation(libs.coroutines.android)
    implementation(libs.okhttp)

    testImplementation(platform(libs.compose.bom))
    testImplementation(libs.junit)
    testImplementation(libs.robolectric)
    testImplementation(libs.compose.ui.test.junit4)
    testImplementation(libs.compose.ui.test.manifest)
    testImplementation(libs.mockwebserver)
    testImplementation(libs.okhttp.tls)
}
