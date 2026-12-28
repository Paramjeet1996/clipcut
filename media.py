"""Video ka kaam: download, audio, speech-to-text, aur clips render karna."""
import ctypes
import json
import re
import subprocess
from pathlib import Path

import numpy as np

from fetch import fetch

SIZES = {"9:16": (1080, 1920), "1:1": (1080, 1080), "16:9": (1920, 1080)}
MAX_SECONDS = 4 * 3600
RATE = 16000


class UserError(Exception):
    """Aisi galti jiska message seedha user ko dikhana hai."""


def run(cmd, cwd=None):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, stdin=subprocess.DEVNULL)
    if p.returncode:
        raise RuntimeError(p.stderr.decode("utf-8", "replace")[-1500:])
    return p.stdout


def probe(path):
    try:
        info = json.loads(run(["ffprobe", "-v", "error", "-show_format", "-show_streams",
                               "-of", "json", str(path)]))
    except RuntimeError:
        raise UserError("Ye file video ki tarah nahi khul rahi. Koi aur file try karo.")
    kinds = {s["codec_type"] for s in info["streams"]}
    duration = float(info["format"].get("duration") or 0)
    if "video" not in kinds or duration <= 0:
        raise UserError("Is file mein video nahi mila.")
    if duration > MAX_SECONDS:
        raise UserError("Video 4 ghante se lambi hai. Chhoti video try karo.")
    return {"duration": duration, "has_audio": "audio" in kinds}


def download(url, folder, progress):
    import yt_dlp

    def hook(d):
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        if d["status"] == "downloading" and total:
            progress(d.get("downloaded_bytes", 0) / total)

    def check(info, *, incomplete=False):
        if info.get("is_live"):
            return "Live stream abhi support nahi hai"
        if (info.get("duration") or 0) > MAX_SECONDS:
            return "Video 4 ghante se lambi hai"
        return None

    opts = {
        "format": "bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b",
        "merge_output_format": "mkv",
        "outtmpl": str(folder / "source.%(ext)s"),
        "noplaylist": True, "playlist_items": "1",
        "quiet": True, "no_warnings": True, "noprogress": True, "color": "never",
        "progress_hooks": [hook], "match_filter": check,
        "js_runtimes": {"node": {}, "deno": {}},
    }
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            info = y.extract_info(url, download=True)
    except yt_dlp.utils.DownloadError as e:
        raise UserError("Is URL se video nahi mil paya: " + str(e).replace("ERROR: ", "")[:300])
    files = [f for f in folder.glob("source.*") if f.suffix not in (".part", ".ytdl")]
    if not files:
        raise UserError("Is URL se video nahi mila (private, live ya bahut lambi ho sakti hai).")
    return files[0], (info or {}).get("title") or "Video"


def load_audio(path):
    raw = run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1",
               "-ar", str(RATE), "-f", "s16le", "-"])
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768


def loudness(audio):
    """Har second ki awaaz, 0 se 1 tak."""
    n = len(audio) // RATE
    if not n:
        return np.zeros(1)
    rms = np.sqrt((audio[: n * RATE].reshape(n, RATE) ** 2).mean(axis=1))
    return rms / (np.percentile(rms, 95) + 1e-6)


_models = {}


SPEECH = Path.home() / "ClippingCuts" / "ai" / "whisper-small"
SPEECH_URLS = [
    "https://huggingface.co/Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120/",
    "https://modelscope.cn/models/Systran/faster-whisper-small/resolve/master/"]
SPEECH_FILES = {
    "config.json": "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828",
    "tokenizer.json": "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
    "vocabulary.txt": "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
    "model.bin": "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671",
}


def speech_model(language):
    """Model ka folder; None matlab pehle download karna hai."""
    from faster_whisper.utils import download_model
    if language == "en":
        try:  # pehle se is PC par hai toh English ke liye ye behtar hai
            return download_model("medium.en", local_files_only=True)
        except Exception:
            pass
    return str(SPEECH) if all((SPEECH / n).exists() for n in SPEECH_FILES) else None


def get_speech_model(progress):
    SPEECH.mkdir(parents=True, exist_ok=True)
    try:
        for name, sha in SPEECH_FILES.items():
            if not (SPEECH / name).exists():
                fetch([u + name for u in SPEECH_URLS], sha, SPEECH / name, progress)
    except OSError as e:
        raise UserError(f"Speech model download nahi ho paya. Internet dekho aur dobara try karo. ({e})")


