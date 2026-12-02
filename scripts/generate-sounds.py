#!/usr/bin/env python3
"""Generate Agent Sentinel 48kHz 16-bit stereo chime WAV assets."""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

SAMPLE_RATE = 48_000
CHANNELS = 2
SAMPLE_WIDTH = 2
OUTPUT_DIR = Path(__file__).resolve().parent.parent / "assets" / "sounds"


def _render_notes(
    duration_sec: float,
    notes: list[tuple[float, float, float, float]],
    *,
    master_gain: float = 0.55,
) -> bytes:
    """Render harmonic chime notes: (start_sec, freq_hz, decay_rate, amp)."""
    total_frames = int(SAMPLE_RATE * duration_sec)
    buf = bytearray(total_frames * CHANNELS * SAMPLE_WIDTH)
    attack_secs = 0.008

    for i in range(total_frames):
        t = i / SAMPLE_RATE
        sample_l = 0.0
        sample_r = 0.0

        for idx, (start, freq, decay, amp) in enumerate(notes):
            if t < start:
                continue
            dt = t - start
            attack = min(1.0, dt / attack_secs)
            env = attack * math.exp(-decay * dt)

            # Warm crystal marimba/bell overtones
            wave_val = (
                1.00 * math.sin(2.0 * math.pi * freq * dt)
                + 0.28 * math.sin(2.0 * math.pi * (freq * 2.0) * dt) * math.exp(-3.0 * dt)
                + 0.09 * math.sin(2.0 * math.pi * (freq * 3.0) * dt) * math.exp(-6.0 * dt)
            )
            pan = -0.12 if idx % 2 == 0 else 0.12
            val = wave_val * env * amp
            sample_l += val * (1.0 - max(0.0, pan))
            sample_r += val * (1.0 + min(0.0, pan))

        # Smooth tail fade-out over the last 25ms
        tail_remain = duration_sec - t
        if tail_remain < 0.025:
            fade = max(0.0, tail_remain / 0.025)
            sample_l *= fade
            sample_r *= fade

        clamped_l = max(-0.98, min(0.98, sample_l * master_gain))
        clamped_r = max(-0.98, min(0.98, sample_r * master_gain))
        struct.pack_into(
            "<hh",
            buf,
            i * 4,
            int(clamped_l * 32767),
            int(clamped_r * 32767),
        )

    return bytes(buf)


def _write_wav(path: Path, pcm: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(SAMPLE_WIDTH)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm)


def main() -> None:
    # 1. Task completion: warm ascending C6 -> G6 crystal marimba chime (~0.38s)
    complete_pcm = _render_notes(
        0.38,
        [
            (0.00, 1046.50, 10.5, 0.72),  # C6
            (0.09, 1567.98, 9.0, 0.85),   # G6
        ],
    )
    _write_wav(OUTPUT_DIR / "agent-sentinel-complete.wav", complete_pcm)

    # 2. Approval / question attention: crisp A5 -> E6 -> A6 gentle bell (~0.45s)
    attention_pcm = _render_notes(
        0.45,
        [
            (0.00, 880.00, 9.5, 0.68),    # A5
            (0.09, 1318.51, 8.5, 0.76),   # E6
            (0.18, 1760.00, 7.5, 0.65),   # A6 shimmer
        ],
    )
    _write_wav(OUTPUT_DIR / "agent-sentinel-attention.wav", attention_pcm)

    # 3. Error / failure: calm descending E5 -> B4 dual-tone (~0.36s)
    error_pcm = _render_notes(
        0.36,
        [
            (0.00, 659.25, 10.0, 0.72),   # E5
            (0.11, 493.88, 9.0, 0.78),    # B4
        ],
    )
    _write_wav(OUTPUT_DIR / "agent-sentinel-error.wav", error_pcm)

    for fname in (
        "agent-sentinel-complete.wav",
        "agent-sentinel-attention.wav",
        "agent-sentinel-error.wav",
    ):
        fpath = OUTPUT_DIR / fname
        print(f"Generated {fpath} ({fpath.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
