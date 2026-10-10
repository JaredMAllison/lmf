package lmf.voice.core

/** What an audio input is, as far as routing is concerned. The app maps wired and USB headsets to EXTERNAL. */
enum class InputKind { BUILT_IN, EXTERNAL, OTHER }

/**
 * Whether audio arriving on [routed] may be recorded, given what capture was pinned to: an
 * external input when [pinnedExternal], the built-in mic otherwise. Anything else, including
 * [InputKind.OTHER], is refused. Checked again on every reroute: Android silently reroutes a
 * live recording when a mic is unplugged, so this is what enforces FR-018's "stop capture
 * before any frame from a different input is written".
 */
fun routeAllowed(pinnedExternal: Boolean, routed: InputKind): Boolean =
    routed == if (pinnedExternal) InputKind.EXTERNAL else InputKind.BUILT_IN
