import java.io.File

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("org.jetbrains.kotlin.plugin.serialization")
    id("org.gradle.test-retry") version "1.6.2"
}

// Version name lives in version.txt; the build number is GitHub Actions' run number
// (CRATE_BUILD), so each published APK installs over the last. Local builds are 1.
val crateVersionName = rootProject.file("version.txt").readText().trim()
val crateVersionCode = (System.getenv("CRATE_BUILD") ?: "1").toInt()

// Release signing, as for Reads: from ~/.gradle/gradle.properties (or the environment),
// never from the repository.
fun secret(name: String): String? =
    (findProperty(name) as String?) ?: System.getenv(name)
val keystorePath: String? = secret("CRATE_KEYSTORE")

val robolectricRuntime: Configuration by configurations.creating { isTransitive = false }
val robolectricDir = layout.buildDirectory.dir("robolectric-jars")
val robolectricJars = tasks.register<Copy>("robolectricJars") {
    from(robolectricRuntime)
    into(robolectricDir)
}

android {
    namespace = "app.crate"
    compileSdk = 35

    defaultConfig {
        applicationId = "app.crate"
        minSdk = 26
        targetSdk = 35
        versionCode = crateVersionCode
        versionName = crateVersionName
        ndk { abiFilters += "arm64-v8a" }
        buildConfigField("String", "RELEASES_REPO", "\"paulholmes82/crate\"")
    }

    signingConfigs {
        if (keystorePath != null) {
            create("release") {
                storeFile = File(keystorePath)
                storePassword = secret("CRATE_KEYSTORE_PASSWORD")
                keyAlias = secret("CRATE_KEY_ALIAS") ?: "crate"
                keyPassword = secret("CRATE_KEY_PASSWORD") ?: secret("CRATE_KEYSTORE_PASSWORD")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            if (keystorePath != null) signingConfig = signingConfigs.getByName("release")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    testOptions {
        unitTests.isIncludeAndroidResources = true
        // Robolectric's Android runtime comes through Gradle (see robolectricRuntime below)
        // rather than Robolectric's own downloader, which ignores proxies and retries.
        unitTests.all {
            it.dependsOn(robolectricJars)
            it.systemProperty("robolectric.offline", "true")
            it.systemProperty("robolectric.dependency.dir", robolectricDir.get().asFile.absolutePath)
            // ./gradlew testDebugUnitTest -Pscreenshots=<server url> renders the screens to build/screenshots
            (findProperty("screenshots") as String?)?.let { url ->
                it.systemProperty("crate.screenshots.server", url)
                it.systemProperty("crate.screenshots.dir", layout.buildDirectory.dir("screenshots").get().asFile.absolutePath)
                it.outputs.upToDateWhen { false }
            }
        }
    }
    buildFeatures { compose = true; buildConfig = true }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2024.12.01")
    implementation(composeBom)
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.material:material-icons-extended")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.navigation:navigation-compose:2.8.5")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.7.3")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
    implementation("io.coil-kt:coil-compose:2.7.0")
    implementation("androidx.palette:palette-ktx:1.0.0")
    // Instant notifications through the ntfy app (UnifiedPush). 3.0.x is the line built with Kotlin 2.0.
    implementation("org.unifiedpush.android:connector:3.0.10")
    // The every-15-minutes check when UnifiedPush isn't available
    implementation("androidx.work:work-runtime-ktx:2.9.1")
    // The home-screen widget (0.8.3)
    implementation("androidx.glance:glance-appwidget:1.1.1")
    implementation("androidx.glance:glance-material3:1.1.1")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.robolectric:robolectric:4.14.1")
    // Must match the SDK the tests run on (NavigationTest: @Config(sdk = [35]))
    robolectricRuntime("org.robolectric:android-all-instrumented:15-robolectric-12650502-i7")
    testImplementation(composeBom)
    testImplementation("androidx.glance:glance-appwidget-testing:1.1.1")
    testImplementation("androidx.compose.ui:ui-test-junit4")
    testImplementation("com.squareup.okhttp3:mockwebserver:4.12.0")
    testImplementation("androidx.work:work-testing:2.9.1")
    debugImplementation("androidx.compose.ui:ui-test-manifest")
}

// On CI only, a failed test gets two more tries: a few Compose tests under Robolectric sometimes fail with a
// thread error that has nothing to do with the change being built. Locally a failure fails straight away.
tasks.withType<Test>().configureEach {
    retry {
        maxRetries.set(if (System.getenv("CI") != null) 2 else 0)
        failOnPassedAfterRetry.set(false)
    }
}
