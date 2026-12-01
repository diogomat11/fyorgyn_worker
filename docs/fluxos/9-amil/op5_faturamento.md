# OP5 — Importar Faturamento (Contas Automáticas SADT) AMIL

**Status: IMPLEMENTADO e testado (`backend/tests/test_amil_op5.py`, `backend/tests/test_amil_faturamento_sync.py`) — contrato confirmado por HAR no portal real em 2026-11-25.**

## 1. API (contrato confirmado via HAR)

### 1.1 Listagem de Guias de Contas Automáticas
```
GET https://credenciado.amil.com.br/credenciadomedico/contas-automaticas/guias
    ?dataDe=YYYY-MM-DD&dataAte=YYYY-MM-DD
    &situacao={NAO_DIGITADO | DIGITADO}
    &tipoGuia=SADT
    &start=1&limit=100&sort=-dataConfirmacao
Headers:
    accept: application/vnd.amil.credenciado.medico.contas.automaticas.v1+json
    authorization: Bearer <tokenInfo.accessToken>
    x-session: <sessionToken JWT>
    x-user: <credenciadoInfo.codigo>
```
- `404` com `messageKey: contas.automaticas.nao.encontrada` = lista vazia (sem erro/retry).
- Paginação: `limit=100`, `start=1, 101, 201...` até `totalCount`.

### 1.2 Detalhe SADT por Guia
```
GET https://credenciado.amil.com.br/sisamil-guias-medicas/api/credenciados/{cod_prestador}/guias-medicas/{codigoGuia}/sadt
```
- Usa `codigoGuia` (`detalheId`), retorna `senha`, `numeroGuia` (`numero_guia_prestador`), `procedimentos[]` (`codigo`, `data`, `horaInicio`, `horaFim`, `valorTotal`) e `profissionais[]` (`nome`, `identificacao`, `cbo`, `conselho{tipo,numero,uf}`, `grauParticipacao.codigo`, `idEquipeClinicaOperadora`).

## 2. Persistência e Fluxo no Hub

- **Lote Convênio por Período (`AmilPeriodoLoteStrategy`):** `GestaoLotes.jsx` cria lote por `data_inicio..data_fim` e dispara `op5_importar_faturamento` no ícone **Sincronizar**.
- **Tabela `public.faturamento_lotes` (migration `0121`):** grava `Guia = numeroPedido`, `detalheId = codigoGuia`, `numero_guia_prestador`, `senha`, `data_confirmacao`, `dataRealizacao`, `hora_inicio`, `hora_fim`, `cod_procedimento_fat`, `id_corpo_clinico`, `profissional_nome`, `grau_participacao`, `situacao_portal` e `portal_meta`.
- **Auto-vínculo em `public.corpo_clinico`:** `idEquipeClinicaOperadora` → `codigo_amil` (fallback CPF / conselho+registro).
- **Edição e Preservação:** ajustes feitos pelo usuário no modal do lote (`hora_inicio`, `hora_fim`, `id_corpo_clinico`, `cod_procedimento_fat`) marcam `portal_meta.editado_local=true` e não são sobrescritos por re-sincronizações enquanto a guia estiver `NAO_DIGITADO`.
