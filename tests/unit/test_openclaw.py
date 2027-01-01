import re
from pathlib import Path

import typer.main

from integraciones.openclaw.instalar import PLANTILLA, instalar
from viajes.cli.main import app

PRIVADOS = {"pasaporte", "documentos", "perfil", "desbloquear"}  # datos personales o configuración


def _comandos():
    return typer.main.get_command(app).commands


def test_la_skill_solo_usa_comandos_que_existen_con_json_y_ninguno_privado():
    texto = PLANTILLA.read_text(encoding="utf-8")
    llamadas = re.findall(r"viajes\.exe ([a-z]+)([^\n`]*)", texto)
    assert len(llamadas) >= 8
    comandos = _comandos()
    for nombre, resto in llamadas:
        assert nombre in comandos and nombre not in PRIVADOS, nombre
        assert any("--json" in p.opts for p in comandos[nombre].params), nombre
        assert "--json" in resto, f"{nombre}{resto}"  # OpenClaw lee JSON estable, no la tabla


def test_la_skill_cumple_el_formato_de_openclaw():
    texto = PLANTILLA.read_text(encoding="utf-8")
    cabecera = texto.split("---")[1]
    assert re.search(r"^name: viajes$", cabecera, re.M)
    descripcion = re.search(r"^description: (.+)$", cabecera, re.M)[1]
    assert len(descripcion) < 160


def test_instalar_pone_la_ruta_real_del_proyecto_fuera_del_repo(tmp_path):
    destino = instalar(tmp_path / "skills")
    texto = destino.read_text(encoding="utf-8")
    assert destino == tmp_path / "skills" / "viajes" / "SKILL.md"
    assert "{{" not in texto and str(Path(__file__).resolve().parents[2]) in texto
