"""OP importar_catalogo do Evoluir (id_integrador=100) — onda 2, DEV-10 + E-11.

Estágio 1 do de-para (plano docs/plano_estrategia_mapeamento_integracoes.md D5):
lê o catálogo disponível no portal e devolve itens para a fila de mapeamento do HUB.
O portal NÃO expõe endpoints de unidades/procedimentos/convênios — hoje são
importáveis: areas (especialidades), profissional (lista + detalhe), paciente e
tipos de falta (motivo_falta — E-11, plano_evoluir_implantacao_ops.md D-E4).

Padrões: espelha op5_ImportCorpoClinico.py (mesma sessão/parsing) e o contrato do
101-aba_clmf/op/op_catalogo_importar.py: retorno {"catalogo": [{entidade,
id_externo, nome_externo, payload}, ...]}; ConnectionError em não-200 (retry x3).
"""
import re

from bs4 import BeautifulSoup

BASE = "https://sistemaevoluir.com.br"


def _parsear_tipos_falta(soup) -> list:
    """Extrai os tipos de falta do HTML server-side de /painel/cadastros/tipos-falta.

    Cada linha é um div.user-row[data-id=UUID] com Nome (input[value]) e os campos
    Contabilizar/Status no texto. Itens no contrato do de-para (entidade
    motivo_falta) — o hub resolve o vínculo com motivos_faltas (auto por nome)."""
    itens = []
    vistos = set()
    for row in soup.find_all("div", class_="user-row"):
        id_externo = (row.get("data-id") or "").strip()
        if not id_externo or id_externo in vistos:
            continue
        texto = row.get_text(" ", strip=True)
        nome = ""
        inp = row.find("input")
        if inp and (inp.get("value") or "").strip():
            nome = inp["value"].strip()
        if not nome:
            mch = re.search(r"Nome:\s*(.+?)\s*(?:Contabilizar:|$)", texto)
            nome = mch.group(1).strip() if mch else ""
        if not nome:
            continue
        vistos.add(id_externo)
        mst = re.search(r"Status:\s*(\w+)", texto)
        itens.append({
            "entidade": "motivo_falta",
            "id_externo": id_externo,
            "nome_externo": nome,
            "payload": {
                "portal": "evoluir",
                "contabilizar": bool(re.search(r"Contabilizar:\s*Sim\b", texto)),
                "status": mst.group(1) if mst else "",
            },
        })
    return itens


