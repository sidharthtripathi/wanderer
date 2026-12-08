package app.wanderer

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class NarrationGateTest {
    @Test
    fun speaksOnlyWithinWindowAndNeverRepeatsPlaceOnTheSameRoute() {
        val guide = NarrationGate()
        val early = place("early", 601)
        val late = place("late", 299)
        val place = place("first", 600)
        val other = place("second", 300)
        assertNull(guide.next(listOf(early, late), 0))
        assertEquals(place, guide.next(listOf(place, other), 1))
        assertNull(guide.next(listOf(other), 179_999))
        assertEquals(other, guide.next(listOf(place, other), 180_001))
        assertNull(guide.next(listOf(place, other), 360_001))
    }

    private fun place(id: String, eta: Int) = Place(
        id = id, name = id, position = Position(28.45, 77.02),
        description = null, distance = null, source = null, eta = eta, reaction = null,
    )
}
