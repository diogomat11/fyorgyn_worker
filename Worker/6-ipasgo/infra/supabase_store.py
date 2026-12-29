import os
import json
import requests

def _env():
    return {
        "url": os.getenv("SUPABASE_URL", "").rstrip("/"),
        "key": os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_SERVICE_KEY", ""),
        "schema": os.getenv("SUPABASE_SCHEMA", "public"),
    }


PASTA_GUIAS_IPASGO = "ipasgo_guias"


def _safe_segmento(valor, padrao):
    """Segmento de chave seguro para o Storage (mesma regra para guia e nome)."""
    import re
    return re.sub(r"[^0-9A-Za-z_-]", "_", str(valor or "").strip()) or padrao


def nome_pdf_guia(guia):
    """Nome do arquivo do PDF oficial da guia: guia_<numero>.pdf"""
    return f"guia_{_safe_segmento(guia, '0')}.pdf"


def chave_pdf_guia(guia):
    """
    Chave determinística do PDF oficial da guia no bucket 'anexos':
    ipasgo_guias/<guia>/guia_<guia>.pdf — o mesmo formato que
    upload_anexo_storage(guia, nome_pdf_guia(guia), ...) gera, e o mesmo que o
    backend valida em /guias/anexos/view e o frontend monta para abrir o PDF.
    """
    return f"{PASTA_GUIAS_IPASGO}/{_safe_segmento(guia, '0')}/{nome_pdf_guia(guia)}"


def upload_anexo_storage(guia, nome, data_bytes, content_type="application/pdf", logger=None):
    """
    Salva um anexo de guia do IPASGO no bucket 'anexos' do Supabase Storage
    (chave determinística: ipasgo_guias/{guia}/{nome}, upsert=true) com fallback
    para backend/uploads/anexos/ em dev local.
    Retorna a `storage_key` ou None em caso de erro.
    """
    import re
    safe_guia = _safe_segmento(guia, "sem_guia")
    safe_nome = re.sub(r'[\\/*?:"<>|]', "_", str(nome or "anexo.pdf").strip()).replace(" ", "")
    storage_key = f"{PASTA_GUIAS_IPASGO}/{safe_guia}/{safe_nome}"

    env = _env()
    use_storage = os.getenv("USE_SUPABASE_STORAGE", "").strip().lower() in ("1", "true", "yes", "on")
    if use_storage and env["url"] and env["key"]:
        url = f"{env['url']}/storage/v1/object/anexos/{storage_key}"
        headers = {
            "Authorization": f"Bearer {env['key']}",
            "Content-Type": content_type or "application/pdf",
            "x-upsert": "true",
        }
        try:
            r = requests.post(url, headers=headers, data=data_bytes, timeout=60)
            if r.status_code < 300:
                return storage_key
            if logger:
                logger.warning(f"Storage upload falhou ({r.status_code}): {r.text[:150]}")
        except Exception as e:
            if logger:
                logger.warning(f"Erro ao enviar anexo ao Supabase Storage: {e}")

    # Fallback local em backend/uploads/anexos/
    try:
        repo_root = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "..", "..", "..")
        )
        local_path = os.path.join(repo_root, "backend", "uploads", "anexos", *storage_key.split("/"))
        os.makedirs(os.path.dirname(local_path), exist_ok=True)
        with open(local_path, "wb") as f:
            f.write(data_bytes)
        return storage_key
    except Exception as e:
        if logger:
            logger.warning(f"Erro no fallback local de anexo: {e}")
        return None

def anexo_storage_existe(storage_key, bucket="anexos"):
    """
    True se o objeto já existe no bucket do Supabase Storage (HEAD) ou no
    fallback local backend/uploads/anexos/. Usado pela OP11 para pular guias
    cujo PDF já foi armazenado (idempotência).
    """
    key = (storage_key or "").strip().lstrip("/")
    if not key:
        return False
    env = _env()
    use_storage = os.getenv("USE_SUPABASE_STORAGE", "").strip().lower() in ("1", "true", "yes", "on")
    if use_storage and env["url"] and env["key"]:
        try:
            r = requests.head(
                f"{env['url']}/storage/v1/object/{bucket}/{key}",
                headers={"Authorization": f"Bearer {env['key']}"},
                timeout=15,
            )
            if r.status_code == 200:
                return True
            if r.status_code == 404:
                pass  # não existe no storage; segue para o fallback local
        except Exception:
            pass  # segue para o fallback local

    try:
        repo_root = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "..", "..", "..")
        )
        return os.path.isfile(os.path.join(repo_root, "backend", "uploads", "anexos", *key.split("/")))
    except Exception:
        return False


