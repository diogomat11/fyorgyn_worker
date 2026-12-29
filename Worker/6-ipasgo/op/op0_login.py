from __future__ import annotations
import time
from typing import TYPE_CHECKING
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
import os
import sys

# ── Isolate Environment (Fix Crosstalk) ──
_mod_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path = [p for p in sys.path if not ("Worker" in p and os.path.basename(p)[0].isdigit() and p != _mod_root)]
if sys.path[0] != _mod_root:
    sys.path.insert(0, _mod_root)

from config.constants import (
    X_LOGIN_USERNAME,
    X_LOGIN_PASSWORD,
    X_LOGIN_BUTTON,
    X_LOGIN_ERROR_MESSAGE,
    DEFAULT_TIMEOUT,
    X_ALERT_CLOSE,
    X_FACPLAN_LINK,
    X_FACPLAN_LINK_ABS,
    X_CAPTCHA_PAGE,
    X_CAPTCHA_IMG,
    X_CAPTCHA_INPUT,
    X_CAPTCHA_SUBMIT,
    X_CAPTCHA_REFRESH,
    CAPTCHA_MAX_ATTEMPTS,
)

if TYPE_CHECKING:
    from base_scraper import BaseScraper


def _find_any_xpath(wait, candidates):
    last_err = None
    for xp in candidates:
        try:
            return wait.until(EC.presence_of_element_located((By.XPATH, xp)))
        except Exception as e:
            last_err = e
    raise last_err or Exception("nenhum xpath encontrado")


# ── Captcha condicional — F5 BIG-IP Bot Defense ────────────────────────
# O WAF F5 pode interceptar o POST de login e exibir página própria de
# challenge (imagem data-URI no canto superior esquerdo, input #ans,
# botão #jar). Após resolver, o F5 replaya o POST original do login.

def _f5_captcha_presente(driver):
    """Retorna True se a página atual é o challenge do F5."""
    try:
        driver.switch_to.default_content()
    except Exception:
        pass
    try:
        return bool(driver.find_elements(By.XPATH, X_CAPTCHA_PAGE))
    except Exception:
        return False


def _f5_captcha_img(driver):
    """Localiza a imagem do captcha: data-URI visível com largura > 100px."""
    try:
        driver.switch_to.default_content()
    except Exception:
        pass
    try:
        for el in driver.find_elements(By.XPATH, X_CAPTCHA_IMG):
            if el.is_displayed() and el.size.get("width", 0) > 100:
                return el
    except Exception:
        pass
    return None


def _aguardar_f5_captcha(driver, wait_s):
    """Escura até wait_s pela página de challenge F5. True se aparecer."""
    end = time.time() + wait_s
    while time.time() < end:
        if _f5_captcha_presente(driver):
            return True
        time.sleep(1)
    return False


def _aguardar_pos_captcha(driver, wait_s, usuario, senha):
    """
    Após resolver o captcha, o F5 replaya o POST original: o portal pode ir
    direto ao dashboard OU reexibir o form de login (sessão nova). Se o form
    voltar, repreeenche credenciais e submete. Retorna False se o challenge
    F5 seguir ativo ou a conexão ter morrido (página de erro).
    """
    end = time.time() + wait_s
    while time.time() < end:
        if _f5_captcha_presente(driver):
            return False
        if _f5_pagina_quebrada(driver):
            return False
        try:
            tem_form = bool(driver.find_elements(By.XPATH, X_LOGIN_USERNAME)) and \
                       bool(driver.find_elements(By.XPATH, X_LOGIN_PASSWORD))
        except Exception:
            tem_form = False
        if tem_form:
            try:
                user_el = driver.find_element(By.XPATH, X_LOGIN_USERNAME)
                pass_el = driver.find_element(By.XPATH, X_LOGIN_PASSWORD)
                btn_el = driver.find_element(By.XPATH, X_LOGIN_BUTTON)
                user_el.clear()
                pass_el.clear()
                user_el.send_keys(usuario)
                pass_el.send_keys(senha)
                try:
                    btn_el.click()
                except Exception:
                    driver.execute_script("arguments[0].click();", btn_el)
                return True
            except Exception:
                pass
        time.sleep(1)
    return True


