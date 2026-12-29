# Fluxo Passo a Passo: Rotina 0 (Login) - IPASGO

> **Classificação do Integrador:**
> - **ID Integrador / Convênio:** `6`
> - **Tipo de Operação:** `convenio`
> - **Tipo de Processamento Padrão:** `local`
> - **Alocação no Worker:** Servidores Genéricos (Portas 9000 a 9004)

**Objetivo:** Autenticar o Scraper no portal do Ipasgo e preparar a sessão principal (FacPlan).

## 1. Carregamento de Credenciais
- O Scraper resgata usuário e senha diretamente do banco de dados (Convênio ID 6).

## 2. Acesso ao Portal Ipasgo
- Acessa o link raiz do site e escaneia a página atrás de inputs de username e password e o botão Entrar (suporta `iframes`).
- Injeta o usuário e senha e aguarda a autenticação.

## 3. Gestão de Alertas / Sessão
- Após logar, verifica ativamente e fecha qualquer modal temporário/faixa de alerta no Dashboard principal.
- Identifica se o link do sistema legado **FacPlan** está visível na tela e clica nele.
- Quando o popup do FacPlan é disparado em nova aba, o Selenium captura a lista de guias (`driver.switch_to.window`), assumindo controle do novo contexto. Esta aba focada no FacPlan está pronta para uso subseqüente.

## 4. Aviso pós-login do WebPlan (`core/utils.py::fechar_aviso_webplan`)
- O WebPlan pode abrir o modal Bootstrap `#aviso-pos-login-modal` (`data-backdrop="static"`, bloqueia cliques na página) logo após carregar e a cada navegação em `GuiasTISS`. O OP0 fecha (`aguardar_e_fechar_aviso_webplan`, até 12 s) e, antes de **cada** OP, `scraper.execute_op` roda uma varredura rápida.
- **Os avisos vêm em fila, no mesmo modal** (bundle `views/shared/_home`, `showTemplates`): o portal fecha o atual, aguarda `hidden.bs.modal` e abre o próximo em ~0,5 s; só remove o elemento do DOM no fim da fila. Por isso a rotina clica, aguarda o modal sair e aguarda mais um instante para ver se vem o próximo — fecha a fila inteira (limite de 8).
- **Botões por tipo de aviso** (`habilitarBotoes`): no aviso comum, `#btnRecusar` fica desabilitado e sobram o X (`#btnXis`) e `#btnFechar` (→ `fecharAviso`, marca como lido); no aviso que exige leitura, X e Fechar ficam desabilitados e `#btnRecusar` é o caminho (→ `recusarAviso`, não marca como lido). A rotina só clica em botão **visível e habilitado**, na ordem Recusar → X → Fechar → close, e **nunca em `#btnAceitar`** (aceite de termo é decisão do usuário). Aviso que só oferece Aceitar fica aberto, com WARN no log.
- O log informa o que aconteceu: `Modal aviso-pos-login fechado (#btnXis, #btnXis; 2 aviso(s))`; quando não consegue, o WARN diz o motivo e o botão clicado.
- **Incidente 17/12/2026**: "checagem do modal aviso-pos-login falhou: ... unexpected keyword argument 'level'". Duas falhas somadas — (1) fila com 2+ avisos: a rotina fechava o primeiro, via o modal "ainda visível" (era o aviso seguinte), esperava 8 s e desistia; (2) os chamadores passavam `log=lambda m: ...`, sem `level`, e o aviso virava um `TypeError` que escondia o motivo. O aviso seguinte acabava fechado pela varredura da OP (sem job_id no log), então os jobs terminavam, com ~8 s perdidos. Não era iframe: o único frame da página é o widget de atendimento (Veriys), oculto.
