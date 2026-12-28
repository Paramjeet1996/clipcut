"""Free AI (llama.cpp + Qwen3 4B) ek baar download karta hai. Beech mein ruk jaye toh dobara chalao."""
import sys
import zipfile

from fetch import fetch
from local_ai import FOLDER, MODEL, find_server

FILES = [
    (["https://github.com/ggml-org/llama.cpp/releases/download/b13743/llama-b13743-bin-win-vulkan-x64.zip"],
     "d6c64cfcc83d06215347d721d76b2ed865e4ae248b09117bb2a3a469b7450832", FOLDER / "llama.zip"),
    (["https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/bc640142c66e1fdd12af0bd68f40445458f3869b/Qwen3-4B-Q4_K_M.gguf",
      "https://modelscope.cn/models/Qwen/Qwen3-4B-GGUF/resolve/master/Qwen3-4B-Q4_K_M.gguf"],
     "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5", MODEL),
]


def show(name):
    last = [-1]

    def progress(p):
        if int(p * 20) != last[0]:
            last[0] = int(p * 20)
            print(f"  {name}: {int(p * 100)}%", flush=True)
    return progress


def main():
    if sys.platform != "win32":
        raise SystemExit("Ye setup abhi sirf Windows ke liye hai.")
    FOLDER.mkdir(parents=True, exist_ok=True)
    (urls, sha, archive), (model_urls, model_sha, _) = FILES
    if not find_server():
        fetch(urls, sha, archive, show("program"))
        with zipfile.ZipFile(archive) as z:
            z.extractall(FOLDER / "llama")
        archive.unlink()
    if not MODEL.exists():
        fetch(model_urls, model_sha, MODEL, show("model"))
    print("Free AI taiyaar hai. Ab start.bat dobara chalao.")


if __name__ == "__main__":
    main()