def _f5_pagina_quebrada(driver):
    """
    True se a sessão morreu: conexão resetada (ERR_CONNECTION_RESET), página
    de erro do Chrome ou driver não responsivo. É a assinatura do print do
    job #31729: o F5 derruba a conexão após o submit do captcha.
    """
    try:
        driver.switch_to.default_content()
    except Exception:
        return True
    try:
        body = driver.find_element(By.TAG_NAME, "body")
        txt = (body.text or "")[:2000]
        sinais = (
            "ERR_CONNECTION_RESET",
            "ERR_CONNECTION_CLOSED",
            "ERR_TIMED_OUT",
            "ERR_NAME_NOT_RESOLVED",
            "não é possível acessar",
            "nao e possivel acessar",
            "this site can't be reached",
            "this site can’t be reached",
        )
        low = txt.lower()
        return any(s.lower() in low for s in sinais)
    except Exception:
        return True


def _recuperar_sessao(scraper, driver, find_with_frames, portal_url, usuario, senha, job_id):
    """
    Recupera de conexão resetada/página morta: reabre o portal, repreeenche
    credenciais e reenvia o login. O F5 pode reapresentar o challenge.
    """
    scraper.log("Página morta/conexão resetada — recuperando sessão (relogar)...", level="WARN", job_id=job_id)
    try:
        driver.get(portal_url)
    except Exception as e:
        scraper.log(f"Falha ao reabrir portal: {e}", level="WARN", job_id=job_id)
        time.sleep(5)
        try:
            driver.get(portal_url)
        except Exception as e2:
            scraper.log(f"Reabertura falhou de novo: {e2}", level="ERROR", job_id=job_id)
            return False
    time.sleep(4)
    try:
        user_el = find_with_frames([
            X_LOGIN_USERNAME,
            "//input[@type='text' and contains(@name,'user')]",
            "//input[contains(@id,'user') or contains(@name,'user')]",
        ])
        pass_el = find_with_frames([
            X_LOGIN_PASSWORD,
            "//input[@type='password']",
        ])
        btn_el = find_with_frames([
            X_LOGIN_BUTTON,
            "//button[@type='submit']",
            "//input[@type='submit']",
            "//button[contains(.,'Entrar') or contains(.,'Login')]",
        ])
        user_el.clear()
        pass_el.clear()
        user_el.send_keys(usuario)
        pass_el.send_keys(senha)
        # pausa humanizada antes do submit
        time.sleep(2)
        try:
            btn_el.click()
        except Exception:
            driver.execute_script("arguments[0].click();", btn_el)
        scraper.log("Login reenviado após recuperação", job_id=job_id)
        time.sleep(5)
        return True
    except Exception as e:
        scraper.log(f"Erro ao relogar após recuperação: {e}", level="WARN", job_id=job_id)
        return False


