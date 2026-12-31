plugins {
    id("com.android.application")

}

android {
    namespace = "com.michael.streamremote"
    compileSdk = 37

    defaultConfig {
        applicationId = "com.michael.streamremote"
        minSdk = 31
        targetSdk = 37
        versionCode = 15
        versionName = "0.8.0"
    }
    buildFeatures {
        buildConfig = true
    }
    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }
}

dependencies {
    testImplementation("junit:junit:4.13.2")
}
