plugins {
    id("com.android.application")
    id("com.chaquo.python")
}

android {
    namespace = "com.local.ytmplayer"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.local.ytmplayer"
        minSdk = 26
        targetSdk = 36
        versionCode = 2
        versionName = "0.2"

        ndk {
            abiFilters += listOf("arm64-v8a")
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

chaquopy {
    defaultConfig {
        version = "3.12"
        buildPython("/Users/admin/ytm_player/.venv/bin/python")
        pip {
            options(
                "--trusted-host", "pypi.org",
                "--trusted-host", "files.pythonhosted.org",
                "--trusted-host", "chaquo.com"
            )
            install("pydantic==1.10.22")
            install("fastapi==0.115.12")
            install("uvicorn==0.34.0")
            install("ytmusicapi>=1.11.0")
            install("yt-dlp>=2025.1.0")
            install("spotifyscraper>=3.9.0")
            install("mutagen>=1.47.0")
            install("httpx>=0.28.0")
            install("python-multipart>=0.0.18")
        }
    }
}

dependencies {
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.webkit:webkit:1.12.1")
    implementation("androidx.media3:media3-exoplayer:1.5.1")
    implementation("androidx.media3:media3-exoplayer-hls:1.5.1")
    implementation("androidx.media3:media3-session:1.5.1")
    implementation("androidx.media3:media3-datasource:1.5.1")
    implementation("androidx.media3:media3-common:1.5.1")
}
