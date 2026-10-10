package lmf.voice.core

/** What an audio input is, as far as pinning is concerned. The app maps wired and USB headsets to EXTERNAL. */
enum class InputKind { BUILT_IN, EXTERNAL, OTHER }

/** How many frames may arrive before the phone has said which input it is recording from. */
const val ROUTE_GRACE_FRAMES = 10

/** What the per-frame route check decided. Anything but [ALLOWED] stops capture. */
enum class FrameRoute {
    ALLOWED,
    /** The phone is recording from an input other than the one capture was pinned to. */
    OTHER_INPUT,
    /** The phone never reported a route within [ROUTE_GRACE_FRAMES]: fail closed. */
    NEVER_CONFIRMED,
    /** A route was reported earlier and has since gone. */
    ROUTE_LOST,
}

/**
 * Whether a frame may be kept, checked before every frame is written (SC-007). Android silently
 * reroutes a live recording when a mic is unplugged, so this is what enforces FR-018's "stop
 * capture before any frame from a different input is written". [routedId] is the input the
 * phone says it is recording from now, if it says; [framesSoFar] counts the frames before this
 * one; [routeSeen] is whether any earlier frame had a reported route.
 */
fun frameRoute(pinnedId: Int, routedId: Int?, framesSoFar: Int, routeSeen: Boolean): FrameRoute = when {
    routedId == pinnedId -> FrameRoute.ALLOWED
    routedId != null -> FrameRoute.OTHER_INPUT
    routeSeen -> FrameRoute.ROUTE_LOST
    framesSoFar < ROUTE_GRACE_FRAMES -> FrameRoute.ALLOWED
    else -> FrameRoute.NEVER_CONFIRMED
}
