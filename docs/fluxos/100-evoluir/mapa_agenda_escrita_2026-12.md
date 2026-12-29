# Mapa da Agenda do Evoluir — AÇÕES DE ESCRITA (2026-12)

> **Data:** 2026-12-28 · **Status:** PARCIAL — endpoints e payloads extraídos do JS do portal; **capturas ao vivo (POST real) pendentes do gate PO** (agendamento fictício).
> **Método:** navegação automatizada só-leitura (Chrome headless + login; asserção de GET-only em cada sonda) + extração estática do JS inline da página da Agenda.
> **Scripts:** `scratch/rae_clmf/sondar_evoluir_escrita_{leitura,menu,evento,js,assets,inline,tipos}.py` · artefatos: `agenda_inline.js` (314 KB, inline do dia), `tiposfalta_2812.json` (401 — ver §1), HTML dos cadastros.
> **Complemento de:** `mapa_agenda_2026-12.md` (leitura). Doc-pai: `backend/docs/plano_evoluir_implantacao_ops.md` (E-10).

## 1. Autenticação das ações (mudou vs. o mapa de leitura)

As ações usam `enviarRequisicao(url, dados, msgSucesso, type="POST")` → `$.ajax` com header **fixo injetado no HTML da sessão**:

```
headers: { Authorization: "<literal 128-hex renderizado no inline da Agenda por login>" }
```

- É o `dashboardAuthHeader` descrito no mapa de leitura — **não é estável entre sessões**; o scraper deve **extrair do HTML da página em runtime** (o `100-evoluir/core/scraper.py` já captura esse header para as OPs de leitura — mesmo mecanismo).
- Sem o header → **401** (confirmado: `GET /api/tiposfalta` com cookies sozinhos = 401).
- ⚠️ O valor do token é segredo de sessão — **nunca versionar, logar ou citar** em doc/commit.

## 2. Modal de detalhe `#view-agenda` (fonte das ações individuais)

Abrir um evento da grade (FullCalendar, `.fc-event`) abre o modal Bootstrap `#view-agenda` com **`data-id` = UUID do agendamento no portal** (a identidade que o hub hoje não persiste — ver plano G-2/D-E1).

Botões (ids fixos; visibilidade por `agendaAtual.status`):

| Botão (id) | Ação visível quando status = | Endpoint (§3) |
|---|---|---|
| `btn-confirmar` (Confirmar) | `nova`, `preconfirmada` | `confirmar/{id}` |
| `btn-falta` (Falta) | `nova`, `preconfirmada` | `registrar-falta/{id}` |
| `btn-remove-confirmar` (Exc. Confirmação) | `confirmada` | `remover-confirmacao/{id}` |
| `btn-remove-falta` (Exc. Falta) | `falta` | `remover-falta/{id}` |
| `btn-evoluir-modal` (Evoluir) | `confirmada` | `evoluir/{id}` |
| `btn-restaurar` (Restaurar) | `excluida`/`cancelada` | `agenda/restore/{id}` |
| `btn-excluir` / `btn-substituicao` / `btn-reposicao` / `btn-excluir-*` | (fora desta onda — inventário) | `excluir/{id}`, `substituir/`, `reposicao/`, … |

Confirmado por extração do inline: `status == 'falta'` → mostra `btn-remove-falta`; `status == 'nova' || 'preconfirmada'` → mostra `btn-falta` (+Confirmar); `confirmada` → Exc. Confirmação + Evoluir.

## 3. Endpoints de escrita (`POST`, base `https://sistemaevoluir.com.br`)

Validado **AO VIVO** (28/12, agendamento fictício `74446725-…` — capturas em `scratch/rae_clmf/capturas_e10_ao_vivo_2812.json` + `capturas_e10_bordas_2812.json`):

**Shape de sucesso** (HTTP 200, todas as ações): `{"mensagem": "<confirmação>", "erro": false, "mensagenserro": [], "id": "<UUID de movimentação>", "codigoretorno": 200}`
> ⚠️ O `id` da resposta é de um registro de **movimentação/histórico** (muda a cada chamada) — **não** é o id do agendamento (a grade mantém o mesmo `id`).

**Shape de recusa de validação** (HTTP 400): `{"mensagem": "Um erro inesperado acabou de acontecer", "erro": true, "mensagenserro": ["Necessário informar o tipo de falta"], "id": "00000000-0000-0000-0000-000000000000", …}` → o worker decide por **`erro:true`/HTTP**, nunca só pelo HTTP (500 vem SEM JSON).

| Ação | Endpoint | Payload (validado) | Re-leitura da grade |
|---|---|---|---|
| Confirmar | `/api/acoes-agenda/confirmar/{agenda_id}` | `{}` | `nova`/`preconfirmada` → `confirmada` |
| Confirmar em massa | `/api/acoes-agenda/confirmacao-massa` | `{ids: [...]}` | — |
| Pré-confirmar | `/api/acoes-agenda/pre-confirmar/{agenda_id}` | `{}` | "Agendamento pré confirmado com sucesso!" |
| Pré-confirmar massa | `/api/acoes-agenda/pre-confirmacao-massa` | `{ids: [...]}` | idem |
| **Registrar falta** | `/api/acoes-agenda/registrar-falta/{agenda_id}` | **`{motivo: <UUID do tipo>}`** (obrigatório) | qualquer → `falta` (**inclusive de `confirmada`** — validado) |
| Registrar falta massa | `/api/acoes-agenda/registrar-falta-massa` | `{ids: [...], motivo: <UUID>}` | — |
| **Remover falta** | `/api/acoes-agenda/remover-falta/{agenda_id}` | `{}` | **sempre → `nova`** (mesmo vindo de `confirmada`) |
| Remover confirmação | `/api/acoes-agenda/remover-confirmacao/{agenda_id}` | `{}` | `confirmada` → `nova` |
| Restaurar | `/api/agenda/restore/{agenda_id}` | `{}` | — |
| (inventário) | `evoluir/{id}` · `excluir/{id}` · `excluir-massa` · `excluir-reposicao/{id}` · `excluir-substituicao/{id}` · `reposicao/` · `substituir/{id}` · `cancelar/{id}` (payload `{motivo}`) | — | — |

