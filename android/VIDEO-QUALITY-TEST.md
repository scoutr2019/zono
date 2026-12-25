# Android video output quality: 2.8.1 (19) candidate

The previous implementation rendered full-screen and TV preview video through TextureView, which composes into the app's UI layer. [Android Media3 recommends SurfaceView](https://developer.android.com/media/media3/ui/surface) for higher quality HDR on supported devices and full display resolution on Android TVs whose UI layer is downscaled. That is a plausible contributor to the reported quality/color mismatch, not a confirmed diagnosis of a particular stream or display.

Full-screen playback now uses SurfaceView behind the transparent WebView; the old TextureView remains only for the TV preview where it needs to sit above opaque page content. The decoder/player, adaptive track selection, source URL, aspect-fit layout and existing playback state stay unchanged. No artificial color filters or forced HDR/bitrate settings.

The debug preview uses an isolated package (be.zono.tv.qualitypreview); it is labelled Zono Beeldtest and does not overwrite the Play installation or earlier tablet preview. Release builds are not signed or deployed by this workflow.

Physical comparison before promotion:
- Use the exact same authorized test stream, same device and display picture settings in original player and new preview.
- Compare SDR color bars/skin tones, black/white levels, 1080p and a genuine 2160p source on compatible screens, plus an HDR source on a capable HDR display. A lower-resolution source cannot become genuine 4K.
- Test full-screen on Android TV, phone and tablet, orientation changes, aspect ratio, touch/remote playback controls and seeking. On TV, switch preview/full-screen/preview repeatedly and check that picture and audio recover without reloading playback or losing viewing position.
- Record device model, Android version, stream format/source resolution (no credentials), display mode and any screenshot comparison available. A build passing CI does not establish actual panel color quality.

Debug builds log decoded video size, MIME, color-space/range/transfer codes under `ZonoVideoQuality` without provider identifiers or URLs; unknown metadata must stay unknown.
