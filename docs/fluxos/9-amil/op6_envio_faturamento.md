# OP6 — Enviar Digitação de Faturamento (SADT) AMIL

**Status: IMPLEMENTADO e testado (`backend/tests/test_amil_op6.py`) — contrato confirmado por HAR (`envio_fat_tem.har`, 2026-11-25).**

## 1. Fluxo de Requisições por Guia

1. **Detalhe SADT atual:**
   `GET /sisamil-guias-medicas/api/credenciados/{cod_prestador}/guias-medicas/{codigoGuia}/sadt`
2. **Tabela e descrição do código de faturamento:**
   `GET /sisamil-credenciado/api/pesquisa/itens-procedimentos-medicos?codigoOuNome={cod_fat}&somenteProcedimentoMedico=false&pesquisaGuiaMedica=true`
   *(retorna `tabela.codigo`, `nome` e `indicadorDeObrigatoriedadeEquipeExecutante`)*
3. **Cálculo automático do valor:**
   `POST /credenciadomedico/contas-automaticas/valor-item-medico`
   Body: `{"numeroPedido": guia, "itemMedico": cod_fat, "cnes": cnes, "profissionais": []}` → `{"valorItemMedico": float}`
4. **Gravação da digitação:**
   `PUT /credenciadomedico/contas-automaticas/guias/sadt/{codigoGuia}`
   → `200/201` `{"id": "...", "mensagem": "Guia alterada com sucesso.", "avisos": []}`

## 2. Retorno e Sincronização

- `op6_enviar_digitacao` devolve `itens_sucesso` (`id`, `detalhe_id`, `valor`) e `itens_erro`.
- `consumir_envio_digitacao_amil` atualiza `public.faturamento_lotes`: `situacao_portal = 'DIGITADO'`, `status_conferencia = 'A'`, `StatusConferencia = 67` e `ValorProcedimento = valor`.
