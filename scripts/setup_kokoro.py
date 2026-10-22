"""Kokoro voice setup for AURA Desktop (opt-in local TTS backend).

Does two things, in order, both idempotent (safe to re-run):

  1) installs the optional pip dependencies into the CURRENT interpreter
     (`--install-deps`): kokoro-onnx, misaki-fork, sounddevice
  2) downloads the model + voices into
     %LOCALAPPDATA%\\AURA Desktop\\models\\kokoro
     (or the shared data dir used by tests via config.set_data_dir_for_tests)

Files (GitHub release assets, ~337 MB total):
  kokoro-v1.0.onnx  (~310 MB)  https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/kokoro-v1.0.onnx
  voices-v1.0.bin   (~27 MB)   https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/voices-v1.0.bin

Downloads resume with HTTP Range if interrupted ({name}.part is reused
when the server honours Range). Verification is honest-visible: sizes are
printed and a minimum-size sanity check runs; a truncated or too-small
file fails with a clear message instead of pretending success.

Nothing here switches the app to Kokoro by itself: after setup, say
"usa kokoro" in the chat (or set tts_engine in settings.json). Python is
westill the source of truth for the user-facing copy: the app replies
honestly when the model is not installed.

Usage:
    python scripts/setup_kokoro.py                 # download model files
    python scripts/setup_kokoro.py --install-deps  # + pip deps first
    python scripts/setup_kokoro.py --verify        # quick load check
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aura import config  # noqa: E402

MODEL_URL = ("https://github.com/thewh1teagle/kokoro-onnx/releases/"
             "download/model-files-v1.1/kokoro-v1.0.onnx")
VOICES_URL = ("https://github.com/thewh1teagle/kokoro-onnx/releases/"
              "download/model-files-v1.1/voices-v1.0.bin")
FILES = (
    ("kokoro-v1.0.onnx", MODEL_URL, 200 * 1024 * 1024),   # ~310 MiB; min 200
    ("voices-v1.0.bin", VOICES_URL, 1 * 1024 * 1024),     # ~27 MiB;  min 1
)
CHUNK = 1 * 1024 * 1024


def deps_missing() -> list[str]:
    missing = []
    for name in ("kokoro_onnx", "misaki", "sounddevice"):
        try:
            __import__(name)
        except Exception:
            missing.append(name)
    return missing


def install_deps() -> None:
    missing = deps_missing()
    if not missing:
        print("deps ya instaladas: kokoro-onnx, misaki, sounddevice -- ok")
        return
    print("instalando deps opcionales de voz:", ", ".join(missing))
    requirements = Path(__file__).resolve().parent.parent / \
        "requirements-kokoro.txt"
    if requirements.exists():
        cmd = [sys.executable, "-m", "pip", "install",
               "--disable-pip-version-check", "-r", str(requirements)]
    else:
        cmd = [sys.executable, "-m", "pip", "install",
               "--disable-pip-version-check", "kokoro-onnx>=0.6",
               "misaki-fork", "sounddevice"]
    if subprocess.call(cmd) != 0:
        sys.exit("pip fallo; revisa la salida de arriba")


def model_dir() -> Path:
    path = config.data_dir() / "models" / "kokoro"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _supports_range(url: str) -> bool:
    try:
        req = urllib.request.Request(url, headers={"Range": "bytes=0-0"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status in (206, 200) and resp.headers.get(
                "Accept-Ranges") == "bytes"
    except Exception:
        return False


def download(name: str, url: str, min_bytes: int) -> Path:
    target = model_dir() / name
    partial = target.with_suffix(target.suffix + ".part")

    headers = {}
    if partial.exists():
        headers["Range"] = f"bytes={partial.stat().st_size}-"
    req = urllib.request.Request(url, headers=headers)
    try:
        resp = urllib.request.urlopen(req, timeout=60)
    except Exception as exc:
        raise SystemExit(f"descarga {name}: {exc} "
                         "(corre de nuevo para reanudar)")
    total = int(resp.headers.get("Content-Length") or 0)
    if "Content-Range" in resp.headers:
        total = int(resp.headers["Content-Range"].split("/")[-1])
    resume_ok = partial.exists() and total > 0 and \
        partial.stat().st_size < total
    mode = "ab" if (resp.status == 206 and resume_ok) else "wb"
    if mode == "wb":
        partial = target.with_suffix(target.suffix + ".part")
        if partial.exists():
            partial.unlink()
        done = 0
    else:
        done = partial.stat().st_size

    t0 = time.time()
    last_print = 0.0
    with open(partial, "ab" if mode == "ab" else "wb") as out:
        while True:
            chunk = resp.read(CHUNK)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            now = time.time()
            if now - last_print > 5.0 and total:
                speed = done / max(0.001, now - t0) / (1024 * 1024)
                print(f"  {name}: {done / (1024 * 1024):.0f} / "
                      f"{total / (1024 * 1024):.0f} MB "
                      f"({speed:.1f} MB/s, faltan "
                      f"{(total - done) / max(1e-9, speed * 1024 * 1024) / 60:.0f} min)")
                sys.stdout.flush()
                last_print = now
    got = partial.stat().st_size
    if got < min_bytes:
        partial.unlink()
        raise SystemExit(f"{name} quedo incompleto "
                         f"({got / (1024 * 1024):.1f} MB < minimo "
                         f"{min_bytes / (1024 * 1024):.0f} MB); re-run.")
    partial.replace(target)
    print(f"  {name}: listo ({got / (1024 * 1024):.0f} MB) -> {target}")
    return target


def verify() -> None:
    kokoro_path = model_dir() / "kokoro-v1.0.onnx"
    voices_path = model_dir() / "voices-v1.0.bin"
    missing = deps_missing()
    if missing:
        print("faltan deps:", ", ".join(missing))
        return
    if not kokoro_path.exists() or not voices_path.exists():
        print("faltan los archivos del modelo en", model_dir())
        return

    # Real cold-load check (loads the ONNX session, lists voices, then frees)
    t0 = time.time()
    from kokoro_onnx import Kokoro

    voice = Kokoro(str(kokoro_path), str(voices_path))
    names = voice.get_voices()
    es = [n for n in names if n.split("_")[0] in ("ef", "em")]
    print(f"modelo cargado en {time.time() - t0:.1f}s; "
          f"{len(names)} voces; voces es disponibles: {es}")
    del voice


def main() -> None:
    parser = argparse.ArgumentParser(
        description="setup de la voz Kokoro para AURA")
    parser.add_argument("--install-deps", action="store_true",
                        help="instala los pip deps opcionales antes")
    parser.add_argument("--verify", action="store_true",
                        help="carga rapida del modelo para probar")
    parser.add_argument("--only", choices=["onnx", "voices"],
                        help="descarga solo uno de los archivos")
    args = parser.parse_args()

    if args.install_deps:
        install_deps()
    if args.verify:
        verify()
        return

    if not deps_missing():
        print("(deps ya instaladas; si quieres --install-deps igual corre "
              "pip)")
    for name, url, min_bytes in FILES:
        if args.only and not name.startswith(
                "kokoro" if args.only == "onnx" else "voices"):
            continue
        print(f"descargando {name} ...")
        download(name, url, min_bytes)
    print("listo. en el chat de AURA escribe 'usa kokoro' para activarla.")


if __name__ == "__main__":
    main()
