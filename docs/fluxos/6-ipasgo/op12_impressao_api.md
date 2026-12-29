# Fluxo Funcional e Arquitetura: Rotina 12 (PDF oficial da Guia → Hub) - IPASGO

**Objetivo:** Baixar o **PDF oficial da guia** (relatório `GuiaSpsadt`, A4 paisagem, gerado pelo servidor de relatórios do portal) e armazená-lo na hub. O botão "Imprimir" da hub abre esse PDF e o usuário imprime na própria impressora. **A OP12 não imprime** — não usa spooler, impressora ou `window.print()`.

Núcleo compartilhado com a OP5: `6-ipasgo/core/guia_pdf.py::armazenar_pdf_guia`. A OP12 (`op/op12_impressao_api.py`) é um invólucro fino.

## 1. Princípios de Design
- **PDF do portal, nunca "print" de tela:** a URL `Relatorios/NovaViewRelatorioGuiaSPSADT?NumGuiaOperadora=..&NumGuiaPrestador=..` responde o próprio arquivo PDF (é o que o visualizador de PDF do navegador exibe ao clicar no ícone de impressão do portal). A OP12 baixa os **bytes** desse arquivo com a sessão logada.
- **Idempotente:** com o PDF já armazenado (`anexo_storage_existe`), devolve `ja_existia=True` sem tocar o portal.
- **Fail Fast, sem plano B de "print":** se o portal não devolver PDF, a OP falha com `PermanentError` descrevendo o que recebeu (Status/Content-Type). Nunca armazena um print da tela no lugar do PDF.
- **Cookies nunca saem do portal:** `url_relatorio` só é aceita se apontar para o próprio host do portal (o campo `Url` do `Localizar` chega como caminho relativo, `/Relatorios/...`, e é completado com a origem do portal); caso contrário a URL é montada a partir da guia.
- **Arquivo em memória:** os bytes vão direto do download ao Storage (sem arquivo temporário em disco).

## 2. Passo a Passo Funcional

### 2.1 Preparação
- Parâmetros: `guia` (Número da Guia Operadora; também aceita `numero_guia`) e `GuiaPrestador`. Opcionais: `url_relatorio` (campo `Url` que o portal devolve no `Localizar`).
- `GuiaPrestador` ausente ou igual ao número da guia (jobs legados da OP5 e de `/agendamentos/imprimir-ipasgo`) é resolvido em `base_guias.guia_prestador` (linha do próprio usuário em primeiro lugar).
- Autenticação garantida pelo wrapper principal (OP0) antes da OP.

### 2.2 Atalho idempotente
- Chave determinística: `ipasgo_guias/<guia>/guia_<guia>.pdf` (`infra/supabase_store.chave_pdf_guia`). Se já existe no bucket `anexos`, retorna na hora.

### 2.3 Bootstrap (contexto da sessão)
- Navega para `https://novowebplanipasgo.facilinformatica.com.br/GuiasTISS/LocalizarProcedimentos` e aguarda `readyState == complete` — garante os cookies do módulo `GuiasTISS` e deixa uma página do portal como contexto.

### 2.4 Download do PDF
1. **Via HTTP (`WebPlanClient.download_pdf_relatorio_guia`):** `GET` da URL do relatório com o `requests.Session` montado a partir dos cookies do Selenium. Resposta que não é PDF (ex.: HTML de sessão expirada) renova a sessão (`refresh_session`) e tenta mais uma vez.
2. **Segunda via (contexto do navegador):** se o `GET` via HTTP não devolver PDF, `fetch` da mesma URL dentro da página do portal (`execute_async_script`), com cookies e User-Agent reais; os bytes voltam em base64.

### 2.5 Validação e armazenamento
- Exige cabeçalho `%PDF` e ao menos 1 KB. Registra no log o tamanho e a orientação (primeiro `/MediaBox`: largura > altura = paisagem).
- `upload_anexo_storage(guia, "guia_<guia>.pdf", bytes, "application/pdf")` → Storage (bucket `anexos`), com fallback local em dev.

### 2.6 Resultado
```json
[{"numero_guia": "27896383", "storage_key": "ipasgo_guias/27896383/guia_27896383.pdf",
  "ja_existia": false, "origem": "pdf_direto", "tamanho_bytes": 142111,
  "orientacao": "paisagem", "sucesso": true}]
```
`origem` é `pdf_direto` (HTTP) ou `pdf_navegador` (fetch). O consumidor do hub ignora o resultado de rotinas 5/12 (`ROTINAS_NAO_IMPORTAVEIS`).

## 3. Quem dispara a OP12
- **Importação de guias (OP11) e autorização (OP1):** o worker devolve `guias_sem_pdf` (guias com senha cujo PDF ainda não está na hub); o consumidor do hub (`guias_sync_service._agendar_op12_pdf_guias`) cria **um job OP12 por guia**, encadeado (`depending_id`) ao job de origem, herdando login/senha/prestador/webhook, com guarda contra OP12 pendente/em processo para a mesma guia.
- **Operação manual** em Importações (campos guia / GuiaPrestador) e `POST /api/jobs/` com rotina `12`.

## 4. Como a hub serve o PDF
`GET /api/guias/anexos/view?storage_key=ipasgo_guias/<guia>/guia_<guia>.pdf` (autenticado; `inline`). O frontend usa `utils/guiaPdf.js::abrirPdfGuiaIpasgo`, que abre a aba e avisa se o PDF ainda não foi armazenado. Nenhum botão "Imprimir" cria job.
Avisos do botão: guia com senha ainda sem PDF → "PDF da guia ainda não armazenado. Importe ou atualize a guia…" (a OP11 agenda a OP12); guia autorizada **sem senha** (só `BaseGuias` distingue esse caso, via `temSenha`) → aviso de que a hub só armazena PDF de guia com senha, para importar depois que a guia receber a senha. Guias importadas antes desta funcionalidade, ou fora da janela de datas da próxima OP11, ficam no primeiro aviso até serem reimportadas.

## 5. Histórico de incidentes
- **Job #31840 (17/12/2026)** — `window.print()` em Chrome headless é um no-op silencioso: job marcado como "impresso" sem aparecer em fila de impressora nenhuma.
- **Guia 27896383 (17/12/2026)** — a versão intermediária gerava o arquivo com `Page.printToPDF` (A4 retrato + zoom 90%): armazenava um print da aba em vez do PDF do portal. Corrigido pelo download direto do PDF (139 KB, paisagem, `Producer: Microsoft Reporting Services PDF Rendering Extension`). Os 39 "prints" foram removidos e as guias reprocessadas (39/39 `pdf_direto`, paisagem).
- **Encadeamento em produção (17/12/2026)** — OP11 #31845 (usuário 1) devolveu 24 guias sem PDF → "[SYNC] 24 guia(s) … OP12 … agendado(s)" → 24 OP12 (#31847–#31870) com PDF. E2E com jobs reais em `scratch/e2e_encadeamento_op11_op12.py` (30/30: com PDF não gera job; sem PDF gera 1 OP12 encadeada; duas OP11 da mesma guia geram 1 OP12 só).
