package be.zono.tv

/** The shared page's three video positions, mapping to two native display paths. */
internal enum class VideoOutputMode {
    HIDDEN, PREVIEW, FULL;

    companion object {
        fun fromBridge(value: Int): VideoOutputMode = when (value) {
            1 -> PREVIEW
            2 -> FULL
            else -> HIDDEN
        }
    }
}

/** Frequent layout updates must not detach and reattach the decoder output. */
internal class VideoOutputRouter {
    var current: VideoOutputMode = VideoOutputMode.HIDDEN
        private set

    fun select(target: VideoOutputMode, apply: (VideoOutputMode) -> Unit) {
        if (target == current) return
        apply(target)
        current = target
    }
}
