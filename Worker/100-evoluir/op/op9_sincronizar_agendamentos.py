"""OP9 do Evoluir (id_integrador=100) — onda 2, DEV-11: sincronizar_agendamentos.

Fonte mapeada ao vivo (docs/fluxos/100-evoluir/mapa_agenda_2026-12.md):
  1. Listagem da janela: GET /api/obtem-agenda-calendario?data_inicial&data_final&plano_saude_id=Todas
  2. Detalhe por id:     GET /api/agenda/{uuid}  (paciente_id, plano_saude_id, numero_guia,
                          assinatura/faturamento, profissional_id, status...)

Desempenho (job 31979: 1.417 agendamentos estouraram 500s com 6 threads — latência do
portal ~4s/detalhe):
  - 20 threads, UMA SESSION POR THREAD (sem contenção do pool do urllib3);
  - detalhes em ORDEM DE DATA (se cortar pelo orçamento, os dias mais próximos
    ficam completos);
  - ENTREGA EM CHUNKS: a cada CHUNK_TAM detalhes o lote vai direto ao hub
    (webhook com `chunk_op9`) que faz MERGE dedupe — o timeout do dispatcher deixa
    de ser risco de perda; o retorno final consolida a lista completa.

Retorno final: {"agendamentos": [payloads completos], "janela": {...}}.
"""
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BASE = "https://sistemaevoluir.com.br"
MAX_WORKERS = 20
CHUNK_TAM = 250
LIMITE_SEGURANCA_S = 480  # orçamento dos detalhes (dispatcher corta em 600s)


def run(scraper, job_data):
    job_id = job_data.get("job_id")
    sess = scraper.session
    auth = sess.headers.get("Authorization", "")

    data_inicio = job_data.get("data_inicio") or job_data.get("start_date")
    data_fim = job_data.get("data_fim") or job_data.get("end_date")
    if not data_fim:
        data_fim = (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d")
    if not data_inicio:
        data_inicio = datetime.now().strftime("%Y-%m-01")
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
        headers={"Authorization": auth} if auth else {}, timeout=60,
    )
    if resp.status_code == 401:
        raise ConnectionError("obtem-agenda-calendario 401 — sessão/token expirado (aguardando login + retry)")
    if resp.status_code != 200:
        raise ConnectionError(f"obtem-agenda-calendario HTTP {resp.status_code}: {resp.text[:200]}")
    lista = resp.json()
    if not isinstance(lista, list):
        raise ConnectionError(f"listagem não é lista: {str(lista)[:150]}")
    # ordena por data (cobertura determinística se o orçamento cortar)
    lista_ordenada = sorted(
        [it for it in lista if it.get("id")],
        key=lambda it: str(it.get("data") or ""),
    )
    ids = [str(it.get("id")) for it in lista_ordenada]
    scraper.log(f"Listagem: {len(ids)} agendamentos na janela {data_inicio}..{data_fim}.", job_id=job_id)

    # ── 2. Detalhe por id — session POR THREAD + chunks incrementais ────────
    def nova_sessao():
        s = requests.Session()
        s.headers.update({"User-Agent": sess.headers.get("User-Agent", "Mozilla/5.0"),
                          "Authorization": auth})
        for c in sess.cookies:
            s.cookies.set(c.name, c.value, domain=c.domain, path=c.path)
        return s

    detalhes = []
    enviados = {"n": 0}  # delta já entregue ao hub (chunks são incrementais)
    inicio_t = time.time()
    stack = [requests.Session() for _ in range(MAX_WORKERS)]  # sessões dedicadas

    def detalhe(args):
        idx, uid = args
        s = stack[idx % MAX_WORKERS]
        r = s.get(f"{BASE}/api/agenda/{uid}", headers={"Authorization": auth} if auth else {}, timeout=45)
        if r.status_code == 401:
            raise ConnectionError("401 no detalhe — token expirou")
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(2)
            r = s.get(f"{BASE}/api/agenda/{uid}", headers={"Authorization": auth} if auth else {}, timeout=45)
        if r.status_code != 200:
            return None
        return r.json()

    def enviar_chunk():
        novos = detalhes[enviados["n"]:]
        if not novos:
            return
        try:
            from hub_client import post_hub
            payload_chunk = {
                "job_id": job_id,
                "status": "processing",
                "rotina": "op9_sincronizar_agendamentos",
                "id_convenio": job_data.get("id_convenio") or 100,
                "params": {k: v for k, v in job_data.items() if k in ("login", "data_inicio", "data_fim")},
                "result_data": {
                    "chunk_op9": True,
                    "agendamentos": novos,
                    "janela": {"data_inicio": data_inicio, "data_fim": data_fim},
                },
                "attempts": 1,
            }
            resp_chunk, base_usada = post_hub("/api/jobs/webhook", json=payload_chunk, timeout=30)
            ok = resp_chunk is not None and resp_chunk.status_code == 200
            if ok:
                enviados["n"] = len(detalhes)
            scraper.log(f"Chunk com {len(novos)} detalhes novos enviado ao hub ({base_usada}): {'ok' if ok else 'FALHOU'}.",
                        level="WARN" if not ok else "INFO", job_id=job_id)
        except Exception as e:
            scraper.log(f"Falha ao enviar chunk (segue com retorno final): {type(e).__name__}", level="WARN", job_id=job_id)

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        futures = {ex.submit(detalhe, (i, uid)): uid for i, uid in enumerate(ids)}
        for i, fut in enumerate(as_completed(futures), 1):
            uid = futures[fut]
            try:
                d = fut.result()
            except ConnectionError:
                enviar_chunk()
                raise  # token expirou no meio: aborta para retry com login
            except Exception as e:
                scraper.log(f"Detalhe {uid}: {type(e).__name__}", level="WARN", job_id=job_id)
                continue
            if d:
                detalhes.append(d)
            if i % 200 == 0:
                scraper.log(f"detalhes {i}/{len(ids)} ({int(time.time()-inicio_t)}s) | coletados {len(detalhes)}",
                            job_id=job_id)
            if (len(detalhes) - enviados["n"]) >= CHUNK_TAM:
                enviar_chunk()
            if time.time() - inicio_t > LIMITE_SEGURANCA_S:
                scraper.log("Orçamento de tempo atingido — chunks enviados cobrem o coletado; retornando parcial.",
                            level="WARN", job_id=job_id)
                break

    # chunk final (resíduo < CHUNK_TAM)
    enviar_chunk()
    scraper.log(f"Detalhes coletados: {len(detalhes)} de {len(ids)} ({int(time.time()-inicio_t)}s).", job_id=job_id)
    return {"agendamentos": detalhes, "janela": {"data_inicio": data_inicio, "data_fim": data_fim}}


execute = run
