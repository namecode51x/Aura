"""Install Aura's offline Spanish wake-word model and configure startup."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aura import config, startup  # noqa: E402

MODEL_NAME = "vosk-model-small-es-0.42"
MODEL_URL = f"https://alphacephei.com/vosk/models/{MODEL_NAME}.zip"
MIN_ARCHIVE_BYTES = 20 * 1024 * 1024
MAX_UNPACKED_BYTES = 200 * 1024 * 1024
CHUNK_SIZE = 1024 * 1024


def model_dir() -> Path:
    path = config.data_dir() / "models"
    path.mkdir(parents=True, exist_ok=True)
    return path


def install_deps() -> None:
    try:
        import vosk  # noqa: F401
    except ImportError:
        result = subprocess.call([
            sys.executable, "-m", "pip", "install",
            "--disable-pip-version-check", "vosk>=0.3.45"])
        if result:
            raise SystemExit("No se pudo instalar Vosk; revisa la salida de pip.")


def download_model() -> Path:
    models = model_dir()
    target = models / MODEL_NAME
    if (target / "am" / "final.mdl").is_file():
        print(f"Modelo local listo: {target}")
        return target

    archive_path = models / f"{MODEL_NAME}.zip.part"
    headers = {}
    if archive_path.exists():
        headers["Range"] = f"bytes={archive_path.stat().st_size}-"
    request = urllib.request.Request(MODEL_URL, headers=headers)
    try:
        response = urllib.request.urlopen(request, timeout=90)
    except Exception as exc:
        raise SystemExit(
            f"No pude descargar el modelo español de Vosk: {exc}. "
            "Vuelve a ejecutar el setup para reanudar.") from exc

    total = int(response.headers.get("Content-Length") or 0)
    if response.headers.get("Content-Range"):
        total = int(response.headers["Content-Range"].split("/")[-1])
    resume = (response.status == 206 and archive_path.exists()
              and total > archive_path.stat().st_size)
    mode = "ab" if resume else "wb"
    downloaded = archive_path.stat().st_size if resume else 0
    started = time.monotonic()
    with response, archive_path.open(mode) as output:
        while True:
            chunk = response.read(CHUNK_SIZE)
            if not chunk:
                break
            output.write(chunk)
            downloaded += len(chunk)
            if total:
                print(f"\rModelo: {downloaded / 1024**2:.0f} / "
                      f"{total / 1024**2:.0f} MB", end="", flush=True)
    if total:
        print()
    if downloaded < MIN_ARCHIVE_BYTES:
        raise SystemExit(
            f"El modelo se descargó incompleto ({downloaded} bytes). "
            "Vuelve a ejecutar el setup.")

    with tempfile.TemporaryDirectory(
            prefix="aura-vosk-", dir=str(models)) as temporary:
        staging = Path(temporary)
        try:
            with zipfile.ZipFile(archive_path) as archive:
                members = archive.infolist()
                expanded = sum(member.file_size for member in members)
                for member in members:
                    name = PurePosixPath(member.filename)
                    if name.is_absolute() or ".." in name.parts:
                        raise SystemExit("El ZIP del modelo contiene una ruta inválida.")
                if expanded > MAX_UNPACKED_BYTES:
                    raise SystemExit("El ZIP del modelo supera el tamaño permitido.")
                archive.extractall(staging)
        except (OSError, zipfile.BadZipFile) as exc:
            raise SystemExit(f"El ZIP del modelo no es válido: {exc}") from exc

        extracted = staging / MODEL_NAME
        if not (extracted / "am" / "final.mdl").is_file():
            raise SystemExit("El ZIP no contiene el modelo Vosk esperado.")
        if target.exists():
            raise SystemExit(f"El destino del modelo ya existe y está incompleto: {target}")
        shutil.move(str(extracted), str(target))

    archive_path.unlink()
    elapsed = time.monotonic() - started
    print(f"Modelo instalado en {target} ({elapsed:.1f} s)")
    return target


def verify_model(path: Path) -> None:
    try:
        from vosk import Model, SetLogLevel
    except ImportError as exc:
        raise SystemExit(
            "Falta Vosk. Ejecuta de nuevo con --install-deps.") from exc
    SetLogLevel(-1)
    Model(str(path))
    print("Vosk cargó el modelo español correctamente.")


def configure(wake_word: bool, autostart: bool) -> None:
    settings = config.Settings()
    if wake_word:
        settings.set("voice_input_mode", "wake_word")
        settings.set("wake_word_enabled", True)
    if autostart:
        settings.set("autostart", True)
        try:
            startup.set_windows_startup(True)
        except Exception:
            settings.set("autostart", False)
            raise
        print("Aura se iniciará al iniciar sesión en Windows.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Configura la activación local «Aura» para AURA Desktop")
    parser.add_argument("--install-deps", action="store_true",
                        help="instala Vosk en el intérprete actual")
    parser.add_argument("--enable-wake-word", action="store_true",
                        help="activa «Aura» como modo de entrada")
    parser.add_argument("--enable-startup", action="store_true",
                        help="inicia Aura al iniciar sesión en Windows")
    parser.add_argument("--verify", action="store_true",
                        help="carga el modelo local como prueba")
    args = parser.parse_args()

    if args.install_deps:
        install_deps()
    path = download_model()
    if args.verify:
        verify_model(path)
    if args.enable_wake_word or args.enable_startup:
        configure(args.enable_wake_word, args.enable_startup)
    print("Listo. Di «Aura» seguido de tu pedido; la detección y "
          "transcripción se hacen localmente.")


if __name__ == "__main__":
    main()
