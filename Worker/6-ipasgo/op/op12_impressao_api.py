"""
Op 12 — Baixar o PDF oficial da Guia (IPASGO) e armazenar na hub

O relatório da guia (Relatorios/NovaViewRelatorioGuiaSPSADT) é servido pelo
portal como arquivo PDF. Esta OP baixa os bytes com a sessão logada e guarda
em ipasgo_guias/<guia>/guia_<guia>.pdf (bucket 'anexos'); o botão "Imprimir"
da hub abre esse PDF para o usuário imprimir na própria impressora.
Não imprime — o núcleo está em core/guia_pdf.py (compartilhado com a OP5).

Quem dispara:
- Importação de guias (OP11): guia com senha e sem PDF armazenado → a hub
  cria um job OP12 encadeado (dependendo_id) para cada guia.
- Operação manual em Importações / API.

Parâmetros (devem constar no job_data):
- guia (Número da Guia Operadora; também aceita numero_guia)
- GuiaPrestador (Número da Guia Prestador)
- url_relatorio (Opcional; campo Url do Localizar — só se for do próprio portal)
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

    guia = str(p.get("guia") or p.get("numero_guia") or "").strip()
    guia_prestador = str(p.get("GuiaPrestador") or "").strip()
    url_relatorio = str(p.get("url_relatorio") or "").strip()

    scraper.log(
        f"OP12 - Iniciado. GuiaOperadora: {guia} | GuiaPrestador: {guia_prestador}",
        job_id=job_data.get("job_id"),
    )

    # O login já é garantido pelo scraper.py antes de chamar a operação.
    resultado = armazenar_pdf_guia(scraper, scraper.driver, {
        "job_id": job_data.get("job_id"),
        "guia": guia,
        "GuiaPrestador": guia_prestador,
        "url_relatorio": url_relatorio,
    })
    return [resultado]
