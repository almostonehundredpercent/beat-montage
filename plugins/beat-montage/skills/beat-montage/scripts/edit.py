import argparse
import json
import os
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

import motion
import reference_timing
import cv2
import librosa
import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont
from scenedetect import ContentDetector, detect

ROOT = Path(__file__).resolve().parent

FPS = 30
WIDTH, HEIGHT = 1440, 2560
HANDLE = 22
EDIT_WIDTH, EDIT_HEIGHT = 1080, 1920
SDR = "setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709"


def binary(name):
    found = shutil.which(name)
    if found:
        return found
    packages = (
        Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
        / "Microsoft/WinGet/Packages"
    )
    for package in sorted(packages.glob("Gyan.FFmpeg*"), reverse=True):
        for executable in package.glob(f"*/bin/{name}.exe"):
            return str(executable)
    raise SystemExit(f"{name} is required.")


@lru_cache(maxsize=None)
def probe(path):
    return json.loads(
        subprocess.check_output(
            [
                binary("ffprobe"),
                "-v",
                "error",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                str(path),
            ]
        )
    )


def audio_signature(path):
    output = subprocess.check_output(
        [
            binary("ffmpeg"),
            "-v",
            "error",
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-c",
            "copy",
            "-f",
            "streamhash",
            "-hash",
            "sha256",
            "-",
        ],
        text=True,
    )
    return output.splitlines()[-1]


def ffmpeg(*args, cwd=None):
    subprocess.run(
        [
            binary("ffmpeg"),
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            *map(str, args),
        ],
        cwd=cwd,
        check=True,
    )


def rhythm(source, wave, limit):
    ffmpeg(
        "-i", source, "-map", "0:a:0", "-t", limit, "-vn", "-ac", 1, "-ar", 22050, wave
    )
    samples, rate = librosa.load(wave, sr=None)
    hop = 256
    onset = librosa.onset.onset_strength(y=samples, sr=rate, hop_length=hop)
    tempo, beat_frames = librosa.beat.beat_track(
        onset_envelope=onset,
        sr=rate,
        hop_length=hop,
        trim=False,
    )
    beats = librosa.frames_to_time(beat_frames, sr=rate, hop_length=hop)
    halves = (beats[:-1] + beats[1:]) / 2
    grid = np.sort(np.r_[beats, halves])
    return float(np.asarray(tempo).flat[0]), beats, grid


def render_shot(work, name, selection, frames, ramp, whip_in, incoming=None):
    path, start = selection
    video = next(
        stream for stream in probe(path)["streams"] if stream["codec_type"] == "video"
    )
    filters = ["setpts=PTS-STARTPTS"]
    if ramp:
        length = frames / FPS
        filters.append(
            f"setpts=if(lt(T\\,{length})\\,(1.32*T-0.32*T*T/{length})"
            f"\\,{length}+(T-{length})*0.8)/TB"
        )
    filters += [
        "fps=30",
        f"tpad=stop_mode=clone:stop_duration={max(1.2, HANDLE / FPS + .1)}",
        f"scale={EDIT_WIDTH}:{EDIT_HEIGHT}:force_original_aspect_ratio=increase:"
        "force_divisible_by=2:flags=lanczos",
        f"crop={EDIT_WIDTH}:{EDIT_HEIGHT}",
        "setsar=1",
    ]
    if video.get("color_transfer") == "arib-std-b67":
        exposure = -0.65
        filters += [
            "zscale=t=linear:npl=100",
            "format=gbrpf32le",
            "zscale=p=bt709",
            f"exposure=exposure={exposure}",
            "tonemap=hable:desat=1.5:peak=6",
            "zscale=t=bt709:m=bt709:r=tv",
        ]
    filters += ["format=yuv420p", SDR, "eq=contrast=1.035:saturation=1.015"]
    if whip_in:
        filters += [
            "zoompan=z='1+0.09*max(0,1-on/4)':x='iw*(1-1/zoom)/2':"
            f"y='ih*(1-1/zoom)/2':d=1:s={EDIT_WIDTH}x{EDIT_HEIGHT}:fps=30",
            "avgblur=sizeX=81:sizeY=1:enable='lt(n,3)'",
        ]
    ffmpeg(
        "-ss",
        f"{start / FPS:.9f}",
        "-i",
        path,
        "-vf",
        ",".join(filters),
        "-map",
        "0:v",
        "-an",
        "-frames:v",
        frames + HANDLE,
        "-c:v",
        "libx264",
        "-threads",
        3,
        "-preset",
        "ultrafast",
        "-crf",
        14,
        work / name,
    )


