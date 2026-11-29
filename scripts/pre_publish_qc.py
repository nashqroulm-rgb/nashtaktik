#!/usr/bin/env python3
"""
Pre-Publish Automated Media Quality Control Gate (Zero-Slop Fleet Validator)
Validates rendered MP4 & metadata before any remote upload is allowed.
Usage:
  python pre_publish_qc.py --video path/to/video.mp4 [--packet path/to/packet.json] [--mode shorts|long] [--max-dur 58.0]
"""

import argparse
import json
import os
import re
import subprocess
import sys

BANNED_OPENERS = [
    r"^\s*(?:[-•*]\s*)?Dunia\s+(?:teknologi|kecerdasan\s+buatan|AI)\b",
    r"^\s*(?:[-•*]\s*)?Di\s+era\s+digital\b",
    r"^\s*(?:[-•*]\s*)?Pernah(?:kah)?\s+(?:kamu|Anda|tidak|merasa|bingung)\b",
    r"^\s*(?:[-•*]\s*)?Inilah\s+(?:tiga|empat|lima|\d+)\b",
]
LEAK_PATTERNS = [
    r"Open\s+A\.I\.",
    r"M\.I\.T\.",
    r"A\.I\.\.",
    r"\\n",
    r"□",
    r"GEMBERI",
]

def run_ffprobe(video_path):
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "stream=codec_type,codec_name,width,height,channels,sample_rate,bit_rate:format=duration,size",
        "-of", "json", video_path
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return json.loads(res.stdout)

def run_volumedetect(video_path):
    res = subprocess.run(
        ["ffmpeg", "-i", video_path, "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True
    )
    mean_v, max_v = None, None
    for line in res.stderr.splitlines():
        if "mean_volume:" in line:
            m = re.search(r"mean_volume:\s*([-\d.]+)\s*dB", line)
            if m:
                mean_v = float(m.group(1))
        elif "max_volume:" in line:
            m = re.search(r"max_volume:\s*([-\d.]+)\s*dB", line)
            if m:
                max_v = float(m.group(1))
    return mean_v, max_v

def run_silencedetect(video_path):
    res = subprocess.run(
        ["ffmpeg", "-i", video_path, "-af", "silencedetect=noise=-45dB:d=1.0", "-f", "null", "-"],
        capture_output=True, text=True
    )
    silences = []
    for line in res.stderr.splitlines():
        m = re.search(r"silence_duration:\s*([\d.]+)", line)
        if m:
            silences.append(float(m.group(1)))
    return silences

def validate(video_path, packet_path=None, mode="shorts", max_dur=58.0, min_width=720):
    errors = []
    warnings = []

    if not os.path.exists(video_path):
        return False, [f"Video missing: {video_path}"], []

    size_bytes = os.path.getsize(video_path)
    if size_bytes < 100_000:
        errors.append(f"File size suspiciously small: {size_bytes} bytes")

    meta = run_ffprobe(video_path)
    streams = meta.get("streams", [])
    fmt = meta.get("format", {})
    duration = float(fmt.get("duration") or 0)

    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    if not v_stream:
        errors.append("Missing video stream")
    else:
        w, h = int(v_stream.get("width") or 0), int(v_stream.get("height") or 0)
        if mode == "shorts":
            if w < min_width or h <= w:
                errors.append(f"Invalid vertical Shorts resolution: {w}x{h} (require vertical w>={min_width})")
            if duration > max_dur:
                errors.append(f"Shorts duration {duration:.2f}s exceeds YT Shorts cap {max_dur}s")
            elif duration < 15.0:
                errors.append(f"Shorts duration too short: {duration:.2f}s")
        else:
            if w < 1280 or w <= h:
                errors.append(f"Invalid landscape resolution: {w}x{h}")

    if not a_stream:
        errors.append("Missing audio stream")
    else:
        ch = int(a_stream.get("channels") or 0)
        sr = int(a_stream.get("sample_rate") or 0)
        if ch < 2:
            errors.append(f"Audio is mono ({ch}ch); stereo (2ch) required")
        if sr < 44100:
            errors.append(f"Audio sample_rate too low: {sr} Hz")

    mean_v, max_v = run_volumedetect(video_path)
    if mean_v is None:
        errors.append("Could not measure audio volume via volumedetect")
    else:
        if mean_v < -19.0 or mean_v > -11.0:
            errors.append(f"Mean volume {mean_v:.1f} dB outside acceptable range [-19.0, -11.0] dB")
        if max_v is not None and max_v > -0.3:
            warnings.append(f"Peak volume high ({max_v:.1f} dB), risk of clipping")

    silences = run_silencedetect(video_path)
    long_silences = [s for s in silences if s > 1.2]
    if long_silences:
        errors.append(f"Detected extended silence >1.2s: {long_silences}")

    if packet_path and os.path.exists(packet_path):
        with open(packet_path, "r", encoding="utf-8") as f:
            pkt_raw = f.read()
        pkt = json.loads(pkt_raw)
        script = (
            pkt.get("verbatim_script_master", {}).get("full_spoken_text_id")
            or pkt.get("script_text")
            or pkt.get("script")
            or ""
        )
        for pat in BANNED_OPENERS:
            if re.search(pat, script, re.I):
                errors.append(f"Packet uses banned generic opener ({pat})")
        for pat in LEAK_PATTERNS:
            if pat == r"\\n":
                # Check parsed text values (in JSON serialization newlines are escaped as \n)
                text_blobs = [script, pkt.get("title", ""), pkt.get("metadata", {}).get("caption", ""), pkt.get("social_fleet_distribution_metadata", {}).get("caption", "")]
                if any("\\n" in str(b) for b in text_blobs):
                    errors.append(f"Packet contains literal backslash-n leak ({pat})")
            elif re.search(pat, pkt_raw):
                errors.append(f"Packet contains forbidden artifact/leak ({pat})")

    report = {
        "video": video_path,
        "size_mb": round(size_bytes / (1024 * 1024), 2),
        "duration_s": round(duration, 2),
        "video_res": f"{v_stream.get('width')}x{v_stream.get('height')}" if v_stream else None,
        "audio_ch": a_stream.get("channels") if a_stream else None,
        "audio_sr": a_stream.get("sample_rate") if a_stream else None,
        "mean_volume_db": mean_v,
        "max_volume_db": max_v,
        "silences_gt1s": silences,
        "passed": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
    }
    return len(errors) == 0, errors, warnings, report

def main():
    p = argparse.ArgumentParser(description="Social Fleet Pre-Publish Media QC Gate")
    p.add_argument("--video", required=True)
    p.add_argument("--packet", default=None)
    p.add_argument("--mode", choices=["shorts", "long"], default="shorts")
    p.add_argument("--max-dur", type=float, default=58.5)
    p.add_argument("--min-width", type=int, default=720)
    args = p.parse_args()

    res = validate(args.video, args.packet, args.mode, args.max_dur, args.min_width)
    ok, errors, warnings, report = res
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if not ok:
        sys.exit(1)

if __name__ == "__main__":
    main()
