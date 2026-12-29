"""
OP22 - Gerenciar Anexos da Guia no regulador do IPASGO (FacPlan).

Ações suportadas (`acao`):
  - "excluir": remove um anexo existente via POST /File/Delete
  - "anexar": envia um novo anexo (arquivo local ou URL) via POST /Upload/Send
  - "trocar": exclui `arquivo_antigo` e envia o novo anexo na mesma sessão

Ao final, executa GetGuiaEstaNaEtapaFinalDoRegulacao (sequência do portal) e
encadeia a OP11 da guia (skip_login) para atualizar `solicitacoes.anexos_guia`
no hub.
"""
import os
import re
import sys
import time
import tempfile
import urllib.parse
import urllib.request
import importlib.util

# ── Isolate Environment ──
_mod_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _mod_root not in sys.path:
    sys.path.insert(0, _mod_root)

from core.webplan_client import WebPlanClient
from core.anexos_guia import montar_upload_id

BOOTSTRAP_URL = "https://novowebplanipasgo.facilinformatica.com.br/GuiasTISS/LocalizarProcedimentos"
MAX_ANEXO_BYTES = 10 * 1024 * 1024  # 10 MB
ALLOWED_EXTENSIONS = (".pdf", ".jpg", ".jpeg", ".png", ".doc", ".docx")


