"""
Op 5 — PDF oficial da Guia (IPASGO) armazenado na hub

Compatibilidade da antiga "Impressão de Guias" (navegação pela interface +
window.print, que só funcionava em Chrome headful e imprimia a tela). Hoje a
OP5 faz o mesmo que a OP12: baixa o PDF oficial da guia do portal e armazena
na hub; o botão "Imprimir" da hub abre esse PDF. Núcleo: core/guia_pdf.py.

Parâmetros esperados em job_data['params']:
  - numero_guia : str (também aceita guia)
  - GuiaPrestador : str (opcional — sem ele, resolve na base_guias da hub)
  - numero_copias : ignorado (não há mais impressão física)
"""
import os
import sys
import json

# ── Isolate Environment (Fix Crosstalk) ──
_mod_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _mod_root not in sys.path:
    sys.path.insert(0, _mod_root)

from core.guia_pdf import armazenar_pdf_guia


def execute(scraper, job_data):
    params = job_data.get("params", "")
    if params:
        try:
            p = json.loads(params) if isinstance(params, str) else params
        except Exception:
            p = {}
    else:
        p = job_data

    guia = str(p.get("numero_guia") or p.get("guia") or "").strip()
    guia_prestador = str(p.get("GuiaPrestador") or "").strip()
    url_relatorio = str(p.get("url_relatorio") or "").strip()

    scraper.log(
        f"OP5 - Iniciado (PDF oficial da guia). Guia: {guia}",
        job_id=job_data.get("job_id"),
    )

    resultado = armazenar_pdf_guia(scraper, scraper.driver, {
        "job_id": job_data.get("job_id"),
        "guia": guia,
        "GuiaPrestador": guia_prestador,
        "url_relatorio": url_relatorio,
    })
    return [resultado]
