import java.util.Properties

plugins {
    alias(libs.plugins.android.application)
    // AGP 9 has Kotlin support built in; only the Compose compiler plugin is added here.
    alias(libs.plugins.kotlin.compose)
}

/*
 * Permanent signing key, kept OUTSIDE the repository so it is never committed:
 *   %USERPROFILE%\.soundmanager\signing\keystore.properties  (or SOUNDMANAGER_SIGNING=<file>)
 * with storeFile (relative to that folder), storePassword, keyAlias and keyPassword.
 * Created by scripts/make_signing_key.ps1. Without it (e.g. on CI) release builds are unsigned
 * and the desktop installs the debug build instead.
 */
val signingFile: File = System.getenv("SOUNDMANAGER_SIGNING")?.let(::File)
    ?: File(System.getProperty("user.home"), ".soundmanager/signing/keystore.properties")
val signingProps: Properties? = signingFile.takeIf { it.isFile }?.let { f ->
    Properties().apply { f.inputStream().use { load(it) } }
}

android {
    namespace = "com.androidsoundmanager.app"
    // Compose 1.13 needs the Android 37.1 SDK to compile against (the app still runs on 26+).
    compileSdk {
        version = release(37) {
            minorApiLevel = 1
        }
    }

    defaultConfig {
        applicationId = "com.androidsoundmanager.app"
        minSdk = 26
        targetSdk = 37
        versionCode = 10
        versionName = "0.10.0"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    signingConfigs {
        signingProps?.let { p ->
            create("permanent") {
                storeFile = File(signingFile.parentFile, p.getProperty("storeFile"))
                storePassword = p.getProperty("storePassword")
                keyAlias = p.getProperty("keyAlias")
                keyPassword = p.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        // Release builds (what the desktop installs) use the permanent key, so updates install
        // over each other from any PC. Debug builds (debuggable, for testing) keep the usual
        // per-computer debug key, so the permanent key never signs a debuggable app.
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            signingConfigs.findByName("permanent")?.let { signingConfig = it }
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        compose = true
    }
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.ui.tooling.preview)
    implementation(libs.androidx.compose.material3)
    implementation(libs.androidx.compose.material.icons)
    debugImplementation(libs.androidx.compose.ui.tooling)

    testImplementation(libs.junit)
    androidTestImplementation(libs.androidx.test.runner)
    androidTestImplementation(libs.androidx.test.ext.junit)
}
