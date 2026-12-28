"""Free AI (llama.cpp + Qwen3 4B) ek baar download karta hai. Beech mein ruk jaye toh dobara chalao."""
import hashlib
import sys
import urllib.request
import zipfile

from local_ai import FOLDER, MODEL, find_server

FILES = [
    ("https://github.com/ggml-org/llama.cpp/releases/download/b13743/llama-b13743-bin-win-vulkan-x64.zip",
     "d6c64cfcc83d06215347d721d76b2ed865e4ae248b09117bb2a3a469b7450832", FOLDER / "llama.zip"),
    ("https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/bc640142c66e1fdd12af0bd68f40445458f3869b/Qwen3-4B-Q4_K_M.gguf",
     "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5", MODEL),
]


def fetch(url, sha, target):
    part = target.with_name(target.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    req = urllib.request.Request(url, headers={"User-Agent": "clipcut-setup", "Range": f"bytes={have}-"})
    try:
        r = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as e:
        if e.code != 416:  # 416 = file pehle se poori hai
            raise
        r = None
    if r:
        if r.status != 206:
            have = 0
        total, shown = have + int(r.headers["Content-Length"]), -1
        with r, open(part, "ab" if have else "wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
                have += len(chunk)
                if have * 20 // total != shown:
                    shown = have * 20 // total
                    print(f"  {target.name}: {have * 100 // total}%", flush=True)
        if have < total:
            raise SystemExit("Internet beech mein toot gaya. Dobara chalao, wahin se aage badhega.")
    h = hashlib.sha256()
    with open(part, "rb") as f:
        while chunk := f.read(1 << 22):
            h.update(chunk)
    if h.hexdigest() != sha:
        part.unlink()
        raise SystemExit(f"{target.name} sahi download nahi hui. Dobara chalao.")
    part.replace(target)


def main():
    if sys.platform != "win32":
        raise SystemExit("Ye setup abhi sirf Windows ke liye hai.")
    FOLDER.mkdir(parents=True, exist_ok=True)
    (url, sha, archive), model = FILES
    if not find_server():
        fetch(url, sha, archive)
        with zipfile.ZipFile(archive) as z:
            z.extractall(FOLDER / "llama")
        archive.unlink()
    if not MODEL.exists():
        fetch(*model)
    print("Free AI taiyaar hai. Ab start.bat dobara chalao.")


if __name__ == "__main__":
    main()
