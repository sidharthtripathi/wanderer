plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

fun setting(name: String, fallback: String = ""): String {
    val value = providers.gradleProperty(name).getOrElse(fallback)
    return "\"" + value.replace("\\", "\\\\").replace("\"", "\\\"") + "\""
}

android {
    namespace = "app.wanderer"
    compileSdk = 36

    defaultConfig {
        applicationId = "app.wanderer"
        minSdk = 26
        targetSdk = 36
        versionCode = 1
        versionName = "0.1.0"
        buildConfigField("String", "API_URL", setting("wandererApiUrl", "http://10.0.2.2:8081"))
        buildConfigField("String", "FIREBASE_PROJECT", setting("wandererFirebaseProject"))
        buildConfigField("String", "FIREBASE_APP_ID", setting("wandererFirebaseAppId"))
        buildConfigField("String", "FIREBASE_API_KEY", setting("wandererFirebaseApiKey"))
        buildConfigField(
            "String", "MAP_STYLE",
            setting("wandererMapStyle", "https://tiles.openfreemap.org/styles/positron"),
        )
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    buildFeatures {
        compose = true
        buildConfig = true
    }
}

dependencies {
    implementation(platform("androidx.compose:compose-bom:2025.08.00"))
    implementation("androidx.activity:activity-compose:1.10.1")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.9.2")
    implementation(platform("com.google.firebase:firebase-bom:34.1.0"))
    implementation("com.google.firebase:firebase-auth")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-play-services:1.10.2")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("org.maplibre.gl:android-sdk:11.11.0")
    testImplementation("junit:junit:4.13.2")
}
