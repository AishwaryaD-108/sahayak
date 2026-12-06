"""Demo assets: a clearly fake specimen ID card photo, and a simulated market-noise bed (TTS babble + noise)."""
import io, math, random, sys, wave
from pathlib import Path

import numpy as np
from dotenv import load_dotenv
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).resolve().parent
OUT = HERE / "assets"
OUT.mkdir(exist_ok=True)
load_dotenv(Path(sys.argv[1]))  # backend/.env (project + Vertex settings)
F = "/System/Library/Fonts/Supplemental/"


def font(name, size):
    return ImageFont.truetype(F + name, size)


def id_card():
    W, H = 1000, 630
    card = Image.new("RGB", (W, H), "#f8fafc")
    d = ImageDraw.Draw(card)
    d.rectangle([0, 0, W, 110], fill="#1e3a8a")
    d.text((40, 22), "SAHAYAK DEMO ID CARD", font=font("Arial Bold.ttf", 44), fill="white")
    d.text((40, 74), "SPECIMEN · NOT A GOVERNMENT DOCUMENT", font=font("Arial.ttf", 22), fill="#c7d2fe")
    # photo placeholder (silhouette)
    d.rounded_rectangle([40, 150, 270, 440], 16, fill="#cbd5e1")
    d.ellipse([105, 190, 205, 290], fill="#64748b")
    d.pieslice([75, 290, 235, 470], 180, 360, fill="#64748b")
    rows = [("Name", "Ramesh Kumar"), ("Date of birth", "15/08/1972"), ("Gender", "Male"),
            ("Village", "Rampur"), ("District", "Sitapur"), ("State", "Uttar Pradesh")]
    y = 150
    for k, v in rows:
        d.text((310, y), k, font=font("Arial.ttf", 22), fill="#64748b")
        d.text((520, y - 4), v, font=font("Arial Bold.ttf", 32), fill="#0f172a")
        y += 50
    d.text((40, 480), "ID No.", font=font("Arial.ttf", 22), fill="#64748b")
    d.text((40, 510), "0000 0000 4821", font=font("Courier New Bold.ttf", 46), fill="#0f172a")
    d.text((560, 560), "DEMO DATA · SPECIMEN", font=font("Arial Bold.ttf", 30), fill="#dc2626")
    # big diagonal watermark
    wm = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(wm).text((150, 230), "SPECIMEN", font=font("Arial Black.ttf", 150), fill=(220, 38, 38, 40))
    card = Image.alpha_composite(card.convert("RGBA"), wm.rotate(14, center=(W / 2, H / 2))).convert("RGB")
    # place on a wooden-ish table, slightly rotated, like a phone photo
    bg = Image.new("RGB", (1280, 960), "#8b6b4a")
    noise = (np.random.default_rng(1).normal(0, 14, (960, 1280, 1)) * np.array([1, 0.8, 0.6])).astype(np.int16)
    grain = np.clip(np.asarray(bg, dtype=np.int16) + noise + (np.sin(np.arange(960) / 9)[:, None, None] * 8).astype(np.int16), 0, 255)
    bg = Image.fromarray(grain.astype(np.uint8))
    mask = Image.new("L", (W, H), 255)
    rc = card.rotate(-4, expand=True, fillcolor=(0, 0, 0))
    rm = mask.rotate(-4, expand=True)
    shadow = Image.new("RGB", rc.size, (40, 30, 20))
    bg.paste(shadow, (150, 190), rm.filter(ImageFilter.GaussianBlur(18)))
    bg.paste(rc, (130, 160), rm)
    bg.save(OUT / "demo_id.jpg", quality=90)
    print("saved demo_id.jpg")


def tts(client, text, voice, style):
    from google.genai import types
    r = client.models.generate_content(
        model="gemini-2.5-flash-tts",
        contents=f"{style}: {text}",
        config=types.GenerateContentConfig(response_modalities=["AUDIO"], speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice)))),
    )
    pcm = r.candidates[0].content.parts[0].inline_data.data
    return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768  # 24 kHz


def market_noise(seconds=30, sr=24000):
    from google import genai
    client = genai.Client(location="us-central1")
    calls = [("Aalu le lo, aalu! Bees rupaye kilo, bees rupaye!", "Fenrir"),
             ("Tamatar taaza hai, le jao behenji, sasta lagaya hai!", "Puck"),
             ("Bhaiya do kilo pyaaz dena, aur thoda dhaniya bhi.", "Aoede"),
             ("Kele le lo kele, chaalis rupaye darjan!", "Orus"),
             ("Arre side ho jao, gaadi aa rahi hai, side!", "Charon"),
             ("Kitne ka diya? Nahi nahi, itna mehenga nahi.", "Leda")]
    rng = random.Random(7)
    n = seconds * sr
    bed = np.zeros(n, dtype=np.float32)
    clips = [tts(client, t, v, "Shout this like a busy street-market vendor, far away") for t, v in calls]
    for _ in range(70):  # many overlapping distant voices -> crowd murmur, no single voice stands out
        c = clips[rng.randrange(len(clips))] * rng.uniform(0.15, 0.35)
        s = rng.randrange(0, n)
        e = min(n, s + len(c))
        bed[s:e] += c[: e - s]
        if s + len(c) > n:  # wrap so the loop is seamless
            bed[: s + len(c) - n] += c[e - s:]
    # muffle the voices a little (distance), then add pink-ish crowd/traffic rumble
    bed = np.convolve(bed, np.ones(40) / 40, mode="same")  # muffle (~600 Hz)
    ir = np.random.default_rng(5).normal(0, 1, int(0.35 * sr)) * np.exp(-np.arange(int(0.35 * sr)) / (0.08 * sr))
    bed = np.convolve(bed, ir.astype(np.float32) / np.abs(ir).sum() * 6, mode="same")  # smear: distance/reverb
    bed /= np.abs(bed).max()
    white = np.random.default_rng(3).normal(0, 1, n).astype(np.float32)
    pink = np.fft.irfft(np.fft.rfft(white) / np.maximum(1, np.sqrt(np.arange(n // 2 + 1))), n).astype(np.float32)
    pink /= np.abs(pink).max()
    bed += pink * 0.35
    # two scooter horns
    for t0 in (7.3, 21.8):
        tt = np.arange(int(0.35 * sr)) / sr
        horn = 0.18 * np.sign(np.sin(2 * math.pi * 420 * tt)) * np.sin(math.pi * tt / 0.35)
        s = int(t0 * sr)
        bed[s:s + len(horn)] += np.convolve(horn, np.ones(8) / 8, mode="same").astype(np.float32)
    bed /= np.abs(bed).max() * 1.1
    with wave.open(str(OUT / "market_noise.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes((bed * 32767).astype(np.int16).tobytes())
    print("saved market_noise.wav")


if __name__ == "__main__":
    market_noise()
