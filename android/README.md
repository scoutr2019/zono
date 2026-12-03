# Zono TV (Android TV)

Zono for Android TV, Google TV, Nvidia Shield, Fire TV and Android TV boxes.
The Android WebView bundles the shared LG webOS interface from `../webos`, and Media3 (ExoPlayer)
handles native playback. The app is available in Nederlands, English, Français and Deutsch.

What it does:

- Connect an Xtream Codes subscription or an M3U link (stored only on the device).
- Discover: continue watching, favourite channels, 4K channels, new and top-rated movies, new series.
- Live TV by group, 4K channels first; ▲▼ or CH+/CH− zaps in the player; hold OK on a channel to make it a favourite.
- Movies and series (seasons and episodes, next episode plays automatically), resume where you stopped.
- Search across channels, movies and series.
- Nederlands, Français, English, Deutsch (or the device language).

## Build

Needs JDK 17+ and Android SDK platform 36.

    ./gradlew :app:testPlayDebugUnitTest :app:testSiteDebugUnitTest
    ./gradlew :app:assemblePlayDebug :app:assembleSiteDebug

From the repository root, `node --test android/bridge-tests/native-video.test.js` also exercises the
JavaScript player bridge (channel changes, retry/close and backward compatibility).

Release builds are signed with the Zono TV key, which is **not** in this repository. Use the
`play` AAB for Google Play, and the `site` APK for direct updates from zono.be:

    ZONO_TV_KEYSTORE=/path/zono-tv.jks ZONO_TV_KEYSTORE_PASSWORD=... ./gradlew :app:bundlePlayRelease :app:assembleSiteRelease

Every update must be signed with the same key, or Android refuses to install it over the old version.

## Install on a TV without the store

1. On the TV: Settings → Device preferences → About → click "Build" 7 times (developer options).
2. Install the free app **Downloader** (by AFTVnews) from the Play Store / Amazon Appstore and allow it to install apps.
3. In Downloader, type the link to the APK and install.

Or with a computer on the same network: `adb connect <tv-ip>` and `adb install Zono-TV.apk`.
