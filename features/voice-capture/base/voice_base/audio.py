"""Opus in, 16 kHz mono float32 out. PyAV directly, because faster-whisper 1.2.1's own file
loading breaks on PyAV 19 (seen 2026-09-29)."""
import av
import numpy as np


def decode_16k_mono(path) -> np.ndarray:
    resampler = av.AudioResampler(format="flt", layout="mono", rate=16000)
    chunks = []
    with av.open(str(path)) as container:
        for frame in container.decode(audio=0):
            chunks.extend(f.to_ndarray().reshape(-1) for f in resampler.resample(frame))
    chunks.extend(f.to_ndarray().reshape(-1) for f in resampler.resample(None))
    return np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
