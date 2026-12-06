"""Cut and encode the recorded scenes into one MP4.

Only the waits while the simulated user 'thinks' (text model + TTS) are trimmed. Any stretch with app or Gemini
activity (events, agent audio) is kept as recorded, so reply times in the video are real.

    python edit.py out.mp4 bill scam tamil scheme operator
"""
import base64, json, subprocess, sys, wave
from pathlib import Path

import imageio_ffmpeg
import numpy as np

HERE = Path(__file__).resolve().parent
NARRATION = {
    "intro": "Meet Sahayak: a voice helper for banking and government schemes. Everything you'll see is the working prototype, with real Gemini Live replies.",
    "bill": "Scene one. Paying a bill by voice, in a noisy market.",
    "scam": "Scene two. A fake call from the bank, in Tamil.",
    "tamil": "Scene three. The same app, in Tamil.",
    "scheme": "Scene four. Applying for PM-KISAN, just by talking.",
    "scheme3": "Scene three. Applying for PM-KISAN, just by talking.",
    "operator": "Every application and scam alert reaches a human operator.",
    "intro2": "Meet Sahayak: a voice helper for banking and government schemes, running on Gemini Live.",
    "outro2": "PINs never reach the model, and scams are stopped before money moves.",
    "outro": "PINs never reach the model, and scams are stopped before money moves. Next, we test with screen-reader users and real market noise.",
}