def _resolver_captcha(scraper, driver, wait, find_with_frames, portal_url, usuario, senha, job_id):
    """
    Resolve o challenge F5 pós-login em até CAPTCHA_MAX_ATTEMPTS tentativas.
    Alterna a estratégia primária (Gemini ↔ ddddocr) a cada tentativa.
    Trata conexão resetada no submit com recuperação de sessão. Só retorna
    sucesso quando o fluxo realmente segue adiante; caso contrário levanta
    PermanentError (evita job preso em processing).
    """
    from core.captcha_solver import solve_captcha_hybrid

    if not _aguardar_f5_captcha(driver, wait_s=8):
        scraper.log("Captcha F5 não apareceu após submit — fluxo normal", job_id=job_id)
        return

    # Gemini primário: nos testes com captchas F5 reais, o ddddocr perde/mis-lê
    # caracteres com frequência (linhas de ruído); Gemini acerta ~95%.
    prefer = "gemini"
    for tentativa in range(1, CAPTCHA_MAX_ATTEMPTS + 1):
        img_el = _f5_captcha_img(driver)
        if img_el is None:
            if _f5_captcha_presente(driver):
                time.sleep(2)
                continue
            # captcha sumiu: pode ter AVANÇADO (sucesso) OU a página morreu
            # (ERR_CONNECTION_RESET) OU o form de login voltou. Nunca tratar
            # ausência como sucesso sem verificar (bug do job #31729).
            if _f5_pagina_quebrada(driver):
                if tentativa >= CAPTCHA_MAX_ATTEMPTS:
                    break
                _recuperar_sessao(scraper, driver, find_with_frames, portal_url, usuario, senha, job_id)
                prefer = "gemini" if prefer == "ddddocr" else "ddddocr"
                continue
            try:
                tem_form = bool(driver.find_elements(By.XPATH, X_LOGIN_USERNAME)) and \
                           bool(driver.find_elements(By.XPATH, X_LOGIN_PASSWORD))
            except Exception:
                tem_form = False
            if tem_form:
                # form voltou sem challenge: reenviar credenciais e reavaliar
                _recuperar_sessao(scraper, driver, find_with_frames, portal_url, usuario, senha, job_id)
                prefer = "gemini" if prefer == "ddddocr" else "ddddocr"
                continue
            # nem captcha, nem erro, nem form: fluxo seguiu adiante (dashboard)
            scraper.log("Captcha resolvido — fluxo seguiu adiante", job_id=job_id)
            return

        scraper.log(f"Captcha F5 detectado (tentativa {tentativa}/{CAPTCHA_MAX_ATTEMPTS})", job_id=job_id)

        try:
            png = img_el.screenshot_as_png
        except Exception as e:
            scraper.log(f"Falha ao capturar imagem do captcha: {e}", level="WARN", job_id=job_id)
            png = None

        texto, metodo = ("", "none")
        if png:
            texto, metodo = solve_captcha_hybrid(png, prefer=prefer)
            scraper.log(f"Captcha '{texto}' via {metodo}", job_id=job_id)

        if not texto:
            scraper.log("Solver não leu o captcha — atualizando imagem...", level="WARN", job_id=job_id)
            _atualizar_captcha(scraper, driver, find_with_frames, job_id)
            prefer = "gemini" if prefer == "ddddocr" else "ddddocr"
            continue

        # preencher #ans com pausas humanizadas e acionar submit JS do F5 (#jar)
        try:
            input_el = find_with_frames([X_CAPTCHA_INPUT])
            input_el.clear()
            time.sleep(1)
            input_el.send_keys(texto)
            time.sleep(2)  # pausa pós-digitação: dá tempo ao JS do F5 preparar
            btn = find_with_frames([X_CAPTCHA_SUBMIT])
            try:
                btn.click()
            except Exception:
                driver.execute_script("arguments[0].click();", btn)
        except Exception as e:
            scraper.log(f"Erro ao submeter captcha: {e}", level="WARN", job_id=job_id)
            if _f5_pagina_quebrada(driver):
                if tentativa >= CAPTCHA_MAX_ATTEMPTS:
                    break
                _recuperar_sessao(scraper, driver, find_with_frames, portal_url, usuario, senha, job_id)
            else:
                _atualizar_captcha(scraper, driver, find_with_frames, job_id)
            prefer = "gemini" if prefer == "ddddocr" else "ddddocr"
            continue

        # aguarda validação F5 + replay do POST de login (form pode reaparecer)
        _aguardar_pos_captcha(driver, wait_s=15, usuario=usuario, senha=senha)
        prefer = "gemini" if prefer == "ddddocr" else "ddddocr"

    # esgotou: falha explicitamente se o challenge persistir ou a sessão morreu
    if _f5_captcha_presente(driver) or _f5_pagina_quebrada(driver):
        scraper.log(
            f"Captcha F5 não resolvido após {CAPTCHA_MAX_ATTEMPTS} tentativas (Gemini+ddddocr)",
            level="ERROR",
            job_id=job_id,
        )
        raise RuntimeError("PermanentError: Captcha IPASGO não resolvido")


