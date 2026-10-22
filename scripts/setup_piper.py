"""Piper voice setup for AURA Desktop (local TTS backend, runs offline).

Mirror of setup_kokoro.py, same honest contract:

  1) installs the optional pip dependency into the CURRENT interpreter
     (`--install-deps`): piper-tts
  2) downloads ONE voice (onnx + onnx.json) from the official HF repo into
     %LOCALAPPDATA%\\AURA Desktop\\models\\piper

Default voice: es_MX-ald-medium (espanol de Mexico, ~63 MB). Others from
https://huggingface.co/rhasspy/piper-voices es/es_ES/... list.

Nothing here switches the app to Piper by itself: after setup, say
"usa piper" is NOT wired (Piper se elige con 'tts_engine': 'piper' en
settings.json o en el panel de ajustes si aparece); el resto del pipeline
(streaming por frases, overlay) funciona igual porque piper implementa la
misma interfaz TTSProvider.

Usage:
    python scripts/setup_piper.py                 # download es_MX-ald-medium
    python scripts/setup_piper.py --install-deps  # + pip deps first
    python scripts/setup_piper.py --voice es_ES-carlfm-x_low
    python scripts/setup_piper.py --verify        # quick synth check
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

HF_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0"
CHUNK = 1 * 1024 * 1024


def voice_urls(voice: str) -> tuple[str, str]:
    """voice 'es_MX-ald-medium' -> (url onnx, url json)."""
    if "_" not in voice:
        raise SystemExit("voz invalida: usa el formato es_XX-nombre-calidad")
    lang, rest = voice.split("_", 1)          # es, MX-ald-medium
    locale_id, model_id = rest.split("-", 1)  # MX, ald-medium
    quality = model_id.rsplit("-", 1)[-1]
    base = f"{HF_BASE}/{lang}/{lang}_{locale_id}/{model_id.rsplit('-', 1)[0]}/{quality}/{voice}"
    return f"{base}.onnx", f"{base}.onnx.json"


def deps_missing() -> list[str]:
    missing = []
    for name in ("piper",):
        try:
            __import__(name)
        except Exception:
            missing.append(name)
    return missing


def install_deps() -> None:
    missing = deps_missing()
    if not missing:
        print("deps ya instaladas: piper-tts -- ok")
        return
    print("instalando deps opcionales de voz:", ", ".join(missing))
    if subprocess.call([sys.executable, "-m", "pip", "install",
                        "--disable-pip-version-check", "piper-tts"]) != 0:
        sys.exit("pip fallo; revisa la salida de arriba")


def model_dir() -> Path:
    path = config.data_dir() / "models" / "piper"
    path.mkdir(parents=True, exist_ok=True)
    return path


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
    if mode == "wb" and partial.exists():
        partial.unlink()

    t0 = time.time()
    last_print = 0.0
    done = partial.stat().st_size if mode == "ab" else 0
    with open(partial, mode) as out:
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
                      f"({speed:.1f} MB/s)")
                sys.stdout.flush()
                last_print = now
    got = partial.stat().st_size
    if got < min_bytes:
        partial.unlink()
        raise SystemExit(f"{name} quedo incompleto "
                         f"({got / (1024 * 1024):.1f} MB < minimo "
                         f"{min_bytes / (1024 * 1024):.0f} MB); re-run.")
    partial.replace(target)
    print(f"  {name}: listo ({got / (1024 * 1024):.1f} MB) -> {target}")
    return target


def verify() -> None:
    root = model_dir()
    onnx_files = list(root.glob("*.onnx")) if root.is_dir() else []
    missing = deps_missing()
    if missing:
        print("faltan deps:", ", ".join(missing))
        return
    if not onnx_files:
        print("no hay modelos .onnx en", root)
        return
    onnx = onnx_files[0]
    t0 = time.time()
    try:
        from aura.tts_provider import sanitize_piper_config
    except Exception:
        from tts_provider import sanitize_piper_config
    from piper import PiperVoice

    sanitize_piper_config(str(onnx) + ".json")
    voice = PiperVoice.load(str(onnx), config_path=str(onnx) + ".json")
    chunks = list(voice.synthesize("prueba de piper"))
    total = sum(len(c.audio_int16_bytes) for c in chunks)
    rate = chunks[0].sample_rate if chunks else 0
    print(f"modelo {onnx.name} cargado en {time.time() - t0:.1f}s y "
          f"sintetizo {total / rate:.2f} s de audio a {rate} Hz")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="setup de la voz local Piper para AURA")
    parser.add_argument("--install-deps", action="store_true")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--voice", default="es_MX-ald-medium",
                        help="id de voz del repo rhasspy/piper-voices")
    args = parser.parse_args()

    if args.install_deps:
        install_deps()
    if args.verify:
        verify()
        return

    if not deps_missing():
        print("(deps ya instaladas; si quieres --install-deps igual corre "
              "pip)")
    voice = args.voice.strip()
    onnx_url, json_url = voice_urls(voice)
    min_onnx = 2 * 1024 * 1024        # todas las voces pesan > 2 MB
    print(f"descargando {voice} ...")
    download(voice + ".onnx", onnx_url, min_onnx)
    download(voice + ".onnx.json", json_url, 1024)
    print("listo. en settings usa 'tts_engine': 'piper' (o 'piper_voice'"
          " para elegir entre modelos descargados).")


if __name__ == "__main__":
    main()
