package be.zono.tv

import org.junit.Assert.*
import org.junit.Test

class VideoOutputRouterTest {
    @Test fun bridgeValuesSelectNativeFullPreviewOrHide() {
        assertEquals(VideoOutputMode.HIDDEN, VideoOutputMode.fromBridge(0))
        assertEquals(VideoOutputMode.PREVIEW, VideoOutputMode.fromBridge(1))
        assertEquals(VideoOutputMode.FULL, VideoOutputMode.fromBridge(2))
        assertEquals(VideoOutputMode.HIDDEN, VideoOutputMode.fromBridge(-1))
        assertEquals(VideoOutputMode.HIDDEN, VideoOutputMode.fromBridge(99))
    }

    @Test fun repeatedLayoutChangesDoNotRebindTheDecoder() {
        val router = VideoOutputRouter()
        val transitions = mutableListOf<VideoOutputMode>()
        val inputs = listOf(0, 1, 1, 2, 2, 1, 0, 0, 2, 2)
        inputs.forEach { router.select(VideoOutputMode.fromBridge(it)) { transitions.add(it) } }
        assertEquals(listOf(VideoOutputMode.PREVIEW, VideoOutputMode.FULL, VideoOutputMode.PREVIEW,
            VideoOutputMode.HIDDEN, VideoOutputMode.FULL), transitions)
        assertEquals(VideoOutputMode.FULL, router.current)
    }

    @Test fun failedOutputChangeCanBeRetried() {
        val router = VideoOutputRouter()
        try {
            router.select(VideoOutputMode.FULL) { error("surface unavailable") }
            fail("Expected the callback to fail")
        } catch (_: IllegalStateException) {}
        assertEquals(VideoOutputMode.HIDDEN, router.current)
        router.select(VideoOutputMode.FULL) {}
        assertEquals(VideoOutputMode.FULL, router.current)
    }
}
