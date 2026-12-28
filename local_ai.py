"""Free AI jo isi PC par chalta hai: llama.cpp ka server + Qwen3 4B."""
import ctypes
import json
import os
import re
import secrets
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

FOLDER = Path.home() / "ClippingCuts" / "ai"
MODEL = FOLDER / "Qwen3-4B-Q4_K_M.gguf"


def find_server():
    return next((FOLDER / "llama").rglob("llama-server.exe"), None)


def ready():
    return MODEL.exists() and find_server() is not None


def die_with_us(proc):
    """Windows Job Object: ye app band ho (crash bhi) toh AI program bhi band ho jaye."""
    if os.name != "nt":
        return None
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = w.HANDLE
    k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    job = k.CreateJobObjectW(None, None)
    info = (ctypes.c_byte * 144)()  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION, 64-bit
    ctypes.c_uint32.from_buffer(info, 16).value = 0x2000  # KILL_ON_JOB_CLOSE
    k.SetInformationJobObject(job, 9, info, len(info))
    k.AssignProcessToJobObject(job, int(proc._handle))
    return job  # handle khula rehna chahiye


def pick_device(server):
    """Laptop mein do GPU hon toh NVIDIA wala, warna llama.cpp khud chune."""
    try:
        text = subprocess.run([str(server), "--list-devices"], capture_output=True, timeout=30,
                              stdin=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                              ).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return []
    m = re.search(r"^\s*(\S+): .*NVIDIA", text, re.M)
    return ["--device", m[1]] if m else []


class LocalAI:
    """`with LocalAI() as ai:` ke andar hi model memory mein rehta hai."""

    restarts = 0

    def __enter__(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.url, self.key = f"http://127.0.0.1:{port}", secrets.token_hex(16)
        server = find_server()
        self.log = open(FOLDER / "server.log", "ab" if self.restarts else "wb")
        self.proc = subprocess.Popen(
            [str(server), "-m", str(MODEL), "--host", "127.0.0.1", "--port", str(port),
             "-c", "4096", "-np", "1", "--jinja",
             "--cache-ram", "0", *pick_device(server)],
            env={**os.environ, "LLAMA_API_KEY": self.key},
            stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.job = die_with_us(self.proc)
        try:
            for _ in range(240):
                if self.proc.poll() is not None:
                    raise RuntimeError("Free AI chalu nahi hua")
                try:
                    with urllib.request.urlopen(self.url + "/health", timeout=2):
                        return self
                except OSError:
                    time.sleep(0.5)
            raise RuntimeError("Free AI chalu hone mein bahut der laga raha hai")
        except BaseException:
            self.__exit__()
            raise

    def __exit__(self, *_):
        self.proc.kill()
        self.proc.wait()
        self.log.close()
        if self.job:
            ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(self.job))
            self.job = None

    def ask(self, system, user, schema):
        while True:
            try:
                return self._ask(system, user, schema)
            except OSError:
                time.sleep(1)
                if self.proc.poll() is None or self.restarts == 3:
                    raise
                self.log.write(f"\n== band hua, code {self.proc.returncode}, dobara chalu ==\n".encode())
                self.__exit__()
                self.restarts += 1
                self.__enter__()

    def _ask(self, system, user, schema):
        body = {"messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "temperature": 0, "max_tokens": 400, "cache_prompt": True,
                "chat_template_kwargs": {"enable_thinking": False},
                "response_format": {"type": "json_schema",
                                    "json_schema": {"name": "clip", "strict": True, "schema": schema}}}
        req = urllib.request.Request(self.url + "/v1/chat/completions", json.dumps(body).encode(),
                                     {"Content-Type": "application/json", "Authorization": "Bearer " + self.key})
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.loads(json.load(r)["choices"][0]["message"]["content"])
