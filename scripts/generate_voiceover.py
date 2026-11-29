#!/usr/bin/env python3
"""
NASH-02 Voiceover Generator
Uses Microsoft Edge TTS (id-ID-ArdiNeural, +5% rate) for deep, authoritative historical narration.
"""

import sys
import os
import asyncio
import edge_tts
import edge_tts.constants
import edge_tts.communicate

# Fix Microsoft Edge TTS 403 on cloud runners (synthesize via api.msedgeservices.com)
_NEW_WSS = (
    "wss://api.msedgeservices.com/tts/cognitiveservices/websocket/v1"
    f"?Ocp-Apim-Subscription-Key={edge_tts.constants.TRUSTED_CLIENT_TOKEN}"
)
edge_tts.constants.WSS_URL = _NEW_WSS
edge_tts.communicate.WSS_URL = _NEW_WSS

VOICE = "id-ID-ArdiNeural"
RATE = "+5%"

ENDPOINTS = [
    (
        "wss://api.msedgeservices.com/tts/cognitiveservices/websocket/v1"
        f"?Ocp-Apim-Subscription-Key={edge_tts.constants.TRUSTED_CLIENT_TOKEN}"
    ),
    (
        "wss://speech.platform.bing.com/consumer/speech/synthesize/readaloud/edge/v1"
        f"?TrustedClientToken={edge_tts.constants.TRUSTED_CLIENT_TOKEN}"
    ),
]

async def synthesize(text: str, output_path: str) -> list[dict]:
    last_err = None
    for endpoint in ENDPOINTS:
        edge_tts.constants.WSS_URL = endpoint
        setattr(edge_tts.communicate, "WSS_URL", endpoint)
        for attempt in range(3):
            try:
                communicate = edge_tts.Communicate(text, voice=VOICE, rate=RATE)
                cues = []
                with open(output_path, "wb") as f:
                    async for chunk in communicate.stream():
                        ctype = chunk.get("type")
                        if ctype == "audio" and "data" in chunk:
                            f.write(chunk["data"])
                        elif ctype == "SentenceBoundary" and "offset" in chunk and "duration" in chunk:
                            st = chunk["offset"] / 10_000_000
                            dur = chunk["duration"] / 10_000_000
                            cues.append({"start": st, "end": st + dur, "text": chunk.get("text", "")})
                print(f"[EdgeTTS] Generated voiceover: {output_path} ({os.path.getsize(output_path)} bytes, {len(cues)} sentences)")
                return cues
            except Exception as e:
                last_err = e
                await asyncio.sleep(1.0)
    raise RuntimeError(f"All TTS endpoints failed. Last error: {last_err}")

import math
import subprocess
from pathlib import Path

def _probe_duration(audio_file: str) -> float:
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(audio_file)],
        capture_output=True, text=True, check=True,
    )
    return float(res.stdout.strip())

def generate_voiceover(text: str, output_path: str) -> list[dict]:
    cues = asyncio.run(synthesize(text, output_path))
    total_dur = _probe_duration(output_path)
    # Onset-to-onset normalization prevents dropping inter-sentence pauses
    for i, cue in enumerate(cues):
        if i < len(cues) - 1:
            cue["scene_dur"] = max(cues[i + 1]["start"] - cue["start"], 1.0)
        else:
            cue["scene_dur"] = max(total_dur - cue["start"], 1.0)
    return cues

def generate_voiceover_per_beat(
    beat_texts: list[str],
    output_path: str,
    pause_sec: float = 0.28,
    fps: int = 24,
) -> tuple[list[dict], float]:
    """Synthesize each narrative beat independently, pad to exact frame multiples, and stitch losslessly."""
    if not beat_texts:
        raise ValueError("beat_texts must not be empty")

    out_p = Path(output_path)
    work_dir = out_p.parent / "_beat_tts_tmp"
    work_dir.mkdir(parents=True, exist_ok=True)

    beat_files: list[Path] = []
    raw_durs: list[float] = []
    frame_durs: list[float] = []

    for i, b_text in enumerate(beat_texts):
        b_path = work_dir / f"beat_{i:02d}.mp3"
        asyncio.run(synthesize(b_text.strip(), str(b_path)))
        raw_d = _probe_duration(str(b_path))
        tail_pad = 0.45 if i == len(beat_texts) - 1 else pause_sec
        quantized_dur = max(math.ceil((raw_d + tail_pad) * fps) / fps, 1.0)
        beat_files.append(b_path)
        raw_durs.append(raw_d)
        frame_durs.append(quantized_dur)

    # Concatenate with exact per-beat padding (whole_dur locks cumulative audio == video timeline)
    cmd = ["ffmpeg", "-y"]
    filter_parts = []
    concat_inputs = []
    for i, (bf, fd) in enumerate(zip(beat_files, frame_durs)):
        cmd.extend(["-i", str(bf)])
        filter_parts.append(f"[{i}:a]aresample=48000,apad=whole_dur={fd:.6f}[a{i}]")
        concat_inputs.append(f"[a{i}]")
    filter_complex = ";".join(filter_parts) + f";{''.join(concat_inputs)}concat=n={len(beat_files)}:v=0:a=1[aout]"
    cmd.extend([
        "-filter_complex", filter_complex,
        "-map", "[aout]",
        "-c:a", "libmp3lame",
        "-b:a", "192k",
        "-ar", "48000",
        str(out_p),
    ])
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    cues: list[dict] = []
    cursor = 0.0
    for i, (b_text, raw_d, fd) in enumerate(zip(beat_texts, raw_durs, frame_durs)):
        cues.append({
            "start": cursor,
            "end": cursor + raw_d,
            "scene_dur": fd,
            "text": b_text.strip(),
        })
        cursor += fd

    for bf in beat_files:
        bf.unlink(missing_ok=True)
    try:
        work_dir.rmdir()
    except OSError:
        pass

    actual_total = _probe_duration(str(out_p))
    print(f"[EdgeTTS Per-Beat] Stitched {len(cues)} beats -> {actual_total:.2f}s (exact sum {cursor:.2f}s)")
    return cues, actual_total

if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python generate_voiceover.py <text> <output_path>")
        sys.exit(1)
    text = sys.argv[1]
    out_path = sys.argv[2]
    generate_voiceover(text, out_path)
