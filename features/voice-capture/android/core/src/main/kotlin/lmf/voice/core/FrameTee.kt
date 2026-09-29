package lmf.voice.core

import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicLong

/**
 * One audio input, several consumers (FR-021). Android allows one capture client per input,
 * so the file writer and the live feed must share this.
 *
 * The writer is privileged: it runs on the capture thread and sees every frame, in order. If it
 * is slow, capture waits for it. Every other consumer gets a bounded queue and loses frames when
 * it falls behind, never slowing the writer.
 */
class FrameTee(private val writer: (ShortArray) -> Unit) {
    private val subscribers = CopyOnWriteArrayList<LossySubscriber>()
    @Volatile private var closed = false

    fun subscribe(capacity: Int): LossySubscriber {
        require(capacity > 0) { "capacity must be positive" }
        return LossySubscriber(capacity).also { subscribers += it }
    }

    fun unsubscribe(sub: LossySubscriber) {
        subscribers -= sub
        sub.clear()
    }

    /**
     * Copy for the subscribers first, then hand the original to the writer, so a writer that
     * reuses its buffer can't change what the live feed shows.
     *
     * After [close], frames are dropped silently: Off closes the tee from another thread while
     * the capture loop may still hold one more frame, and throwing there would kill capture.
     */
    fun push(frame: ShortArray) {
        if (closed) return
        val copy = if (subscribers.isEmpty()) null else frame.copyOf()
        writer(frame)
        if (copy != null) for (sub in subscribers) sub.offer(copy)
    }

    /**
     * Stop the stream. Subscribers are emptied, so nothing captured before Off can still be
     * displayed after it (SC-009): Off is provable by construction.
     */
    fun close() {
        closed = true
        for (sub in subscribers) sub.clear()
        subscribers.clear()
    }
}

class LossySubscriber internal constructor(capacity: Int) {
    private val queue = ArrayBlockingQueue<ShortArray>(capacity)
    private val droppedCount = AtomicLong()

    /** Frames this subscriber lost because it fell behind. */
    val dropped: Long get() = droppedCount.get()

    internal fun offer(frame: ShortArray) {
        if (!queue.offer(frame)) droppedCount.incrementAndGet()
    }

    internal fun clear() = queue.clear()

    /** The next frame, or null if none is waiting. Never blocks. */
    fun poll(): ShortArray? = queue.poll()
}