**Comportamento ao vivo (28/12):**
- **Idempotência do portal:** `confirmar` em item já `confirmada` → 200 `erro:false` de novo (sem reclamar; cria movimentação nova). Ainda assim o worker mantém a re-leitura prévia (D-E2) para minimizar escrita.
- **Sem motivo** → HTTP 400 `erro:true` `mensagenserro:["Necessário informar o tipo de falta"]`, status inalterado → `PermanentError` com a mensagem do portal.
- **Motivo inválido** → HTTP **500 em HTML** (sem JSON), status inalterado → tratar como `PermanentError` após 1 retry (500 pode ser transitório; sem mensagem aproveitável).
- **Falta em item `confirmada`** → permitida (200; grade → `falta`).
- **Remover falta** sempre → `nova` (não volta para `confirmada`) — consumer OP12 → `Status="A Confirmar"` ✓.
- A falta não expôs campos de `justificativa`/`anexo` no POST (payload só `motivo`) — o formulário do portal é apenas o tipo.

## 4. Tipos de falta (para o de-para `motivo_falta`, E-11)

Fonte: `/painel/cadastros/tipos-falta` (HTML server-side, `data-id` por linha — 10 tipos ativos; a API `GET /api/tiposfalta?per_page=500` requer o header do §1).

| UUID (`id_externo`) | Nome | Contabilizar |
|---|---|---|
| `74790d5e-8ec8-4f95-8718-ac83268e88c1` | Atestado | Não |
| `1e9a626b-a893-4332-91f3-950df34e7316` | BO - Batida de Carro / Oficina | Não |
| `d4305834-3c80-457a-9385-22fb99b6f9b7` | Escolar | Não |
| `6a9878e9-2091-48f1-aea4-203eee04c286` | Falta do terapeuta/ não aceitou substituição | **Sim** |
| `86ebf21c-e671-4637-89d4-372300287d65` | Feriado | Não |
| `3bb09d25-aaf4-4e40-9135-d7e19baa8752` | Férias/Feriado - Paciente ou/e Terapeuta | Não |
| `5be2a73a-4ede-4045-a400-466bdc25dd63` | Luto em Família | Não |
| `5a4cba34-c2bc-4a81-b455-c7acc9aa3f9a` | Paciente bloqueado/suspenso pelo plano | **Sim** |
| `0306cb8d-edf0-4ca5-a798-b4fca3ce235f` | Realizando avalição neuro/ Psicologia | Não |
| `48838e8c-09e1-4882-a1d2-f6a893a71903` | Sem atestado/sem justificativa | **Sim** |

> **Impacto no hub:** tipos com `Contabilizar: Sim` são os que o portal considera falta contabilizável (afeta faturamento/indicadores). O de-para do E-11 deve registrar o UUID como `id_externo`; o hub pode sugerir o auto-match pelo nome.

## 5. Relatórios de apoio (validação pós-escrita)

- `/painel/relatorios/faltas` · `/painel/relatorios/faltas-planos` · `/painel/relatorios/faltas-pacientes` — conferência de falta lançada/removida.
- `/api/obtem-indicadores-agenda` + `/api/obtem-agenda-calendario` — re-leitura de estado (base do D-E2).

## 6. Pendências de captura ao vivo — ~~TODAS RESOLVIDAS em 28/12~~

> **Status final 28/12:** capturas ao vivo completas contra o agendamento fictício `74446725-…` ("Teste de Orelhinha e Linguinha", 28/12/2026 08:00) — `scratch/rae_clmf/capturar_e10_api_direta.py` + `capturar_e10_bordas.py` (evidências em `capturas_e10_bordas_2812.json`). Estado inicial e final: `nova` (restaurado). Nota: em 27/12 (domingo) o portal não gravou o agendamento — regravado pelo PO em 28/12.

1. ~~Shape de sucesso/erro~~ **RESOLVIDO** — §3 (sucesso JSON com `erro:false`; validação = HTTP 400 + `erro:true` + `mensagenserro`; motivo inválido = HTTP 500 HTML).
2. ~~Justificativa/anexo na falta~~ **RESOLVIDO** — o POST aceita só `{"motivo": UUID}`; sem campos de justificativa/anexo na chamada.
3. ~~Falta em item `confirmada`~~ **RESOLVIDO** — permitida (200; grade → `falta`); `remover-falta` → `nova` sempre.
4. ~~Shape JSON de `/api/tiposfalta`~~ **RESOLVIDO** — HTTP 200 com o header do §1; Laravel paginate `{current_page, data:[{id (UUID), nome, status, contabilizar: 0|1, hyperflow, tipo, str_*}]}` · `scratch/rae_clmf/tiposfalta_api_2812.json` (10 tipos — bate com o §4).
