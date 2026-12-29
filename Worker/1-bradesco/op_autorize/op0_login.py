"""
OP0 - Login no portal Polimed/Orizon (Bradesco) — AUTORIZE
Autentica o usuário no portal de autorização.

Autenticador em 2 etapas (HAR login_AUTORIZE.har, 28/12/2026):
  1) Identificação (form #formIdentificacao): id="login" → POST identificarUsuario
  2) Senha na tela authSSO (form #formLogin): id="senha" → POST authSSO/autenticar
     → 2 páginas-ponte com auto-submit JS → home /autorize/prestadores/home (login OK).

A tela de senha exige sessionStorage.autenticadorLoginIdentificado (setado SOMENTE
pela etapa 1) — não é possível pular direto para a tela de senha.
"""
from __future__ import annotations
import time
from typing import TYPE_CHECKING, Optional
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
import os
import sys

# ── Isolate Environment ──
_mod_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path = [p for p in sys.path if not ("Worker" in p and os.path.basename(p)[0].isdigit() and p != _mod_root)]
if sys.path[0] != _mod_root:
    sys.path.insert(0, _mod_root)

from config.constants import (
    LOGIN_FIELD_IDENTIFICACAO_ID,
    LOGIN_BUTTON_IDENTIFICACAO_XPATH,
    LOGIN_FIELD_PASSWORD_ID,
    LOGIN_BUTTON_XPATH,
    LOGIN_SUCESSO_URL_PARCIAL,
    LOGIN_ERRO_TITULO_XPATH,
    LOGIN_SENHA_EXPIRADA_URL_PARCIAL,
    LOGIN_BLOQUEIO_URL_PARCIAL,
    DEFAULT_TIMEOUT,
    SHORT_TIMEOUT,
    LONG_TIMEOUT,
)
from config.settings import PORTAL_URL
from core.selenium_helpers import (
    aguardar_clicavel,
    preencher_input,
    clicar_elemento,
    elemento_existe,
)
from core.exceptions import LoginFailedError

if TYPE_CHECKING:
    from base_scraper import BaseScraper

# Botão de saída — indicador defensivo de sessão já ativa
SAIR_XPATH = "//*[contains(text(), 'Sair') or contains(text(), 'Desconectar')]"

# Indicadores de erro de credencial (o novo autenticador usa span.erro-titulo)
ERROR_INDICATORS = [
    "//div[contains(@class,'alert-danger')]",
    "//*[contains(@class,'error')]",
    "//*[contains(text(),'Usuário ou senha inválidos')]",
    LOGIN_ERRO_TITULO_XPATH,
]


def _aguardar_url(driver, parcial: str, timeout: int) -> bool:
    """
    Aguarda o carregamento completo pós-submit: a URL atual conter `parcial`.
    Poll explícito (sem sleep fixo). Retorna False se o timeout estourar.
    """
    try:
        WebDriverWait(driver, timeout).until(lambda d: parcial in (d.current_url or ""))
        return True
    except Exception:
        return False


def _capturar_erro(driver) -> Optional[str]:
    """Texto do primeiro indicador de erro presente na tela, ou None."""
    for xpath in ERROR_INDICATORS:
        if elemento_existe(driver, By.XPATH, xpath, timeout=1):
            try:
                texto = driver.find_element(By.XPATH, xpath).text.strip()
            except Exception:
                texto = ""
            return texto or "credencial recusada pelo portal"
    return None


