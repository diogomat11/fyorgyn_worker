# Mapa da AGENDA do Evoluir — sondagem 2026-12-17 (DEV-11 desbloqueado)

> Fonte: navegação automatizada (Chrome dedicado + login) no `sistemaevoluir.com.br`,
> conta Admin/Master do tenant 14. Scripts: `scratch/rae_clmf/sondar_evoluir_*.py`.

## Menu relevante (existe! o portal sempre teve agenda — os scrapers é que não a usavam)

| Tela | URL |
|---|---|
| **Agenda (grade)** | `/painel/cadastros/agenda` |
| Agendamentos (relatório, server-side) | `/painel/relatorios/agendamentos` |
| Grade disponibilidade | `/painel/cadastros/agenda/disponibilidade` |
| Agenda > Pacientes/Profissional/Especialidade | `/painel/cadastros/agenda/{paciente,profissional,especialidade}` |
| Cadastros úteis p/ catálogo | `/painel/cadastros/{planos-saude,catalogo-procedimentos,tipos-falta,tipos-agendamento,areas-atendimento}` |
| Unidades | `/painel/financeira/unidades` |

## Endpoint da grade (base da OP9 `op9_sincronizar_agendamentos`)

```
GET /api/obtem-agenda-calendario?data_inicial=YYYY-MM-DD&data_final=YYYY-MM-DD&plano_saude_id=Todas
Authorization: <window.dashboardAuthHeader>     ← token do SPA; cookies SOZINHOS = 401
```

- 200 com **lista** (1.691 itens em janela de 8 dias)
- Item: `id` (UUID), `data`/`data_fim`/`hora`, `status` (ex.: 'concluida'), `nome_paciente`,
  `nome_profissional`, `sala`/`sala_id`, `especialidade`, `nome_tipoagendamento`,
  `faz_evolucao`, `tempo_consulta_minutos`, `parent_id`/`status_pai`
- **Não traz plano/convênio** → resolver via de-para do paciente (→ carteirinha → convenio);
  alternativa: `/painel/relatorios/agendamentos` (HTML server-side, 2.778 linhas, COM coluna Plano)
- Indicadores: `GET /api/obtem-indicadores-agenda?dataInicial=..&dataFinal=..`

## Autenticação (igual às OPs existentes)

1. `op0_login` (Selenium) exporta sessão requests + `XSRF-TOKEN` + `Authorization` (`dashboardAuthHeader`);
2. API do SPA aceita o header Authorization puro (sem X-XSRF para GET);
3. Login alternativo puro-requests já existe: `get_evoluir_session` (`backend/routes/jobs.py`).

## Plano de implementação (onda 2 — nasce no de-para)

1. **`op9_sincronizar_agendamentos.py`** (100-evoluir/op): login → janela (params do job,
   default mês corrente→+30d) → `obtem-agenda-calendario` → `{"agendamentos": [itens]}`;
   retorna `id_integrador=100` no envelope de consumo (D8).
2. Migration `0139`: catálogo canônico `op9_sincronizar_agendamentos` → `sincronizar_agendamentos`
   (worker+public, ativo) — op9 porque op8 já é relatórios médicos.
3. **`EvoluirStrategy.sincronizar_agendamentos`** (hoje 403): cria o job com janela do
   `user_integradores.config.janela_agendamento_dias` (D6).
4. **Consumer `_sync_evoluir_op9`**: upsert `agendamentos` (id_integrador=100, surrogate 0138,
   unique guard), entidades via `mapeamento_service` (paciente→convenio pela carteirinha),
   placeholder tolerante §5.4; status do portal → `Status` do HUB (mapa: concluida/confirmada/...).
5. Fases seguintes: confirmar (OP10)/falta (OP11) conforme endpoints de escrita descobertos
   na mesma tela; `tipos-falta` para o `motivos_faltas` mapping.

## Riscos abertos

- TTL do `dashboardAuthHeader` (renovar via op0 a cada job — padrão atual do scraper já faz)
- Paginação/janela máxima do endpoint (usar janelas semanais se grande)
- Status do portal → status do HUB: enumerar valores ('concluida', 'confirmada', 'falta'...)
  numa janela maior na implementação

## ATUALIZAÇÃO 2026-12-17 — endpoint de DETALHE (muda o desenho da OP9)

**`GET /api/agenda/{uuid}`** (mesmo header Authorization) — validado ao vivo: retorna o
agendamento completo:

- **IDs universais**: `paciente_id`, `profissional_id`, `plano_saude_id`, `especialidade_id`,
  `area_atendimento_id`, `sala_id` (UUIDs) + nomes — bindings de-para por chave universal
  (paciente `exato` sem depender de nome; convênio direto, não precisa da rota via carteirinha)
