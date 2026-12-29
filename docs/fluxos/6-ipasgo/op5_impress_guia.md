# Fluxo Funcional e Arquitetura: Rotina 5 (PDF oficial da Guia → Hub) - IPASGO

**Objetivo:** Compatibilidade da antiga "Impressão de Guia". A OP5 faz o mesmo que a OP12: baixa o **PDF oficial da guia** do portal e armazena na hub; o botão "Imprimir" da hub abre esse PDF. **Não imprime** — o fluxo antigo (navegação pela interface + `window.print()` em Chrome headful com kiosk-printing, com zoom de 90% no corpo) foi substituído.

## 1. Princípios de Design
- **Um único núcleo:** `6-ipasgo/core/guia_pdf.py::armazenar_pdf_guia` (compartilhado com a OP12). A OP5 é um invólucro fino em `op/op5_impress_guia.py`.
- **Fail Fast:** sem `guia`, interrompe com `PermanentError`.
- **Compatibilidade de parâmetros:** aceita `numero_guia` (nome legado) ou `guia`. `GuiaPrestador`, ausente nos jobs legados, é resolvido em `base_guias.guia_prestador`. `numero_copias` é ignorado (não há mais impressão física).

## 2. Passo a Passo Funcional
1. Extrai `numero_guia`/`guia`, `GuiaPrestador` (opcional) e `url_relatorio` (opcional) dos params.
2. Delega ao núcleo: atalho idempotente (PDF já armazenado) → bootstrap → download do PDF com a sessão do portal → validação → armazenamento em `ipasgo_guias/<guia>/guia_<guia>.pdf`.
3. Devolve `[{numero_guia, storage_key, ja_existia, origem, tamanho_bytes, orientacao, sucesso}]`.

Detalhes do download, da segunda via pelo contexto do navegador e do encadeamento pela OP11/OP1: veja `op12_impressao_api.md`.
