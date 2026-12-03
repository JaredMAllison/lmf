plugins {
    id("com.android.application")
}

// A one-activity companion so the Samsung side key can launch the toggle: One UI's side-key
// menu lists apps, not activities, so the main app's toggle can't be picked there.
android {
    namespace = "lmf.voice.toggle"
    compileSdk = 36

    defaultConfig {
        applicationId = "lmf.voice.toggle"
        minSdk = 31
        targetSdk = 36
        versionCode = 1
        versionName = "0.3.0"
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}
