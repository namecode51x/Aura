# -*- coding: utf-8 -*-
"""Demo del punto 3: muestra que se salta cada archivo y POR QUE."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aura.knowledge import KnowledgeIndex  # noqa: E402

tmp = Path(tempfile.mkdtemp(prefix="aura_demo_"))
src = tmp / "proyecto"
src.mkdir()

files = {
    # --- legítimos que DEBEN indexarse (antes falsos positivos) ---
    "KeyboardController.lua": "local self = KeyboardController.new()",
    "KeybindService.luau": "local KeybindService = {}",
    "monkey.py": "import monkey",
    "password_validator.py": "def validate(pwd: str) -> bool:\n    return len(pwd) > 8\n",
    "api_key.txt": "sk-xxxxx  <- placeholder corto de ejemplo",
    "creds.json": "{\"nota\": \"nombre generico, contenido inofensivo\"}",
    "readme.md": "La reunion se movio al viernes",
    # --- sensibles por NOMBRE ---
    ".env": "GROQ_KEY=real",
    "credentials.json": "{}",
    "passwords.csv": "usuario,en la vida real seria una contrasea",
    "secret_keys.md": "notas sensibles",
    "id_rsa": "-----BEGIN OPENSSH PRIVATE KEY-----",
    "server.key": "contenido de llave",
    "auth.pem": "-----BEGIN CERTIFICATE-----",
    # --- sensibles por CONTENIDO ---
    "config_normal.py": 'GROQ_KEY = "gsk_a1B2c3D4e5F6g7H8i9J0k1L2m3"',  # typo incluido a proposito
    "backup.txt": "notas\n-----BEGIN PRIVATE KEY-----\nMIIEvQ\n",
    # --- otros saltos ---
    "foto.png": "binario de imagen? no: por extension",
    "grande.txt": "palabra " * 120000,   # > 512 KB
    "oculto.txt": "esta en carpeta oculta",
    "node_modules/lib.js": "// nunca",
}
for rel, content in files.items():
    p = src / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
(src / ".secrets-dir").mkdir(exist_ok=True)
(src / ".secrets-dir" / "interno.txt").write_text("oculto", encoding="utf-8")

idx = KnowledgeIndex(tmp / "demo.db")
idx.add_folder(src)
report = idx.reindex()
print(report.display())
print()
hits = idx.search("reunion")
print("Busqueda 'reunion' ->", len(hits), "resultado(s):", hits[0].evidence_line() if hits else "-")
idx.close()
