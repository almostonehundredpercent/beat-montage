# Beat Montage

Give Codex your clips, a reference video and a soundtrack. Beat Montage estimates the reference's cut density, finds beats in your track, and renders a portrait montage with optional English lyric captions.

> Use $beat-montage with my clips, reference and music. Match the pace, use glass captions and check the lyrics before exporting.

The renderer creates a 1440 × 2560 master and a 720 × 1280 preview at 30 fps, with H.264 video and AAC audio. It uses only the chosen soundtrack. The VHS preset deliberately softens detail. Output dimensions do not imply native 2K detail. Use `--clean` to skip the tape look. The default composition stage works at 540 × 960.

## Install the Codex plugin

Use a Codex CLI with plugin support.

```sh
codex plugin marketplace add almostonehundredpercent/beat-montage
codex plugin add beat-montage@beat-montage-tools
```

Open a new session. The plugin bundles a skill and Python scripts. Install their dependencies in a separate Python environment as shown below, or ask Codex to do it using the bundled requirements file. For a standalone skill, copy the entire [beat-montage folder](plugins/beat-montage/skills/beat-montage) into `~/.codex/skills/` instead.

## Run directly

Install Python 3.11 or 3.12 and FFmpeg with ffprobe and libx264 on PATH. Use a fresh virtual environment. On Windows activate with `.venv\Scripts\Activate.ps1`. On macOS or Linux use `source .venv/bin/activate`. Windows is the tested platform.

```sh
git clone https://github.com/almostonehundredpercent/beat-montage.git
cd beat-montage/plugins/beat-montage/skills/beat-montage
python -m venv .venv
# Activate the environment before continuing.
python -m pip install -r requirements.txt
python scripts/edit.py --clips ./clips --reference ./reference.mp4 --audio ./track.mp3 --captions --out ./render-1
```

Use your own local files and a new output folder each run. You can pass several files after `--clips`. The audio can also come from a video. First use downloads Faster Whisper models. The Python renderer processes media locally and does not publish it. Keep timeline and report files private because they can contain file paths and lyrics.

## How lyric checks work

Before rendering captions, the script compares two Whisper models on the original audio and a third pass on a band-filtered copy. It aligns words in sequence, compares timing and confidence, and corrects likely errors. The filtered audio is used only for analysis. The passes can share mistakes, especially for music, names and slang. Check `lyrics-check.json` for uncertain cues. A clean report is no guarantee of accuracy.

- Add `--lyrics lyrics.txt` for the best chance of matching the words. Supply plain UTF-8 text in performance order, including repeats. Words without audio evidence can be skipped and flagged.
- Use `--strict` to stop before rendering if any cues are uncertain. Otherwise the script exports its best estimate.
- Use `--analyze` to write an editable timeline first. Caption entries are [start frame, exclusive end frame, word]. Edit the captions array only for wording or timing corrections. Recheck and render with `python scripts/edit.py --plan render-1/timeline.json --out render-2`. Edited caption lists and legacy plans are treated as reviewed and protected from automatic overwrites. Use only trusted local plans.
- Omit caption options for an instrumental. Try `--seconds 6` for a short test. Optional `--tag` and `--stamp` add user-specified text.

## Reference timing and transitions

Run with `--analyze` first. Compare `reference-markers.json` against the source frames and correct the estimated boundaries, including holds. Pass the reviewed file with `--markers reviewed.json` when planning again in a fresh output folder. Markers use 30 fps frames, with an exclusive end. A horizontal strip that opens, holds and releases over 15 frames looks like this.

```json
[{"start":154,"end":169,"shape":"strip","mask":{"ease":"linear","progress":[[0,0],[0.16,0.42],[0.92,0.42],[1,1]]}}]
```

Use `--masks` for diagonal reveals on unclassified multi-frame events. Use `--stepped` for classic card and caption motion. Adjust bounce per transition. Subject cutouts require manually traced polygon keys. The [skill guide](plugins/beat-montage/skills/beat-montage/SKILL.md) covers easing, masks, glow cutouts and frame checks.

The editing preset uses portrait center crops, eased transitions, and a short fade to black. It estimates timing from the reference. It cannot automatically reproduce every visual effect. Inspect generated shot choices, especially for landscape footage or short source clips.

## Layered lettering for custom renders

Version 1.2 adds [lettering.py](plugins/beat-montage/skills/beat-montage/scripts/lettering.py) for custom Python edits. The standard command still renders the original glass captions.

- Choose from 40 recognized font names in six groups. Availability depends on locally installed files. Pass a font folder to `fonts()` outside Windows. No fonts are bundled.
- Use `animate()` with `rise`, `slide`, `drift`, `lift`, `write`, `track` or `focus` inside an existing lyric cue. Apply the returned offsets when positioning the sprite.
- Choose `crystal`, `frost`, `outline` or `prism` for translucent text. Restore the foreground after drawing so a subject can cover part of the lettering.

From the skill's scripts directory, given an OpenCV BGR frame and a matching single-channel uint8 glyph mask, composite a title behind a manually traced edge like this.

```python
import lettering

clean = frame.copy()
lettering.glass(frame, glyph_mask, finish="prism")
# Replace these example points with the subject outline for each frame.
outline = [(60, 180), (88, 70), (130, 45), (166, 180)]
matte = lettering.polygon(frame.shape, outline, base=(320, 180))
frame = lettering.foreground(frame, clean, matte)
```

Run `python -m unittest discover -s tests` from the repository root for the lyric, motion, lettering and timing tests.
