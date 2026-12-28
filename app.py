"""Clipping Cuts server.  python app.py [--lan] [--port 8765]"""
import argparse
import json
import os
import queue
import re
import secrets
import shutil
import socket
import threading
import time
import traceback
import uuid
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, abort, jsonify, redirect, request, send_file, send_from_directory

import media
import picker

HERE = Path(__file__).parent
# Videos OneDrive ke bahar rehti hain, warna har clip cloud par sync hogi
DATA = Path(os.environ.get("CLIPPER_DATA") or Path.home() / "ClippingCuts") / "jobs"

app = Flask(__name__, static_folder=None)
jobs, lock, tasks = {}, threading.RLock(), queue.Queue()
ACCESS = {"lan": False, "code": ""}


def load_env():
    f = HERE / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8-sig").splitlines():
            k, eq, v = line.partition("=")
            if eq and v.strip() and not k.strip().startswith("#"):
                os.environ.setdefault(k.strip(), v.strip().strip("\"'"))


def save(job, **changes):
    with lock:
        job.update(changes)
        if job["id"] not in jobs:
            return
        tmp = DATA / job["id"] / "job.tmp"
        tmp.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
        tmp.replace(DATA / job["id"] / "job.json")


def load_jobs():
    DATA.mkdir(parents=True, exist_ok=True)
    for f in DATA.glob("*/job.json"):
        try:
            job = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        jobs[job["id"]] = job
        if job["status"] not in ("done", "error"):
            # App beech mein band hui thi: wahin se dobara, par baar-baar nahi
            if job.get("tries", 0) < 5:
                save(job, status="queued", progress=0, clips=[], tries=job.get("tries", 0) + 1)
            else:
                save(job, status="error", error="Ye video baar-baar beech mein ruk rahi hai. Dobara daal kar dekho.")
        for c in job["clips"]:
            if c["status"] == "rendering":
                c["status"] = "ready" if (f.parent / f"clip{c['n']}.mp4").exists() else "error"


def resume_jobs():
    for job in sorted(jobs.values(), key=lambda j: j["created"]):
        if job["status"] == "queued":
            tasks.put((job, None))


def read_words(job):
    f = DATA / job["id"] / "words.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else []


def clip_words(job, clip, text=None):
    """Clip ke captions: dobara dhyan se sune hue, ya user ke likhe hue."""
    f = DATA / job["id"] / f"clip{clip['n']}.json"
    if text is not None:
        words = media.retime(json.loads(f.read_text(encoding="utf-8")), text)
    else:
        words = read_words(job)
        if words:
            words = media.refine(DATA / job["id"] / job["source"], clip["start"], clip["end"],
                                 job["options"]["language"], job["title"], words)
    f.write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
    clip["text"] = " ".join(w["w"] for w in words)
    return words


def render_clip(job, clip, text=None):
    o = job["options"]
    folder = DATA / job["id"]
    try:
        media.render(folder / job["source"], folder, f"clip{clip['n']}", clip["start"], clip["end"],
                     o["ratio"], o["fit"], o["captions"], clip_words(job, clip, text))
        clip.update(status="ready", v=clip["v"] + 1)
    except Exception:
        traceback.print_exc()
        clip["status"] = "error"
    save(job)


def reuse(job):
    """Wahi link pehle aa chuka ho toh uski video (aur bhasha same ho toh transcript) dobara kaam mein lo."""
    folder = DATA / job["id"]
    for old in list(jobs.values()):
        if old is job or old["url"] != job["url"] or not old["source"]:
            continue
        src = DATA / old["id"] / old["source"]
        if not src.exists():
            continue
        try:
            if not (folder / old["source"]).exists():
                os.link(src, folder / old["source"])  # jagah nahi leta
            words = DATA / old["id"] / "words.json"
            if words.exists() and old["options"]["language"] == job["options"]["language"]:
                shutil.copy(words, folder / "words.json")
        except OSError:
            continue
        save(job, source=old["source"], title=old["title"])
        return


