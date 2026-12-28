package be.zono.tv

import android.annotation.SuppressLint
import android.content.pm.ActivityInfo
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.Color
import androidx.activity.OnBackPressedCallback
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.view.Gravity
import android.view.KeyEvent
import android.view.SurfaceView
import android.view.TextureView
import android.view.View
import android.view.WindowManager
import android.webkit.JavascriptInterface
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.widget.FrameLayout
import androidx.activity.ComponentActivity
import androidx.annotation.OptIn
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MimeTypes
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.VideoSize
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.exoplayer.DefaultRenderersFactory
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.ui.AspectRatioFrameLayout
import androidx.webkit.WebViewAssetLoader
import androidx.webkit.WebViewClientCompat
import java.io.ByteArrayInputStream
import java.net.HttpURLConnection
import java.net.URL

/**
 * Zono for Android TV: the same app as Zono for LG TV (the web app in assets/web, built from ../webos),
 * with video from Android's own player (ExoPlayer: HLS, MPEG-TS, MKV, AC3, 4K).
 *
 * - The page talks to [Bridge] (window.ZonoAndroid): load / play / pause / seek / stop, and where the picture goes.
 * - The player reports back with window.ZonoVideoEvent(type, position, duration, paused, errorCode).
 * - Requests to the IPTV provider go through /proxy?u=… here, so the page has no browser limits (like on LG).
 */