def _model(language):
    from faster_whisper import WhisperModel

    name = speech_model(language)
    if name not in _models:
        _models.clear()
        try:
            ctypes.CDLL("cublas64_12.dll")
            device, kind = "cuda", "int8_float16"
        except OSError:
            device, kind = "cpu", "int8"
        _models[name] = WhisperModel(name, device=device, compute_type=kind)
    return _models[name]


def transcribe(audio, language, progress):
    segments, info = _model(language).transcribe(
        audio, language=language, word_timestamps=True, vad_filter=True,
        condition_on_previous_text=False)
    words = []
    for s in segments:
        words += [{"s": round(w.start, 2), "e": round(w.end, 2), "w": w.word.strip()}
                  for w in s.words or [] if w.word.strip()]
        progress(min(1, s.end / info.duration))
    return words


def _stamp(t):
    cs = max(0, round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}"


def write_captions(path, words, start, end, size):
    w, h = size
    words = [x for x in words if x["e"] > start and x["s"] < end]
    font = "Nirmala UI" if any(re.search(r"[\u0900-\u0dff]", x["w"]) for x in words) else "Arial"
    fs = round(min(w, h) * 0.075)
    margin = round(h * (0.2 if h > w else 0.08))
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {w}", f"PlayResY: {h}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
        "Format: Name,Fontname,Fontsize,PrimaryColour,OutlineColour,BackColour,Bold,"
        "BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV",
        f"Style: D,{font},{fs},&H00FFFFFF,&H00101010,&H80000000,-1,1,{fs // 12},0,2,60,60,{margin}",
        "", "[Events]", "Format: Layer,Start,End,Style,Text"]
    groups, cur = [], []
    for x in words:
        if cur and (len(cur) == 4 or x["s"] - cur[-1]["e"] > 0.6
                    or re.search(r"[.?!।]$", cur[-1]["w"])):
            groups.append(cur)
            cur = []
        cur.append(x)
    if cur:
        groups.append(cur)
    clean = lambda t: re.sub(r"[{}\\\r\n]", "", t)
    for g in groups:
        for i, x in enumerate(g):  # jo shabd bola ja raha hai wo peela
            a = max(x["s"], start) - start
            b = min(g[i + 1]["s"] if i + 1 < len(g) else x["e"], end) - start
            if b <= a:
                continue
            text = " ".join(
                r"{\c&H3DD8FF&}" + clean(y["w"]) + r"{\c&HFFFFFF&}" if j == i else clean(y["w"])
                for j, y in enumerate(g))
            lines.append(f"Dialogue: 0,{_stamp(a)},{_stamp(b)},D,{text}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return bool(words)


def render(source, folder, name, start, end, ratio, fit, captions, words):
    """name.mp4 aur name.jpg banata hai."""
    w, h = SIZES[ratio]
    if fit == "crop":
        graph = f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"
    else:
        graph = (f"[0:v]split[a][b];"
                 f"[a]scale={w // 4}:{h // 4}:force_original_aspect_ratio=increase,"
                 f"crop={w // 4}:{h // 4},boxblur=8:2,scale={w}:{h}[bg];"
                 f"[b]scale={w}:{h}:force_original_aspect_ratio=decrease[fg];"
                 f"[bg][fg]overlay=(W-w)/2:(H-h)/2")
    graph += ",setsar=1"
    ass = folder / f"{name}.ass"
    if captions and write_captions(ass, words, start, end, (w, h)):
        graph += f",ass={name}.ass"  # cwd=folder, isliye path escaping ka jhanjhat nahi
    graph += ",format=yuv420p[v]"
    tmp = folder / f"{name}.tmp.mp4"
    run(["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.3f}", "-i", str(source),
         "-t", f"{end - start:.3f}", "-filter_complex", graph, "-map", "[v]", "-map", "0:a:0?",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-b:a", "160k",
         "-ac", "2", "-movflags", "+faststart", tmp.name], cwd=folder)
    tmp.replace(folder / f"{name}.mp4")
    run(["ffmpeg", "-v", "error", "-y", "-ss", f"{min(1, (end - start) / 2):.2f}",
         "-i", f"{name}.mp4", "-frames:v", "1", "-vf", "scale=360:-2", f"{name}.jpg"], cwd=folder)
    ass.unlink(missing_ok=True)
