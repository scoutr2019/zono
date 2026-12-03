package be.zono.tv

import org.junit.Assert.*
import org.junit.Test

class PlaybackEventGateTest {
    @Test fun oldChannelCannotConsumeNewChannelsEvents() {
        val gate = PlaybackEventGate()
        gate.open("a", 16)
        assertTrue(gate.takeMetadata("a"))
        assertFalse(gate.takeMetadata("a"))
        gate.open("b", 18)
        assertEquals(18L, gate.generation)
        assertFalse(gate.accepts("a"))
        assertFalse(gate.takeMetadata("a"))
        assertTrue(gate.takeMetadata("b"))
        gate.close()
        assertFalse(gate.isActive)
        assertFalse(gate.accepts("b"))
        assertFalse(gate.accepts(null))
    }

    @Test fun behindLiveWindowHasOneNativeRetryPerLoad() {
        val gate = PlaybackEventGate()
        gate.open("one", 4)
        assertTrue(gate.takeLiveSeek("one"))
        assertFalse(gate.takeLiveSeek("one"))
        gate.open("two", 5)
        assertFalse(gate.takeLiveSeek("one"))
        assertTrue(gate.takeLiveSeek("two"))
        assertFalse(gate.takeLiveSeek("two"))
    }
}
