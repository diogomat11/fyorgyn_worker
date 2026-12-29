# Fluxo Funcional e Arquitetura: Rotina 11 — Registrar Falta (Evoluir)

> **Integrador:** 100 EVOLUIR (`sistemaevoluir.com.br`) · **OP criada em:** 28/12/2026 (E-20, plano_evoluir_implantacao_ops.md)
> **Rotina no catálogo:** `op11_registrar_falta` · **Operação canônica:** `registrar_falta` · **Depende de:** E-11 (de-para `motivo_falta`), E-21/E-22/E-23 (catálogo/estratégia/ativação)

## 1. Princípios de Design

1. **Identidade pela CHAVE COMPLETA (D-E1)** — o hub não guarda o UUID do portal; a OP recebe os descritores (`Nome_Paciente`, `data`, `hora_inicio`, `sala`, `Nome_profissional`), lista a grade do dia e casa pela chave normalizada `nome|data|hora|sala|profissional` (`core/agenda.py`, fonte única extraída do op9 V5.1).
2. **Escrita idempotente por re-leitura (D-E2)** — item já em `falta` → `ja_estava` (sem POST); após o POST, a grade é re-lida (cache do dia invalidado) e o item só é `ok` se o status virou `falta`.
3. **Modo simulação (D-E3)** — sem `confirmar: true` a OP só resolve o UUID e devolve `{"status": "simulacao", payload}`; nenhum POST sai.
4. **Erros tipados** — recusa do portal (HTTP 400 com `erro:true` + `mensagenserro`, ou 5xx sem JSON) → `PermanentError` **no item** (o lote segue); **401 → `SessaoExpirada` PROPAGADA** (o dispatcher refaz login e repete o job — itens já marcados caem no `ja_estava` do retry). Nenhum POST é repetido pela OP (G-6).
5. **Sem retry cego do dispatcher** — a OP é idempotente por re-leitura; o retry do job é seguro por construção.
6. **Resultado por item** — `{"id", "ok", "status_antes", "status_depois", "ja_estava"?, "portal_id"?, "payload"?, "erro"?}`; o consumer do hub só aplica itens `ok` (E-22).
7. **Fontes** — endpoints/payloads/erros validados ao vivo em 28/12/2026 (mapa_agenda_escrita_2026-12.md §3); tipo de falta por UUID do de-para (E-11).

## 2. Passo a Passo Funcional

1. **Entrada** — params do job (montados pela estratégia `EvoluirStrategy.registrar_falta`, E-22): `{"agendamentos": [descritores], "tipo_falta_id": "<UUID>", "confirmar": bool, "justificativa"?: texto}`.
   - `tipo_falta_id` ausente → retorno `{"status": "erro"}` (o hub já teria recusado com 422 no `resolver_externo` — reforço aqui).
   - `justificativa` presente → registrada no log como WARN (o portal não tem campo para ela no POST).
2. **Grade do dia** — `GET /api/obtem-agenda-calendario?data_inicial=data_final=<dia>&plano_saude_id=Todas` com o header `Authorization` de sessão (capturado no login do scraper); cache por dia no lote.
3. **Casamento** — `casar_na_grade(itens, chave_completa(...))`; sem correspondência → item com `erro` (nada é escrito no portal).
4. **Já em falta** — status `falta` antes do POST → `{"ok": true, "ja_estava": true}`.
5. **Simulação** — sem `confirmar` → `{"ok": true, "status": "simulacao", "portal_id": UUID, "status_antes": …, "payload": {"motivo": UUID}}`.
6. **POST efetivo** — `POST /api/acoes-agenda/registrar-falta/{portal_id}` corpo `{"motivo": tipo_falta_id}` (payload idêntico ao capturado ao vivo; sucesso = 200 `erro:false` "Falta registrada").
7. **Re-leitura** — grade do dia re-baixada; `status == "falta"` → item `ok` com `status_antes`/`status_depois`; diferente → item com `erro` (POST aceito mas estado não confirmado).
8. **Retorno do lote** — `{"status": "ok"|"ok_parcial"|"erro", "confirmar", "resultados": [...], "contagem": {no_estado, ja_estava, simulacao, erro, total}}` (runner único `core.agenda.executar_lote_escrita`, compartilhado com OP12/OP10).
9. **Consumer (E-22)** — `_sync_evoluir_escrita_agenda` aplica somente itens `ok` efetivos: `Status="Falta"`, `evolucao_registrada=False`, desvincula guia elegível (`_unlink_guia_if_eligible`, devolve saldo), dispara workflow e marca `result_consumed=True`.

## 3. Observações operacionais

- O POST **não aceita** `justificativa`/`anexo` — payload é só `motivo` (validado ao vivo).
- Falta sobre item `confirmada` é **permitida** pelo portal (validado: 200 → `falta`).
- `remover_falta` (OP12) devolve o item para `nova` — nunca re-confirma (par obrigatório: D-E6 — OP11 só vai à produção com a OP12 homologada).
- Unitários: `Local_worker/tests/test_op11_registrar_falta_unit.py` (dublês sem rede); smoke de simulação: `scratch/rae_clmf/smoke_e20_op11_simulacao.py`.