def run(scraper, job_data):
    job_id = job_data.get("job_id")
    max_pac_pages = int(job_data.get("max_pacientes_paginas", 10) or 10)
    catalogo = []

    def _get(url, what):
        resp = scraper.session.get(url)
        if resp.status_code != 200:
            raise ConnectionError(f"Erro ao buscar {what} ({resp.status_code}): {resp.text[:200]}")
        return BeautifulSoup(resp.text, "html.parser")

    # ── ÁREAS (especialidades) ──────────────────────────────────────────────
    scraper.log("Importando especialidades (areas)...", job_id=job_id)
    soup = _get(f"{BASE}/painel/cadastros/especialidades", "especialidades")
    areas_vistas = set()
    for row in soup.find_all("div", class_="user-row"):
        data_id = row.get("data-id")
        nome_div = row.find("div", class_="nome-usuario")
        nome = nome_div.text.strip() if nome_div else None
        if nome:
            chave = (data_id or f"nome:{nome}", nome)
            if chave not in areas_vistas:
                areas_vistas.add(chave)
                catalogo.append({
                    "entidade": "area",
                    "id_externo": data_id or f"nome:{nome}",
                    "nome_externo": nome,
                    "payload": {"portal": "evoluir"},
                })
    scraper.log(f"{len(areas_vistas)} areas encontradas.", job_id=job_id)

    # ── PROFISSIONAIS (lista + detalhe) ─────────────────────────────────────
    scraper.log("Importando profissionais (per_page=100)...", job_id=job_id)
    soup = _get(f"{BASE}/painel/cadastros/profissionais?per_page=100", "profissionais")
    profissionais = []
    for row in soup.find_all("div", class_="user-row"):
        id_prof = row.get("data-id")
        if not id_prof:
            continue
        nome_prof = None
        btn = row.find("button", class_="btn-disponibilidade-grade")
        if btn:
            nome_prof = btn.get("data-nome")
        if not nome_prof:
            nome_span = row.find("span", class_="nome-usuario")
            if nome_span:
                nome_prof = nome_span.text.strip()
        cpf = None
        for span in row.find_all("span", class_="idade-usuario"):
            if "Documento:" in span.text:
                cpf = " ".join(span.text.replace("Documento:", "").split()).strip()
                break
        profissionais.append({"id_profissional": id_prof, "nome_profissional": nome_prof, "cpf": cpf})

    for idx, p in enumerate(profissionais, 1):
        id_prof = p["id_profissional"]
        registro = None
        especialidades = []
        try:
            resp_api = scraper.session.get(f"{BASE}/api/usuario/{id_prof}?perfil=profissionais")
            if resp_api.status_code == 200:
                detail = resp_api.json()
                conselho_raw = str(detail.get("conselho") or "")
                nums = "".join(re.findall(r"\d+", conselho_raw))
                registro = nums or None
                especialidades = list(detail.get("especialidades") or [])
            else:
                scraper.log(f"Detalhe de {id_prof}: HTTP {resp_api.status_code}", level="WARN", job_id=job_id)
        except Exception as e:
            scraper.log(f"Detalhe de {id_prof} falhou: {e}", level="WARN", job_id=job_id)
        catalogo.append({
            "entidade": "profissional",
            "id_externo": str(id_prof),
            "nome_externo": p.get("nome_profissional") or f"Profissional {id_prof}",
            "payload": {"cpf": p.get("cpf"), "registro": registro,
                        "especialidades": especialidades, "portal": "evoluir"},
        })
    scraper.log(f"{len(profissionais)} profissionais importados.", job_id=job_id)

    # ── PACIENTES (paginado; 'Plano:' vira payload p/ binding de convenio) ──
    scraper.log("Importando pacientes (paginado)...", job_id=job_id)
    pacientes = 0
    for page in range(1, max_pac_pages + 1):
        soup = _get(f"{BASE}/painel/cadastros/pacientes?per_page=500&page={page}", "pacientes")
        rows = soup.find_all("div", class_="user-row")
        novos = 0
        for row in rows:
            data_id = row.get("data-id")
            nome_span = row.find("span", class_="nome-usuario")
            nome = nome_span.text.strip() if nome_span else None
            if not data_id or not nome:
                continue
            plano = None
            for span in row.find_all("span"):
                txt = span.text or ""
                if "Plano:" in txt:
                    plano = txt.split("Plano:", 1)[1].strip()
                    break
            catalogo.append({
                "entidade": "paciente",
                "id_externo": str(data_id),
                "nome_externo": nome,
                "payload": {"plano": plano, "portal": "evoluir"},
            })
            novos += 1
        pacientes += novos
        scraper.log(f"página {page}: {novos} pacientes.", job_id=job_id)
        if not rows or novos == 0:
            break
    scraper.log(f"{pacientes} pacientes importados.", job_id=job_id)

    # ── TIPOS DE FALTA (motivo_falta — E-11/D-E4) ───────────────────────────
    scraper.log("Importando tipos de falta (motivo_falta)...", job_id=job_id)
    soup = _get(f"{BASE}/painel/cadastros/tipos-falta", "tipos-falta")
    itens_tf = _parsear_tipos_falta(soup)
    catalogo.extend(itens_tf)
    scraper.log(f"{len(itens_tf)} tipos de falta importados.", job_id=job_id)

    scraper.log(f"Catálogo Evoluir concluído: {len(catalogo)} itens.", job_id=job_id)
    return {"catalogo": catalogo}


# alias usado pelo execute_op do scraper (padrão dos ops)
execute = run
