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
# aparecer após abrir a aba do WebPlan e em qualquer OP. Fechar clicando em
# #btnRecusar (fallback: #btnXis / #btnFechar / botão close do modal). Nunca
# em #btnAceitar: aceite de termo é decisão do usuário.
#
# O portal exibe os avisos em FILA, no mesmo modal (bundle views/shared/_home,
# showTemplates): fecha o atual, aguarda hidden.bs.modal e abre o próximo em
# ~0,5 s; só remove o elemento do DOM quando a fila acaba. "Modal ainda visível
# depois do clique" normalmente é o aviso SEGUINTE, não falha do clique
# (incidente 17/12/2026: 8 s de espera + WARN sem sentido a cada fila com 2+
# avisos, e o aviso seguinte ficava para a varredura da OP).
_X_AVISO_MODAL = "//*[@id='aviso-pos-login-modal']"
_X_AVISO_RECUSAR = "//*[@id='btnRecusar']"
_X_AVISO_BOTOES = ("//*[@id='btnRecusar']", "//*[@id='btnXis']", "//*[@id='btnFechar']")
_X_AVISO_FECHAMENTO = (
    "//*[@id='aviso-pos-login-modal']//button[contains(@class,'close')]"
    " | //*[@id='aviso-pos-login-modal']//*[contains(@data-dismiss,'modal') and not(contains(@id,'btnAceitar'))]"
)
_AVISO_MAX_FECHAMENTOS = 8   # avisos numa mesma fila
_AVISO_ESPERA_FECHAR = 6.0   # s: clique → modal sair da tela (fade do Bootstrap ~0,5 s)
_AVISO_ESPERA_PROXIMO = 2.0  # s: modal saiu → o portal abre o próximo aviso?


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


def _aviso_webplan_no_dom(driver):
    """True enquanto o elemento do modal existe no DOM (o portal o remove no fim da fila)."""
    try:
        return bool(driver.find_elements(By.XPATH, _X_AVISO_MODAL))
    except Exception:
        return False


def _botao_fechamento_aviso(driver):
    """
    Botão para fechar o aviso: visível E habilitado. O portal desabilita
    #btnRecusar/#btnXis conforme o tipo de aviso (habilitarBotoes) e clique em
    botão desabilitado não faz nada — era mais um motivo de "não fechou".
    """
    try:
        for xp in _X_AVISO_BOTOES + (_X_AVISO_FECHAMENTO,):
            for el in driver.find_elements(By.XPATH, xp):
                try:
                    if el.is_displayed() and el.is_enabled():
                        return el
                except Exception:
                    continue
    except Exception:
        pass
    return None


def _aguardar(condicao, segundos, passo=0.1):
    """Espera `condicao()` ficar verdadeira por até `segundos` (relógio monotônico)."""
    fim = time.monotonic() + segundos
    while True:
        try:
            if condicao():
                return True
        except Exception:
            pass
        if time.monotonic() >= fim:
            return False
        time.sleep(passo)


def _avisar(log, msg, level="WARN"):
    """
    Registra um alerta sem deixar um logger incompatível esconder o motivo da
    falha. Incidente 17/12/2026: os chamadores passavam `log=lambda m: ...` (sem
    `level`); o "modal ainda visível após clique" virava um TypeError sem sentido
    ("unexpected keyword argument 'level'") e o motivo real se perdia.
    """
    if not log:
        return
    try:
        log(msg, level=level)
    except TypeError:
        try:
            log(msg)
        except Exception:
            pass


def fechar_aviso_webplan(driver, log=None):
    """
    Varredura RÁPIDA (1 checagem, sem espera) do modal de aviso pós-login.
    Para usar antes de cada OP — retorna False imediatamente se não houver.

    Com aviso na tela, fecha a FILA inteira: clica, aguarda o modal sair e
    aguarda um instante para ver se o portal abre o próximo aviso (ver nota
    no topo da seção). True se ao menos um aviso foi fechado e o modal
    terminou fora da tela; False (com WARN no log) se não conseguiu fechar.
    """
    if not _aviso_webplan_visivel(driver):
        return False
    fechados = []
    try:
        for _ in range(_AVISO_MAX_FECHAMENTOS):
            botao = _botao_fechamento_aviso(driver)
            if botao is None:
                _avisar(log, "Modal aviso-pos-login aberto sem botão de fechamento habilitado "
                             "(aviso que exige leitura/aceite); o worker não aceita termos — "
                             "feche o aviso manualmente no portal.", level="WARN")
                return False
            try:
                rotulo = botao.get_attribute("id") or "close"
            except Exception:
                rotulo = "close"
            try:
                driver.execute_script("arguments[0].click();", botao)
            except Exception:
                botao.click()
            # 1) o aviso atual tem de sair da tela
            if not _aguardar(lambda: not _aviso_webplan_visivel(driver), _AVISO_ESPERA_FECHAR):
                _avisar(log, f"Modal aviso-pos-login ainda visível {int(_AVISO_ESPERA_FECHAR)}s após "
                             f"clicar em #{rotulo}.", level="WARN")
                return False
            fechados.append(rotulo)
            # 2) fim de fila → o portal remove o elemento; se ele continua no DOM,
            #    o próximo aviso reaparece em ~0,5 s — não dar como fechado antes disso
            if _aviso_webplan_no_dom(driver):
                _aguardar(lambda: _aviso_webplan_visivel(driver) or not _aviso_webplan_no_dom(driver),
                          _AVISO_ESPERA_PROXIMO)
            if not _aviso_webplan_visivel(driver):
                break
        else:
            if _aviso_webplan_visivel(driver):
                _avisar(log, f"Fila de avisos pós-login com mais de {_AVISO_MAX_FECHAMENTOS} itens: "
                             "o modal continua aberto (a varredura da próxima OP segue fechando).", level="WARN")
    except Exception as e:
        _avisar(log, f"Erro ao fechar aviso-pos-login: {e}", level="WARN")
    if fechados and log:
        log(f"Modal aviso-pos-login fechado ({', '.join('#' + r for r in fechados)}; {len(fechados)} aviso(s))")
    return bool(fechados)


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