def process(job):
    folder, o = DATA / job["id"], job["options"]
    last = [0.0]

    def progress(p):
        if job["id"] not in jobs:
            raise media.UserError("Job hata diya gaya.")
        if time.time() - last[0] > 0.5:
            last[0] = time.time()
            job["progress"] = round(p, 3)

    if job["url"] and not job["source"]:
        reuse(job)
    if job["url"] and not (job["source"] and (folder / job["source"]).exists()):
        save(job, status="downloading", progress=0)
        source, title = media.download(job["url"], folder, progress)
        save(job, source=source.name, title=title)
    source = folder / job["source"]
    info = media.probe(source)
    save(job, status="transcribing", progress=0, duration=info["duration"])
    words, loud = [], media.np.zeros(1)
    if info["has_audio"]:
        audio = media.load_audio(source)
        loud = media.loudness(audio)
        done = folder / "words.json"
        if not done.exists() and not media.speech_model():
            save(job, status="preparing", progress=0)
            media.get_speech_model(progress)
            save(job, status="transcribing", progress=0)
        if done.exists():
            words = read_words(job)
        else:
            words = media.transcribe(audio, o["language"], progress)
            done.write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
    progress(1)
    save(job, status="choosing", progress=0)
    clips, mode, note = picker.choose(words, loud, info["duration"], job["title"],
                                      o["count"], o["length"], progress)
    save(job, status="rendering", mode=mode, note=note,
         clips=[{**c, "n": i + 1, "v": 0, "status": "rendering"} for i, c in enumerate(clips)])
    for i, c in enumerate(job["clips"]):
        progress(i / len(clips))
        render_clip(job, c)
    media.free_model()
    describe(job, job["clips"])
    if all(c["status"] == "error" for c in job["clips"]):
        raise media.UserError("Clips ban nahi paaye. Koi aur video try karo.")
    save(job, status="done", progress=1)


def describe(job, clips):
    """YouTube ke liye title, description aur tags."""
    try:
        picker.describe(clips, job["title"], job["url"], job["options"]["ratio"] == "9:16")
    except Exception:  # clips phir bhi kaam ki hain
        traceback.print_exc()


def redo(job, clip, text):
    render_clip(job, clip, text)
    media.free_model()
    if text is None:
        describe(job, [clip])
        save(job)


def worker():
    while True:
        job, clip, *text = tasks.get()
        if job["id"] not in jobs:
            continue
        try:
            redo(job, clip, text[0] if text else None) if clip else process(job)
        except media.UserError as e:
            save(job, status="error", error=str(e))
        except Exception as e:
            traceback.print_exc()
            save(job, status="error", error=f"Kuch gadbad ho gayi: {str(e)[-300:]}")
        finally:
            if job["id"] not in jobs:
                shutil.rmtree(DATA / job["id"], ignore_errors=True)


def web_origins():
    return {o.strip().rstrip("/") for o in os.environ.get("WEB_ORIGIN", "").split(",") if o.strip()}


@app.after_request
def allow_website(r):
    """Sirf .env ke WEB_ORIGIN wali website (Vercel) is engine se baat kar sakti hai."""
    r.headers.add("Vary", "Origin")
    if request.headers.get("Origin") in web_origins():
        r.headers["Access-Control-Allow-Origin"] = request.headers["Origin"]
        r.headers["Access-Control-Allow-Methods"] = "GET, POST, DELETE"
        r.headers["Access-Control-Allow-Headers"] = "Content-Type"
        r.headers["Access-Control-Allow-Private-Network"] = "true"
    return r