- **`nome_plano_saude`** (ex.: 'Bradesco Convencional') — convênio vem no próprio detalhe
- **`numero_guia`** (quando há guia vinculada), `subiu_a_guia`, `sem_assinatura`,
  `faturado`, `data_do_faturamento`, `guia_cobre_varios_procedimentos` — ciclo TISS/faturamento
- `status` (valores vistos: 'concluida', 'reposicao'...), `confirmed_at`, `tipo_agendamento`,
  `tempo_consulta`, reposição (`parent_id`, `id_prof_origem/destino`, `status_reposicao`)
- `data_nascimento_paciente`, `observacao`, `valor_sessao_particular`
- Procedimentos: aparecem nos agendamentos de avaliação (`tipoagendamento_proc`) — capturar
  o payload completo e inspecionar em cenário real na implementação

### Desenho final OP9 (v2)

1. **Listagem da janela**: `obtem-agenda-calendario` (ou `obtem-indicadores-agenda`) → ids
2. **Detalhe por id**: `GET /api/agenda/{uuid}` (batch; ~N chamadas = N agendamentos da janela)
3. Upsert `agendamentos` com `id_integrador=100` + de-para via `mapeamento_service`
   (convenio por `plano_saude_id`/`nome_plano_saude`; paciente por `paciente_id`;
   profissional por `profissional_id`/conselho) + `numero_guia` → vinculação de guias
4. TTL do token: login a cada job (op0) — token expira em minutos (401 medido)

Nota: `obtem-indicadores-agenda` **não** traz listagem — devolve só contadores (verificado em 19/12; a nota anterior estava errada).

## ATUALIZAÇÃO 2026-12-19 — a legenda da Agenda é o `status` da grade; V5 da OP9 (jobs #32114–#32119)

**Legenda × grade.** `GET /api/obtem-indicadores-agenda?dataInicial=AAAA-MM-DD&dataFinal=AAAA-MM-DD`
(mesmo header) devolve a legenda da tela da Agenda, e cada número é a contagem do campo
`status` da grade (`obtem-agenda-calendario`) na janela — conferido em 14–18/12/2026:

| indicador | `status` da grade | janela | no hub |
|---|---|---|---|
| `qtdeagendados` (Agendados) | `nova` | 89 | A Confirmar |
| `qtdepreconfirmados` | `preconfirmada` | 0 | A Confirmar |
| `qtdeconfirmados` (Confirmados) | `confirmada` | 26 | Confirmado |
| `qtdeevolucoes` (Evoluídos) | `concluida` | 857 | Confirmado + `evolucao_registrada` |
| `qtdefaltas` (Faltas) | `falta` | 379 | Falta |
| `qtdesubstituicoes` | `substituida` | 16 | Excluído |
| `qtdereposicoes` (Reposições) | `reposicao` | 50 | Excluído |

**O que a sondagem de 18–19/12 estabeleceu:**

- O relatório `/painel/relatorios/agendamentos` só lista o que está **em aberto** (`Nova`/`Reposicao`):
  não serve para status, só para o **Plano**. Linha que sai de aberto some dele.
- `reposicao` é um **marcador** (`parent_id` nulo); a reposição realizada é um **filho** com status
  normal (`status_pai='reposicao'`) e conta na própria categoria — igual à legenda.
- Mesmo paciente no mesmo horário pode ter **atendimentos paralelos** (sala/profissional diferentes;
  41 casos na janela): a identidade é a chave completa `nome|data/hora|sala|profissional`.
