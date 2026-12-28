"""Video ka kaam: download, audio, speech-to-text, aur clips render karna."""
import ctypes
import difflib
import json
import os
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


def load_audio(path, start=0, length=None):
    part = ["-t", f"{length:.3f}"] if length else []
    raw = run(["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-i", str(path), *part, "-vn", "-ac", "1",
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


AI_FOLDER = Path.home() / "ClippingCuts" / "ai"
SPEECH = {
    # GPU ke liye: Hindi aur Hinglish mein kaafi behtar
    "whisper-large-v3-turbo": (
        ["https://huggingface.co/mobiuslabsgmbh/faster-whisper-large-v3-turbo/resolve/main/",
         "https://modelscope.cn/models/mobiuslabsgmbh/faster-whisper-large-v3-turbo/resolve/master/"], {
        "config.json": "b0253ea6c0d3bea6b1e19e91a02acfd3b53f4467362efcb5a3e6b16c9b3a9b7e",
        "preprocessor_config.json": "7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711",
        "tokenizer.json": "297b13372ac43916285644fb9687add3cc62ee2a1adb60da3dc25cc94c1871fd",
        "vocabulary.json": "c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1",
        "model.bin": "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da"}),
    # GPU na ho toh chhota wala
    "whisper-small": (
        ["https://huggingface.co/Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120/",
         "https://modelscope.cn/models/Systran/faster-whisper-small/resolve/master/"], {
        "config.json": "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828",
        "tokenizer.json": "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
        "vocabulary.txt": "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
        "model.bin": "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671"}),
}


def _speech_name():
    return "whisper-large-v3-turbo" if gpu_ready() else "whisper-small"


def speech_model():
    """Model ka folder; None matlab pehle download karna hai."""
    name = _speech_name()
    folder = AI_FOLDER / name
    return str(folder) if all((folder / n).exists() for n in SPEECH[name][1]) else None


def get_speech_model(progress):
    name = _speech_name()
    folder = AI_FOLDER / name
    folder.mkdir(parents=True, exist_ok=True)
    urls, files = SPEECH[name]
    try:
        for n, sha in files.items():
            if not (folder / n).exists():
                fetch([u + n for u in urls], sha, folder / n, progress)
    except OSError as e:
        raise UserError(f"Speech model download nahi ho paya. Internet dekho aur dobara try karo. ({e})")


def _model():
    from faster_whisper import WhisperModel

    name = speech_model()
    if name not in _models:
        _models.clear()
        if gpu_ready():
            try:
                _models[name] = WhisperModel(name, device="cuda", compute_type="int8_float16")
            except RuntimeError:  # GPU ki memory bhari ho
                pass
        if name not in _models:
            _models[name] = WhisperModel(name, device="cpu", compute_type="int8",
                                         cpu_threads=max(4, (os.cpu_count() or 4) // 2))
    return _models[name]


def gpu_ready():
    """NVIDIA GPU + cuBLAS (requirements.txt se aata hai) dono hon tabhi."""
    import ctranslate2
    try:
        if not ctranslate2.get_cuda_device_count():
            return False
        import nvidia
        for root in nvidia.__path__:
            for dll in sorted(Path(root).glob("*/bin/*.dll")):
                ctypes.CDLL(str(dll))
        ctypes.CDLL("cublas64_12.dll")
        return True
    except (ImportError, OSError, RuntimeError):
        return False


def transcribe(audio, language, progress):
    from faster_whisper import BatchedInferencePipeline
    model = _model()
    segments, info = BatchedInferencePipeline(model).transcribe(
        audio, language=language, word_timestamps=True, vad_filter=True, beam_size=5,
        multilingual=language is None, repetition_penalty=1.1, no_repeat_ngram_size=4,
        batch_size=6 if model.model.device == "cuda" else 4)
    words = []
    for s in segments:
        words += [{"s": round(w.start, 2), "e": round(w.end, 2), "w": w.word.strip()}
                  for w in s.words or [] if w.word.strip()]
        progress(min(1, s.end / info.duration))
    free_model()
    return words


def free_model():
    _models.clear()  # GPU ki jagah AI ke liye khaali


# Ye shabd model aksar galat likhta hai (CIBIL ko "Sibyl")
HOTWORDS = "CIBIL, Aadhaar, UPI, crore, lakh"


def refine(source, start, end, language, title, rough):
    """Chuni hui clip ko dobara, dhyan se suno. Poori video wala tez tareeka shabd galat likh deta hai."""
    a = max(0, start - 0.3)
    audio = load_audio(source, a, end + 0.3 - a)
    segments, _ = _model().transcribe(
        audio, language=language, beam_size=5, word_timestamps=True, vad_filter=True,
        condition_on_previous_text=False, hotwords=f"{HOTWORDS}, {title[:100]}")
    words = []
    for w in (w for s in segments for w in s.words or [] if w.word.strip()):
        t = w.word.strip()
        if words and re.match(r"[-%]", t):  # "70 %" aur "two -wheeler" ek hi shabd hain
            words[-1].update(e=round(w.end + a, 2), w=words[-1]["w"] + t)
        else:
            words.append({"s": round(w.start + a, 2), "e": round(w.end + a, 2), "w": t})
    words = [w for w in words if start <= (w["s"] + w["e"]) / 2 <= end]
    # agli baat ka adhoora pehla shabd aakhir mein na latke
    while len(words) > 5 and words[-1]["s"] > end - 0.6 and re.search(r"[.?!।]$", words[-2]["w"]):
        words.pop()
    rough = [w for w in rough if start <= (w["s"] + w["e"]) / 2 <= end]
    return words if len(words) >= 0.6 * len(rough) else rough


def retime(words, text):
    """Haath se badle captions ko purane shabdon ke time par baithao."""
    new, out = text.split(), []
    same = difflib.SequenceMatcher(None, [w["w"] for w in words], new, autojunk=False)
    for tag, i, j, k, m in same.get_opcodes():
        if tag == "equal":
            out += words[i:j]
        elif k < m:
            if i < j:
                s, e = words[i]["s"], words[j - 1]["e"]
            else:  # naya shabd: do shabdon ke beech ki jagah
                s = words[i - 1]["e"] if i else words[0]["s"]
                e = words[i]["s"] if i < len(words) else words[-1]["e"]
                if e - s < 0.15 * (m - k) and out:
                    s = out[-1]["s"]
                    k -= 1
                    new[k] = out.pop()["w"]
                e = max(e, s + 0.1 * (m - k))
            step = (e - s) / (m - k)
            out += [{"s": round(s + n * step, 2), "e": round(s + (n + 1) * step, 2), "w": w}
                    for n, w in enumerate(new[k:m])]
    out = [dict(w) for w in out]
    for x, y in zip(out, out[1:]):
        if y["s"] < x["e"]:  # do shabd ek saath peele na hon
            y["s"] = x["e"] = round((max(x["s"], y["s"]) + min(x["e"], y["e"])) / 2, 2)
    return out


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
    for n, g in enumerate(groups):
        after = groups[n + 1][0]["s"] if n + 1 < len(groups) else end
        g[-1] = {**g[-1], "e": min(after, g[-1]["e"] + 0.6)}  # chhote pause mein caption gayab na ho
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
