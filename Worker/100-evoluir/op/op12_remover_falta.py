"""OP12 — remover_falta do Evoluir (id_integrador=100) — E-30 (onda Fase 2).

Remove a FALTA no portal (reversão da OP11 — D-E6: par obrigatório) em
agendamentos identificados pela CHAVE COMPLETA (D-E1), sem depender de UUID.

Contrato do job (params montados pela estratégia no hub, E-32):
    {"agendamentos": [{"id": <id hub>, "Nome_Paciente": …, "data": "YYYY-MM-DD",
                       "hora_inicio": "HH:MM", "sala": …, "Nome_profissional": …}, …],
     "confirmar": true|false}                                  # false = SIMULAÇÃO (D-E3)

Mecânica (D-E2): runner único `core.agenda.executar_lote_escrita` —
POST /api/acoes-agenda/remover-falta/{uuid} {} → status DEVE virar `nova`
(validado ao vivo: sempre volta para nova, mesmo vindo de confirmada). Item já
em `nova` → `ja_estava`. 401 → SessaoExpirada PROPAGADA; recusa → erro no item
(o portal expõe remover-falta só para itens em falta).

Retorno: {"status": "ok"|"ok_parcial"|"erro", "confirmar", "resultados": […],
          "contagem": {"no_estado", "ja_estava", "simulacao", "erro", "total"}}.
Consumer (E-22): `nova` → Status="A Confirmar", sem religar guia.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.agenda import executar_lote_escrita  # noqa: E402


def run(scraper, job_data):
    return executar_lote_escrita(scraper, job_data, acao="remover-falta",
                                 status_esperado="nova", rotulo="OP12")


execute = run  # alias usado pelo execute_op do scraper (padrão dos ops)
