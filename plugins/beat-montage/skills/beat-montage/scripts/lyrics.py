"""Cross-check English caption cues against the selected audio at 30 fps."""

import re
from collections import Counter
from statistics import median


def key(word):
    return re.sub(r"[^a-z0-9]", "", word.casefold())


def align(left, right):
    """Monotone alignment. Nearby repeated words must use distinct evidence."""
    costs = list(range(len(right) + 1))
    trace = []
    for i, (a, end, word, *_) in enumerate(left, 1):
        row = [i]
        steps = bytearray([1])
        for j, (b, stop, candidate, *_) in enumerate(right, 1):
            dt = (abs(a - b) + abs(end - stop)) / 2 if a is not None else 0
            miss = 0 if key(word) == key(candidate) else 1.25
            choices = (
                costs[j - 1] + miss + dt / 10 if dt <= 24 else float("inf"),
                costs[j] + 1,
                row[-1] + 1,
            )
            step = min(range(3), key=choices.__getitem__)
            steps.append(step)
            row.append(choices[step])
        costs = row
        trace.append(steps)
    i, j = len(left), len(right)
    matches = {}
    while i and j:
        step = trace[i - 1][j]
        if not step:
            matches[i - 1] = right[j - 1]
        i -= step != 2
        j -= step != 1
    return matches


def reconcile(draft, passes, total, supplied=False, reviewed=False):
    maps = [align(draft, p) for p in passes]
    cues, flags = [], []
    for i, original in enumerate(draft):
        start, end, word = original[:3]
        evidence = [m[i] for m in maps if i in m]
        if reviewed:
            if sum(key(x[2]) == key(word) for x in evidence) < 2:
                flags.append(
                    [start, word, "reviewed wording disagrees with audio models"]
                )
            if not 0 <= start < end <= total or (cues and start < cues[-1][1]):
                raise ValueError("Review overlapping or out-of-range caption frames")
            cues.append([start, end, word])
            continue
        if not evidence:
            flags.append([start, word, "no acoustic match"])
            continue
        votes = Counter(key(x[2]) for x in evidence)
        winner, count = votes.most_common(1)[0]
        support = [x for x in evidence if key(x[2]) == winner]
        best = max(support, key=lambda x: x[3])
        # Prefer a clearly stronger reading in a three-way tie.
        strongest = max(evidence, key=lambda x: x[3])
        if count == 1 and strongest[3] >= 0.8 and strongest[3] - best[3] > 0.22:
            best = strongest
            support = [best]
            if not supplied:
                word = best[2]
        if not supplied and count >= 2 and best[3] >= 0.65:
            word = best[2]
        elif key(word) in votes:
            support = [x for x in evidence if key(x[2]) == key(word)]
        elif start is None:
            support = evidence
        if votes[key(word)] < 2 or max(x[3] for x in support) < 0.5:
            flags.append(
                [start if start is not None else best[0], word, "uncertain wording"]
            )
        a = round(median(x[0] for x in support))
        b = round(median(x[1] for x in support))
        if start is not None and (len(support) < 2 or abs(a - start) <= 2):
            a, b = start, end
        a = max(0, a)
        b = min(total, max(a + 3, b))
        if a >= b or (cues and a <= cues[-1][0]):
            flags.append([a, word, "timing conflict"])
            continue
        if cues:
            cues[-1][1] = min(cues[-1][1], a)
        cue = [a, b, word]
        cues.append(cue)
    return cues, flags


def verify(samples, total, draft, lyrics=None, reviewed=False):
    import numpy as np
    from faster_whisper import WhisperModel
    from scipy.signal import butter, sosfilt

    def decode(model, audio, prompt=None):
        segments, _ = model.transcribe(
            audio,
            language="en",
            beam_size=5,
            temperature=0,
            word_timestamps=True,
            condition_on_previous_text=False,
            initial_prompt=prompt,
        )
        rows = []
        for segment in segments:
            for w in segment.words or []:
                token = w.word.strip().strip('.,!?:;"').upper()
                if key(token):
                    rows.append(
                        [
                            round(w.start * 30),
                            round(w.end * 30),
                            token,
                            float(w.probability),
                        ]
                    )
        return rows

    def load(name):
        return WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=6)

    model = load("small.en")
    first = decode(model, samples)
    second = decode(load("base"), samples)
    filtered = sosfilt(
        butter(3, [155, 6500], btype="bandpass", fs=16000, output="sos"), samples
    )
    filtered = (filtered / max(0.01, np.max(np.abs(filtered)))).astype(np.float32)
    third = decode(model, filtered, lyrics[:500] if lyrics else None)
    passes = [first, second, third]
    if lyrics and not reviewed:
        draft = [
            [None, None, w.upper()]
            for w in re.findall(r"['’]?[a-zA-Z0-9]+(?:['’][a-zA-Z0-9]+)*", lyrics)
        ]
    elif not draft:
        draft = [w[:3] for w in first] or [w[:3] for w in max(passes, key=len)]
    cues, flags = reconcile(draft, passes, total, bool(lyrics), reviewed)
    if reviewed and not cues:
        raise ValueError("Empty review")
    if not cues:
        raise ValueError(
            "No lyrics aligned. Check the audio or choose a caption-free edit."
        )
    return cues, dict(
        draft=draft,
        corrected=cues,
        uncertain=flags,
        passes=dict(original=first, base=second, filtered=third),
    )
