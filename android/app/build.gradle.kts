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
        versionCode = 22
        versionName = "0.8.7"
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
