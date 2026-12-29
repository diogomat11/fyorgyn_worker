# Fluxo Funcional e Arquitetura: Rotina 10 — Confirmar Agendamento (Evoluir)

> **Integrador:** 100 EVOLUIR (`sistemaevoluir.com.br`) · **OP criada em:** 29/12/2026 (E-40, plano_evoluir_implantacao_ops.md)
> **Rotina no catálogo:** `op10_confirmar_agendamento` · **Operação canônica:** `confirmar_agendamento` · **Duas ações** no mesmo worker (flag `remover`)
> **Depende de:** E-41/E-42/E-43 (catálogo/estratégia/ativação); consumer único já mapeia `confirmada` → "Confirmado" e `nova` → "A Confirmar"

## 1. Princípios de Design

1. **Mesmo rito da OP11/OP12** (D-E2/D-E3): runner único `core.agenda.executar_lote_escrita` — grade do dia → chave completa → `ja_estava` → `simulacao` → POST → RE-LEITURA.
2. **Duas ações pela flag `remover`** (paridade com a assinatura `confirmar_agendamentos(user_id, portal_ids, remover=False)` de `base.py`):
   - `remover=false` → `POST /api/acoes-agenda/confirmar/{uuid}` `{}` → estado `confirmada`;
   - `remover=true` → `POST /api/acoes-agenda/remover-confirmacao/{uuid}` `{}` → estado `nova`.
3. **Comportamento do portal (validado ao vivo em 28/12)** — `confirmar` é idempotente no portal (re-confirmar → 200 sucesso, cria movimentação nova); `remover-confirmacao` devolve para `nova`.
4. **Erros tipados** — idênticos à OP11/OP12 (401 propaga; 400 `erro:true`/5xx sem JSON → `PermanentError` no item).
5. **Fonte** — `mapa_agenda_escrita_2026-12.md` §3.

## 2. Passo a Passo Funcional

1. **Entrada** — `{"agendamentos": [descritores], "confirmar": bool, "remover": bool}` (a rota `/confirmar-portal` já era integrador-agnóstica — nenhuma mudança nela).
2. **Grade do dia** → casamento pela chave completa (sem correspondência → erro no item).
3. **Já no estado alvo** (`confirmada` no modo confirmar; `nova` no modo remover) → `{"ok": true, "ja_estava": true}`.
4. **Simulação** — sem `confirmar` → `{"status": "simulacao", "portal_id", "payload": {}}`.
5. **POST efetivo** — conforme a ação (§1.2).
6. **Re-leitura** — status deve virar o esperado; diferente → erro no item.
7. **Retorno do lote** — formato único das OPs de escrita (`contagem.no_estado`).
8. **Consumer** — `confirmada` → `Status="Confirmado"`; `nova` → `Status="A Confirmar"`; `execucao_status="concluido"`; workflow disparado.

## 3. Observações operacionais

- Unitários: `Local_worker/tests/test_op10_confirmar_agendamento_unit.py` (as duas ações, payloads, ja_estava por modo, simulação, recusa 400).
- Estratégia: `EvoluirStrategy.confirmar_agendamentos` com os guardas testados (job com/sem `remover`, ids fora do tenant → 400, catálogo inativo → 403).
- **Produção**: ativação só com autorização expressa do PO (script idempotente `--ativar`).