def save_rows(rows, logger):
    env = _env()
    if not env["url"] or not env["key"]:
        logger.warning("supabase não configurado no .env (SUPABASE_URL/SUPABASE_SERVICE_KEY)")
        return
    endpoint = f"{env['url']}/rest/v1/base_guias?on_conflict=numero_guia"
    headers = {
        "apikey": env["key"],
        "Authorization": f"Bearer {env['key']}",
        "Content-Type": "application/json",
        "Accept-Profile": env["schema"],
        "Content-Profile": env["schema"],
        "Prefer": "return=representation,resolution=merge-duplicates",
    }
    try:
        if not rows:
            return
        r = requests.post(endpoint, headers=headers, json=rows, timeout=15)
        if r.status_code >= 300:
            logger.error(f"falha ao salvar no supabase: {r.status_code} {r.text}")
        else:
            logger.info(f"salvos {len(rows)} registros em base_guias")
    except Exception as e:
        logger.error(f"erro de integração supabase: {e}")

def log_import_page(info, logger):
    env = _env()
    if not env["url"] or not env["key"]:
        return
    endpoint = f"{env['url']}/rest/v1/import_guias_log"
    headers = {
        "apikey": env["key"],
        "Authorization": f"Bearer {env['key']}",
        "Content-Type": "application/json",
        "Accept-Profile": env["schema"],
        "Content-Profile": env["schema"],
        "Prefer": "return=minimal",
    }
    try:
        r = requests.post(endpoint, headers=headers, data=json.dumps(info), timeout=20)
        if r.status_code >= 300:
            logger.warning(f"falha ao registrar log: {r.status_code} {r.text}")
    except Exception as e:
        logger.warning(f"erro ao registrar log: {e}")

def get_last_log(op, data_inicio, data_fim, logger):
    env = _env()
    if not env["url"] or not env["key"]:
        return None
    endpoint = f"{env['url']}/rest/v1/import_guias_log"
    headers = {
        "apikey": env["key"],
        "Authorization": f"Bearer {env['key']}",
        "Accept-Profile": env["schema"],
    }
    params = {
        "op": f"eq.{op}",
        "data_inicio": f"eq.{data_inicio}" if data_inicio else None,
        "data_fim": f"eq.{data_fim}" if data_fim else None,
        "select": "pagina,created_at",
        "order": "pagina.desc",
        "limit": "1",
    }
    # remove None values
    params = {k: v for k, v in params.items() if v is not None}
    try:
        r = requests.get(endpoint, headers=headers, params=params, timeout=15)
        if r.status_code >= 300:
            logger.warning(f"falha ao consultar log: {r.status_code} {r.text}")
            return None
        data = r.json() if r.text else []
        if data:
            item = data[0]
            return {
                "pagina": int(item.get("pagina") or 0),
                "created_at": item.get("created_at"),
            }
        return None
    except Exception as e:
        logger.warning(f"erro ao consultar log: {e}")
        return None

def clear_log(op, data_inicio, data_fim, logger):
    env = _env()
    if not env["url"] or not env["key"]:
        return False
    endpoint = f"{env['url']}/rest/v1/import_guias_log"
    headers = {
        "apikey": env["key"],
        "Authorization": f"Bearer {env['key']}",
        "Accept-Profile": env["schema"],
        "Content-Type": "application/json",
        "Prefer": "return=minimal",
    }
    params = {
        "op": f"eq.{op}",
        "data_inicio": f"eq.{data_inicio}" if data_inicio else None,
        "data_fim": f"eq.{data_fim}" if data_fim else None,
    }
    params = {k: v for k, v in params.items() if v is not None}
    try:
        r = requests.delete(endpoint, headers=headers, params=params, timeout=20)
        return r.status_code < 300
    except Exception:
        return False
