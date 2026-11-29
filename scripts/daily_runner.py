#!/usr/bin/env python3
"""
NASH-02 Daily Short Orchestrator & Auto-Publisher
Executed autonomously by GitHub Actions Cron every Monday-Saturday.
Renders the daily short and distributes it across YouTube Shorts, TikTok, and Instagram.
"""

import os
import sys
import json
import subprocess
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent

KEYWORD_MAP = {
    "kavaleri": ["cavalry", "horse"],
    "kuda": ["horse", "cavalry"],
    "baji": ["wedge"],
    "segitiga": ["wedge"],
    "darius": ["darius"],
    "kaisar": ["darius", "emperor", "leader"],
    "aleksander": ["alexander", "leader"],
    "bucephalus": ["horse", "leader", "mounting"],
    "celah": ["wedge", "clash", "gap"],
    "sayap": ["wing", "flank"],
    "menukik": ["attack", "attacking", "clash"],
    "menusuk": ["attack", "attacking", "clash"],
    "pasukan": ["infantry", "phalangites", "phalanx", "army"],
    "tempur": ["clash", "battle", "fighting"],
    "kepanikan": ["fleeing", "retreat", "flee"],
    "meremukkan": ["fleeing", "clash", "attack"],
    "kereta": ["chariot"],
    "tanah": ["plain", "plains", "laborers"],
    "panah": ["archers", "peltasts"],
    "obor": ["campfires", "dawn"],
    "pelajaran": ["leader", "commander", "tablet"],
    "epaminondas": ["epaminondas", "general"],
    "sparta": ["sparta", "phalanx", "hoplite"],
    "kapal": ["fireship", "ship", "naval", "harbor"],
    "perahu": ["ship", "naval"],
    "api": ["fireship", "fire", "burning", "flame"],
    "kamikaze": ["fireship", "rams", "ship"],
    "fenisia": ["phoenician", "fireship"],
    "tyre": ["tyre"],
    "jembatan": ["causeway", "mole", "workers"],
    "tanggul": ["causeway", "mole", "stone_mole"],
    "menara": ["siege_tower", "tower", "catapult"],
    "laut": ["waves", "naval", "ship", "water", "sea"],
    "ombak": ["waves", "water"],
    "belerang": ["fireship", "shipwrights"],
    "minyak": ["fireship", "kuali"],
    "kuali": ["fireship"],
    "pelaut": ["phoenician", "naval", "marines", "divers"],
    "roboh": ["destroyed", "demolishing", "breach"],
    "hancur": ["destroyed", "breach", "demolishing"],
    "batu": ["stone", "boulder", "causeway"],
    "benteng": ["fortress", "wall", "sea_walls"],
    "dinding": ["wall", "sea_walls", "breach"],
    "katapel": ["catapult", "artillery"],
    "meriam": ["artillery", "ballista"],
}

