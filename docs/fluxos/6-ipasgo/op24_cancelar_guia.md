# Fluxo OP24 - Cancelar Guia/Solicitação (IPASGO WebPlan)

## Objetivo

Cancelar uma guia/solicitação no regulador via o mesmo POST que o botão
"Cancelar" da tela `LocalizarProcedimentos` faz (`POST /LocalizarProcedimentos/Cancelar`),
e deixar o hub ciente (status `Cancelado` na solicitação via OP11).

**OP DESTRUTIVA:** o hub só aceita o job com `params.confirmar: true`; sem
`confirmar` o worker apenas **simula** (lê a linha e devolve o que faria).

## Requisitos do POST (HAR `cancelar_solicitacao_ipasgo.har`, 26/12/2026)

- Form-urlencoded com **~489 campos**: é a serialização jQuery do **viewmodel
  da linha** que a tela já carregou — escalares da guia, `ChavesUtLib[]`,
  `Situacoes[]`, `CodigoAMBESituacoes[]`, `CodigoAMB[]`, `Anexos[]`,
  `Itens[i][18 campos]` (com `IsChecked/CanChange/FoiGeradoSenha` adicionados
  pela tela) e ~58 flags de viewmodel (`TooltipCancelamento`, `novaObservacao=undefined`,
  `openClose=undefined`, …).
- `Content-Type: application/x-www-form-urlencoded; charset=UTF-8`,
  `X-Requested-With: XMLHttpRequest`, Referer do módulo LocalizarProcedimentos.
- **Sem token anti-forgery** (não existe no portal) — a proteção é a sessão de
  cookies (`.ASPXFORMAUTH`, `ASP.NET_SessionId`).
- Nenhum campo de motivo é obrigatório (o cancelamento capturado foi sem texto).
- Resposta 200: `{"Guias":[{"NumeroGuiaPrestador":…,"StatusCancelamentoGuia":0}],
  "LoteGuias":{…}}` — código **0 = sucesso**; após o sucesso a própria tela
  recarrega a lista e a guia aparece `Cancelado` com `DataUltimaAlteracao`
  carimbada no instante do POST.

## Parâmetros Aceitos

- `guia` (**obrigatório**) — número da guia **operadora**.
- `guia_prestador` (opcional) — obrigatório na prática se a guia operadora bater em 2+ linhas no portal (a OP recusa e pede).
- `confirmar` — **obrigatório `true` para cancelar de fato**; ausente/false →
  `{"status":"simulacao", …}` sem nenhum POST no Cancelar (o hub também recusa
  o job sem `confirmar`).

## Lógica Interna

1. Bootstrap `GuiasTISS/LocalizarProcedimentos` (OP0 se cair em login; fecha notificações).
2. `POST /LocalizarProcedimentos/Localizar` (JSON, via `post_consultar_guias`)
   filtrando pela guia → localiza a **linha** (model pré-cancelamento). 0 linhas →
   erro; >1 linha sem `guia_prestador` → erro pedindo desambiguação; `Situacao`
   já contém "Cancelad" → **`ja_cancelada`** (idempotente, sem POST).
3. `_serializar_linha`: linha → pares `(chave, valor)` no formato jQuery
   (bool minúsculo; `null` → `""`; `/Date(ms)/` como vêm; listas → `k[]`;
   `Itens[i][campo]`; vazios não enviados) + flags de item ausentes.
4. `_bloco_viewmodel`: constantes de tela do HAR + campos derivados
   (`Url`, `SituacaoTiss`, `CodSegurado`…), anexados **só para chaves que a
   linha não trouxer**.
5. `POST /Cancelar` com a lista de pares (ordem/duplicatas preservados) via
   `WebPlanClient.cancelar_guia`. `StatusCancelamentoGuia != 0` → erro
   ("portal recusou").
6. Confirmação: re-consulta até 3× (2 s) exigindo `Situacao` com "Cancelad";
   não confirmado → erro (o dispatcher pode repetir; a repetição cai no
   `ja_cancelada` idempotente).
7. Encadeia a OP11 (`skip_login`) e devolve `op11_data` — o import genérico do
   hub grava o status do portal na `solicitacoes.status_solicitacao` (mesmo
   caminho da OP15/OP22).

## Retorno

```json
{"status": "guia_cancelada" | "ja_cancelada" | "simulacao",
 "numero_guia": "28167848", "guia_prestador": "00631224122678315901",
 "status_cancelamento": 0, "situacao_portal": "Cancelado", "op11_data": [...]}
```

## Disparo

`POST /api/jobs/` com `id_convenio=6, rotina="24"` (ou `"op24_cancelar_guia"`),
`params={"guia": "…", "confirmar": true, "guia_prestador": "…" (se preciso)}`.
Hub recusa com 400 sem `guia` ou sem `confirmar: true`.

## Falhas

- Sessão rejeitada (401/HTML) → relogin OP0 (captcha F5) + 1 retry (client retrya ×3 com `refresh_session`).
- Bloqueio 403/429 do portal → fail-fast do dispatcher (padrão OP19).
- `StatusCancelamentoGuia != 0` → `ValueError("Portal recusou o cancelamento …")`.
- Não confirmado na re-consulta → `ValueError("… não confirmou 'Cancelado' …")`.

## Estado no hub

`Solicitacao.status_solicitacao` recebe o status cru do portal ("Cancelado")
pelo consumer genérico da OP11 (`bulk_upsert_guias_from_json`, não autorizadas
→ `solicitacoes`). Não há coluna de id externo na `Solicitacao`: a identidade é
o próprio nº da guia operadora.
