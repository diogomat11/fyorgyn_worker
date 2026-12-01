# OP2 — Elegibilidade (Consulta de Beneficiário) AMIL

**Status: IMPLEMENTADO e testado (`backend/tests/test_amil_op2.py`) — contrato confirmado por captura HAR no portal real em 2026-11-25.**

## 1. API (contrato confirmado via HAR — 2026-11-25)

```
GET https://credenciado.amil.com.br/credenciadomedico/elegibilidade/credenciado/{codigoCredenciado}/beneficiario/{carteirinha}/1
Headers:
    accept: application/vnd.amil.credenciado.medico.elegibilidade.v1+json
    authorization: Bearer <tokenInfo.accessToken>
    x-session: <sessionToken JWT>
    x-user: <credenciadoInfo.codigo>
    content-type: application/json
    credentials: include (cookies Akamai/JSESSIONID)
```

### Comportamentos e Classificação

| Caso | Resposta da API | Tratamento no worker (`classificar_resposta`) |
|---|---|---|
| Beneficiário encontrado | **200** JSON `{"elegibilidade": {"beneficiario": {...}, "elegivel": bool, "motivosNegativa": []}}` | `('ok', payload)` → mapeado via `mapear_elegibilidade` |
| Carteirinha inexistente / inválida | **400** (ou 404) JSON `{"messageKey": "elegibilidade.contrato.nao.encontrado", "defaultMessage": "Contrato não encontrado."}` | `('nao_encontrado', None)` → **resultado de negócio** (`encontrado=False, elegivel=False, situacao='NAO_ENCONTRADO'`), sem retry |
| Sessão expirada | **401 / 403** JSON | `SessionExpiredError` → escada de re-login do core |
| Bloqueio Akamai | **403 HTML** (`Acesso Negado`) | `SessionExpiredError` com diagnóstico Akamai |
| Falha transiente | **0 / 429 / 5xx** ou 200 não-JSON | 1 retry com backoff de 2s (`FETCH_RETRIES=1`) |

## 2. Parâmetros de Entrada e Normalização

- **Rotina:** `2` / `op2_elegibilidade`
- **Parâmetros do job (`params`):**
  - `carteirinha` (ou alias `numeroAssociado`): string obrigatória.
  - `normalizar_carteirinha` mantém apenas dígitos como **texto** (preservando zeros à esquerda, ex.: `"080988488"`). Levanta `ValueError("AMIL_OP2_SEM_CARTEIRINHA: ...")` se vazia.
  - `cod_prestador`: lido do scraper (`user_convenios`) ou do job (`67628788`).

## 3. Formato de Retorno (`result_data`) e Privacidade (LGPD)

A API da AMIL retorna dados extensos do contrato familiar (CPF de todos os dependentes, endereço residencial, telefones e e-mails). Por **minimização de dados (LGPD)**, `mapear_elegibilidade` filtra e retorna **apenas** os campos necessários para a operação clínica/faturamento:

```json
[
  {
    "carteirinha": "104831847",
    "encontrado": true,
    "elegivel": true,
    "situacao": "ATIVO",
    "motivos_negativa": [],
    "nome_beneficiario": "NOME DO BENEFICIARIO",
    "data_nascimento": "2014-04-03",
    "plano": "BLUE 500 NAC QP PF FAM II",
    "codigo_plano": "449128",
    "rede": "REDE 500 NACIONAL BLUE IND",
    "operadora": "AMIL Ind",
    "acomodacao": "INDIVIDUAL",
    "segmento": "Ambulatorial, Hospitalar com Obstetrícia",
    "contrato_numero": "61236221",
    "data_inclusao": "2014-05-03",
    "carencias": []
  }
]
```
*(CPF, endereços, telefones, e-mails e lista de outros beneficiários do contrato são descartados).*