def narration(cid):
    """Narrator voice for title cards (Gemini TTS), cached on disk."""
    f = HERE / "assets" / f"narr_{cid}.wav"
    if not f.exists():
        from dotenv import load_dotenv
        from google import genai
        from google.genai import types
        load_dotenv(HERE.parent.parent / "backend" / ".env")
        c = genai.Client(location="us-central1")
        r = c.models.generate_content(
            model="gemini-2.5-flash-tts", contents=f"Read this as a warm, clear product-demo narrator, at a brisk pace: {NARRATION[cid]}",
            config=types.GenerateContentConfig(response_modalities=["AUDIO"], speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Aoede")))))
        with wave.open(str(f), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000)
            w.writeframes(r.candidates[0].content.parts[0].inline_data.data)
    with wave.open(str(f)) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    idx = np.where(np.abs(x) > 0.02)[0]
    if len(idx):
        x = x[idx[0]:idx[-1] + 2400]
    return up(x, 24000)
SR = 48000
FPS = 30
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()


def up(x, sr_in):
    n = int(len(x) * SR / sr_in)
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


def pcm(b64):
    return np.frombuffer(base64.b64decode(b64), dtype=np.int16).astype(np.float32) / 32768


def subtract(a, b, holes):
    """Interval [a,b] minus a list of intervals -> list of pieces."""
    pieces = [(a, b)]
    for h0, h1 in holes:
        nxt = []
        for p0, p1 in pieces:
            if h1 <= p0 or h0 >= p1:
                nxt.append((p0, p1))
            else:
                if h0 > p0:
                    nxt.append((p0, h0))
                if h1 < p1:
                    nxt.append((h1, p1))
        pieces = nxt
    return pieces


SHORT = False
TWO = False  # 1-2 minute cut: no per-scene narration, more labelled fast-forwards
RENUM = {}  # scene key -> new scene number (short cut without Tamil)


def nid(cid):
    if TWO and cid in ("intro", "outro"):
        return cid + "2"
    return "scheme3" if (cid == "scheme" and RENUM.get("scheme") == 3) else cid


def scene(key):
    r = json.loads((HERE / "rec" / key / "rec.json").read_text())
    frames = [(t, str(HERE / "rec" / key / n)) for t, n in r["frames"]]
    t0 = frames[0][0]
    t1 = frames[-1][0] + 0.4
    log = r["log"]

    # ---- agent playback, as the app's playback worklet does it (queue, flushed on 'interrupted')
    placements = []  # [start, samples(24k)]
    playhead = 0.0
    stream = sorted([(t, "a", b) for t, b in r["audio"]] +
                    [(o["t"] / 1000, "i", None) for o in log if o["k"] == "ev" and o["ev"]["type"] == "interrupted"])
    for t, kind, b in stream:
        if kind == "a":
            x = pcm(b)
            s = max(playhead, t + 0.04)
            placements.append([s, x])
            playhead = s + len(x) / 24000
        else:
            keep = []
            for s, x in placements:
                if s >= t:
                    continue
                e = s + len(x) / 24000
                if e > t:
                    x = x[: int((t - s) * 24000)]
                keep.append([s, x])
            placements = keep
            playhead = min(playhead, t)
    busy = [(s - 0.2, s + len(x) / 24000 + 0.6) for s, x in placements]
    light = ("transcript", "transcript_final", "turn_complete") if SHORT else ()
    busy += [(o["t"] / 1000 - 0.3, o["t"] / 1000 + 2.2) for o in log
             if o["k"] in ("sent",) or (o["k"] == "ev" and o["ev"]["type"] not in ("usage",) + light)]
    busy += [(o["t"] / 1000 - 0.2, o["t"] / 1000 + 0.6) for o in log if o["k"] == "ev" and o["ev"]["type"] in light]

    cuts = []
    if SHORT:
        ends = sorted(s_ + len(x) / 24000 for s_, x in placements)
        for o in log:
            if o["k"] == "speak_start":
                S_ = o["t"] / 1000
                prev = [e for e in ends if e < S_]
                lead = 0.2 if TWO else 0.7
                if prev and S_ - prev[-1] > lead + 0.2:
                    for p0, p1 in subtract(prev[-1] + lead, S_ - 0.1, busy):
                        if p1 - p0 > 0.3:
                            cuts.append((p0, p1))
    for a, b in r["gaps"]:
        for p0, p1 in subtract(a, b, busy):
            if p1 - p0 > 0.4:
                cuts.append((p0, p1))
    ffs = []  # labelled fast-forwards (short cut only): (source_start, source_end)
    if SHORT and key != "operator":
        # end the scene when the user starts the closing thank-you
        starts_ = [o["t"] / 1000 for o in log if o["k"] == "speak_start"]
        if starts_:
            t1 = min(t1, starts_[-1] - 0.3)
        # long agent turns: keep the start and the end, fast-forward the middle
        runs = []
        for s_, x in sorted(placements, key=lambda p: p[0]):
            e_ = s_ + len(x) / 24000
            if runs and s_ - runs[-1][1] < 0.4:
                runs[-1][1] = max(runs[-1][1], e_)
            else:
                runs.append([s_, e_])
        for a_, b_ in runs:
            if TWO and b_ - a_ > 3.2:
                ffs.append((a_ + 1.5, b_ - 0.6))
            elif b_ - a_ > 4.5:
                ffs.append((a_ + 2.0, b_ - 1.0))
        # scheme: a rejected early submit led to a second full read-back; skip from the first "send it" to the second
        if key == "scheme":
            errs = [o["t"] / 1000 for o in log if o["k"] == "ev" and o["ev"]["type"] == "tool"
                    and o["ev"]["name"] == "submit_application" and o["ev"]["status"] == "error"]
            if errs:
                before = [t for t in starts_ if t < errs[0]]
                after = [t for t in starts_ if t > errs[0]]
                if before and after:
                    ffs = [f for f in ffs if not (before[-1] - 0.3 <= f[0] <= after[0] - 0.3)]
                    ffs.append((before[-1] - 0.3, after[0] - 0.3))
        if TWO:
            def agent_after(t):
                return next((a_ for a_, b_ in runs if a_ > t), None)
            S = starts_
            if key == "scheme" and len(S) >= 4 and agent_after(S[1]):
                ffs = [f for f in ffs if not (S[1] - 0.3 <= f[0] < S[3] - 0.3)]
                ffs.append((S[1] - 0.3, agent_after(S[1]) - 0.2))           # tax / job questions
                ffs.append((agent_after(S[1]) + 4.0, S[3] - 0.3))           # gender + start form, up to the photo
        # waiting for the photo to be read
        ir = [o["t"] / 1000 for o in log if o["k"] == "ev" and o["ev"]["type"] == "image_received"]
        dr = [o["t"] / 1000 for o in log if o["k"] == "ev" and o["ev"]["type"] == "document_read"]
        if ir and dr and dr[0] - ir[0] > 3:
            ffs.append((ir[0] + 1.2, dr[0] - 0.8))
    # skip the repeated greeting (in the short cut: in every scene); the greeting bubble stays visible on screen
    if key in ("scam", "tamil", "scheme") or (SHORT and key == "bill"):
        ready = [o["t"] / 1000 for o in log if o["k"] == "ev" and o["ev"]["type"] == "ready"]
        first = [o["t"] / 1000 for o in log if o["k"] == "speak_start"]
        if ready and first and first[0] - 1.2 > ready[0] + 0.3:
            cuts = [c for c in cuts if c[1] <= ready[0] + 0.3 or c[0] >= first[0] - 1.2]
            cuts.append((ready[0] + 0.3, first[0] - 1.2))
    if TWO and key != "operator":
        # skip the app connecting (between the scene card and the session being ready)
        cards = [o for o in log if o["k"] == "card" and o.get("id") == key]
        ready = [o["t"] / 1000 for o in log if o["k"] == "ev" and o["ev"]["type"] == "ready"]
        if cards and ready:
            cend = cards[0]["t"] / 1000 + cards[0].get("secs", 0) + 0.3
            if ready[0] + 0.3 > cend:
                cuts.append((cend - 0.3, ready[0] + 0.3))  # includes the card's fade-out
    if TWO:
        for o in log:
            if o["k"] == "card" and o.get("id") == "intro":
                c0 = o["t"] / 1000
                cuts.append((c0 + 0.8 + len(narration("intro2")) / SR + 0.25, c0 + o.get("secs", 0) + 0.3))
    if SHORT:
        # title cards: hold only until the narration ends
        for o in log:
            if o["k"] == "card" and o.get("id") in NARRATION and o["id"] not in ("intro", "outro"):
                c0 = o["t"] / 1000
                nend = c0 + 0.5 + len(narration(nid(o["id"]))) / SR + 0.25
                if TWO:
                    nend = c0 + 1.7
                    cuts.append((c0 - 0.05, c0 + 0.5))   # no fade-in: only fully visible card frames
                cend = c0 + o.get("secs", 0) + 0.3
                if cend - nend > 0.3:
                    cuts.append((nend, cend))
        if key == "operator":
            cs = {o["id"]: o["t"] / 1000 for o in log if o["k"] == "card"}
            c1, c2 = cs["operator"], cs["outro"]
            if TWO:
                cuts.append((c1 - 0.5, c1 + 18.0))                          # straight to the approval (the banner explains)
                t1 = min(t1, c2 + 0.5 + len(narration("outro2")) / SR + 0.1)
            else:
                cuts.append((c1 + 4.5 + 0.6 + 2.2, c1 + 4.5 + 0.6 + 4.5))   # shorter look at the overview
                cuts.append((c1 + 11.4, c1 + 18.3))                           # skip scrolling down and back up
            t1 = min(t1, c2 + 9.0)
    ffs = [f for f in ffs if f[1] - f[0] >= (2.0 if TWO else 2.5)]
    plain_cuts = list(cuts)  # pauses, waits and card trims (no badge)
    cuts += ffs
    cuts.sort()
    keep = subtract(t0, t1, cuts)
    print(f"{key}: recorded {t1 - t0:.1f}s, trimmed {sum(b - a for a, b in cuts):.1f}s -> {sum(b - a for a, b in keep):.1f}s")

    # ---- audio in source time
    n = int((t1 - t0) * SR) + SR
    agent = np.zeros(n, np.float32)
    for s, x in placements:
        y = up(x, 24000)
        i = int((s - t0) * SR)
        if 0 <= i < n:
            agent[i:i + len(y)] += y[: n - i]
    user = np.zeros(n, np.float32)
    starts = [o for o in log if o["k"] == "speak_start"]
    for o, sp in zip(starts, r["speech"]):
        y = up(pcm(sp["b64"]), 24000)
        i = int((o["t"] / 1000 - t0) * SR)
        user[i:i + len(y)] += y[: n - i]
    noise = np.zeros(n, np.float32)
    ns = [o for o in log if o["k"] == "noise_start"]
    if ns:
        with wave.open(str(HERE / "assets/market_noise.wav")) as w:
            nz = up(np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768, w.getframerate())
        i = int((ns[0]["t"] / 1000 - t0) * SR)
        reps = int(np.ceil((n - i) / len(nz)))
        noise[i:] = np.tile(nz, reps)[: n - i] * ns[0]["gain"]
    # levels: agent voice a bit louder than the user's mic signal; the mic signal (voice + noise) as heard
    def rms(x):
        v = x[np.abs(x) > 1e-3]
        return float(np.sqrt(np.mean(v ** 2))) if len(v) else 1.0
    ag = 0.16 / rms(agent) if agent.any() else 1
    ug = 0.13 / rms(user) if user.any() else 1
    mix = agent * ag + (user + noise) * ug
    for o in log:
        if o["k"] == "card" and o.get("id") in NARRATION:
            if TWO and o["id"] not in ("intro", "outro"):
                continue
            y = narration(nid(o["id"]))
            y = y * (0.16 / (np.sqrt(np.mean(y[np.abs(y) > 1e-3] ** 2)) + 1e-9))
            i = int((o["t"] / 1000 - t0 + 0.5) * SR)
            if o["id"] == "intro":
                i = int((o["t"] / 1000 - t0 + 0.8) * SR)
            mix[i:i + len(y)] += y[: max(0, len(mix) - i)]
            print(f"  narration {o['id']}: {len(y) / SR:.1f}s for a {o.get('secs', 0):.1f}s card")

    # ---- apply cuts (short crossfades)
    out_audio, segs = [], []
    fade = int(0.02 * SR)
    for a, b in keep:
        seg = mix[int((a - t0) * SR): int((b - t0) * SR)].copy()
        if len(seg) > 2 * fade:
            seg[:fade] *= np.linspace(0, 1, fade)
            seg[-fade:] *= np.linspace(1, 0, fade)
        out_audio.append(seg)
        segs.append((a, b))
    audio = np.concatenate(out_audio)
    # badge every hole in the timeline that contains a fast-forward; label it with the full time skipped
    def measure(iv):
        iv = sorted(iv)
        tot, cur = 0.0, None
        for x0, x1 in iv:
            if cur and x0 <= cur[1]:
                cur[1] = max(cur[1], x1)
            else:
                if cur:
                    tot += cur[1] - cur[0]
                cur = [x0, x1]
        return tot + (cur[1] - cur[0] if cur else 0.0)

    marks = []
    acc = 0.0
    for i, (a, b) in enumerate(segs):
        if i > 0:
            pb = segs[i - 1][1]
            pieces = []
            for f0, f1 in ffs:
                for q0, q1 in subtract(max(f0, pb), min(f1, a), plain_cuts):
                    if q1 > q0:
                        pieces.append((q0, q1))
            d = measure(pieces)
            if d >= 1.0:
                marks.append((acc, d))
        acc += b - a

    # ---- video frames on the output timeline
    vids = []
    fi = 0
    total = len(audio) / SR
    for k in range(int(total * FPS)):
        tau = k / FPS
        acc = 0.0
        src = segs[-1][1]
        for a, b in segs:
            if tau < acc + (b - a):
                src = a + (tau - acc)
                break
            acc += b - a
        while fi + 1 < len(frames) and frames[fi + 1][0] <= src:
            fi += 1
        vids.append(frames[fi][1])
    cw = [(o["t"] / 1000, o["t"] / 1000 + o.get("secs", 0) + 0.6) for o in log if o["k"] == "card" and o.get("id") == key]
    card_frames = {p for t, p in frames if any(a <= t <= b for a, b in cw)}
    return vids, audio, marks, card_frames


_FONT = "/System/Library/Fonts/Supplemental/Arial Bold.ttf"
_FONT_R = "/System/Library/Fonts/Supplemental/Arial.ttf"


def relabel(path, n, total, card_ok):
    """Repaint 'Scene N of 4' (studio pill) and 'SCENE N OF 4' (title card) for the short cut."""
    from PIL import Image, ImageDraw, ImageFont
    im = Image.open(path).convert("RGB")
    a = np.asarray(im)
    changed = False
    d = ImageDraw.Draw(im)
    px = a[91, 1300].astype(int)
    if abs(px[0] - 49) < 10 and abs(px[1] - 46) < 10 and abs(px[2] - 129) < 10:  # studio pill fully visible
        d.rounded_rectangle([1294, 71, 1429, 112], radius=20, fill=(49, 46, 129))
        f = ImageFont.truetype(_FONT, 18)
        t = f"Scene {n} of {total}"
        w = d.textlength(t, font=f)
        d.text((1294 + (136 - w) / 2, 81), t, font=f, fill=(199, 210, 254))
        changed = True
    ph = a[700, 400].astype(int)
    # find the label row: lavender text (#a5b4fc) at the card's left margin; its height depends on the title's line count
    reg = a[200:700, 181:384].astype(int)
    lav = (abs(reg[:, :, 0] - 165) < 30) & (abs(reg[:, :, 1] - 180) < 30) & (reg[:, :, 2] > 220)
    rows = np.where(lav.sum(axis=1) > 3)[0]
    y0 = int(rows[0]) + 200 if len(rows) else 436
    lab = a[y0:y0 + 19, 181:384].astype(int)
    if card_ok and ph.sum() < 160 and len(rows) and (lab.sum(axis=2) > 450).sum() > 150:  # this scene's title card, fully visible
        for y in range(y0 - 8, y0 + 26):
            l, r_ = a[y, 172].astype(float), a[y, 410].astype(float)
            for x in range(174, 409):
                k = (x - 172) / (410 - 172)
                im.putpixel((x, y), tuple(int(v) for v in l * (1 - k) + r_ * k))
        f = ImageFont.truetype(_FONT_R, 26)
        x = 181.0
        for ch in f"SCENE {n} OF {total}":
            d.text((x, y0 - 4), ch, font=f, fill=(165, 180, 252))
            x += d.textlength(ch, font=f) + 3.1
        changed = True
    if not changed:
        return path
    outp = HERE / "rec" / "relabel" / (Path(path).parent.parent.name + "_" + Path(path).name)
    outp.parent.mkdir(parents=True, exist_ok=True)
    im.save(outp, quality=90)
    return str(outp)


def main(out, keys):
    allv, alla, allm = [], [], []
    for k in keys:
        v, a, m, cf = scene(k)
        if k in RENUM:
            cache = {}
            for p in set(v):
                cache[p] = relabel(p, RENUM[k], 3, p in cf)
            v = [cache[p] for p in v]
        base = sum(len(x) for x in alla) / SR
        allm += [(base + t, d) for t, d in m]
        # 0.25 s fade to black between scenes is handled by the cards; just butt-join
        allv += v
        alla.append(a)
    audio = np.concatenate(alla)
    audio = audio / max(1.0, np.abs(audio).max() / 0.95)
    wav = HERE / "rec" / "mix.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((audio * 32767).astype(np.int16).tobytes())
    lst = HERE / "rec" / "frames.txt"
    lines, prev, cnt = [], None, 0
    for p in allv + [None]:
        if p == prev:
            cnt += 1
            continue
        if prev is not None:
            lines.append(f"file '{prev}'\nduration {cnt / FPS:.6f}")
        prev, cnt = p, 1
    lines.append(f"file '{allv[-1]}'")
    lst.write_text("\n".join(lines) + "\n")
    merged = []
    for t, d in sorted(allm):
        if merged and t - merged[-1][0] < 2.0:
            merged[-1] = (merged[-1][0], merged[-1][1] + d)
        else:
            merged.append((t, d))
    allm = merged
    vf = f"fps={FPS}"
    font = "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"
    for t, d in allm:
        en = f"between(t,{t:.2f},{t + 1.8:.2f})"
        vf += (f",drawbox=x=1290:y=18:w=520:h=58:color=0xf59e0b@0.95:t=fill:enable='{en}'"
               f",drawtext=fontfile='{font}':text='▶▶  fast-forward {d:.0f} s':x=1290+(520-tw)/2:y=32:fontsize=30:fontcolor=0x111827:enable='{en}'")
    vf += ",format=yuv420p"
    print(f"{len(allm)} fast-forwards:", [(round(t, 1), round(d, 1)) for t, d in allm])
    cmd = [FFMPEG, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-i", str(wav),
           "-vf", vf, "-c:v", "libx264", "-preset", "medium", "-crf", "20",
           "-c:a", "aac", "-b:a", "160k", "-ac", "2", "-shortest", "-movflags", "+faststart", out]
    subprocess.run(cmd, check=True)
    print(f"wrote {out}: {len(audio) / SR:.1f}s")


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[0] in ("--short", "--two"):
        SHORT = True
        TWO = args[0] == "--two"
        args = args[1:]
        if "tamil" not in args:
            RENUM = {k: i + 1 for i, k in enumerate([k for k in args[1:] if k != "operator"])}
    main(args[0], args[1:])
