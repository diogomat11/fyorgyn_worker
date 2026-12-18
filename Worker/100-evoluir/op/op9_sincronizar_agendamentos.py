"""OP9 do Evoluir (id_integrador=100) — onda 2, DEV-11: sincronizar_agendamentos.

Fonte mapeada ao vivo (docs/fluxos/100-evoluir/mapa_agenda_2026-12.md):
  1. Listagem da janela: GET /api/obtem-agenda-calendario?data_inicial&data_final&plano_saude_id=Todas
  2. Detalhe por id:     GET /api/agenda/{uuid}  (paciente_id, plano_saude_id, numero_guia,
                          assinatura/faturamento, profissional_id, status...)

Auth: header `Authorization` do SPA exportado pelo op0_login na session do scraper
(cookies sozinhos = 401 "token não existe ou já foi deslogado"). 401 → ConnectionError
para o retry com login do core/scraper.

Retorno: {"agendamentos": [payloads completos], "janela": {...}} — consumer do hub
(_sync_evoluir_op9) resolve via de-para e upserta com id_integrador=100.
"""
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BASE = "https://sistemaevoluir.com.br"
MAX_WORKERS = 6
LIMITE_SEGURANCA_S = 500  # orçamento total dos detalhes (dispatcher corta em 600s)


def run(scraper, job_data):
    job_id = job_data.get("job_id")
    sess = scraper.session
    auth = sess.headers.get("Authorization", "")
    headers = {"Authorization": auth} if auth else {}

    data_inicio = job_data.get("data_inicio") or job_data.get("start_date")
    data_fim = job_data.get("data_fim") or job_data.get("end_date")
    if not data_fim:
        data_fim = (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d")
    if not data_inicio:
        data_inicio = datetime.now().strftime("%Y-%m-01")
    # guard de janela invertida (mesma regra do op1 do CLMF)
    try:
        if str(data_inicio) > str(data_fim):
            scraper.log(f"Janela invertida (data_inicio={data_inicio} > data_fim={data_fim}) — trocando.",
                        level="WARN", job_id=job_id)
            data_inicio, data_fim = data_fim, data_inicio
    except Exception:
        pass
    scraper.log(f"Parametros: data_inicio={data_inicio}, data_fim={data_fim}", job_id=job_id)

    # ── 1. Listagem da janela ────────────────────────────────────────────────
    resp = sess.get(
        f"{BASE}/api/obtem-agenda-calendario",
        params={"data_inicial": data_inicio, "data_final": data_fim, "plano_saude_id": "Todas"},
        headers=headers, timeout=60,
    )
    if resp.status_code == 401:
        raise ConnectionError("obtem-agenda-calendario 401 — sessão/token expirado (aguardando login + retry)")
    if resp.status_code != 200:
        raise ConnectionError(f"obtem-agenda-calendario HTTP {resp.status_code}: {resp.text[:200]}")
    lista = resp.json()
    if not isinstance(lista, list):
        raise ConnectionError(f"listagem não é lista: {str(lista)[:150]}")
    ids = [str(it.get("id")) for it in lista if it.get("id")]
    scraper.log(f"Listagem: {len(ids)} agendamentos na janela {data_inicio}..{data_fim}.", job_id=job_id)

    # ── 2. Detalhe por id (paralelo, com orçamento de tempo) ────────────────
    import time
    inicio_t = time.time()
    detalhes, falhas = [], 0

    def detalhe(uid):
        r = sess.get(f"{BASE}/api/agenda/{uid}", headers=headers, timeout=45)
        if r.status_code == 401:
            raise ConnectionError("401 no detalhe")
        if r.status_code != 200:
            return None
        return r.json()

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        futures = {ex.submit(detalhe, uid): uid for uid in ids}
        for i, fut in enumerate(as_completed(futures), 1):
            uid = futures[fut]
            try:
                d = fut.result()
            except ConnectionError:
                raise  # token expirou no meio: aborta para retry com login
            except Exception as e:
                scraper.log(f"Detalhe {uid}: {type(e).__name__}", level="WARN", job_id=job_id)
                falhas += 1
                continue
            if d:
                detalhes.append(d)
            if i % 200 == 0:
                scraper.log(f"detalhes {i}/{len(ids)} ({int(time.time()-inicio_t)}s)", job_id=job_id)
            if time.time() - inicio_t > LIMITE_SEGURANCA_S:
                scraper.log("Orçamento de tempo atingido — retornando parcial.", level="WARN", job_id=job_id)
                break

    scraper.log(f"Detalhes coletados: {len(detalhes)} (falhas: {falhas}).", job_id=job_id)
    return {"agendamentos": detalhes, "janela": {"data_inicio": data_inicio, "data_fim": data_fim}}


execute = run
