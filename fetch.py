"""Badi file download: ruk jaye toh wahin se aage, ek site na chale toh doosri, aur aakhir mein checksum."""
import hashlib
import urllib.error
import urllib.request


def _pull(url, part, progress):
    have = part.stat().st_size if part.exists() else 0
    req = urllib.request.Request(url, headers={"User-Agent": "clipcut", "Range": f"bytes={have}-"})
    try:
        r = urllib.request.urlopen(req, timeout=20)
    except urllib.error.HTTPError as e:
        if e.code == 416:  # file pehle se poori hai
            return
        raise
    with r:
        if r.status != 206:
            have = 0
        total = have + int(r.headers.get("Content-Length") or 0)
        with open(part, "ab" if have else "wb") as f:
            while chunk := r.read(1 << 18):
                f.write(chunk)
                have += len(chunk)
                progress(min(1, have / total) if total else 0)
    if have < total:
        raise OSError("connection beech mein toot gaya")


def fetch(urls, sha, target, progress=lambda p: None):
    part, error = target.with_name(target.name + ".part"), None
    for url in urls * 3:
        try:
            _pull(url, part, progress)
        except OSError as e:
            error = e
            continue
        h = hashlib.sha256()
        with open(part, "rb") as f:
            while chunk := f.read(1 << 22):
                h.update(chunk)
        if h.hexdigest() == sha:
            part.replace(target)
            return
        part.unlink()
        error = OSError("file sahi nahi aayi")
    raise OSError(f"{target.name} download nahi hui: {error}")
