plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.kotlin.serialization)
}

/** A setting from `-Pfamilymon.name=…`, gradle.properties or FAMILYMON_NAME. */
fun setting(name: String): String? =
    providers.gradleProperty("familymon.$name")
        .orElse(providers.environmentVariable("FAMILYMON_" + name.uppercase()))
        .orNull

android {
    namespace = "io.github.nebezpechnoste.familymon"
    compileSdk {
        version = release(37) { minorApiLevel = 1 }
    }
    buildToolsVersion = "36.0.0"

    defaultConfig {
        // Google ties a name to one signing key. Build your own copy under a name of your own.
        applicationId = setting("applicationId") ?: "io.github.nebezpechnoste.familymon"
        minSdk = 26
        targetSdk = 37
        versionCode = setting("versionCode")?.toInt() ?: 1
        versionName = setting("versionName") ?: "0.1"
        // Where this copy looks for its updates (scripts/release-app.sh). Empty: nowhere.
        buildConfigField("String", "UPDATE_URL", "\"${setting("updateUrl").orEmpty()}\"")
    }

    val keystore = setting("keystore")
    if (keystore != null) {
        signingConfigs.create("release") {
            storeFile = file(keystore)
            storePassword = setting("keystorePassword")
            keyAlias = setting("keyAlias") ?: "familymon"
            keyPassword = setting("keyPassword") ?: setting("keystorePassword")
        }
    }

    buildTypes {
        debug {
            // Next to the real app, so that a trial never touches its data.
            applicationIdSuffix = ".debug"
        }
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"))
            signingConfig = signingConfigs.findByName("release")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
    packaging { resources.excludes += "/META-INF/{AL2.0,LGPL2.1}" }
    lint { warningsAsErrors = false }

    testOptions.unitTests {
        isIncludeAndroidResources = true
        all {
            it.maxParallelForks = 3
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
    implementation(libs.activity.compose)
    implementation(libs.lifecycle.runtime.compose)
    implementation(libs.lifecycle.viewmodel.compose)
    implementation(libs.coroutines.android)
    implementation(libs.serialization.json)
    implementation(libs.okhttp)

    debugImplementation(libs.compose.ui.test.manifest)
    testImplementation(platform(libs.compose.bom))
    testImplementation(libs.junit)
    testImplementation(libs.robolectric)
    testImplementation(libs.coroutines.test)
    testImplementation(libs.compose.ui.test.junit4)
    testImplementation(libs.mockwebserver)
    testImplementation(libs.okhttp.tls)
}
