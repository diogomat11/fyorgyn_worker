# Fluxo OP23 - Dados da Nota Fiscal / Fatura (IPASGO WebPlan)

## Objetivo

Dada a **chave da fatura** (o nº que vem no e-mail do IPASGO pedindo emissão de
NF), consultar os dados dela no WebPlan/FacPlan: se a NF já foi emitida
(número/data), valores bruto/impostos/líquido/glosa e situação/datas de
pagamento. **Somente leitura** — a OP nunca emite nota nem altera a fatura.
Surge do caso real da fatura 1915273 (19/12/2026): o e-mail pedia NF que já
havia sido emitida (nº 451), e a fatura "sumiu" da tela de emissão porque só
lista faturas sem nota.

## Parâmetros Aceitos

- `fatura` (**obrigatório**) — chave da fatura no WebPlan (aceita `chave`), ex. `1915273`.
- `codigo_entidade` (opcional) — default = prefixo do `cod_prestador` do tenant (`00631-2` → `00631`); fallback fixo `00631`.
- `tipo_entidade` (opcional) — default `2`.

## Requisição (validada ao vivo 19/12/2026, sonda fora do worker)

1. Bootstrap Selenium: `GET https://novowebplanipasgo.facilinformatica.com.br/GuiasTISS/Relatorios/ViewRelatorioServicos`
   (cai em login → OP0 e navega de novo).
2. Sessão HTTP com os cookies do navegador (`WebPlanClient`): `.ASPXFORMAUTH`,
   `ASP.NET_SessionId`, AWS…; sem token anti-forgery.
3. `POST https://novowebplanipasgo.facilinformatica.com.br/Relatorios/GetDadosNotaFatura`
   — form-urlencoded `chave=<fatura>&codigoEntidade=<entidade>&tipoEntidade=<tipo>`
   com `X-Requested-With: XMLHttpRequest` e Referer da página do passo 1 →
   HTTP 200 `application/json`.

## Lógica Interna

1. Bootstrap + `WebPlanClient` (referer = página do relatório).
2. Wrapper relogin (molde OP22): erro com 401/"sessão rejeitada" → `scraper.login()`,
   bootstrap de novo, 1 retry.
3. POST via `WebPlanClient.get_dados_nota_fatura` (retry ×3 do client,
   HTML → `refresh_session`, `HasError` → ValueError).
4. Log de resumo: `NF <n> em <data> | bruto … | líquido … | pago … venc …`.

## Retorno

```json
{"status": "dados_nota_fatura_ok", "fatura": "1915273",
 "codigo_entidade": "00631", "tipo_entidade": "2",
 "dados": {"RazaoSocial": …, "Cnpj": …, "RazaoSocialOperadora": …, "CnpjOperadora": …,
           "DadosFatura": {"EmiteNota": true, "NumeroNota": "451", "DataNota": "19/12/2026",
                           "ValorReal": "9.880,00", "ValorLiquido": "8.778,38", …},
           "DadosPagamentoReal": [{"Pago": "NÃO", "DataVencimento": "01/02/2027", …}]}}
```

O resultado fica **apenas em `worker.jobs.result_data`** — a rotina está em
`ROTINAS_NAO_IMPORTAVEIS` no hub (nada toca `base_guias`).

## Disparo

`POST /api/jobs/` com `id_convenio=6, rotina="23"` (ou `"op23_dados_nota_fatura"`),
`params={"fatura": "1915273"}` — o hub exige `fatura` (400 sem ela). Acompanhamento
pelo modal de Importações/logs (worker.logs `[IPASGO]`).

## Falhas

- Sem `fatura` → `ValueError` imediato (e o hub recusa o job com 400).
- Sessão rejeitada (HTML/401) → relogin OP0 (captcha F5 automático) + 1 retry; depois o client esgota 3 tentativas.
- `HasError` do portal → `ValueError("API Error GetDadosNotaFatura: …")`.