def resolve_beats_and_images(images_dir: Path, packet: dict) -> tuple[list[str], list[Path]]:
    """
    Resolve 1-to-1 narrative beat texts and explicit visual image paths.
    Supports unified `beats: [{text, image}, ...]` as well as `spoken_text` + `scene_images`.
    Rejects missing files or consecutive duplicate visuals.
    """
    import re
    available = {f.name: f for f in images_dir.glob("*.jpg") if "thumb" not in f.name.lower()}
    if not available:
        raise FileNotFoundError(f"No valid images found in {images_dir}")

    beats = packet.get("beats")
    if isinstance(beats, list) and len(beats) > 0:
        beat_texts = [str(b["text"]).strip() for b in beats if str(b.get("text", "")).strip()]
        image_names = [str(b["image"]).strip() for b in beats if str(b.get("image", "")).strip()]
    else:
        raw_text = (packet.get("spoken_text") or packet.get("script") or "").strip()
        beat_texts = [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw_text) if s.strip()]
        image_names = list(packet.get("scene_images") or [])

    if not beat_texts or not image_names:
        raise ValueError(
            f"CRITICAL: Missing beat texts ({len(beat_texts)}) or scene_images ({len(image_names)}) "
            f"in packet '{packet.get('title')}'."
        )
    if len(beat_texts) != len(image_names):
        raise ValueError(
            f"CRITICAL 1-to-1 MISMATCH in '{packet.get('title')}': "
            f"{len(beat_texts)} sentences/beats vs {len(image_names)} images."
        )

    resolved: list[Path] = []
    for item in image_names:
        p = images_dir / item
        if p.exists():
            resolved.append(p)
            continue
        # Fallback for legacy ellipsis filenames if exact normalized match wasn't migrated yet
        if "…" in item or "\u2026" in item:
            item_clean = item.lower().replace("…", "").replace(".jpg", "").strip()
            tokens = [t for t in item_clean.split("_") if t and not t.isdigit() and len(t) > 2]
            best_match, best_score = None, 0
            for fn, fpath in sorted(available.items()):
                score = sum(1 for t in tokens if t in fn.lower())
                if score > best_score:
                    best_score = score
                    best_match = fpath
            if best_match and best_score >= max(2, len(tokens) // 2):
                resolved.append(best_match)
                continue
        raise FileNotFoundError(
            f"Declared scene image '{item}' not found in {images_dir} for packet '{packet.get('title')}'"
        )

    for i in range(1, len(resolved)):
        if resolved[i].name == resolved[i - 1].name:
            raise ValueError(
                f"Consecutive duplicate scene image '{resolved[i].name}' at beat {i}/{i+1} "
                f"in packet '{packet.get('title')}'"
            )

    return beat_texts, resolved

def run_daily_pipeline(target_day: str | None = None, target_week: int | None = None, dry_run: bool = False):
    import datetime
    print("=" * 60)
    print("  NASH-02 AUTONOMOUS DAILY SHORTS PIPELINE")
    print("=" * 60)
    
    state_file = ROOT_DIR / "state" / "campaign_state.json"
    with open(state_file, "r", encoding="utf-8") as f:
        state = json.load(f)
        
    week_num = target_week or state.get("active_week", 1)
    
    # Dynamic Calendar Mapping (Rule 33 in Thematic Content Factory)
    days_order = ["senin", "selasa", "rabu", "kamis", "jumat", "sabtu"]
    days_map = {0: "senin", 1: "selasa", 2: "rabu", 3: "kamis", 4: "jumat", 5: "sabtu"}
    
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    now_wib = now_utc + datetime.timedelta(hours=7)
    cur_weekday = now_wib.weekday()
    
    if target_day:
        day_name = target_day.lower()
        short_idx = (days_order.index(day_name) + 1) if day_name in days_order else 1
    else:
        published_days = set()
        hist_p = ROOT_DIR / "state" / "publish_history.json"
        if hist_p.exists():
            try:
                for entry in json.loads(hist_p.read_text(encoding="utf-8")):
                    if entry.get("type") == "short" and entry.get("week") == week_num:
                        d_val = str(entry.get("day", "")).lower().strip()
                        if d_val:
                            published_days.add(d_val)
            except Exception:
                pass

        if cur_weekday in days_map and days_map[cur_weekday] not in published_days:
            day_name = days_map[cur_weekday]
            short_idx = cur_weekday + 1
        else:
            # Sunday or calendar weekday already published: pick next unpublished day in active week
            next_d = state.get("next_short_day", "senin").lower()
            if next_d in days_order and next_d not in published_days:
                day_name = next_d
            else:
                day_name = next((d for d in days_order if d not in published_days), next_d)
            short_idx = (days_order.index(day_name) + 1) if day_name in days_order else state.get("next_short_index", 1)
    
    week_dir = ROOT_DIR / "curriculum" / f"week_{week_num:03d}"
    short_packet_file = week_dir / f"short_{short_idx:02d}_{day_name}.json"
    
    if not short_packet_file.exists():
        # Fallback search by day
        found = list(week_dir.glob(f"short_*_{day_name}.json"))
        if found:
            short_packet_file = found[0]
        else:
            raise FileNotFoundError(f"Packet not found for week {week_num}, day {day_name}: {short_packet_file}")
            
    print(f"Loading packet: {short_packet_file.name}")
    with open(short_packet_file, "r", encoding="utf-8") as f:
        packet = json.load(f)
        
    title = packet["title"]
    images_dir = week_dir / "images"

    # 1. Resolve 1-to-1 Beat Texts & Explicit Visuals BEFORE TTS
    beat_texts, selected_imgs = resolve_beats_and_images(images_dir, packet)
    spoken_text = packet.get("spoken_text") or " ".join(beat_texts)

    # Check parent long form link
    long_form_file = week_dir / "long_form.json"
    long_url = None
    if long_form_file.exists():
        with open(long_form_file, "r", encoding="utf-8") as f:
            lf_data = json.load(f)
            long_url = lf_data.get("published_youtube_url")
            
    temp_dir = ROOT_DIR / "temp_render"
    temp_dir.mkdir(parents=True, exist_ok=True)
    
    voice_path = temp_dir / f"voice_{day_name}.mp3"
    ass_path = temp_dir / f"subs_{day_name}.ass"
    output_video = temp_dir / f"short_{day_name}_1080x1920.mp4"
    bgm_path = ROOT_DIR / "assets" / "audio" / "The Weight of the Shield.mp3"
    
    # 2. Generate Per-Beat Synchronized Voiceover (Zero Timing Drift)
    print(f"\n[1/4] Generating Per-Beat Voiceover (EdgeTTS ArdiNeural, {len(beat_texts)} beats)...")
    from generate_voiceover import generate_voiceover_per_beat
    sentence_cues, duration = generate_voiceover_per_beat(beat_texts, str(voice_path), pause_sec=0.28, fps=24)
    print(f"Voiceover duration: {duration:.2f}s ({len(sentence_cues)} synced beats)")
    
    # 3. Generate Subtitles locked to exact per-beat timings
    print(f"\n[2/4] Generating Kinetic ASS Subtitles...")
    from generate_subtitles import create_ass_subtitles
    create_ass_subtitles(spoken_text, duration, str(ass_path), sentence_cues=sentence_cues)
    
    # 4. Record Images & Build Frame-Locked Scene List (100% 1-to-1 Beat Parity)
    state_key = f"used_images_week_{week_num:03d}"
    used_images_this_week = set(state.get(state_key, []))
    for img in selected_imgs:
        used_images_this_week.add(img.name)
    state[state_key] = sorted(list(used_images_this_week))
    
    scenes = []
    for i, cue in enumerate(sentence_cues):
        img_p = selected_imgs[i]
        dur = float(cue["scene_dur"])
        scenes.append({
            "image": str(img_p),
            "duration": dur,
            "zoom": "in" if i % 2 == 0 else "out"
        })
        print(f"  Scene {i+1}: {img_p.name} ({cue['start']:.2f}s->{cue['start']+dur:.2f}s, {dur:.2f}s) -> {cue['text'][:40]}...")
        
    # 4. Render Modern Multi-Scene Short Video
    print(f"\n[3/4] Rendering Modern Multi-Scene 1080x1920 Video...")
    from render_short import render_multiscene_short
    render_multiscene_short(
        scenes=scenes,
        voice_audio_path=str(voice_path),
        bgm_audio_path=str(bgm_path),
        ass_subtitle_path=str(ass_path),
        output_video_path=str(output_video)
    )
    
    # Verify rendered video integrity with ffprobe (Rule 53)
    if not output_video.exists() or output_video.stat().st_size < 100_000:
        raise RuntimeError(f"Rendered video missing or empty: {output_video}")
    check_res = subprocess.run([
        "ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(output_video)
    ], capture_output=True, text=True)
    if check_res.returncode != 0 or not check_res.stdout.strip():
        raise RuntimeError(f"Rendered video corrupted (moov atom missing or unreadable): {output_video}")
    rendered_dur = float(check_res.stdout.strip())
    print(f"[Verification] Master video verified: {rendered_dur:.2f}s, {output_video.stat().st_size / (1024*1024):.2f} MB")

    qc_script = Path(__file__).resolve().parent / "pre_publish_qc.py"
    if not qc_script.exists():
        qc_script = Path(r"c:\Users\K4G3\social-fleet-assets\.agents\scripts\pre_publish_qc.py")
    if qc_script.exists():
        qc_res = subprocess.run([sys.executable, str(qc_script), "--video", str(output_video), "--mode", "shorts", "--min-width", "1080"], capture_output=True, text=True)
        print(qc_res.stdout)
        if qc_res.returncode != 0:
            raise RuntimeError(f"Pre-Publish QC Gate rejected short: {qc_res.stdout}")
    
    # 5. Publish
    if dry_run:
        print("\n[Dry Run] Skipping publishing step.")
        return
        
    print(f"\n[4/4] Publishing Across All Platforms...")
    from publish_short import publish_short
    desc = f"{spoken_text}\n\nAnalisis taktik sejarah lengkap di channel YouTube @nashtaktik!"
    pub_res = publish_short(str(output_video), title, desc, long_url)
    
    # Update State
    next_idx = short_idx + 1
    days_order = ["senin", "selasa", "rabu", "kamis", "jumat", "sabtu"]
    try:
        cur_d_idx = days_order.index(day_name)
        next_d = days_order[(cur_d_idx + 1) % len(days_order)]
    except ValueError:
        next_d = "senin"
        
    state["next_short_index"] = next_idx
    state["next_short_day"] = next_d
    state["total_shorts_published"] = state.get("total_shorts_published", 0) + 1
    state["last_updated"] = time.strftime("%Y-%m-%dT%H:%M:%SZ")
    
    with open(state_file, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
        
    # Append History
    history_file = ROOT_DIR / "state" / "publish_history.json"
    history = []
    if history_file.exists():
        with open(history_file, "r", encoding="utf-8") as f:
            history = json.load(f)
            
    history.append({
        "type": "short",
        "week": week_num,
        "short_number": short_idx,
        "day": day_name.capitalize(),
        "title": title,
        "images_used": [img.name for img in selected_imgs],
        "published_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "platforms": pub_res
    })
    with open(history_file, "w", encoding="utf-8") as f:
        json.dump(history, f, indent=2)
        
    print("\n" + "=" * 60)
    print("  DAILY SHORT PRODUCTION & PUBLISHING COMPLETED!")
    print("=" * 60)

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--day", help="Target day (senin-sabtu)")
    parser.add_argument("--week", type=int, help="Target week (1-26)")
    parser.add_argument("--dry-run", action="store_true", help="Render without publishing")
    args = parser.parse_args()
    
    run_daily_pipeline(args.day, args.week, args.dry_run)
