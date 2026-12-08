package app.wanderer

/** Keep the guide quiet unless there is a new place five to ten minutes ahead. */
class NarrationGate {
    private val announced = mutableSetOf<String>()
    private var lastNoteAt: Long? = null

    fun next(candidates: List<Place>, now: Long): Place? {
        if (lastNoteAt?.let { now - it < 180_000 } == true) return null
        val next = candidates.firstOrNull { it.id !in announced && (it.eta ?: -1) in 300..600 }
            ?: return null
        announced += next.id
        lastNoteAt = now
        return next
    }
}
