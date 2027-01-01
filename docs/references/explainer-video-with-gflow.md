# Building Explainer Videos with Glasscage & `gflow` (CLI / MCP)

Instead of treating a launch video as a one-off marketing artifact, you can
produce **repeatable, scriptable product explainer videos directly inside
Glasscage** using [`gflow-cli`](gflow.md) (CLI or MCP), headless Chromium
(Playwright), HTML/CSS cards, and `ffmpeg`.

This is the exact workflow used to build the standalone Glasscage and Glasstap
launch videos:

- **AI B-roll (`gflow video t2v`)** for short, text-free conceptual shots (never ask Veo to render terminal text or UI labels).
- **Real UI captures** (Playwright screen recording + VHS terminal GIFs + authentic screenshots) for everything technical.
- **Per-scene voiceover (`gflow voice tts`)** so every cut locks precisely to its spoken line, with zero audio drift.
- **Procedural ambient underscore + sidechain ducking** (`ffmpeg` / Python stdlib) — 100% offline, zero copyright or licensing risk.
- **Collision-free burned-in captions + `.srt` sidecar** (`.ass` styles that place captions at the top when a lower-third card is visible, and at the bottom otherwise).

## Prerequisites

- Glasscage running with `gflow` enabled (see [`docs/references/gflow.md`](gflow.md)):
  ```bash
  gcage gflow status
  gcage gflow login          # Sign in once via noVNC (:7900) if using Veo credits
  gcage gflow credits        # Check available Flow credits (free TTS uses 0)
  ```
- Inside the container: `ffmpeg`, `ffprobe`, and Python 3 (already installed).
- On the host (optional, for HTML title cards & UI recordings): Playwright with Chromium.

> **Tip (MCP vs. CLI):** Every `gflow` subcommand below is also exposed over
> `gflow`'s Streamable HTTP MCP server (`gcage gflow mcp`), so coding agents
> running inside Glasscage can script the entire pipeline automatically.

## 1. Write Per-Beat, Newbie-Friendly Narration

Split the script into **5–7 short beats** (one scene per beat, ~8–14 seconds
each). Keep wording plain, active, and concrete:

- Spell acronyms clearly if TTS rushes them (for example `C.D.P., M.C.P., and the command line`).
- Keep **one product per video** so viewers never confuse sibling projects.
- Save each beat as `/scratchpad/gflow/output/<project>/beats/b1.txt` … `b6.txt`.

## 2. Synthesize Passionate Voiceover (0 Flow Credits)

List available voices and pick one whose tone fits your video (for example,
`en-US-GuyNeural` is tagged *Passion* in Edge TTS):

```bash
gcage exec "gflow voice tts \
  --text-file /scratchpad/gflow/output/my-video/beats/b1.txt \
  --out-file  /scratchpad/gflow/output/my-video/beats/b1.mp3 \
  --provider edge \
  --voice en-US-GuyNeural \
  --rate '+9%' \
  --pitch '+2Hz'"
```

*(Other supported providers: `--provider gemini --voice Charon`, or
`--provider elevenlabs --max-credits <N>`.)*

Generating **one MP3 per beat** lets you measure exact durations with `ffprobe`
and tweak a single sentence later without re-rendering your AI B-roll.

## 3. Generate Text-Free Conceptual B-Roll (10 Credits per Clip)

Always include `"strictly no readable text, no letters, no watermark"` in Veo
prompts, and set `--max-credits` as a hard spend cap:

```bash
gcage gflow cli video t2v \
  "Cinematic macro studio shot in a dark obsidian lab: a curved clear glass containment chamber holding glowing emerald telemetry streams, separated from a solid titanium vault outside. Smooth dolly-in, shallow depth of field, photorealistic, strictly no readable text, no letters, no watermark." \
  --aspect 16:9 \
  --model veo-lite \
  --out-dir /scratchpad/gflow/output/my-video \
  --max-credits 100 \
  --json
```

> **Note:** On some Google Flow cohorts, `veo-lite` rejects an explicit
> `--duration` flag pre-submit (zero credits charged). Omit `--duration` to
> accept Flow's default 8-second clip length and scale smoothly with `setpts` in
> `ffmpeg`.

## 4. Capture Real Product Footage & HTML Overlay Cards

- **Terminal footage:** Record clean, read-only CLI demos with [VHS](https://github.com/charmbracelet/vhs) (see [`docs/demo/README.md`](../demo/README.md)).
- **Web UI footage:** Use Playwright `record_video_dir` at `1280x720` to drive real tabs, buttons, and keyboard shortcuts cleanly.
- **Crisp cards & transparent lower-thirds:** Render HTML/CSS templates at `1280x720` via Playwright (`omit_background=True` for overlays, `omit_background=False` for end cards). Never rely on AI video models for sharp SVG logos, install commands, or URLs.

## 5. Synthesize a Royalty-Free Ambient Music Bed

You can generate a warm, stereo, chord-based ambient pad using only Python's
standard library (`math`, `struct`, `wave`) — zero external downloads and zero
copyright claims — then duck it automatically beneath the voiceover with
`ffmpeg`'s `sidechaincompress`:

```bash
ffmpeg -y -i video-voice.mp4 -i ambient-bed.wav \
  -filter_complex "
    [1:a]atrim=0:71,asetpts=PTS-STARTPTS,volume=0.20,afade=t=in:st=0:d=1.8,afade=t=out:st=68:d=3.0[bg];
    [0:a]asplit=2[vo_sc][vo_mix];
    [bg][vo_sc]sidechaincompress=threshold=0.04:ratio=4:attack=60:release=450[bg_d];
    [vo_mix][bg_d]amix=inputs=2:normalize=0:dropout_transition=2,alimiter=limit=0.95[aout]
  " \
  -map 0:v -map "[aout]" -c:v copy -c:a aac -b:a 192k video-music.mp4
```

## 6. Add Collision-Free Captions (`.srt` + Burned-In `.ass`)

You can burn quick subtitles directly with `gflow video captions` (no Flow
credits):

```bash
gcage exec "gflow video captions \
  /scratchpad/gflow/output/my-video/video-music.mp4 \
  --srt /scratchpad/gflow/output/my-video/captions.srt \
  --out-file /scratchpad/gflow/output/my-video/final-captioned.mp4"
```

When scenes mix **bottom lower-thirds** and **top header bars**, convert your
`.srt` cues into an `.ass` file with two styles (`Alignment=8` top, `Alignment=2`
bottom) so captions never collide with on-screen UI or titles, then burn them
in with `-vf "ass=captions.ass"`.

## Hygiene Checklist Before Publishing

- Confirm no tokens, emails, private hostnames, or local paths appear in CLI
  captures or screenshots.
- Keep raw renders and intermediate MP4s under `/scratchpad/gflow/output/`
  (host-visible, never committed to git).
- Run `python3 -B scripts/check-repo-hygiene.py` before committing any new
  documentation or tape files.
