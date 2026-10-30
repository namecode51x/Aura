"""Prepara el MODO JARVIS de AURA (OpenJarvis vendorizado).

Hace tres cosas, en orden, y dice la verdad de cada una:

    1. Instala las dependencias de requirements-jarvis.txt.
    2. Compila la extensión Rust `openjarvis_rust` (memoria, knowledge, tools
       nativos). Si no hay toolchain, avisa y sigue: el resto funciona.
    3. Hace un smoke test real (importa OpenJarvis y muestra el estado del
       puente de AURA).

Uso:
    python scripts/setup_jarvis.py              # todo
    python scripts/setup_jarvis.py --skip-rust  # solo dependencias
    python scripts/setup_jarvis.py --require-rust  # falla si Rust no compila
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor" / "openjarvis"
REQUIREMENTS = ROOT / "requirements-jarvis.txt"
CRATE = VENDOR / "rust" / "crates" / "openjarvis-python"


def _run(args: list[str], *, cwd: Path | None = None,
         env: dict[str, str] | None = None, timeout: int | None = None) -> int:
    print("+", " ".join(args), flush=True)
    try:
        return subprocess.call(args, cwd=str(cwd) if cwd else None,
                               env=env, timeout=timeout)
    except FileNotFoundError:
        print(f"  ! no encontré el ejecutable: {args[0]}")
        return 127
    except subprocess.TimeoutExpired:
        print("  ! el comando tardó demasiado y lo corté")
        return 124


def install_python_deps() -> bool:
    if not REQUIREMENTS.is_file():
        print(f"! falta {REQUIREMENTS}")
        return False
    code = _run([sys.executable, "-m", "pip", "install",
                 "-r", str(REQUIREMENTS)])
    if code != 0:
        print("! la instalación de dependencias falló; revisa el error de arriba")
        return False
    print("OK dependencias Python del modo Jarvis")
    return True


def _active_rust_toolchain() -> str:
    """Toolchain instalado (evita que rustup intente bajar el pin 1.89)."""
    env = dict(os.environ)
    try:
        out = subprocess.check_output(
            ["rustup", "show", "active-toolchain"], text=True,
            stderr=subprocess.DEVNULL, timeout=20, env=env)
        name = out.split()[0].strip()
        if name:
            return name
    except Exception:
        pass
    try:
        out = subprocess.check_output(
            ["rustc", "--version"], text=True, stderr=subprocess.DEVNULL,
            timeout=20, env=env)
        # "rustc 1.99.1 (....)" -> "1.99.1"
        parts = out.split()
        if len(parts) >= 2:
            return parts[1]
    except Exception:
        pass
    return ""


def build_rust() -> bool:
    try:
        import openjarvis_rust  # noqa: F401

        print("OK extensión Rust ya instalada")
        return True
    except Exception:
        pass

    if not CRATE.is_dir():
        print(f"! no encontré el crate en {CRATE}")
        return False
    if not (shutil.which("cargo") or shutil.which("rustc")):
        print("! Rust no está instalado (https://rustup.rs). La memoria y "
              "algunos tools quedarán limitados; el resto del modo Jarvis "
              "funciona.")
        return False

    if _run([sys.executable, "-m", "pip", "install", "maturin"]) != 0:
        print("! no pude instalar maturin")
        return False
    maturin = Path(sys.executable).with_name(
        "maturin.exe" if os.name == "nt" else "maturin")
    if not maturin.is_file():
        maturin = Path(shutil.which("maturin") or "maturin")

    env = dict(os.environ)
    env["VIRTUAL_ENV"] = sys.prefix
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get(
        "PATH", "")
    toolchain = _active_rust_toolchain()
    if toolchain:
        env["RUSTUP_TOOLCHAIN"] = toolchain
    target = Path(os.environ.get("CARGO_TARGET_DIR")
                  or (Path(os.environ.get("TEMP", "/tmp")) / "aura_oj_target"))
    env["CARGO_TARGET_DIR"] = str(target)

    print(f"  compilando con {toolchain or 'el toolchain por defecto'} "
          f"(target={target}); puede tardar varios minutos...")
    code = _run([str(maturin), "develop", "--release"],
                cwd=CRATE, env=env, timeout=None)
    if code != 0:
        print("! la extensión Rust no compiló. La memoria/conocimiento de "
              "OpenJarvis queda deshabilitada, pero los agentes, skills y "
              "tools de texto siguen funcionando.")
        return False

    code = _run([sys.executable, "-c", "import openjarvis_rust; "
                 "print('openjarvis_rust OK')"])
    return code == 0


def smoke_test() -> bool:
    sys.path.insert(0, str(ROOT))
    try:
        from aura.jarvis.bridge import JarvisBridge

        bridge = JarvisBridge()
        info = bridge.status()
        print("Estado del puente:")
        print("  disponible:", info["available"])
        print("  versión:", info["version"] or "desconocida")
        print("  proveedores con clave:", ", ".join(info["providers"]) or
              "ninguno (pon tu clave en AURA)")
        print("  modelo de agente:", info["model"])
        print("  skills:", info["skills"], "| tools:", info["tools"])
        print("  Rust:", "sí" if info["rust"] else "no")
        print("  home:", info["home"])
        if not info["available"]:
            print("  detalle:", info["error"])
            return False
        return True
    except Exception as exc:
        print("! smoke test falló:", type(exc).__name__, exc)
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-rust", action="store_true")
    parser.add_argument("--require-rust", action="store_true")
    parser.add_argument("--skip-deps", action="store_true")
    args = parser.parse_args()

    if not VENDOR.is_dir():
        print(f"! falta el framework vendorizado en {VENDOR}")
        print("  Copia OpenJarvis-main a vendor/openjarvis y reintenta.")
        return 2

    deps_ok = True if args.skip_deps else install_python_deps()
    rust_ok = True
    if not args.skip_rust:
        rust_ok = build_rust()
    else:
        try:
            import openjarvis_rust  # noqa: F401
            rust_ok = True
        except Exception:
            rust_ok = False

    smoke_ok = smoke_test() if deps_ok else False
    print()
    print("Resumen: dependencias", "OK" if deps_ok else "FALLARON",
          "| Rust", "OK" if rust_ok else "no disponible",
          "| puente", "OK" if smoke_ok else "con problemas")
    if args.require_rust and not rust_ok:
        return 1
    return 0 if deps_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