@OptIn(UnstableApi::class)
class MainActivity : ComponentActivity() {
    private lateinit var web: WebView
    private lateinit var player: ExoPlayer
    private lateinit var videoBox: AspectRatioFrameLayout
    private lateinit var fullSurface: SurfaceView
    private lateinit var previewTexture: TextureView
    private val videoOutput = VideoOutputRouter()
    private val main = Handler(Looper.getMainLooper())
    private val playback = PlaybackEventGate()
    private var nextMediaId = 0L
    private val ticker = object : Runnable {
        override fun run() {
            if (playback.isActive && player.isPlaying) send("timeupdate")
            main.postDelayed(this, 500)
        }
    }
    private val assets by lazy {
        WebViewAssetLoader.Builder().addPathHandler("/assets/", WebViewAssetLoader.AssetsPathHandler(this)).build()
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val root = FrameLayout(this).apply { setBackgroundColor(Color.BLACK) }

        // Some tablets expose Leanback as well as a touchscreen. Only a genuine TV UI mode
        // or a non-touch Leanback device should get the fixed 1920px television layout.
        val tvMode = resources.configuration.uiMode and Configuration.UI_MODE_TYPE_MASK == Configuration.UI_MODE_TYPE_TELEVISION
        val hasTouch = packageManager.hasSystemFeature(PackageManager.FEATURE_TOUCHSCREEN)
        val isTv = tvMode || (packageManager.hasSystemFeature(PackageManager.FEATURE_LEANBACK) && !hasTouch)
        val touch = !isTv
        if (!touch) {
            requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE
        } else {
            window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
            root.setOnApplyWindowInsetsListener { view, insets ->
                @Suppress("DEPRECATION")
                view.setPadding(insets.systemWindowInsetLeft, insets.systemWindowInsetTop,
                    insets.systemWindowInsetRight, insets.systemWindowInsetBottom)
                insets
            }
            onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
                override fun handleOnBackPressed() {
                    web.evaluateJavascript("window.Zono && Zono.key(461)", null)
                }
            })
        }

        val http = DefaultHttpDataSource.Factory()
            .setUserAgent(AGENT)
            .setAllowCrossProtocolRedirects(true)
            .setConnectTimeoutMs(15_000)
            .setReadTimeoutMs(20_000)
        player = ExoPlayer.Builder(this, DefaultRenderersFactory(this).setEnableDecoderFallback(true))
            .setMediaSourceFactory(DefaultMediaSourceFactory(this).setDataSourceFactory(http))
            .build()

        // Full-screen video uses a native, independently composed surface. Unlike TextureView, this can
        // preserve HDR output and the physical display resolution on TVs with a lower-resolution UI.
        // Keep TextureView only for the existing TV mini-preview, which is layered over an opaque WebView.
        videoBox = AspectRatioFrameLayout(this).apply { resizeMode = AspectRatioFrameLayout.RESIZE_MODE_FIT; visibility = View.GONE }
        fullSurface = SurfaceView(this).apply { visibility = View.GONE }
        previewTexture = TextureView(this).apply { visibility = View.GONE }
        videoBox.addView(fullSurface, FrameLayout.LayoutParams(-1, -1, Gravity.CENTER))
        videoBox.addView(previewTexture, FrameLayout.LayoutParams(-1, -1, Gravity.CENTER))
        player.addListener(object : Player.Listener {
            override fun onVideoSizeChanged(size: VideoSize) {
                if (playback.accepts(player.currentMediaItem?.mediaId) && size.height > 0) {
                    videoBox.setAspectRatio(size.width * size.pixelWidthHeightRatio / size.height)
                    if (BuildConfig.DEBUG) {
                        val format = player.videoFormat
                        val color = format?.colorInfo
                        // Only technical metadata; never log source URLs, channel names or credentials.
                        Log.d("ZonoVideoQuality", "output=${videoOutput.current} size=${size.width}x${size.height} " +
                            "mime=${format?.sampleMimeType} colorSpace=${color?.colorSpace} " +
                            "range=${color?.colorRange} transfer=${color?.colorTransfer}")
                    }
                }
            }
            override fun onPlaybackStateChanged(state: Int) {
                when (state) {
                    Player.STATE_BUFFERING -> send("waiting")
                    Player.STATE_READY -> {
                        if (playback.takeMetadata(player.currentMediaItem?.mediaId)) send("loadedmetadata")
                    }
                    Player.STATE_ENDED -> send("ended")
                }
            }
            override fun onIsPlayingChanged(isPlaying: Boolean) { if (isPlaying) send("playing") }
            override fun onPlayerError(error: PlaybackException) {
                val mediaId = player.currentMediaItem?.mediaId
                if (!playback.accepts(mediaId)) return
                if (error.errorCode == PlaybackException.ERROR_CODE_BEHIND_LIVE_WINDOW &&
                    playback.takeLiveSeek(mediaId)) {
                    // One silent catch-up per load. If it fails again, hand recovery to the shared TV UI.
                    player.seekToDefaultPosition()
                    player.prepare()
                    return
                }
                send("error", 4)
            }
        })

        web = WebView(this).apply {
            setBackgroundColor(Color.TRANSPARENT)
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.databaseEnabled = true
            settings.mediaPlaybackRequiresUserGesture = false
            settings.mixedContentMode = WebSettings.MIXED_CONTENT_ALWAYS_ALLOW // channel logos and posters are often http
            settings.allowFileAccess = false
            // the app is laid out for a 1920 x 1080 screen (like on LG): show that whole page on any TV,
            // whatever the screen density or font size setting (otherwise everything is blown up)
            settings.useWideViewPort = true
            settings.loadWithOverviewMode = !touch
            settings.textZoom = 100
            settings.setSupportZoom(false)
            settings.builtInZoomControls = false
            if (!touch) setInitialScale((resources.displayMetrics.widthPixels * 100) / 1920)
            isFocusable = true
            isFocusableInTouchMode = true
            addJavascriptInterface(Bridge(), "ZonoAndroid")
            webViewClient = object : WebViewClientCompat() {
                override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
                    val url = request.url
                    if (url.host == HOST && url.path == "/proxy") return proxy(url.getQueryParameter("u") ?: "")
                    return assets.shouldInterceptRequest(url)
                }
            }
        }
        WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG)
        root.addView(videoBox, FrameLayout.LayoutParams(0, 0))
        root.addView(web, FrameLayout.LayoutParams(-1, -1))
        setContentView(root)
        val layout = if (touch) "?touch" else ""
        web.loadUrl("https://$HOST/assets/web/index.html$layout")
        web.requestFocus()
        main.post(ticker)
    }

    /** The provider, reached by the app (no browser limits), with the same agent as Zono for Windows. */
    private fun proxy(target: String): WebResourceResponse {
        val headers = mapOf("Access-Control-Allow-Origin" to "*", "Cache-Control" to "no-store")
        return try {
            var url = target
            var connection: HttpURLConnection
            var hops = 0
            while (true) {
                connection = URL(url).openConnection() as HttpURLConnection
                connection.instanceFollowRedirects = false
                connection.connectTimeout = 15_000
                connection.readTimeout = 120_000
                connection.setRequestProperty("User-Agent", AGENT)
                val code = connection.responseCode
                if (code in 300..399 && hops++ < 6) {
                    val next = connection.getHeaderField("Location") ?: break
                    url = URL(URL(url), next).toString()
                    connection.disconnect()
                    continue
                }
                break
            }
            val code = connection.responseCode
            val body = if (code >= 400) connection.errorStream ?: ByteArrayInputStream(ByteArray(0)) else connection.inputStream
            val type = connection.contentType?.substringBefore(';')?.trim()?.ifEmpty { null } ?: "application/octet-stream"
            WebResourceResponse(type, "utf-8", code, connection.responseMessage?.ifBlank { null } ?: "OK", headers, body)
        } catch (problem: Exception) {
            WebResourceResponse("text/plain", "utf-8", 502, "Bad Gateway", headers, ByteArrayInputStream((problem.message ?: "error").toByteArray()))
        }
    }

    /** Reports only events for the open media item; the page also checks the generation on delivery. */
    private fun send(type: String, code: Int = 0) {
        if (!::web.isInitialized || !playback.accepts(player.currentMediaItem?.mediaId)) return
        val duration = if (player.duration == C.TIME_UNSET || player.isCurrentMediaItemLive) -1.0 else player.duration / 1000.0
        val position = player.currentPosition / 1000.0
        val paused = !player.playWhenReady
        web.evaluateJavascript(
            "window.ZonoVideoEvent && ZonoVideoEvent('$type', $position, $duration, $paused, $code, ${playback.generation})",
            null
        )
    }

    private fun prepareMedia(url: String, generation: Long) {
        val mediaId = "zono-${++nextMediaId}"
        playback.open(mediaId, generation)
        val item = MediaItem.Builder().setMediaId(mediaId).setUri(url)
        if (url.substringBefore('?').endsWith(".m3u8", true)) item.setMimeType(MimeTypes.APPLICATION_M3U8)
        player.setMediaItem(item.build())
        player.prepare()
    }

    /** Switch output without creating a new player, reloading the stream or seeking. Runs on the main thread. */
    private fun selectVideoOutput(target: VideoOutputMode) {
        videoOutput.select(target) { output ->
            when (output) {
                VideoOutputMode.FULL -> {
                    fullSurface.visibility = View.VISIBLE
                    player.setVideoSurfaceView(fullSurface)
                    previewTexture.visibility = View.GONE
                }
                VideoOutputMode.PREVIEW -> {
                    previewTexture.visibility = View.VISIBLE
                    player.setVideoTextureView(previewTexture)
                    fullSurface.visibility = View.GONE
                }
                VideoOutputMode.HIDDEN -> {
                    player.clearVideoSurface()
                    fullSurface.visibility = View.GONE
                    previewTexture.visibility = View.GONE
                }
            }
        }
    }

    /** What the page calls. Runs on a background thread: everything goes to the main thread. */
    inner class Bridge {
        // Keep load(url) available for older cached HTML; generation zero is legacy.
        @JavascriptInterface fun load(url: String) = main.post { prepareMedia(url, 0) }
        @JavascriptInterface fun loadTagged(url: String, generation: Long) = main.post { prepareMedia(url, generation) }
        @JavascriptInterface fun play() = main.post { if (playback.isActive) player.playWhenReady = true }
        @JavascriptInterface fun pause() = main.post { if (playback.isActive) player.playWhenReady = false }
        @JavascriptInterface fun seek(ms: Long) = main.post { if (playback.isActive) player.seekTo(ms) }
        @JavascriptInterface fun stop() = main.post {
            playback.close()
            player.playWhenReady = false
            player.stop()
            player.clearMediaItems()
        }
        @JavascriptInterface fun exit() = main.post { finish() }
        /** Only the zono.be edition updates itself; the Play Store edition gets its updates from Play. */
        @JavascriptInterface fun canUpdate(): Boolean = SelfUpdate.AVAILABLE
        @JavascriptInterface fun installUpdate(url: String, size: Double) =
            SelfUpdate.start(this@MainActivity, url, size.toLong()) { state, percent ->
                main.post { web.evaluateJavascript("window.ZonoUpdateEvent && ZonoUpdateEvent('$state', $percent)", null) }
            }
        /** Where the picture goes: 0 hidden, 1 small picture at x, y, w, h (page pixels of 1920 wide), 2 full screen. */
        @JavascriptInterface fun rect(newMode: Int, x: Double, y: Double, w: Double, h: Double) = main.post {
            val target = VideoOutputMode.fromBridge(newMode)
            val scale = web.width / 1920.0
            val params = videoBox.layoutParams as FrameLayout.LayoutParams
            when (target) {
                VideoOutputMode.HIDDEN -> {
                    selectVideoOutput(target)
                    videoBox.visibility = View.GONE
                }
                VideoOutputMode.PREVIEW -> {
                    params.width = (w * scale).toInt(); params.height = (h * scale).toInt()
                    params.leftMargin = (x * scale).toInt(); params.topMargin = (y * scale).toInt()
                    params.gravity = Gravity.TOP or Gravity.START
                    videoBox.layoutParams = params
                    videoBox.visibility = View.VISIBLE
                    videoBox.bringToFront() // above the page
                    selectVideoOutput(target)
                }
                VideoOutputMode.FULL -> {
                    params.width = -1; params.height = -1; params.leftMargin = 0; params.topMargin = 0
                    videoBox.layoutParams = params
                    videoBox.visibility = View.VISIBLE
                    web.bringToFront() // the page (live bar, channel list) on top of the picture
                    selectVideoOutput(target)
                    web.requestFocus()
                }
            }
        }
    }

    /** Keys the page does not get by itself from an Android TV remote. */
    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        val code = when (event.keyCode) {
            KeyEvent.KEYCODE_BACK -> 461
            KeyEvent.KEYCODE_CHANNEL_UP -> 33
            KeyEvent.KEYCODE_CHANNEL_DOWN -> 34
            KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE, KeyEvent.KEYCODE_HEADSETHOOK -> 10252
            KeyEvent.KEYCODE_MEDIA_PLAY -> 415
            KeyEvent.KEYCODE_MEDIA_PAUSE -> 19
            KeyEvent.KEYCODE_MEDIA_STOP -> 413
            KeyEvent.KEYCODE_MEDIA_FAST_FORWARD -> 417
            KeyEvent.KEYCODE_MEDIA_REWIND -> 412
            else -> 0
        }
        if (code == 0 || !::web.isInitialized) return super.dispatchKeyEvent(event)
        if (event.action == KeyEvent.ACTION_DOWN && event.repeatCount == 0) {
            web.evaluateJavascript("window.Zono && Zono.key($code)", null)
        }
        return true
    }

    override fun onPause() {
        super.onPause()
        player.playWhenReady = false
        send("pause")
        web.onPause()
    }

    override fun onResume() {
        super.onResume()
        web.onResume()
    }

    override fun onDestroy() {
        main.removeCallbacksAndMessages(null)
        playback.close()
        player.release()
        web.destroy()
        super.onDestroy()
    }


    companion object {
        const val HOST = "appassets.androidplatform.net"
        const val AGENT = "VLC/3.0 LibVLC/3.0"
    }
}
