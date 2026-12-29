"""OP11 — registrar_falta do Evoluir (id_integrador=100) — E-20 (onda Fase 2).

Marca FALTA no portal em agendamentos identificados pela CHAVE COMPLETA
(nome|data|hora|sala|profissional — D-E1), sem depender de UUID do hub.

Contrato do job (params montados pela estratégia no hub, E-22/D-E4):
    {"agendamentos": [{"id": <id hub>, "Nome_Paciente": …, "data": "YYYY-MM-DD",
                       "hora_inicio": "HH:MM", "sala": …, "Nome_profissional": …}, …],
     "tipo_falta_id": "<UUID do tipo de falta no portal>",
     "confirmar": true|false,                                  # false = SIMULAÇÃO (D-E3)
     "justificativa"?: texto}   # o portal NÃO tem campo para ela (mapa §3) — só log

Mecânica (D-E2): runner único `core.agenda.executar_lote_escrita` —
grade do dia → chave completa → `ja_estava` → `simulacao` →
POST /api/acoes-agenda/registrar-falta/{uuid} {"motivo": tipo_falta_id} →
RE-LEITURA (status deve virar 'falta'). 401 → SessaoExpirada PROPAGADA
(dispatcher refaz login e repete; itens prontos caem no `ja_estava`).

Retorno: {"status": "ok"|"ok_parcial"|"erro", "confirmar", "resultados": […],
          "contagem": {"falta_gravado", "ja_estava", "simulacao", "erro", "total"}}.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.agenda import executar_lote_escrita  # noqa: E402


def run(scraper, job_data):
    justificativa = job_data.get("justificativa")
    if justificativa:
        scraper.log(f"justificativa recebida (o portal não tem campo para ela): {str(justificativa)[:120]}",
                    level="WARN", job_id=job_data.get("job_id"))
    return executar_lote_escrita(scraper, job_data, acao="registrar-falta",
                                 status_esperado="falta", rotulo="OP11",
                                 payload_extra={"motivo": str(job_data.get("tipo_falta_id") or "").strip()})


execute = run  # alias usado pelo execute_op do scraper (padrão dos ops)