def _load_op11_module():
    spec = importlib.util.spec_from_file_location(
        "op11_import_guias_api", os.path.join(_mod_root, "op", "op11_import_guias_api.py")
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _bootstrap_localizar_context(driver, scraper, job_id):
    """Navega ao módulo LocalizarProcedimentos, garante sessão autenticada e fecha notificações."""
    def _nav_and_wait():
        driver.get(BOOTSTRAP_URL)
        for _ in range(10):
            try:
                if driver.execute_script("return document.readyState;") == "complete":
                    break
            except Exception:
                pass
            time.sleep(1)
        time.sleep(2)

    _nav_and_wait()
    curr = (getattr(driver, "current_url", "") or "").lower()
    if any(k in curr for k in ("login", "logon", "account")) or "localizarprocedimentos" not in curr:
        scraper.log("OP22 - Sessão expirada detectada no bootstrap; refazendo login (OP0)...", job_id=job_id)
        scraper.login()
        _nav_and_wait()

    op11_mod = _load_op11_module()
    for attempt in range(5):
        if op11_mod._close_notification_robust(driver, scraper, job_id):
            scraper.log(f"OP22 - Notificação fechada na tentativa {attempt + 1}", job_id=job_id)
            break
    time.sleep(1)


def _rodar_op11_da_guia(scraper, job_data, guia):
    """Executa a OP11 filtrando pela guia operadora e devolve suas linhas."""
    op11_job_data = dict(job_data)
    op11_job_data["guia"] = guia
    op11_job_data["skip_login"] = True
    op11_job_data.pop("data_ini", None)
    op11_job_data.pop("data_fim", None)
    # A OP11 devolve {"data": <linhas>, "guias_sem_pdf": [...]}; aqui só importam as linhas.
    resultado = scraper.execute_op("op11_import_guias_api", op11_job_data)
    if isinstance(resultado, dict):
        return resultado.get("data") or []
    return resultado or []


def _descobrir_guia_prestador(scraper, job_data, guia):
    """Descobre o NumeroGuiaPrestador consultando a OP11 pela guia operadora."""
    for item in _rodar_op11_da_guia(scraper, job_data, guia):
        if str(item.get("numero_guia") or "") == str(guia) and item.get("guia_prestador"):
            return str(item["guia_prestador"])
    return None


def _carregar_bytes_anexo(caminho_ou_url: str, nome_sugerido: str, scraper, job_id):
    """
    Lê arquivo local ou faz download de URL HTTP/HTTPS.
    Retorna `(nome_arquivo, bytes_arquivo)`.
    """
    raw = str(caminho_ou_url or "").strip().strip('"')
    if not raw:
        raise ValueError("OP22 - Caminho ou URL do arquivo não informado.")

    temp_path = None
    try:
        if raw.lower().startswith("http://") or raw.lower().startswith("https://"):
            import requests
            scraper.log(f"OP22 - Baixando anexo de URL...", job_id=job_id)
            if ".supabase.co/object/sign/" in raw:
                raw = raw.replace(".supabase.co/object/sign/", ".supabase.co/storage/v1/object/sign/")
            parsed = urllib.parse.urlparse(raw)
            basename = urllib.parse.unquote(os.path.basename(parsed.path)) or "anexo.pdf"
            basename = re.sub(r'[\\/*?:"<>|]', "_", basename)
            resp = requests.get(raw, timeout=60)
            resp.raise_for_status()
            data_bytes = resp.content
            nome = (nome_sugerido or basename or "anexo.pdf").strip()
            ext = os.path.splitext(nome)[-1].lower() or os.path.splitext(basename)[-1].lower()
            if ext and ext not in ALLOWED_EXTENSIONS:
                raise ValueError(f"OP22 - Extensão '{ext}' não permitida. Permitidas: {ALLOWED_EXTENSIONS}")
            if not os.path.splitext(nome)[-1]:
                nome = f"{nome}{ext or '.pdf'}"
            if len(data_bytes) == 0:
                raise ValueError(f"OP22 - Arquivo '{nome}' está vazio.")
            if len(data_bytes) > MAX_ANEXO_BYTES:
                raise ValueError(f"OP22 - Arquivo '{nome}' excede 10MB ({len(data_bytes)/1024/1024:.1f}MB).")
            return nome, data_bytes
        else:
            local_path = raw

        if not os.path.isfile(local_path):
            raise ValueError(f"OP22 - Arquivo não encontrado: {local_path}")

        nome = (nome_sugerido or os.path.basename(local_path) or "anexo.pdf").strip()
        ext = os.path.splitext(nome)[-1].lower() or os.path.splitext(local_path)[-1].lower()
        if ext and ext not in ALLOWED_EXTENSIONS:
            raise ValueError(f"OP22 - Extensão '{ext}' não permitida. Permitidas: {ALLOWED_EXTENSIONS}")
        if not os.path.splitext(nome)[-1]:
            nome = f"{nome}{ext or '.pdf'}"

        size = os.path.getsize(local_path)
        if size == 0:
            raise ValueError(f"OP22 - Arquivo '{nome}' está vazio.")
        if size > MAX_ANEXO_BYTES:
            raise ValueError(f"OP22 - Arquivo '{nome}' excede 10MB ({size/1024/1024:.1f}MB).")

        with open(local_path, "rb") as f:
            return nome, f.read()
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
                os.rmdir(os.path.dirname(temp_path))
            except Exception:
                pass


def run(scraper, job_data):
    driver = scraper.driver
    job_id = job_data.get("job_id")

    guia = str(job_data.get("guia") or job_data.get("numero_guia") or "").strip()
    guia_prestador = str(job_data.get("guia_prestador") or "").strip()
    acao = str(job_data.get("acao") or "").strip().lower()
    if not acao:
        acao = "excluir" if (job_data.get("nome_arquivo") and not job_data.get("caminho_arquivo")) else "anexar"

    if not guia:
        raise ValueError("OP22 exige o parâmetro 'guia' (número da guia operadora).")
    if acao not in ("excluir", "anexar", "trocar"):
        raise ValueError(f"OP22 - Ação inválida '{acao}'. Use 'excluir', 'anexar' ou 'trocar'.")

    nome_excluir = str(job_data.get("arquivo_antigo") or job_data.get("nome_arquivo") or "").strip()
    caminho_arquivo = str(job_data.get("caminho_arquivo") or job_data.get("url_arquivo") or "").strip()
    nome_sugerido = str(job_data.get("nome_arquivo") or "").strip()
    cod_tipo_anexo = job_data.get("cod_tipo_anexo") or job_data.get("tipo_anexo_id")

    if acao in ("excluir", "trocar") and not nome_excluir:
        raise ValueError(f"OP22 ({acao}) exige o nome do arquivo a excluir ('arquivo_antigo' ou 'nome_arquivo').")
    if acao in ("anexar", "trocar"):
        if not caminho_arquivo:
            raise ValueError(f"OP22 ({acao}) exige 'caminho_arquivo' (arquivo ou URL).")
        if not cod_tipo_anexo:
            raise ValueError(f"OP22 ({acao}) exige 'cod_tipo_anexo' (1, 33 ou 72).")

    scraper.log(
        f"OP22 - Ação='{acao}' na guia {guia} (prestador={guia_prestador or 'a descobrir'})...",
        job_id=job_id,
    )

    if not guia_prestador:
        scraper.log("OP22 - guia_prestador ausente: consultando OP11 para descobrir...", job_id=job_id)
        guia_prestador = _descobrir_guia_prestador(scraper, job_data, guia)
        if not guia_prestador:
            raise ValueError(
                f"Não foi possível descobrir o número da guia do prestador para a guia {guia}."
            )

    # Carrega e valida o novo arquivo ANTES de excluir o antigo (em 'trocar'),
    # evitando remover o anexo existente se o download/leitura do novo falhar.
    nome_arq, bytes_arq = None, None
    if acao in ("anexar", "trocar"):
        nome_arq, bytes_arq = _carregar_bytes_anexo(caminho_arquivo, nome_sugerido, scraper, job_id)

    _bootstrap_localizar_context(driver, scraper, job_id)
    client = WebPlanClient(driver, referer_url=BOOTSTRAP_URL)

    def _executar_com_relogin(fn_call):
        nonlocal client
        try:
            return fn_call(client)
        except Exception as exc:
            err_low = str(exc).lower()
            if "401" in err_low or "sessão rejeitada" in err_low or "sessao rejeitada" in err_low:
                scraper.log("OP22 - Sessão rejeitada (401); refazendo login e repetindo operação...", level="WARN", job_id=job_id)
                scraper.login()
                _bootstrap_localizar_context(driver, scraper, job_id)
                client = WebPlanClient(driver, referer_url=BOOTSTRAP_URL)
                try:
                    return fn_call(client)
                except Exception:
                    try:
                        driver.get("about:blank")
                    except Exception:
                        pass
                    raise
            raise

    if acao in ("excluir", "trocar"):
        scraper.log(f"OP22 - Excluindo anexo '{nome_excluir}' da guia {guia}...", job_id=job_id)
        _executar_com_relogin(lambda c: c.post_delete_file(nome_excluir))
        scraper.log(f"OP22 - Anexo '{nome_excluir}' excluído.", job_id=job_id)

    upload_id = None
    if acao in ("anexar", "trocar"):
        upload_id = montar_upload_id(guia, guia_prestador, nome_arq)
        scraper.log(
            f"OP22 - Enviando anexo '{upload_id}' (codTipoAnexo={cod_tipo_anexo}, {len(bytes_arq)/1024:.0f}KB)...",
            job_id=job_id,
        )
        _executar_com_relogin(lambda c: c.post_upload_file_guia(upload_id, cod_tipo_anexo, bytes_arq))
        scraper.log(f"OP22 - Anexo enviado com sucesso: '{upload_id}'.", job_id=job_id)

    try:
        client.post_guia_etapa_final_regulacao(guia, guia_prestador)
    except Exception as etapa_err:
        scraper.log(
            f"OP22 - Etapa final do regulamento indisponível (segue): {etapa_err}",
            level="WARN", job_id=job_id,
        )

    try:
        op11_data = _rodar_op11_da_guia(scraper, job_data, guia)
    except Exception as e:
        scraper.log(
            f"OP22 - OP11 pós-envio falhou (anexos serão atualizados na próxima consulta): {e}",
            level="WARN", job_id=job_id,
        )
        op11_data = []

    return {
        "status": f"anexo_{acao}_ok",
        "acao": acao,
        "numero_guia": guia,
        "guia_prestador": guia_prestador,
        "upload_id": upload_id,
        "op11_data": op11_data,
    }