def run(scraper: "BaseScraper", job_data: dict) -> list:
    """
    Executa o login no portal Polimed/Orizon (Bradesco).
    Credenciais carregadas previamente pelo BradescoScraper._load_credentials().
    """
    job_id = job_data.get("job_id")
    usuario = getattr(scraper, "username", None)
    senha = getattr(scraper, "password", None)

    if not usuario or not senha:
        scraper.log("Credenciais Bradesco não encontradas / não configuradas", level="ERROR", job_id=job_id)
        # Prefixo LOGIN_REJEITADO: é o mesmo contrato do contexto fature — o
        # scraper (fatal por prefixo) e o breaker do dispatcher (
        # error_message LIKE 'LOGIN_REJEITADO%') reconhecem e NÃO retentam.
        raise LoginFailedError("LOGIN_REJEITADO: Credenciais Bradesco ausentes (configure no frontend)")

    driver = scraper.driver

    # Limpar abas residuais — essencial: sessão única por navegador
    # (orizon_sessao_login no localStorage derruba abas antigas)
    scraper.log("Limpando abas residuais...", job_id=job_id)
    try:
        main_h = driver.window_handles[0]
        for h in driver.window_handles[1:]:
            driver.switch_to.window(h)
            driver.close()
        driver.switch_to.window(main_h)
    except Exception as e:
        scraper.log(f"Aviso ao limpar abas: {e}", level="WARN", job_id=job_id)

    # 1. Navegar para o portal
    driver.get(PORTAL_URL)
    scraper.log(f"Acessando portal Bradesco: {PORTAL_URL}", job_id=job_id)

    # 2. Sessão já ativa? (defensivo — o process_job já checa a allowlist antes)
    if LOGIN_SUCESSO_URL_PARCIAL in (driver.current_url or ""):
        scraper.log("Sessão já ativa (URL home do Autorize). Pulando login.", job_id=job_id)
        return []
    if not elemento_existe(driver, By.ID, LOGIN_FIELD_IDENTIFICACAO_ID, timeout=SHORT_TIMEOUT):
        if elemento_existe(driver, By.XPATH, SAIR_XPATH, timeout=3):
            scraper.log("Sessão já estava ativa (botão Sair encontrado). Pulando login.", job_id=job_id)
            return []
        scraper.log("Tela de identificação não apareceu. Prosseguindo mesmo assim...", level="WARN", job_id=job_id)

    # 3. Etapa 1 — Identificação (POST identificarUsuario, ~1,4s no servidor)
    try:
        preencher_input(driver, By.ID, LOGIN_FIELD_IDENTIFICACAO_ID, usuario, timeout=DEFAULT_TIMEOUT)
        clicar_elemento(driver, By.XPATH, LOGIN_BUTTON_IDENTIFICACAO_XPATH, timeout=DEFAULT_TIMEOUT)
        scraper.log("Identificação submetida. Aguardando tela de senha (authSSO)...", job_id=job_id)
    except Exception as e:
        scraper.log(f"Falha na etapa de identificação: {e}", level="ERROR", job_id=job_id)
        raise

    # 4. Aguardar carregamento da tela de senha e preencher (etapa 2).
    #    Se o login não existir, o portal permanece na identificação com erro —
    #    a tela de senha nunca chega e o texto do erro é capturado abaixo.
    try:
        aguardar_clicavel(driver, By.ID, LOGIN_FIELD_PASSWORD_ID, timeout=DEFAULT_TIMEOUT)
    except Exception:
        erro = _capturar_erro(driver)
        if erro:
            # Login rejeitado pelo Polimed — FATAL (sem retry): mesma mensagem
            # do contexto fature, reconhecida pelo scraper e pelo breaker.
            raise LoginFailedError(f"LOGIN_REJEITADO: {erro}")
        raise

    try:
        preencher_input(driver, By.ID, LOGIN_FIELD_PASSWORD_ID, senha, timeout=DEFAULT_TIMEOUT)
        clicar_elemento(driver, By.XPATH, LOGIN_BUTTON_XPATH, timeout=DEFAULT_TIMEOUT)
        scraper.log("Login submetido com sucesso no portal Bradesco", job_id=job_id)
    except Exception as e:
        scraper.log(f"Falha na etapa de senha: {e}", level="ERROR", job_id=job_id)
        raise

    # 5. Aguardar carregamento COMPLETO pós-login: 2 páginas-ponte com
    #    auto-submit (~1,6s) + SPA onLoad (~3,4s) terminam na home do Autorize.
    sucesso = _aguardar_url(driver, LOGIN_SUCESSO_URL_PARCIAL, timeout=LONG_TIMEOUT)
    if not sucesso:
        scraper.log(
            f"URL de sucesso não alcançada em {LONG_TIMEOUT}s. URL atual: {driver.current_url}",
            level="WARN", job_id=job_id,
        )

    url_final = driver.current_url or ""

    # 6. Senha expirada → redirect para /autorize/senha-expira
    #    (isMostraModalAtualizacaoSenha). FATAL com mensagem específica.
    if LOGIN_SENHA_EXPIRADA_URL_PARCIAL in url_final:
        raise LoginFailedError(
            "LOGIN_REJEITADO: Senha expirada — atualize sua senha no portal Autorize e tente novamente"
        )

    # 6.1 SESSÃO ÚNICA (LGPD): o portal redireciona para /autorize/block-session
    #     quando já existe sessão ativa com o mesmo login — SEM botão "derrubar"
    #     no novo fluxo. FATAL com mensagem acionável (retry não resolve: a
    #     sessão anterior precisa do logoff nela mesma ou expira em ~30 min).
    if LOGIN_BLOQUEIO_URL_PARCIAL in url_final:
        raise LoginFailedError(
            "LOGIN_REJEITADO: Já existe uma sessão ativa com este usuário no portal "
            "(sessão única). Encerre a sessão anterior (botão Sair dela) ou aguarde "
            "~30 min a expiração automática — o portal não oferece 'derrubar'"
        )

    # 7. Sem a home e sem redirect de expiração/bloqueio → erro na tela ou falha de
    #    carregamento. Com a home carregada o login funcionou (o servidor
    #    emitiu o JWT) — indicadores de erro só são checados no fracasso.
    if not sucesso:
        erro = _capturar_erro(driver)
        if erro:
            raise LoginFailedError(f"LOGIN_REJEITADO: {erro}")
        raise LoginFailedError(
            f"LOGIN_REJEITADO: Login não concluído — URL final: {driver.current_url}"
        )

    scraper.log("Sessão Bradesco autenticada com sucesso", job_id=job_id)

    # 8. Fechar notificações e popups (Chrome nativo e HTML do site)
    scraper.log("Verificando e fechando possíveis notificações/popups...", job_id=job_id)

    # 8.1 Tentar fechar balões nativos do Chrome (como o de senha vazada) enviando ESCAPE
    try:
        from selenium.webdriver.common.action_chains import ActionChains
        from selenium.webdriver.common.keys import Keys
        # Pressiona ESCAPE duas vezes para garantir que modais de browser percam o foco ou fechem
        ActionChains(driver).send_keys(Keys.ESCAPE).perform()
        time.sleep(0.5)
        ActionChains(driver).send_keys(Keys.ESCAPE).perform()
        time.sleep(1)
    except Exception as e:
        scraper.log(f"Aviso ao enviar ESCAPE: {e}", level="WARN", job_id=job_id)

    # 8.2 Loop para fechar modais/banners HTML do site
    try:
        popup_close_selectors = [
            "//button[contains(@class, 'close')]",
            "//span[contains(@class, 'close')]",
            "//a[contains(text(), 'Fechar') or contains(text(), 'fechar')]",
            "//button[contains(text(), 'Fechar') or contains(text(), 'fechar')]",
            "//div[contains(@class, 'modal')]//button[contains(@class, 'btn-close')]",
            "//button[contains(text(), 'OK') or contains(text(), 'Ok')]",
            "//a[contains(text(), 'OK') or contains(text(), 'Ok')]",
        ]

        # Tenta fechar até 3 popups sucessivos
        for _ in range(3):
            fechou_algum = False
            for xpath in popup_close_selectors:
                if elemento_existe(driver, By.XPATH, xpath, timeout=1):
                    clicar_elemento(driver, By.XPATH, xpath, timeout=2)
                    scraper.log(f"Popup fechado via seletor: {xpath}", job_id=job_id)
                    time.sleep(1)
                    fechou_algum = True

            if not fechou_algum:
                break  # Nenhum popup encontrado nesta iteração, sai do loop

    except Exception as e:
        scraper.log(f"Aviso ao tentar fechar popups HTML: {e}", level="WARN", job_id=job_id)

    return []
