"""Download Vosk's local speaker embedding model for Aura."""

from __future__ import annotations

import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aura import config  # noqa: E402

MODEL_NAME = "vosk-model-spk-0.4"
MODEL_URL = f"https://alphacephei.com/vosk/models/{MODEL_NAME}.zip"
MAX_ARCHIVE_BYTES = 25 * 1024 * 1024
MAX_UNPACKED_BYTES = 100 * 1024 * 1024
REQUIRED_FILES = ("final.ext.raw", "mean.vec", "mfcc.conf", "transform.mat")


def model_dir() -> Path:
    path = config.data_dir() / "models"
    path.mkdir(parents=True, exist_ok=True)
    return path


def download_model() -> Path:
    models = model_dir()
    target = models / MODEL_NAME
    if target.is_dir() and all((target / name).is_file() for name in REQUIRED_FILES):
        print(f"Modelo local de identidad de voz listo: {target}")
        return target
    if target.exists():
        raise ValueError(f"El directorio del modelo existe pero está incompleto: {target}")

    archive_path = models / f"{MODEL_NAME}.zip"
    request = urllib.request.Request(
        MODEL_URL,
        headers={"User-Agent": "Aura/1.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            content_length = int(response.headers.get("Content-Length", "0"))
            if content_length <= 0 or content_length > MAX_ARCHIVE_BYTES:
                raise ValueError("El tamaño del modelo de voz no es válido.")
            downloaded = 0
            with archive_path.open("wb") as output:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    downloaded += len(chunk)
                    if downloaded > MAX_ARCHIVE_BYTES:
                        raise ValueError("El modelo supera el tamaño máximo permitido.")
                    output.write(chunk)
            if downloaded != content_length:
                raise ValueError("La descarga del modelo de voz quedó incompleta.")
    except Exception:
        archive_path.unlink(missing_ok=True)
        raise

    with tempfile.TemporaryDirectory(prefix="aura-speaker-", dir=models) as temporary:
        staging = Path(temporary)
        try:
            with zipfile.ZipFile(archive_path) as archive:
                members = archive.infolist()
                if len(members) > 500:
                    raise ValueError("El modelo contiene demasiados archivos.")
                if sum(member.file_size for member in members) > MAX_UNPACKED_BYTES:
                    raise ValueError("El modelo de voz supera el tamaño descomprimido permitido.")
                for member in members:
                    name = PurePosixPath(member.filename)
                    is_symlink = (member.external_attr >> 16) & 0o170000 == 0o120000
                    if name.is_absolute() or ".." in name.parts or is_symlink:
                        raise ValueError("El ZIP del modelo contiene una ruta no válida.")
                archive.extractall(staging)
        except (OSError, zipfile.BadZipFile) as exc:
            raise ValueError(f"El ZIP del modelo de voz no es válido: {exc}") from exc

        extracted = staging / MODEL_NAME
        if not extracted.is_dir() or not all((extracted / name).is_file() for name in REQUIRED_FILES):
            raise ValueError("El modelo descargado no contiene los archivos esperados.")
        shutil.move(str(extracted), str(target))

    archive_path.unlink()
    print(f"Modelo de identidad de voz instalado en {target}")
    return target


if __name__ == "__main__":
    download_model()
