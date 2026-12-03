package be.zono.tv

/** Per-load bookkeeping for the Android player and its asynchronous web page callbacks. */
internal class PlaybackEventGate {
    private var mediaId: String? = null
    private var metadataPending = false
    private var liveSeekPending = false
    var generation: Long = 0
        private set

    val isActive: Boolean get() = mediaId != null

    fun open(mediaId: String, generation: Long) {
        this.mediaId = mediaId
        this.generation = generation
        metadataPending = true
        liveSeekPending = true
    }

    fun close() { mediaId = null }

    fun accepts(mediaId: String?): Boolean = this.mediaId != null && this.mediaId == mediaId

    fun takeMetadata(mediaId: String?): Boolean {
        if (!accepts(mediaId) || !metadataPending) return false
        metadataPending = false
        return true
    }

    fun takeLiveSeek(mediaId: String?): Boolean {
        if (!accepts(mediaId) || !liveSeekPending) return false
        liveSeekPending = false
        return true
    }
}
