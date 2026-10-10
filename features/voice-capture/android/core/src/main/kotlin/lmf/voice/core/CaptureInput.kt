package lmf.voice.core

/** An audio input, as far as consent is concerned. */
enum class InputKind { BUILT_IN, WIRED_HEADSET, OTHER }

/*
 * Until plan 5 lets the operator declare a mic, capture records only from a wired headset.
 * The household consented to the throat mic, which plugs into a 3.5 mm jack as one, and not
 * to the phone's own mic (2026-09-30). So with no headset there is nothing to record from:
 * refuse, never fall back to the built-in mic.
 */

/** The index of the input to record from, or null to refuse. */
fun consentedInput(inputs: List<InputKind>): Int? =
    inputs.indexOfFirst(::mayRecordFrom).takeIf { it >= 0 }

/** Whether audio arriving from this input may be recorded; checked again on every reroute. */
fun mayRecordFrom(kind: InputKind): Boolean = kind == InputKind.WIRED_HEADSET