@app.before_request
def guard():
    host = urlparse("//" + request.host).hostname
    local = host in ("localhost", "127.0.0.1")
    if not ACCESS["lan"] and not local:
        abort(403)
    origin = request.headers.get("Origin")
    if request.method != "GET" and origin and urlparse(origin).netloc != request.host \
            and origin not in web_origins():
        abort(403)
    if request.method == "OPTIONS":
        return "", 204
    if ACCESS["lan"] and request.remote_addr != "127.0.0.1":
        if secrets.compare_digest(request.args.get("code", "").encode(), ACCESS["code"].encode()):
            r = redirect("/")
            r.set_cookie("code", ACCESS["code"], httponly=True, samesite="Strict", max_age=30 * 86400)
            return r
        if not secrets.compare_digest(request.cookies.get("code", "").encode(), ACCESS["code"].encode()):
            return "Computer par dikh raha poora link (code ke saath) kholo.", 401


def options(d):
    try:
        count = max(1, min(20, int(d.get("count", 5))))
    except ValueError:
        abort(400)
    o = {"ratio": d.get("ratio", "9:16"), "fit": d.get("fit", "blur"),
         "length": d.get("length", "auto"), "count": count,
         "captions": str(d.get("captions", "1")).lower() in ("1", "true"),
         "language": d.get("language") or None}
    if (o["ratio"] not in media.SIZES or o["fit"] not in ("blur", "crop")
            or o["length"] not in picker.LENGTHS or o["language"] not in (None, "hi", "en")):
        abort(400)
    return o


def new_job(opts, **extra):
    job = {"id": uuid.uuid4().hex, "created": time.time(), "status": "queued", "progress": 0,
           "title": "Video", "url": None, "source": None, "duration": 0, "error": None,
           "note": None, "mode": None, "clips": [], "options": opts, **extra}
    (DATA / job["id"]).mkdir(parents=True)
    return job


def start(job):
    jobs[job["id"]] = job
    save(job)
    tasks.put((job, None))
    return jsonify(id=job["id"])


def get(jid):
    return jobs.get(jid) or abort(404)


@app.post("/api/url")
def from_url():
    d = request.get_json()
    url = str(d.get("url", "")).strip()
    if not re.match(r"https?://[^\s/]+", url):
        return jsonify(error="Poora link daalo, jo https:// se shuru ho."), 400
    return start(new_job(options(d), url=url, title=url))


@app.post("/api/upload")
def from_file():
    name = Path(request.args.get("name", "video.mp4").replace("\\", "/")).name
    job = new_job(options(request.args), title=Path(name).stem[:150] or "Video")
    ext = Path(name).suffix.lower()
    job["source"] = "source" + (ext if re.fullmatch(r"\.\w{2,5}", ext) else ".mp4")
    folder = DATA / job["id"]
    try:
        with open(folder / job["source"], "wb") as f:
            shutil.copyfileobj(request.stream, f, 1 << 20)
        media.probe(folder / job["source"])
    except media.UserError as e:
        shutil.rmtree(folder, ignore_errors=True)
        return jsonify(error=str(e)), 400
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return start(job)


@app.get("/api/jobs")
def list_jobs():
    with lock:
        items = sorted(jobs.values(), key=lambda j: -j["created"])
        return jsonify(ai=picker.has_ai(), jobs=[
            {"id": j["id"], "title": j["title"], "status": j["status"], "clips": len(j["clips"])}
            for j in items])


@app.get("/api/jobs/<jid>")
def one_job(jid):
    with lock:
        return jsonify(get(jid))


@app.delete("/api/jobs/<jid>")
def delete_job(jid):
    with lock:
        get(jid)
        del jobs[jid]
    shutil.rmtree(DATA / jid, ignore_errors=True)
    return jsonify(ok=True)


@app.post("/api/jobs/<jid>/retry")
def retry(jid):
    with lock:
        job = get(jid)
        if job["status"] not in ("error", "done"):
            return jsonify(error="Ye video pehle se chal rahi hai."), 409
        if job["status"] == "done":  # poora naya: transcript bhi dobara
            (DATA / jid / "words.json").unlink(missing_ok=True)
        save(job, status="queued", progress=0, error=None, note=None, clips=[], tries=0)
    tasks.put((job, None))
    return jsonify(ok=True)


