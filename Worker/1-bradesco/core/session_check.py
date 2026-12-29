"""
Decisão de sessão válida para o contexto AUTORIZE (Polimed/Orizon).

Função PURA (sem Selenium/banco) — testável em pytest (backend/tests/
test_op0_login_autorize.py), usada pelo core/scraper.py no gate de need_login.

Correções sobre a allowlist histórica — evidências do HAR login_AUTORIZE.har
(28/12/2026, novo autenticador em 2 etapas):
  1. Domínio apex: a home pós-login fica em https://polimed.com.br/autorize/
     (SEM www) → a checagem startswith("https://www.polimed...") nunca
     batia e o scraper re-logava em todo job.
  2. Query string: a nova home carrega loginPrestador=<user> na query — o
     check "login" na URL INTEIRA dava falso-positivo e zerava a sessão
     mesmo logado. O check correto é no PATH (a tela de login tem "login"
     no path: /autenticadorOrizon/loginAutenticador).
"""
from urllib.parse import urlparse

# Área autenticada do Autorize (domínio normalizado, sem www)
AUTORIZE_AREA_AUTENTICADA = "https://polimed.com.br/autorize/"


def sessao_autorize_valida(url: str) -> bool:
    """
    True se a URL atual do driver está na área autenticada do Autorize
    (allowlist positiva, contexto-aware). Query NÃO conta para o check de
    tela de login — só o path.
    """
    if not url:
        return False
    url_norm = url.lower().replace("https://www.", "https://", 1)
    if not url_norm.startswith(AUTORIZE_AREA_AUTENTICADA):
        return False
    path = urlparse(url_norm).path.lower()
    return "login" not in path and "/acesso-restrito" not in path
