"""Instala la skill `viajes` en OpenClaw con la ruta real de este proyecto.

La plantilla del repo (público) no lleva rutas personales: usa {{REPO}}. Uso:
    uv run python -m integraciones.openclaw.instalar
"""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PLANTILLA = Path(__file__).parent / "viajes" / "SKILL.md"
SKILLS = Path.home() / ".openclaw" / "workspace" / "skills"


def instalar(skills: Path = SKILLS) -> Path:
    destino = skills / "viajes" / "SKILL.md"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(PLANTILLA.read_text(encoding="utf-8").replace("{{REPO}}", str(REPO)), encoding="utf-8")
    return destino


if __name__ == "__main__":
    if not (REPO / ".venv" / "Scripts" / "viajes.exe").exists():
        sys.exit("Falta .venv\\Scripts\\viajes.exe: corre `uv sync` primero.")
    print(f"Skill instalada en {instalar()}. Reinicia el gateway: openclaw gateway restart")
