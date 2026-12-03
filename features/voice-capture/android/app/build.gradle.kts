plugins {
    id("com.android.application")
}

android {
    namespace = "lmf.voice.app"
    compileSdk = 36

    defaultConfig {
        applicationId = "lmf.voice.app"
        minSdk = 31 // the floor for on-device recognition (wearable-adr-009)
        targetSdk = 36 // targeting current is what earns One UI's foreground-service guarantee
        versionCode = 1
        versionName = "0.3.0"
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    implementation(project(":core"))
}
