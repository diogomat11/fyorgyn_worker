"""OP10 — confirmar_agendamento do Evoluir (id_integrador=100) — E-40 (onda Fase 2).

Confirma (ou desfaz a confirmação de) agendamentos no portal identificados pela
CHAVE COMPLETA (nome|data|hora|sala|profissional — D-E1), sem depender de UUID.

Contrato do job (params montados pela estratégia no hub, E-42):
    {"agendamentos": [{"id": <id hub>, "Nome_Paciente": …, "data": "YYYY-MM-DD",
                       "hora_inicio": "HH:MM", "sala": …, "Nome_profissional": …}, …],
     "confirmar": true|false,                                  # false = SIMULAÇÃO (D-E3)
     "remover": true|false}   # true = desfaz a confirmação (Exc. Confirmação)

Duas ações (mapa_agenda_escrita_2026-12.md §3, validado ao vivo):
    remover=false → POST /api/acoes-agenda/confirmar/{uuid}      {} → status `confirmada`
                    (portal é idempotente: re-confirmar retorna 200 sucesso)
    remover=true  → POST /api/acoes-agenda/remover-confirmacao/{uuid} {} → status `nova`

Mecânica (D-E2): runner único `core.agenda.executar_lote_escrita` — grade do dia →
chave completa → `ja_estava` → `simulacao` → POST → RE-LEITURA. 401 →
SessaoExpirada PROPAGADA; recusa do portal → erro no item.

Retorno: {"status": "ok"|"ok_parcial"|"erro", "confirmar", "resultados": […],
          "contagem": {"no_estado", "ja_estava", "simulacao", "erro", "total"}}.
Consumer (E-22): `confirmada` → Status="Confirmado"; `nova` (remover) → "A Confirmar".
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.agenda import executar_lote_escrita  # noqa: E402


def run(scraper, job_data):
    remover = bool(job_data.get("remover"))
    return executar_lote_escrita(
        scraper, job_data,
        acao="remover-confirmacao" if remover else "confirmar",
        status_esperado="nova" if remover else "confirmada",
        rotulo="OP10-remover" if remover else "OP10",
    )


execute = run  # alias usado pelo execute_op do scraper (padrão dos ops)
