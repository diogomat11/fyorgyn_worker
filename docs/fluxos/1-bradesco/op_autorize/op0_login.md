# OP0 - Login Polimed/Orizon (Bradesco) — AUTORIZE

> **Classificação do Integrador:**
> - **ID Integrador / Convênio:** `1`
> - **Tipo de Operação:** `convenio`
> - **Tipo de Processamento Padrão:** `local` (com `strict_session_affinity`)
> - **Alocação no Worker:** Servidores Genéricos (Portas 9000 a 9004)

## Objetivo
Autenticação no portal Polimed/Orizon para acesso às funcionalidades de autorização do Bradesco (contexto `autorize` — NÃO confundir com o contexto `fature`/Faturi, que tem login/MFA próprios e não foi afetado pela migração do autenticador).

## Portal
- **URL:** `https://polimed.com.br/autenticadorOrizon/loginAutenticador` — **domínio apex, SEM www**
  > **Por que sem www (validado ao vivo 28/12/2026):** os cookies de sessão são **host-only** (`JSESSIONID@polimed.com.br`) e o redirect do POST de identificação manda para o apex. Navegar pelo `www` setava a sessão no host `www.polimed.com.br` → a tela de senha (authSSO no apex) chegava sem sessão e o portal servia a identificação de novo, sem mensagem de erro. Pelo apex o fluxo funciona de primeira. Mesma regra para `OP1_URL`.

## Autenticador em 2 etapas (migração 12/2026 — evidências: HAR `login_AUTORIZE.har`)

O autenticador saiu da tela única (`name="usuario.login"` + `id="senha"` + 1 clique) para um fluxo em 2 etapas na mesma URL:

1. **Identificação** (form `#formIdentificacao`): campo `id="login"` → botão `//*[@id='formIdentificacao']/button` → `POST /autenticadorOrizon/identificarUsuario` (~1,4s no servidor) → 302 → tela de senha `authSSO`
2. **Senha** (form `#formLogin`, tela `authSSO`): campo `id="senha"` → botão `//*[@id='formLogin']/button` → `POST /autenticadorOrizon/authSSO/autenticar`
3. **Pós-login:** 2 páginas-ponte com auto-submit JS (`frmRedirecionar` → `acessoNovaHomePrestador`) terminam em **`/autorize/prestadores/home?tokenHashUsuario=<JWT>&loginPrestador=<user>`** = login completo (SPA Angular, onLoad ~3,4s)

> A tela `authSSO` exige `sessionStorage.autenticadorLoginIdentificado` (setado SOMENTE pela etapa 1) — não é possível pular direto para a tela de senha.

## Credenciais
- Armazenadas em `user_convenios` (colunas `login` e `senha_criptografada`)
- Criptografia: Fernet (via `security_utils.py`)
- Carregadas automaticamente pelo `BradescoScraper._load_credentials()`

## Fluxo (op0_login.py)
1. Limpar abas residuais (essencial: sessão única por navegador — `orizon_sessao_login`)
2. Navegar para a URL do portal
3. Sessão já ativa? (URL contém `/autorize/prestadores/home` ou botão "Sair") → pular login
4. **Etapa 1 — Identificação:** preencher `id="login"` (`.clear()` + `.send_keys()`) e clicar `//*[@id='formIdentificacao']/button`
5. **Aguardar carregamento da tela de senha:** campo `id="senha"` clicável — poll explícito (`DEFAULT_TIMEOUT=20s`; POST ~1,4s + recursos ~3s; sem sleep fixo). Se o login não existir, a tela não chega e o erro é capturado aqui
6. **Etapa 2 — Senha:** preencher `id="senha"` e clicar `//*[@id='formLogin']/button`
7. Sessão duplicada → clicar link "derrubar" (defensivo, mantido do fluxo anterior)
8. **Aguardar carregamento COMPLETO pós-login:** URL contém `/autorize/prestadores/home` — poll (`LONG_TIMEOUT=45s`; pontes ~1,6s + SPA onLoad ~3,4s)
9. Senha expirada (URL `/autorize/senha-expira`) → fatal com mensagem específica
10. Sem a home e sem redirect de expiração → indicadores de erro (`alert-danger`, `span.erro-titulo`, "Usuário ou senha inválidos") → `LOGIN_REJEITADO` fatal; sem erro reconhecido → fatal com URL final no log (diagnóstico)
11. Fechar notificações/popups (ESCAPE + loop de botões close)

## Sessão (para as ops dependentes)
- **Cookie `xtkn` + JWT `tokenHashUsuario`** — o JWT expira em 30 min (`tempoMaxSessaoEmSegundos=1800`)
- **SESSÃO ÚNICA (LGPD): 1 login por usuário.** Login novo com sessão ativa → `/autorize/block-session` (sem "derrubar" no portal novo). Por isso o **logoff via botão Sair é obrigatório** antes de descartar o driver: o pool (`selenium_manager.close_driver`) já clica `id="sair"` para o convenio 1; scripts de smoke/diagnóstico também fazem (com emergência no `finally`)
- Sessão viva no driver do pool (`selenium_manager`); reuso por job checado em `core/session_check.py` → `sessao_autorize_valida(url)`: aceita `polimed.com.br/autorize/` com e sem `www`, e checa tela de login no **PATH** (a home nova carrega `loginPrestador=<user>` na query — checar a URL inteira dava falso-positivo)
- OP1 (`op1_solicitar_autorizacao`) roda no mesmo driver reutilizando os cookies; `strict_session_affinity` serializa jobs do mesmo usuário
- **Decisão PO:** cookies/tokens NÃO são persistidos em banco/arquivo — o padrão segue sendo sessão viva no driver (JWT 30 min + guardas de `sessionStorage` tornam captura/replay sem valor; ver `backend/docs/plano_login_autorize_2etapas.md`)

## Retorno
- `[]` (lista vazia — login é operação de sessão)

## Erros Tratados
| Cenário | Comportamento |
|---------|---------------|
| Credenciais ausentes | `LOGIN_REJEITADO` — fatal, sem retry (breaker do dispatcher reconhece o prefixo) |
| Login inexistente (erro na identificação) | `LOGIN_REJEITADO: <texto do span.erro-titulo>` — fatal |
| Senha inválida (erro na tela authSSO) | `LOGIN_REJEITADO: <texto>` — fatal |
| Senha expirada (redirect `/autorize/senha-expira`) | `LOGIN_REJEITADO: Senha expirada — atualize sua senha no portal Autorize` — fatal |
| **Sessão única bloqueada** (redirect `/autorize/block-session`) | `LOGIN_REJEITADO: Já existe uma sessão ativa com este usuário (sessão única). Encerre a sessão anterior (botão Sair dela) ou aguarde ~30 min` — fatal (o portal novo NÃO tem "derrubar"; LGPD 1 login/usuário) |
| Home não alcançada sem erro visível | `LOGIN_REJEITADO: Login não concluído — URL final: <url>` — fatal com diagnóstico |
| Timeout de carregamento (telas de login/senha) | Exceção padrão — retenta até `max_retries` |

## Reutilização
O `BradescoScraper.process_job()` chama `login()` automaticamente quando:
- É a primeira execução (sessão nova)
- A URL atual NÃO está na área autenticada do Autorize (`sessao_autorize_valida`)
- Uma tentativa anterior falhou (retry)