def _atualizar_captcha(scraper, driver, find_with_frames, job_id):
    """
    Gera uma nova imagem de captcha: clica no ícone alt='bottle' (regenera
    no próprio challenge F5); senão recarrega a página (novo challenge).
    """
    try:
        refresh_el = find_with_frames([X_CAPTCHA_REFRESH])
        try:
            refresh_el.click()
        except Exception:
            driver.execute_script("arguments[0].click();", refresh_el)
        scraper.log("Captcha atualizado via ícone refresh (bottle)", job_id=job_id)
        time.sleep(1.5)
        return
    except Exception:
        pass

    scraper.log("Sem ícone refresh — recarregando página p/ novo challenge F5", level="WARN", job_id=job_id)
    try:
        driver.refresh()
        time.sleep(3)
    except Exception as e:
        scraper.log(f"Erro ao recarregar página p/ novo captcha: {e}", level="WARN", job_id=job_id)


def run(scraper: BaseScraper, job_data: dict) -> list[dict]:
    """
    Executa o login no portal IPASGO.
    Usa o scraper._get_credential() para pegar login e senha do banco.
    """
    job_id = job_data.get("job_id")
    usuario = getattr(scraper, "username", None)
    senha = getattr(scraper, "password", None)

    if not usuario or not senha:
        scraper.log("Credenciais IPASGO não encontradas / não configuradas para este conveniado", level="ERROR", job_id=job_id)
        raise ValueError("PermanentError: Credenciais IPASGO ausentes")

    driver = scraper.driver
    
    scraper.log("Limpando abas residuais. Mantendo apenas aba Portal primária...", job_id=job_id)
    try:
        main_h = driver.window_handles[0]
        for h in driver.window_handles[1:]:
             driver.switch_to.window(h)
             driver.close()
        driver.switch_to.window(main_h)
    except Exception as e:
        scraper.log(f"Aviso ao limpar abas: {e}", level="WARN", job_id=job_id)

    # URL inicial do IPASGO listada na configuração (ou fallback hardcoded)
    portal_url = "https://portalos.ipasgo.go.gov.br/Portal_Dominio/Common.PrestadorLogin.aspx" 
    try:
        from config.settings import PORTAL_URL
        if PORTAL_URL:
            portal_url = PORTAL_URL
    except ImportError:
        pass
    
    driver.get(portal_url)
    scraper.log(f"Acessando portal IPASGO: {portal_url}", job_id=job_id)
    
    wait = WebDriverWait(driver, DEFAULT_TIMEOUT)
    
    def find_with_frames(candidates):
        try:
            return _find_any_xpath(wait, candidates)
        except Exception:
            pass
        frames = driver.find_elements(By.TAG_NAME, "iframe")
        for i, f in enumerate(frames):
            try:
                driver.switch_to.frame(i)
                try:
                    el = _find_any_xpath(wait, candidates)
                    return el
                except Exception:
                    for xp in candidates:
                        elems = driver.find_elements(By.XPATH, xp)
                        for el in elems:
                            if el.is_displayed() and el.is_enabled():
                                return el
            except Exception:
                driver.switch_to.default_content()
                continue
        driver.switch_to.default_content()
        try:
            return _find_any_xpath(wait, candidates)
        except Exception:
            for xp in candidates:
                elems = driver.find_elements(By.XPATH, xp)
                for el in elems:
                    if el.is_displayed() and el.is_enabled():
                        return el
            raise

    # 1. Preencher Credenciais
    try:
        user_el = find_with_frames([
            X_LOGIN_USERNAME,
            "//input[@type='text' and contains(@name,'user')]",
            "//input[contains(@id,'user') or contains(@name,'user') or contains(@placeholder,'usuário') or contains(@placeholder,'usuario')]",
        ])
        pass_el = find_with_frames([
            X_LOGIN_PASSWORD,
            "//input[@type='password']",
            "//input[contains(@id,'pass') or contains(@name,'pass') or contains(@placeholder,'senha')]",
        ])
        btn_el = find_with_frames([
            X_LOGIN_BUTTON,
            "//button[@type='submit']",
            "//input[@type='submit']",
            "//button[contains(.,'Entrar') or contains(.,'Login')]",
        ])
        
        user_el.clear()
        pass_el.clear()
        user_el.send_keys(usuario)
        pass_el.send_keys(senha)
        btn_el.click()
        
        try:
            wait.until_not(EC.presence_of_element_located((By.XPATH, X_LOGIN_ERROR_MESSAGE)))
        except Exception:
            pass

        scraper.log("Login submetido com sucesso no portal IPASGO", job_id=job_id)

    except Exception as e:
        scraper.log(f"Falha ao encontrar/preencher formulário de login (provavelmente xpath out of sync): {str(e)}", level="ERROR", job_id=job_id)
        raise e

    # 1b. Captcha condicional pós-submit (F5 Bot Defense).
    # Se não houver captcha, retorna sem alterar o fluxo normal.
    try:
        _resolver_captcha(scraper, driver, wait, find_with_frames, portal_url, usuario, senha, job_id)
    except RuntimeError as e:
        raise e
    except Exception as e:
        scraper.log(f"Erro inesperado no handler de captcha: {e}", level="WARN", job_id=job_id)

    # Fechar possíveis alertas/modais iniciais
    try:
        short = WebDriverWait(driver, 5)
        candidates_close = [
            X_ALERT_CLOSE,
            "//button[contains(@class,'close')]",
            "//span[contains(@class,'fa-times')]",
            "//a[contains(@class,'close')]",
            "//*[@aria-label='Fechar']",
        ]
        el = _find_any_xpath(short, candidates_close)
        try:
            el.click()
        except Exception:
            driver.execute_script("arguments[0].click();", el)
        scraper.log("Alerta/modal fechado na home", job_id=job_id)
    except Exception:
        pass

    # Acesso opcional ao FACPLAN caso disponível no Dashboard
    try:
        link = find_with_frames([
            X_FACPLAN_LINK_ABS,
            X_FACPLAN_LINK,
            "//a[contains(.,'Web') and contains(.,'Plan')]",
            "//a[contains(.,'Fac') and contains(.,'Plan')]",
            "//a[contains(@href,'Portal_FAC') or contains(@href,'facplan') or contains(@href,'webplan')]",
        ])        
        driver.execute_script("arguments[0].scrollIntoView(true);", link)
        time.sleep(1)
        
        try:
            link.click()
        except Exception:
            driver.execute_script("arguments[0].click();", link)
            
        time.sleep(2)
        try:
            driver.switch_to.window(driver.window_handles[-1])
        except Exception:
            pass
        scraper.log("Facplan aberto e aba focada no IPASGO", job_id=job_id)

        # Aviso pós-login do WebPlan: aguarda carregamento e fecha se surgir.
        # O logger aceita `level`: sucesso sai como INFO e "modal não saiu" como WARN.
        try:
            from core.utils import aguardar_e_fechar_aviso_webplan

            if aguardar_e_fechar_aviso_webplan(
                driver, log=lambda m, level="INFO", **_: scraper.log(str(m), level=level, job_id=job_id)
            ):
                scraper.log("Modal aviso-pos-login fechado após abrir WebPlan", job_id=job_id)
        except Exception as aviso_err:
            scraper.log(f"Aviso: checagem do modal aviso-pos-login falhou: {aviso_err}", level="WARN", job_id=job_id)

    except Exception:
        scraper.log("Página do Facplan não processada automaticamente no login (Acesso será feito nas rotinas subsequentes)", level="WARN", job_id=job_id)
        pass

    return []