@app.post("/api/jobs/<jid>/clips/<int:n>")
def recut(jid, n):
    job, d = get(jid), request.get_json()
    clip = next((c for c in job["clips"] if c["n"] == n), None) or abort(404)
    try:
        a, b = float(d["start"]), float(d["end"])
    except (KeyError, TypeError, ValueError):
        abort(400)
    if job["status"] != "done" or clip["status"] == "rendering":
        return jsonify(error="Pehle wala kaam khatam hone do."), 409
    if not (0 <= a and b <= job["duration"] + 0.5 and 1 <= b - a <= 600):
        return jsonify(error="Start aur end video ke andar ho, aur clip 1 second se 10 minute ka ho."), 400
    clip.update(start=round(a, 2), end=round(b, 2), status="rendering")
    save(job)
    tasks.put((job, clip))
    return jsonify(ok=True)


@app.post("/api/jobs/<jid>/clips/<int:n>/text")
def retext(jid, n):
    job, text = get(jid), str(request.get_json().get("text", "")).strip()[:5000]
    clip = next((c for c in job["clips"] if c["n"] == n), None) or abort(404)
    if job["status"] != "done" or clip["status"] == "rendering":
        return jsonify(error="Pehle wala kaam khatam hone do."), 409
    if not text or not clip.get("text"):
        return jsonify(error="Captions khaali nahi ho sakte."), 400
    clip["status"] = "rendering"
    save(job)
    tasks.put((job, clip, text))
    return jsonify(ok=True)


@app.get("/media/<jid>/<int:n>.<any(mp4, jpg):ext>")
def clip_file(jid, n, ext):
    job = get(jid)
    f = DATA / jid / f"clip{n}.{ext}"
    if not f.exists():
        abort(404)
    if "download" in request.args:
        clip = next((c for c in job["clips"] if c["n"] == n), None) or abort(404)
        safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", clip["title"]).strip(" .")[:60]
        return send_file(f, as_attachment=True, download_name=f"{n:02} {safe or 'clip'}.{ext}")
    return send_file(f, conditional=True)


@app.get("/")
def home():
    return send_from_directory(HERE / "static", "index.html")


@app.get("/config.js")
def config():
    return app.response_class('window.ENGINE = "";', mimetype="text/javascript")


@app.get("/<path:name>")
def static_file(name):
    return send_from_directory(HERE / "static", name)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--lan", action="store_true", help="same WiFi ke phone se bhi kholo")
    p.add_argument("--port", type=int, default=8765)
    a = p.parse_args()
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise SystemExit(f"{tool} nahi mila. Pehle FFmpeg install karo: winget install Gyan.FFmpeg")
    load_env()
    load_jobs()
    resume_jobs()
    threading.Thread(target=worker, daemon=True).start()
    print(f"\n  Clipping Cuts chal raha hai:  http://localhost:{a.port}")
    print("  AI cuts:", "Claude" if picker.has_claude() else "free AI (isi PC par)" if picker.has_ai()
          else "OFF, basic mode (free AI ke liye setup_ai.bat chalao)")
    if a.lan:
        ACCESS.update(lan=True, code=secrets.token_urlsafe(9))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # packet nahi jaata, sirf apna LAN IP pata chalta hai
            ip = s.getsockname()[0]
        print(f"  Phone par (same WiFi):  http://{ip}:{a.port}/?code={ACCESS['code']}")
    print("  Band karne ke liye Ctrl+C\n", flush=True)
    from waitress import serve
    serve(app, host="0.0.0.0" if a.lan else "127.0.0.1", port=a.port, threads=12,
          max_request_body_size=20 << 30)


if __name__ == "__main__":
    main()