cv2.setNumThreads(2)


def cropfit(img, w, h, dx=0, zoom=1):
    # One scale factor for both axes, including narrow split panels.
    scale = max(w / 540, h / 960) * zoom
    x = np.clip((w - 540 * scale) / 2 + dx, w - 540 * scale, 0)
    return cv2.warpAffine(
        img,
        np.float32([[scale, 0, x], [0, scale, (h - 960 * scale) / 2]]),
        (w, h),
        borderMode=cv2.BORDER_REPLICATE,
    )


def wash(img, a):
    return cv2.addWeighted(img, 1 - a, img, 0, 255 * a)


def compose(work, jobs, raw, variants, shots=None, smooth=False):
    shots = shots or [{"fx": k} for k in [*variants, ""]]
    motion.validate(shots)
    boxes = set()
    dark = {}
    slices = set()
    flashes = set()
    pos = 0

    def read(i):
        if i >= len(jobs):
            return []
        cap = cv2.VideoCapture(str(work / raw[i]))
        frames = []
        for _ in range(jobs[i][1] + HANDLE):
            ok, f = cap.read()
            assert ok
            frames.append(cv2.resize(f, (540, 960), interpolation=cv2.INTER_AREA))
        cap.release()
        return frames

    old, oldlen = [], 0
    curr = read(0)
    cmd = [
        binary("ffmpeg"),
        "-v",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        "540x960",
        "-r",
        "30",
        "-i",
        "-",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-crf",
        "10",
        "-pix_fmt",
        "yuv420p",
        str(work / "joined.mp4"),
    ]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as writer:
        for i, (_, length, *_) in enumerate(jobs):
            nxt = read(i + 1)
            prev = variants[i - 1] if i else ""
            kind = variants[i] if nxt else ""
            lead = motion.lead(shots[i-1]) if i else 0
            for n in range(length):
                t = pos + n
                r = length - n
                f = curr[n + lead].copy()

                def panel(src, x, w, a=0, dx=0, h=518, z=1.14):
                    y = (960 - h) // 2
                    patch = cropfit(src, w, h, dx, z)
                    f[y : y + h, x : x + w] = wash(patch, a) if a else patch
                    boxes.add(t)
                    if a >= 0.7:
                        dark.setdefault(t, []).append((x, x + w))

                if prev == "A" and n < 4:
                    f = cv2.GaussianBlur(f, (0, 0), (19, 11, 6, 2)[n])
                if prev == "C" and n < 4:
                    flashes.add(t)
                    f = cv2.addWeighted(
                        f,
                        [0.58, 0, 0.5, 0.59][n],
                        np.full_like(
                            f,
                            [
                                (0, 255, 255),
                                (255, 255, 255),
                                (15, 248, 255),
                                (0, 65, 255),
                            ][n],
                        ),
                        [0.92, 1, 0.84, 0.66][n],
                        0,
                    )
                if prev == "B" and n < 15:
                    if n < 13:
                        src = f
                        f = old[oldlen + n].copy()
                        w, h = (460, 518) if n < 7 else (506, 736)
                        if smooth:
                            k = motion.ease(n / 12)
                            w, h = round(460 + 80*k), round(518 + 442*k)
                        panel(src, (540 - w) // 2, w, 0, 24, h, 1.13)
                    else:
                        f = cv2.blur(f, (91 if n == 13 else 39, 1))
                if prev == "D" and n == 0:
                    f = cv2.GaussianBlur(f, (0, 0), 1.8)
                if prev == "E":
                    if n == 0:
                        slices.add(t)
                    if n in (1, 2):
                        f = cv2.blur(f, (107 if n == 1 else 49, 1))
                    if n >= 3:
                        f = cropfit(f, 540, 960, 0, 1 + (0.064 * motion.ease((n-3)/16) if smooth else 0.004 * min(n - 3, 16)))
                if kind == "B" and r <= 12:
                    if smooth:
                        w = round(190 + 270*motion.ease((12-r)/11))
                        panel(f.copy(), (540-w)//2, w, motion.ease((5-r)/4), 0, 518, 1)
                    elif r > 6:
                        panel(f.copy(), 175, 190, 0, 0, 518, 1)
                    else:
                        panel(
                            f.copy(),
                            40,
                            460,
                            0.4 if r > 4 else 0.8 if r > 2 else 1,
                            0,
                            518,
                            1,
                        )
                if kind == "D" and r <= 10:
                    boxes.add(t)
                    x = 265 if r <= 2 else 270
                    b = nxt[10 - r][:, x:].copy()
                    if r == 9:
                        b = cv2.resize(
                            cv2.resize(b, (18, 64)),
                            (540 - x, 960),
                            interpolation=cv2.INTER_NEAREST,
                        )
                    if r >= 8:
                        b = wash(b, {10: 0.5, 9: 0.7, 8: 1}[r])
                        if r <= 9:
                            dark[t] = [(x, 540)]
                    f[:, x:] = b
                    if r == 2:
                        f = cv2.blur(f, (103, 1))
                    if r == 1:
                        f[:, :x] = wash(
                            cv2.addWeighted(f[:, :x], 0.45, nxt[9][:, :x], 0.55, 0),
                            0.55,
                        )
                        dark[t] = [(0, x)]
                if kind == "E" and r <= 21:
                    j = 21 - r
                    panel(nxt[j], 70, 184, [0.4, 0.8, 1][j] if j < 3 else 0, 47)
                    if j >= 11:
                        panel(
                            nxt[j], 286, 184, {12: 0.4, 13: 0.8, 14: 1}.get(j, 0), -48
                        )
                if kind in ("S", "O") and r <= 5:
                    if kind == "S":
                        for k in range(3):
                            panel(nxt[5 - r], 54 + 144 * k, 144, 0, (1 - k) * 66)
                    else:
                        panel(nxt[5 - r], 24, 318, 0, -34, 518, 1.32)
                if kind == "W" and r <= 2:
                    f = cv2.blur(f, (85, 1))
                if kind == "M":
                    duration = motion.lead(shots[i])
                    if r <= duration:
                        j = duration - r
                        f = motion.reveal(f, nxt[j], j/(duration-1), shots[i].get("mask", {}))
                # Only transform the picture. Caption timing and audio stay independent.
                incoming = shots[i-1].get("bounce",0) if i else 0
                outgoing = shots[i].get("bounce",0) if nxt else 0
                before = shots[i].get("bounce_before",6)
                after = shots[i-1].get("bounce_after",10) if i else 10
                pre,post = -6*r/max(1,before),10*n/max(1,after)
                zoom = max(motion.bounce_scale(post,incoming),motion.bounce_scale(pre,outgoing))
                if zoom > 1:
                    frame, strength = (post,incoming) if zoom == motion.bounce_scale(post,incoming) else (pre,outgoing)
                    f = motion.bounce(f,frame,strength)
                writer.stdin.write(f.tobytes())
            old, oldlen = curr, length + lead
            curr = nxt
            pos += length
        writer.stdin.close()
        assert writer.wait() == 0
    return flashes, boxes, dark, slices


CARD_WIDTH, CARD_HEIGHT = 540, 240


def glass_card(word, font):
    advance = [round(font.getlength(letter)) + 10 for letter in word]
    glyphs = Image.new("L", (max(1, sum(advance) + 22), 355))
    draw = ImageDraw.Draw(glyphs)
    x = 11
    for letter, step in zip(word, advance):
        draw.text((x, 6), letter, font=font, fill=255)
        x += step
    glyphs = glyphs.crop(glyphs.getbbox())
    width = glyphs.width * 1.21
    factor = 0.90 * min(
        1.0, (CARD_WIDTH - 36) / width, (CARD_HEIGHT * 0.36) / glyphs.height
    )
    size = (max(1, round(width * factor)), max(1, round(glyphs.height * factor)))
    glyphs = glyphs.resize(size, Image.Resampling.LANCZOS)
    mask = Image.new("L", (CARD_WIDTH, CARD_HEIGHT))
    mask.paste(glyphs, ((CARD_WIDTH - size[0]) // 2, (CARD_HEIGHT - size[1]) // 2))
    inner = ImageChops.subtract(mask, mask.filter(ImageFilter.MinFilter(5)))
    outer = ImageChops.subtract(mask.filter(ImageFilter.MaxFilter(5)), mask)
    art = Image.new("RGBA", mask.size)
    for dx, color in ((-2, (157, 198, 255)), (2, (255, 153, 225))):
        fringe = Image.new("RGBA", mask.size, color)
        fringe.putalpha(
            outer.filter(ImageFilter.GaussianBlur(0.7)).point(lambda x: round(x * 0.48))
        )
        art.alpha_composite(fringe, (dx, 0))
    rim = Image.new("RGBA", mask.size, (251, 248, 255))
    rim.putalpha(inner.point(lambda x: round(x * 0.82)))
    art.alpha_composite(rim)
    dots = Image.new("L", mask.size, 255)
    dot_draw = ImageDraw.Draw(dots)
    for y in range(72, CARD_HEIGHT, 7):
        for x in range(2 + (y // 7 % 2) * 3, CARD_WIDTH, 7):
            dot_draw.ellipse((x, y, x + 2, y + 2), fill=220)
    mask = ImageChops.multiply(mask, dots)
    return mask, art


def caption_stream(work, frame_count, captions, flashes, boxes, dark, slices, smooth=False):
    font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/ariblk.ttf"
    if not font_path.is_file():
        font_path = font_path.with_name("arialbd.ttf")
    font = font_for(font_path, 270, "DejaVuSans-Bold.ttf")
    path = work / "captions.mkv"
    empty = Image.new("RGBA", (CARD_WIDTH, CARD_HEIGHT * 2)).tobytes()
    command = [
        binary("ffmpeg"),
        "-v",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgba",
        "-video_size",
        f"{CARD_WIDTH}x{CARD_HEIGHT * 2}",
        "-framerate",
        str(FPS),
        "-i",
        "pipe:0",
        "-c:v",
        "ffv1",
        "-pix_fmt",
        "bgra",
        str(path),
    ]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as process:
        end = 0
        for frame in range(frame_count):
            if frame in captions:
                end, word = captions[frame]
                start = frame
                mask, art = glass_card(word, font)
                variants = {}
                for mode, color in (("glass", None), ("navy", (9, 21, 44))):
                    overlay = art
                    alpha = mask if color is None else Image.new("L", mask.size)
                    if color is not None:
                        overlay = Image.new("RGBA", mask.size, color)
                        overlay.putalpha(
                            mask.point(lambda value: 255 if value > 110 else 0)
                        )
                    for blur, radius in enumerate((0, 2.5, 5.0)):
                        packed = Image.new("RGBA", (CARD_WIDTH, CARD_HEIGHT * 2))
                        packed.paste(
                            alpha.filter(ImageFilter.GaussianBlur(radius)).convert(
                                "RGBA"
                            )
                        )
                        packed.paste(
                            overlay.filter(ImageFilter.GaussianBlur(radius)),
                            (0, CARD_HEIGHT),
                        )
                        variants[mode, blur] = packed.tobytes()
            if frame < end:
                length = end - start
                entered = min(2, (length - 1) // 2)
                blur = max(
                    0,
                    entered - (frame - start),
                    min(2, (length - 1) // 2) - (end - 1 - frame),
                )
                mode = "navy" if frame in flashes else "glass"
                data = variants[mode, blur]
                if frame in dark or frame in slices:
                    pic = np.frombuffer(data, np.uint8).reshape(480, 540, 4).copy()
                    if frame in dark:
                        ink = np.asarray(mask) > 110
                        pic[:240, :, :3] = 0
                        pic[240:, :, :3] = 250
                        pic[240:, :, 3] = ink * 255
                        for x, y in dark[frame]:
                            pic[240:, x:y, :3] = 0
                    if frame in slices:
                        for row in (110, 350):
                            pic[row : row + 10] = np.roll(
                                pic[row : row + 10], 14, axis=1
                            )
                    data = pic.tobytes()
                if smooth and frame not in dark and frame not in slices:
                    data = motion.animate_caption(data, frame-start, length)
                process.stdin.write(data)
            else:
                process.stdin.write(empty)
        process.stdin.close()
        if process.wait():
            raise subprocess.CalledProcessError(process.returncode, command)
    return path


def font_for(path, size, alt):
    for candidate in (str(path), alt, "Arial Bold.ttf", "Arial.ttf"):
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


def vhs_art(work, text, tag_text):
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    stamp_font = font_for(fonts / "OCRAEXT.TTF", 24, "DejaVuSansMono.ttf")

    draw = ImageDraw.Draw(Image.new("L", (1, 1)))
    left, top, right, bottom = draw.multiline_textbbox(
        (0, 0), text, font=stamp_font, spacing=1
    )
    stamp = Image.new("RGBA", (right - left + 4, bottom - top + 4))
    for dx, dy, color in (
        (0, 1, (20, 15, 20, 170)),
        (-1, 0, (77, 207, 243, 148)),
        (1, 0, (240, 105, 64, 155)),
        (0, 0, (255, 248, 222, 244)),
    ):
        layer = Image.new("RGBA", stamp.size)
        ImageDraw.Draw(layer).multiline_text(
            (2 - left + dx, 2 - top + dy), text, font=stamp_font, fill=color, spacing=1
        )
        stamp.alpha_composite(layer)
    stamp.save(work / "stamp.png")

    tag_font = font_for(fonts / "ariali.ttf", 39, "DejaVuSans-Oblique.ttf")

    left, top, right, bottom = draw.textbbox((0, 0), tag_text, font=tag_font)
    tag = Image.new("RGBA", (right - left + 4, bottom - top + 4))
    ImageDraw.Draw(tag).text(
        (2 - left, 2 - top), tag_text, font=tag_font, fill=(255, 255, 255, 140)
    )
    tag.save(work / "tag.png")


VHS = (
    "scale=480:854:flags=bicubic,format=yuv444p,"
    "gblur=sigma=0.55,eq=saturation=1.03:contrast=1.07:brightness=-0.009,"
    "colorbalance=rs=0.023:bs=-0.021:rm=0.016:bm=-0.015,"
    "format=yuv444p,chromashift=cbh=3:crh=-3:cbv=1:crv=-1,"
    "noise=alls=15:allf=t+u,drawgrid=w=480:h=4:t=1:c=black@0.028,"
    "drawbox=x=0:y=0:w=5:h=854:t=fill:c=black@0.96,"
    "drawbox=x=5:y=0:w=1:h=854:t=fill:c=cyan@0.45,"
    "drawbox=x=475:y=0:w=5:h=854:t=fill:c=black@0.96,"
    "drawbox=x=474:y=0:w=1:h=854:t=fill:c=red@0.36,"
    "drawbox=x=28:y=810:w=140:h=2:t=fill:c=white@0.65:enable='lt(mod(t,1.7),0.09)',"
    "drawbox=x=207:y=824:w=232:h=1:t=fill:c=white@0.75:enable='lt(mod(t+0.07,2.1),0.14)',"
    "drawbox=x=76:y=798:w=305:h=2:t=fill:c=black@0.50:enable='lt(mod(t+0.12,2.9),0.16)',"
    "drawbox=x=0:y=841:w=480:h=3:t=fill:c=white@0.40:enable='lt(mod(t+0.03,1.3),0.15)'"
)


def glass_filter(captions, total):
    calm = [
        f"between(n,{start},{end - 1})"
        for start, (end, word) in captions.items()
        if word in {"THAT", "THEN", "YEAH", "BACK"}
    ]
    is_calm = f"gt({'+'.join(calm)},0)" if calm else "0"

    def shift(amount, enable):
        x = f"clip(X+{amount}*sin(floor(Y/11)*1.7+N*0.22),0,W-1)"
        channels = ":".join(f"{plane}='{plane}({x},Y)'" for plane in ("r", "g", "b"))
        return f"geq={channels}:enable='{enable}'"

    return (
        f"[0:v]settb=1/30,setpts=N,{VHS},scale={EDIT_WIDTH}:{EDIT_HEIGHT}:flags=bicubic,"
        "setsar=1,format=yuv420p,split[video][reflection];"
        "[1:v]settb=1/30,setpts=N,split[alpha_input][rim_input];"
        f"[alpha_input]crop={CARD_WIDTH}:{CARD_HEIGHT}:0:0,format=gray,scale=1080:480[mask];"
        f"[rim_input]crop={CARD_WIDTH}:{CARD_HEIGHT}:0:{CARD_HEIGHT},"
        "scale=1080:480[rim];"
        "[reflection]scale=405:720,crop=360:160:31:280,hflip,"
        f"format=gbrp,{shift(4.8, f'not({is_calm})')},{shift(1.3, is_calm)},"
        "gblur=sigma=0.85,format=yuv444p,"
        "eq=brightness=0.095:saturation=0.8,"
        "drawbox=x=0:y=0:w=360:h=160:t=fill:c=0xE5C7FF@0.48,scale=1080:480[frost];"
        "[frost][mask]alphamerge[glass];"
        "[video][glass]overlay=(W-w)/2:(H-h)/2[filled];"
        "[filled][rim]overlay=(W-w)/2:(H-h)/2[captioned];"
        "[2:v]scale=2*iw:2*ih:flags=neighbor[stamp];"
        "[captioned][stamp]overlay=106:H-h-265[dated];"
        "[dated][3:v]overlay=(W-w)/2:H-h-42,tpad=stop_mode=clone:stop=2,"
        f"trim=end_frame={total},settb=1/30,setpts=N,fade=t=out:s={total - 24}:n=23,scale={WIDTH}:{HEIGHT}:flags=lanczos[v]"
    )


def plan(args):
    ref = args.reference.resolve()
    music = args.audio.resolve()
    files = []
    for entry in args.clips:
        for p in sorted(entry.iterdir()) if entry.is_dir() else [entry]:
            p = p.resolve()
            if p.suffix.lower() in {
                ".mov",
                ".mp4",
                ".mkv",
                ".webm",
                ".avi",
                ".m4v",
            } and p not in [ref, music, *files]:
                files.append(p)
    duration = float(
        next(s for s in probe(music)["streams"] if s["codec_type"] == "audio").get(
            "duration", probe(music)["format"]["duration"]
        )
    )
    seconds = min(duration, args.seconds or duration)
    total = round(seconds * FPS)
    with TemporaryDirectory() as d:
        wave = Path(d) / "track.wav"
        bpm, beats, _ = rhythm(music, wave, seconds)
        captions = []
    scenes = detect(str(ref), ContentDetector(threshold=27, min_scene_len=3))
    refdur = float(probe(ref)["format"]["duration"])
    cuts = [a.seconds for a, b in scenes][1:]

    grid = sorted(set(round(b * FPS) for b in beats if 0 < b * FPS < total))
    if len(grid) < 2:
        grid = list(range(0, total, 23))
    if args.markers:
        markers = json.loads(args.markers.read_text(encoding="utf-8-sig"))
    else:
        markers = reference_timing.measure(ref,cuts)
    events = reference_timing.boundaries(markers,round(refdur*FPS),total)
    bounds = [0]+[e["end"] for e in events]+[total]
    sizes = {p: round(float(probe(p)["format"]["duration"]) * FPS) for p in files}
    cursor = {p: 0 for p in files}
    shots = []
    last = None
    for i,(a,b) in enumerate(zip(bounds,bounds[1:])):
        n = b-a
        style = reference_timing.settings(events[i],args.masks,args.stepped) if i<len(events) else dict(fx="",bounce=0)
        extra = motion.lead(shots[-1]) if shots else 0
        need = n + extra
        pool = [p for p in files if sizes[p] >= need and p != last] or [
            p for p in files if sizes[p] >= need
        ]
        if not pool:
            raise ValueError(
                f"Need a longer source for frame {a}, or shorten that shot"
            )
        p = min(pool, key=lambda p: (cursor[p] + need > sizes[p], cursor[p] / sizes[p]))
        start = cursor[p] if cursor[p] + need <= sizes[p] else 0
        shots.append(
            dict(
                file=str(p),
                offset=start,
                frames=n,
                **style,
                reused=cursor[p] + need > sizes[p],
            )
        )
        cursor[p] = start + need
        last = p
    return dict(
        audio=str(music),
        reference=str(ref),
        bpm=bpm,
        beats=grid,
        reference_cuts=cuts,
        reference_markers=markers,
        timing_source="manual" if args.markers else "estimated",
        shots=shots,
        captions=captions,
        tag=args.tag,
        stamp=args.stamp,
        vhs=not args.clean,
        smooth=not args.stepped,
    )


def main():
    parser = argparse.ArgumentParser()
    for k in ["reference", "audio", "out", "plan"]:
        parser.add_argument("--" + k, type=Path)
    parser.add_argument("--clips", nargs="+", type=Path)
    parser.add_argument("--seconds", type=float)
    parser.add_argument("--tag", default="")
    parser.add_argument("--stamp", default="")
    for k in ["clean", "captions", "analyze"]:
        parser.add_argument("--" + k, action="store_true")
    parser.add_argument("--lyrics", type=Path, help="UTF-8 words in performance order")
    parser.add_argument(
        "--strict", action="store_true", help="Stop on uncertain lyrics"
    )
    parser.add_argument("--markers",type=Path,help="Reviewed reference transitions in 30 fps frames")
    parser.add_argument("--masks", action="store_true", help="Use diagonal reveals for unclassified multi-frame reference transitions")
    parser.add_argument("--stepped", action="store_true", help="Use classic stepped cards and captions in new plans")
    args = parser.parse_args()
    if not args.out or not (
        args.plan or (args.reference and args.audio and args.clips)
    ):
        parser.error("Supply --out plus --plan or --reference --audio --clips")
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    cfg = (
        json.loads(args.plan.read_text(encoding="utf-8-sig"))
        if args.plan
        else plan(args)
    )
    if (out / "timeline.json").exists():
        parser.error("Choose a new output folder")
    motion.validate(cfg["shots"])
    if "reference_markers" in cfg:
        (out / "reference-markers.json").write_text(json.dumps(cfg["reference_markers"],indent=2),encoding="utf8")
        if cfg.get("timing_source")=="estimated":
            print("Review estimated reference markers against the footage. Use --markers to replan.")
    flags = []
    reviewed = False
    if args.plan and not args.lyrics and cfg["captions"]:
        # Preserve manual edits to generated timelines and pre-verifier projects.
        reviewed = cfg.get("verified_captions") != cfg["captions"] or cfg.get(
            "reviewed", False
        )
    if args.lyrics or args.captions or cfg["captions"] or args.strict:
        from lyrics import verify

        frames = sum(x["frames"] for x in cfg["shots"])
        with TemporaryDirectory() as tmp:
            track = Path(tmp) / "check.wav"
            ffmpeg(
                "-i",
                cfg["audio"],
                "-map",
                "0:a:0",
                "-t",
                frames / FPS,
                "-ac",
                1,
                "-ar",
                16000,
                track,
            )
            samples = librosa.load(track, sr=16000)[0]
        if args.lyrics:
            cfg["lyrics"] = args.lyrics.read_text(encoding="utf-8-sig")
        cfg["captions"], report = verify(
            samples, frames, cfg["captions"], cfg.get("lyrics"), reviewed
        )
        cfg["verified_captions"] = cfg["captions"]
        cfg["reviewed"] = reviewed
        flags = report["uncertain"]
        (out / "lyrics-check.json").write_text(
            json.dumps(report, indent=2), encoding="utf8"
        )
        print("Caption check:", len(cfg["captions"]), "words,", len(flags), "uncertain")
    with (out / "timeline.json").open("x", encoding="utf8") as fp:
        json.dump(cfg, fp, indent=2)
    print(len(cfg["shots"]), "shots", cfg["bpm"], "BPM", flush=True)
    if args.analyze:
        return
    if args.strict and flags:
        raise SystemExit("Uncertain lyrics. See lyrics-check.json before export.")
    global VHS, HANDLE
    if not cfg["vhs"]:
        VHS = "null"
    HANDLE = max(36, 13 + max(motion.lead(x) for x in cfg["shots"]))
    source = Path(cfg["audio"])
    jobs = [((Path(x["file"]), x["offset"]), x["frames"]) for x in cfg["shots"]]
    variants = [x["fx"] for x in cfg["shots"][:-1]]
    total = sum(n for _, n in jobs)
    captions = {a: (b, w) for a, b, w in cfg["captions"]}
    with TemporaryDirectory(dir=out) as d:
        work = Path(d)
        raw_names = []
        pos = 0
        for i, (sel, length, *_) in enumerate(jobs):
            prev = variants[i - 1] if i else ""
            kind = variants[i] if i < len(variants) else ""
            name = f"raw-{i:03d}.mp4"
            print(pos, length, kind, flush=True)
            render_shot(work, name, sel, length, kind == "R", prev == "W")
            raw_names.append(name)
            pos += length
        smooth = cfg.get("smooth", False)
        effects = compose(work, jobs, raw_names, variants, cfg["shots"], smooth)
        overlays = caption_stream(work, total, captions, *effects, smooth)
        names = ["joined.mp4"]
        vhs_art(work, cfg["stamp"], cfg["tag"])
        (work / "list.txt").write_text(
            "".join(f"file '{name}'\n" for name in names), encoding="ascii"
        )
        silent = work / "picture.mp4"
        result = work / "montage-2k.mp4"
        ffmpeg(
            "-reinit_filter",
            0,
            "-f",
            "concat",
            "-safe",
            0,
            "-i",
            "list.txt",
            "-i",
            overlays,
            "-i",
            "stamp.png",
            "-i",
            "tag.png",
            "-filter_complex_threads",
            2,
            "-filter_complex",
            glass_filter(captions, total),
            "-map",
            "[v]",
            "-an",
            "-frames:v",
            total,
            "-r",
            FPS,
            "-fps_mode",
            "cfr",
            "-c:v",
            "libx264",
            "-profile:v",
            "baseline",
            "-level:v",
            "5.0",
            "-tag:v",
            "avc1",
            "-preset",
            "veryfast",
            "-crf",
            13,
            "-maxrate",
            "50M",
            "-bufsize",
            "75M",
            "-g",
            "60",
            "-bf",
            0,
            "-pix_fmt",
            "yuv420p",
            "-color_range",
            "tv",
            "-colorspace",
            "bt709",
            "-color_trc",
            "bt709",
            "-color_primaries",
            "bt709",
            "-movflags",
            "+faststart",
            silent,
            cwd=work,
        )

        ffmpeg(
            "-i",
            silent,
            "-i",
            source,
            "-map",
            "0:v",
            "-map",
            "1:a:0",
            "-t",
            total / FPS,
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "256k",
            "-ac",
            2,
            "-ar",
            48000,
            "-movflags",
            "+faststart",
            result,
        )
        video = next(
            stream
            for stream in probe(result)["streams"]
            if stream["codec_type"] == "video"
        )
        assert (video["width"], video["height"], int(video["nb_frames"])) == (
            WIDTH,
            HEIGHT,
            total,
        )
        preview = work / "montage-preview.mp4"
        ffmpeg(
            "-i",
            result,
            "-map",
            "0:v:0",
            "-map",
            "0:a:0",
            "-vf",
            "scale=720:1280:flags=lanczos,setsar=1",
            "-c:v",
            "libx264",
            "-profile:v",
            "baseline",
            "-level:v",
            "3.1",
            "-crf",
            "19",
            "-maxrate",
            "7M",
            "-bufsize",
            "14M",
            "-bf",
            0,
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            preview,
        )

        assert audio_signature(result) == audio_signature(preview)
        for path in (result, preview):
            ffmpeg("-xerror", "-i", path, "-f", "null", "-")
            path.rename(out / path.name)


if __name__ == "__main__":
    main()
