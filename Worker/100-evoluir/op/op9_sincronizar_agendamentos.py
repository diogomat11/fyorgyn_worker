"""OP9 do Evoluir (id_integrador=100) — onda 2, DEV-11: sincronizar_agendamentos.

V3 (2026-12-18) — decisão de arquitetura após o job 31979/31980:
  - DETALHE por UUID MORTO: endpoint lento (~4s/detalhe) que não aceita lote e
    trava com ReadTimeout sob paralelismo (20 threads engasgaram o portal).
  - FONTE ÚNICA AGORA: /painel/relatorios/agendamentos — tabela server-side com
    o ACERVO completo em UMA resposta (2.7+ mil linhas medidas), colunas:
    Paciente | Data Agendamento | Sala | Profissional | Plano | Status.
  - Janela: filtrada EM MEMÓRIA (o filtro por query param da tela não aplica).
  - O plano (convênio) vem na linha; paciente/profissional por nome (o hub casa
    via cascade de carteirinhas e corpo clínico — padrão dos ops Evoluir).
  - numero_guia não vem no relatório: a vinculação guia↔agendamento do HUB é
    por trigger (paciente+convenio+procedimento+data) e não depende dele.

Retorno: {"agendamentos": [itens no formato do detalhe sem IDs], "janela": {...}}.
"""
import os
import sys
from datetime import datetime, timedelta

from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BASE = "https://sistemaevoluir.com.br"
RELATORIO_URL = f"{BASE}/painel/relatorios/agendamentos"


def run(scraper, job_data):
    job_id = job_data.get("job_id")
    sess = scraper.session

    data_inicio = job_data.get("data_inicio") or job_data.get("start_date")
    data_fim = job_data.get("data_fim") or job_data.get("end_date")
    if not data_fim:
        data_fim = (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d")
    if not data_inicio:
        data_inicio = datetime.now().strftime("%Y-%m-01")
    try:
        if str(data_inicio) > str(data_fim):
            scraper.log(f"Janela invertida (data_inicio={data_inicio} > data_fim={data_fim}) — trocando.",
                        level="WARN", job_id=job_id)
            data_inicio, data_fim = data_fim, data_inicio
    except Exception:
        pass
    scraper.log(f"Parametros: data_inicio={data_inicio}, data_fim={data_fim} (fonte: relatório server-side)", job_id=job_id)

    # ── 1 requisição: acervo completo server-side ───────────────────────────
    resp = sess.get(RELATORIO_URL, timeout=120)
    if resp.status_code == 401 or "login" in resp.url.lower():
        raise ConnectionError("sessão expirada no relatório de agendamentos (aguardando login + retry)")
    if resp.status_code != 200:
        raise ConnectionError(f"relatório HTTP {resp.status_code}: {resp.text[:200]}")

    soup = BeautifulSoup(resp.text, "html.parser")
    linhas = soup.select("table tbody tr")
    if not linhas:
        raise ConnectionError("relatório veio sem linhas — verificar tela/título: "
                              f"{resp.url[:100]} ({len(resp.text)} bytes)")

    agendamentos = []
    for tr in linhas:
        tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
        if len(tds) < 6:
            continue
        nome_paciente, data_str, sala, nome_profissional, plano, status = tds[0], tds[1], tds[2], tds[3], tds[4], tds[5]
        try:
            data_iso = datetime.strptime(data_str, "%d/%m/%Y %H:%M").strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if not (str(data_inicio) <= data_iso[:10] <= str(data_fim)):
            continue
        agendamentos.append({
            "nome_paciente": nome_paciente,
            "data": data_iso,
            "sala": sala,
            "nome_profissional": nome_profissional,
            "nome_plano_saude": plano,
            "status": status,
        })

    scraper.log(f"Acervo do relatório: {len(linhas)} linhas | na janela {data_inicio}..{data_fim}: {len(agendamentos)}.",
                job_id=job_id)
    return {"agendamentos": agendamentos, "janela": {"data_inicio": data_inicio, "data_fim": data_fim}}


execute = run
