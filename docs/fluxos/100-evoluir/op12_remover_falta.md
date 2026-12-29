# Fluxo Funcional e Arquitetura: Rotina 12 — Remover Falta (Evoluir)

> **Integrador:** 100 EVOLUIR (`sistemaevoluir.com.br`) · **OP criada em:** 28/12/2026 (E-30, plano_evoluir_implantacao_ops.md)
> **Rotina no catálogo:** `op12_remover_falta` · **Operação canônica:** `remover_falta` · **Par reverso:** OP11 (D-E6 — OP11 só vai à produção com esta homologada)
> **Depende de:** E-31/E-32/E-33 (catálogo/estratégia/ativação); consumer único já mapeia `nova` → "A Confirmar"

## 1. Princípios de Design

1. **Mesmo rito da OP11** (D-E2/D-E3): runner único `core.agenda.executar_lote_escrita` — grade do dia → chave completa → `ja_estava` → `simulacao` → POST → RE-LEITURA.
2. **Sem motivo** — o POST não leva payload (`{}`); o `tipo_falta_id`, se aparecer no job, é ignorado (o consumer `_sync_evoluir_escrita_agenda` já mapeia `nova` → `Status="A Confirmar"` sem religar guia).
3. **Comportamento do portal (validado ao vivo em 28/12)** — `remover-falta` devolve o item para `nova` **sempre** (mesmo vindo de `confirmada`); só é exposto pelo portal para itens em falta.
4. **Erros tipados** — idênticos à OP11 (401 propaga; 400 `erro:true`/5xx sem JSON → `PermanentError` no item).
5. **Fonte** — `mapa_agenda_escrita_2026-12.md` §3.

## 2. Passo a Passo Funcional

1. **Entrada** — `{"agendamentos": [descritores], "confirmar": bool}` (a estratégia ignora `id_paciente`/`data_inicial`/`data_final`, que são do contrato CLMF).
2. **Grade do dia** → casamento pela chave completa (sem correspondência → erro no item).
3. **Já em `nova`** → `{"ok": true, "ja_estava": true}` (nada é enviado).
4. **Simulação** — sem `confirmar` → `{"status": "simulacao", "portal_id", "payload": {}}`.
5. **POST efetivo** — `POST /api/acoes-agenda/remover-falta/{portal_id}` corpo `{}` (sucesso: 200 "Falta Removida").
6. **Re-leitura** — status deve virar `nova`; diferente → erro no item.
7. **Retorno do lote** — mesmo formato da OP11 (`contagem.no_estado` = itens em `nova`).
8. **Consumer** — `Status="A Confirmar"`, `execucao_status="concluido"`; **não** religa guia (a re-sync decide).

## 3. Observações operacionais

- Unitários: `Local_worker/tests/test_op12_remover_falta_unit.py` (endpoint/payload/estado/ja_estava/simulação).
- Estratégia: `EvoluirStrategy.remover_falta` com os 3 guardas testados (job sem motivo, ids fora do tenant → 400, catálogo inativo → 403).
