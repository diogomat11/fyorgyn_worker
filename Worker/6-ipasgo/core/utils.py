# core/utils.py
from loguru import logger as _logger
from pathlib import Path
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
import time
from datetime import datetime

def get_logger():
    logs_dir = Path("logs")
    logs_dir.mkdir(parents=True, exist_ok=True)
    _logger.remove()
    _logger.add("logs/app.log", rotation="1 week", enqueue=True, backtrace=True, diagnose=False)
    _logger.add(lambda msg: print(msg, end=""))
    return _logger

def parse_bool(value):
    return str(value).strip().lower() in {"1", "true", "yes", "y"}

def wait(seconds):
    time.sleep(seconds)

def find_xpath(driver, xpath, timeout=20):
    wait_obj = WebDriverWait(driver, timeout)
    return wait_obj.until(EC.presence_of_element_located((By.XPATH, xpath)))

def scroll_to(driver, element):
    try:
        driver.execute_script("arguments[0].scrollIntoView({behavior:'instant', block:'center'});", element)
    except Exception:
        pass

def parse_date(s):
    s = str(s).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, fmt)
        except Exception:
            continue
    raise ValueError("data inválida")
import time
from selenium.webdriver.common.by import By


def wait(seconds: int):
    time.sleep(seconds)


def find(driver, xpath: str):
    return driver.find_element(By.XPATH, xpath)


def scroll_to(driver, element):
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", element)


# ── Modal "aviso pós-login" do WebPlan ─────────────────────────────────
# Bootstrap modal #aviso-pos-login-modal (data-backdrop="static") que pode
# aparecer após abrir a aba do WebPlan e em qualquer OP. Fechar clicando
# em #btnRecusar (fallback: #btnXis / botão close do modal).
_X_AVISO_MODAL = "//*[@id='aviso-pos-login-modal']"
_X_AVISO_RECUSAR = "//*[@id='btnRecusar']"
_X_AVISO_FECHAMENTO = (
    "//*[@id='btnRecusar'] | //*[@id='btnXis']"
    " | //*[@id='aviso-pos-login-modal']//button[contains(@class,'close')]"
    " | //*[@id='aviso-pos-login-modal']//*[contains(@data-dismiss,'modal')]"
)


def _aviso_webplan_visivel(driver):
    """True se o modal de aviso pós-login está visível na aba atual."""
    try:
        driver.switch_to.default_content()  # OP anterior pode ter deixado frame ativo
    except Exception:
        pass
    try:
        for xp in (_X_AVISO_MODAL, _X_AVISO_RECUSAR):
            for el in driver.find_elements(By.XPATH, xp):
                if el.is_displayed():
                    return True
    except Exception:
        pass
    return False


def fechar_aviso_webplan(driver, log=None):
    """
    Varredura RÁPIDA (1 checagem, sem espera) do modal de aviso pós-login.
    Para usar antes de cada OP — retorna False imediatamente se não houver.
    """
    if not _aviso_webplan_visivel(driver):
        return False
    try:
        botao = None
        for xp in (_X_AVISO_RECUSAR, "//*[@id='btnXis']", _X_AVISO_FECHAMENTO):
            els = [e for e in driver.find_elements(By.XPATH, xp) if e.is_displayed()]
            if els:
                botao = els[0]
                break
        if botao:
            try:
                driver.execute_script("arguments[0].click();", botao)
            except Exception:
                botao.click()
            # aguarda o modal sair (fade do Bootstrap)
            fim = time.time() + 8
            while time.time() < fim:
                if not _aviso_webplan_visivel(driver):
                    if log:
                        log("Modal aviso-pos-login fechado (btnRecusar)")
                    return True
                time.sleep(0.5)
            if log:
                log("Modal aviso-pos-login ainda visível após clique", level="WARN")
    except Exception as e:
        if log:
            log(f"Erro ao fechar aviso-pos-login: {e}", level="WARN")
    return False


def aguardar_e_fechar_aviso_webplan(driver, log=None, espera_carregamento=12):
    """
    Após abrir a aba do WebPlan: aguarda o carregamento (o modal pode surgir
    só depois da página pronta) e fecha o aviso pós-login se aparecer.
    """
    fim = time.time() + espera_carregamento
    while time.time() < fim:
        if fechar_aviso_webplan(driver, log=log):
            return True
        time.sleep(1)
    return False
