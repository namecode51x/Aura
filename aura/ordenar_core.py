"""Ordena los archivos sueltos de una carpeta, con vista previa y deshacer.

Reglas: nunca borra, nunca sobrescribe, no entra en subcarpetas y solo aplica
exactamente el plan que se mostró (plan_id).
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
import time
import uuid
from datetime import datetime
from pathlib import Path

CATEGORIAS = {
    "Imágenes": "jpg jpeg png gif webp bmp svg heic tif tiff",
    "Videos": "mp4 mkv avi mov webm wmv",
    "Música": "mp3 wav flac m4a ogg aac",
    "Documentos": "pdf doc docx txt md odt rtf xls xlsx csv ods ppt pptx odp epub",
    "Comprimidos": "zip rar 7z tar gz",
    "Instaladores": "exe msi msix appx iso",
    "Código": "py js ts lua luau json html css java c cpp cs rs go",
}
POR_EXTENSION = {"." + ext: cat for cat, exts in CATEGORIAS.items() for ext in exts.split()}
INCOMPLETOS = {".crdownload", ".part", ".partial", ".tmp", ".download", ".opdownload"}
INTOCABLES = {"desktop.ini", "thumbs.db"}
MAX_ARCHIVOS = 500
SEGUNDOS_RECIENTE = 120


def _raices_por_defecto() -> list[Path]:
    return [Path.home() / "Downloads"]


def _logs_por_defecto() -> Path:
    return Path.home() / ".aura" / "ordenar_logs"


def _fallo(texto: str) -> dict:
    return {"ok": False, "verified": False, "texto": texto}


def _es_enlace(path: Path) -> bool:
    isjunction = getattr(os.path, "isjunction", None)  # Python 3.12+
    return path.is_symlink() or bool(isjunction and isjunction(path))


def _validar(carpeta, raices) -> Path:
    raices = [Path(r).expanduser().resolve() for r in (raices or _raices_por_defecto())]
    root = Path(carpeta).expanduser() if carpeta else raices[0]
    if _es_enlace(root) or not root.is_dir():
        raise ValueError("La carpeta no existe o es un enlace.")
    root = root.resolve()
    if not any(root == r or root.is_relative_to(r) for r in raices):
        permitidas = ", ".join(str(r) for r in raices)
        raise ValueError(f"Solo puedo ordenar dentro de: {permitidas}")
    return root


def _motivo_para_saltar(path: Path, info: os.stat_result, ahora: float) -> str | None:
    name = path.name.lower()
    ocultos = getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 2) | getattr(stat, "FILE_ATTRIBUTE_SYSTEM", 4)
    if name.startswith((".", "~$")) or name in INTOCABLES:
        return "oculto o del sistema"
    if getattr(info, "st_file_attributes", 0) & ocultos:
        return "oculto o del sistema"
    if path.suffix.lower() in INCOMPLETOS:
        return "descarga incompleta"
    if path.suffix.lower() == ".lnk":
        return "acceso directo"
    if ahora - info.st_mtime < SEGUNDOS_RECIENTE:
        return "modificado hace menos de 2 minutos"
    return None


def _destino_libre(folder: Path, name: str, reservados: set[str]) -> Path:
    stem, suffix = Path(name).stem, Path(name).suffix
    candidate, number = folder / name, 2
    while os.path.lexists(candidate) or str(candidate).casefold() in reservados:
        candidate = folder / f"{stem} ({number}){suffix}"
        number += 1
    reservados.add(str(candidate).casefold())
    return candidate


def planificar(carpeta=None, por_fecha: bool = False, raices=None, ahora: float | None = None) -> dict:
    """Vista previa. No cambia nada."""
    try:
        root = _validar(carpeta, raices)
        entries = sorted(root.iterdir(), key=lambda p: p.name.casefold())
    except (ValueError, OSError) as exc:
        return _fallo(str(exc))
    ahora = time.time() if ahora is None else ahora
    moves, skipped, huellas, reservados = [], [], [], set()
    pendientes = 0
    for path in entries:
        try:
            if _es_enlace(path):
                skipped.append((path.name, "enlace"))
                continue
            info = path.lstat()
        except OSError:
            skipped.append((path.name, "no se pudo leer"))
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        motivo = _motivo_para_saltar(path, info, ahora)
        if motivo:
            skipped.append((path.name, motivo))
            continue
        if len(moves) >= MAX_ARCHIVOS:
            pendientes += 1
            continue
        folder = root / POR_EXTENSION.get(path.suffix.lower(), "Otros")
        if por_fecha:
            folder = folder / datetime.fromtimestamp(info.st_mtime).strftime("%Y-%m")
        chain = [folder] if folder.parent == root else [folder.parent, folder]
        if any(os.path.lexists(f) and (_es_enlace(f) or not f.is_dir()) for f in chain):
            skipped.append((path.name, "la carpeta de destino no es una carpeta normal"))
            continue
        target = _destino_libre(folder, path.name, reservados)
        moves.append({"origen": path.name, "destino": target.relative_to(root).as_posix()})
        huellas.append([path.name, moves[-1]["destino"], info.st_size, info.st_mtime_ns])

    plan_id = hashlib.sha256(json.dumps([str(root), huellas]).encode("utf-8")).hexdigest()[:12]
    if not moves:
        texto = f"No hay nada que ordenar en {root}."
    else:
        lineas = [f"Vista previa para {root} (todavía no moví nada):"]
        lineas += [f"- {m['origen']} → {m['destino']}" for m in moves[:40]]
        if len(moves) > 40:
            lineas.append(f"...y {len(moves) - 40} más.")
        lineas.append(f"Total: {len(moves)} archivos. Plan: {plan_id}")
        texto = "\n".join(lineas)
    if skipped:
        texto += f"\nDejo en su sitio {len(skipped)}: " + "; ".join(
            f"{n} ({m})" for n, m in skipped[:10])
    if pendientes:
        texto += f"\nQuedan {pendientes} para otra pasada (tope {MAX_ARCHIVOS})."
    return {"ok": True, "verified": True, "texto": texto, "carpeta": str(root),
            "plan_id": plan_id, "movimientos": moves, "saltados": skipped}


def _guardar(log: Path, data: dict) -> None:
    temp = log.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temp, log)


def _mover(source: Path, target: Path) -> None:
    if os.path.lexists(target):
        raise FileExistsError("el destino ya existe")
    os.rename(source, target)  # en Windows tampoco sobrescribe
    if os.path.lexists(source) or not os.path.lexists(target):
        raise OSError("no se pudo verificar el movimiento")


def aplicar(carpeta=None, plan_id: str = "", por_fecha: bool = False, raices=None,
            logs=None, ahora: float | None = None, cancelado=None) -> dict:
    """Mueve los archivos del plan mostrado. `cancelado` es un threading.Event opcional."""
    plan = planificar(carpeta, por_fecha, raices, ahora)
    if not plan["ok"]:
        return plan
    if plan["plan_id"] != plan_id:
        return _fallo("El plan no coincide (la carpeta cambió). Pide la vista previa otra vez.")
    if not plan["movimientos"]:
        return _fallo("No hay nada que ordenar.")
    root = Path(plan["carpeta"])
    logs = Path(logs) if logs else _logs_por_defecto()
    logs.mkdir(parents=True, exist_ok=True)
    log = logs / f"{time.time_ns():020d}-{uuid.uuid4().hex[:6]}.json"
    data = {"carpeta": str(root), "deshecho": False, "movimientos": []}
    _guardar(log, data)
    errores = []
    for move in plan["movimientos"]:
        if cancelado is not None and cancelado.is_set():
            errores.append("cancelado antes de terminar")
            break
        source, target = root / move["origen"], root / move["destino"]
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.parent.resolve().is_relative_to(root):
                raise OSError("el destino sale de la carpeta")
            # se anota antes de mover: si el proceso muere, deshacer sigue funcionando
            data["movimientos"].append(move)
            _guardar(log, data)
            _mover(source, target)
        except OSError as exc:
            if move in data["movimientos"] and os.path.lexists(source):
                data["movimientos"].remove(move)
                _guardar(log, data)
            errores.append(f"{move['origen']}: {exc.strerror or exc}")
    movidos = len(data["movimientos"])
    texto = f"Moví {movidos} de {len(plan['movimientos'])} archivos."
    if errores:
        texto += " Problemas: " + "; ".join(errores[:10])
    if movidos:
        texto += " Puedes decir «deshaz el orden»."
    return {"ok": not errores, "verified": movidos > 0, "texto": texto,
            "movidos": movidos, "errores": errores}


def deshacer(carpeta=None, raices=None, logs=None) -> dict:
    """Revierte la última pasada de esa carpeta."""
    try:
        root = _validar(carpeta, raices)
    except (ValueError, OSError) as exc:
        return _fallo(str(exc))
    logs = Path(logs) if logs else _logs_por_defecto()
    for log in sorted(logs.glob("*.json"), reverse=True):
        try:
            data = json.loads(log.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("carpeta") != str(root) or data.get("deshecho") or not data.get("movimientos"):
            continue
        quedan, errores, devueltos = [], [], 0
        for move in reversed(data["movimientos"]):
            source, target = root / move["destino"], root / move["origen"]
            try:
                inside = (source.parent.resolve().is_relative_to(root)
                          and target.parent.resolve() == root)
                if not inside:
                    raise OSError("ruta fuera de la carpeta")
                if not os.path.lexists(source):
                    # nunca se movió, o tú ya lo sacaste: no se reintenta para siempre
                    if not os.path.lexists(target):
                        errores.append(f"{move['origen']}: ya no está donde lo dejé")
                    continue
                _mover(source, target)
                devueltos += 1
            except OSError as exc:
                quedan.insert(0, move)
                errores.append(f"{move['origen']}: {exc.strerror or exc}")
        data["movimientos"], data["deshecho"] = quedan, not quedan
        _guardar(log, data)
        texto = f"Devolví {devueltos} archivos a su lugar."
        if errores:
            texto += " No pude con: " + "; ".join(errores[:10])
        return {"ok": not errores, "verified": devueltos > 0, "texto": texto,
                "devueltos": devueltos, "errores": errores}
    return _fallo("No tengo ningún orden que deshacer en esa carpeta.")
