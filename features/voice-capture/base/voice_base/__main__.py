"""Run the base: the HTTP server plus the transcription worker thread.

Configuration is environment only (instance config, not code):
    VOICE_BASE_DATA        data root (audio, transcripts, errors, liveness)
    VOICE_BASE_TOKEN_FILE  file holding the bearer token
    VOICE_BASE_PORT        default 7840
    VOICE_BASE_MODEL       default small
    VOICE_BASE_POLL_S      seconds between transcription passes, default 30
"""
import os
import sys
import threading
import time
from pathlib import Path

from .server import make_server, now_ms
from .store import SegmentStore
from .worker import WhisperTranscriber, WorkerStatus, worker_pass


def main() -> int:
    store = SegmentStore(Path(os.environ["VOICE_BASE_DATA"]))
    store.sweep_temp()
    for sid in store.recover_attempts():
        print(f"voice-base: {sid} crashed the last run; recorded as an error", flush=True)
    token = Path(os.environ["VOICE_BASE_TOKEN_FILE"]).read_text().strip()
    status = WorkerStatus()
    server = make_server(store, token, port=int(os.environ.get("VOICE_BASE_PORT", "7840")), status=status)
    transcriber = WhisperTranscriber(os.environ.get("VOICE_BASE_MODEL", "small"))
    poll = float(os.environ.get("VOICE_BASE_POLL_S", "30"))

    def work():
        while True:
            worker_pass(store, transcriber, now_ms, status)
            time.sleep(poll)

    threading.Thread(target=work, daemon=True, name="transcriber").start()
    print(f"voice-base listening on :{server.server_address[1]}", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