- O relatório escreve nomes em Title Case ("Dos Santos") e a grade na caixa original ("dos
  Santos"): o hub casa pela chave **normalizada** e reusa o `id_externo` já gravado.
- A conta de faltas muda ao longo do dia (279 no print da manhã → 379 à tarde): é lançamento no
  portal, não regra de mapeamento.

**Desenho V5 da OP9:** grade = esqueleto e status; relatório = plano (chave completa, 1×1 por
paciente+horário quando a sala/profissional mudou); `substituida`/`reposicao`/canceladas →
`excluidos`; indicadores do portal no payload e no log (`portal × entregue`). No hub
(`_sync_evoluir_op9`): ausente da grade na janela e duplicata antiga → `Excluído`; log final
`hub na janela × legenda do portal`. Grade indisponível → só relatório em aberto, nada excluído.
Param `diag: 1` (+ `diag_paciente`) da OP9 mantém o modo de reconciliação no log do job.

## ATUALIZAÇÃO 2026-12-19 (2) — número da guia: rota Pré-Faturamento; a guia é por ITEM de procedimento; V5.1 da OP9

A grade não traz `numero_guia`. As fontes, sondadas em 14–18/12/2026 (jobs #32120–#32123 + sonda standalone):

| fonte | uso | custo |
|---|---|---|
| `GET /painel/relatorios/guias-subiram?paciente_id=0&data_inicial&data_final` (**Pré-Faturamento**, sem `form_subiu_a_guia`) | todos os atendimentos com guia | ~3,5 MB / 30 s por janela de 5 dias |
| `GET /api/agenda/{uuid}` (detalhe) | só para concluído/confirmado que ficou de fora do relatório | 1–4 s cada |

- **Não mandar `plano_saude_id`** no Pré-Faturamento: com `plano_saude_id=Todas` o portal responde **HTTP 500**.
- Ele filtra pela **data de faturamento** (`data_do_faturamento`), não pela data do atendimento: 9 concluídos
  da janela com a data de faturamento mexida para antes dela não aparecem (o detalhe cobre; janela alargada
  −90 d os traria, mas são 44,6 MB).
- Colunas: `[checkbox] | Paciente | Plano | Especialidade | Guia | Assinada? | Subiu? | Faturado? | Horário |
  Data de faturamento | Qtd. uso da Guia`. O `tr` leva `data-plano-nome` e `data-exige-guia-unica`.

**A guia é por ITEM de procedimento.** O Pré-Faturamento tem **uma linha por item**: a célula
`td.guia-cell.editable-guia` leva `data-id` = UUID do agendamento (o `id` da grade) e `data-item-id` =
UUID do item (vazio quando o atendimento tem um só procedimento; 304 de 899 atendimentos de 1 item vêm
preenchidos). Atendimento com mais de um procedimento vem em mais de uma linha, cada uma com a sua guia,
na ordem do portal. No detalhe: `procedimentos_guias: [{id, linha_id, nome_snapshot, numero_guia, …}]`
— `id` = o `data-item-id`; a lista vem **vazia** quando há um só procedimento, e aí a guia é o
`numero_guia` de topo (com vários, `numero_guia` de topo = o do 1º item). Há ainda
`guia_cobre_varios_procedimentos` e `contabilizacao_unica_guia` (ambos `false` nos casos vistos).

Em 14–18/12/2026: 927 linhas, 913 atendimentos, **14 com 2 itens** (mesmo paciente, mesmo horário;
10 de Psicologia ×2 e 4 de Avaliação Neuro ×2; em 2 deles a guia se repete nos itens), 882 na grade.
Na grade com guia: `concluida` 848, `confirmada` 26, `falta` 8 (falta com guia existe no portal).

**O que a célula "Guia" pode trazer** (além do número): `Em Analise` (143 — guia ainda em análise na
operadora, não há número) e `Particular` (27). Nenhuma das duas é número de guia.

**Desenho V5.1 da OP9:** cada item vivo sai com `numero_guia` = a 1ª guia do atendimento, ou `''`
quando o portal não tem número (nova/pré-confirmada/falta fora do relatório, `Em Analise`,
`Particular`); com mais de um procedimento sai também `guias_itens: [{item_id, numero_guia}]`.
Item **sem** a chave = sem informação (relatório fora do ar e detalhe esgotado em `DETALHE_LIMITE`).
No hub (`_sync_evoluir_op9`): a chave é autoritativa — número → `agendamentos.numero_guia` com
**saldo −1** na `base_guias` do tenant (espelho do +1 da desvinculação); `''` → desvincula e devolve o
saldo; sem a chave → não mexe; `Falta` fica sem guia. `GET /agendamentos/` devolve `guia_cadastrada`
(existe a guia na base do mesmo tenant) e o frontend acende o aviso **"Guia não cadastrada ou digitada
incorretamente"**.

**Ao vivo** (jobs #32125 e #32126, tenant 14, 14–18/12): worker `720 com guia (relatório 715, detalhe 5) |
464 sem guia | 140 com guia em análise | 27 particular | 0 sem informação | 14 com mais de um procedimento`;
hub `vinculadas 720`, das quais **313 de 464 guias não cadastradas** na base (416 atendimentos); saldos das
151 guias cadastradas (IPASGO) caíram exatamente 1 por atendimento (−304); a 2ª sincronia não mexeu em nada.

**Pendência de modelo:** `agendamentos` é 1:1 com procedimento (`numero_guia` único). Hoje só a 1ª
guia de um atendimento multi-procedimento cabe nela; os itens ficam no payload do job. O destino é a
`agendamento_itens` planejada (plano TISS §0.3) — um item por procedimento, cada um com a sua guia.
