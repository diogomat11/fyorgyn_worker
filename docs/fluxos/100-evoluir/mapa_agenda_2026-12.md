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
