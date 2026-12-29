"""Helpers compartilhados da AGENDA do Evoluir — leitura e escrita.

Fonte única da identidade (`chave_completa`, extraída do op9 V5.1 — D-E1 do
plano_evoluir_implantacao_ops.md) e da mecânica de escrita validada ao vivo
(mapa_agenda_escrita_2026-12.md): grade por dia, POST de ação com interpretação
de erro e erros tipados (D-E2).

Consumidores: op9 (leitura; importa norm/chave_completa/SessaoExpirada) e
op10/op11/op12 (escrita). O módulo é carregado via sys.path da raiz do
integrador (padrão do op9); o purge do execute_op evita colisão com o `core`
do 101-aba_clmf.
"""
from datetime import datetime, timedelta
from unicodedata import category, normalize

import requests

BASE = "https://sistemaevoluir.com.br"
LISTAGEM_URL = f"{BASE}/api/obtem-agenda-calendario"
ACOES_URL = f"{BASE}/api/acoes-agenda"
FATIA_DIAS = 7  # mesma fatia do op9: teto de janela do endpoint não mapeado


class SessaoExpirada(ConnectionError):
    """401 com token enviado → o dispatcher refaz o login e repete o job."""


class PermanentError(ConnectionError):
    """Recusa do portal (400 com erro:true / 500 sem JSON) — não adianta repetir."""


def norm(txt) -> str:
    """Mesma regra do normalizar_texto do hub: sem acentos, espaços colapsados, upper."""
    s = normalize("NFD", str(txt or ""))
    return " ".join("".join(c for c in s if category(c) != "Mn").split()).upper()


def chave_completa(nome, dt, sala, nome_profissional):
    """A chave de identidade que o hub monta: nome|data|sala|profissional (texto normalizado).

    `dt` é datetime; a datahora entra como 'YYYY-MM-DD HH:MM' (minuto é o teto do portal)."""
    return (norm(nome), dt.strftime("%Y-%m-%d %H:%M"), norm(sala), norm(nome_profissional))


def _get_json(sess, url, params, contexto):
    tem_token = bool(sess.headers.get("Authorization"))
    r = sess.get(url, timeout=60, params=params)
    if r.status_code == 401:
        if tem_token:
            raise SessaoExpirada(f"{contexto} 401 — token expirado (aguardando login + retry)")
        raise RuntimeError(f"{contexto} 401 — sessão sem o token do SPA")
    if r.status_code != 200:
        raise RuntimeError(f"{contexto} HTTP {r.status_code}: {r.text[:200]}")
    lote = r.json()
    if not isinstance(lote, list):
        raise RuntimeError(f"{contexto} não é lista: {str(lote)[:150]}")
    return lote


def listar_grade(sess, data_inicio, data_fim) -> list:
    """Itens crus da grade na janela, em fatias semanais, dedupe por id (mesma regra do op9)."""
    ini = datetime.strptime(str(data_inicio), "%Y-%m-%d")
    fim = datetime.strptime(str(data_fim), "%Y-%m-%d")
    itens, vistos = [], set()
    while ini <= fim:
        fatia_fim = min(ini + timedelta(days=FATIA_DIAS - 1), fim)
        lote = _get_json(sess, LISTAGEM_URL, {
            "data_inicial": ini.strftime("%Y-%m-%d"),
            "data_final": fatia_fim.strftime("%Y-%m-%d"),
            "plano_saude_id": "Todas",
        }, "obtem-agenda-calendario")
        for it in lote:
            uid = str(it.get("id") or "") if isinstance(it, dict) else ""
            if uid and uid in vistos:
                continue
            if uid:
                vistos.add(uid)
            itens.append(it)
        ini = fatia_fim + timedelta(days=1)
    return itens


def casar_na_grade(itens, chave):
    """Item da grade cuja chave completa casa — None se nenhum (a identidade do hub é a chave)."""
    for it in itens:
        try:
            dt = datetime.strptime(str(it.get("data") or "")[:16], "%Y-%m-%d %H:%M")
        except ValueError:
            continue
        if chave_completa(it.get("nome_paciente"), dt, it.get("sala"), it.get("nome_profissional")) == chave:
            return it
    return None


def post_acao(sess, acao: str, agenda_id, payload: dict = None) -> dict:
    """POST de ação de escrita (mapa §3) com interpretação de erro (D-E2).

    - 401 → SessaoExpirada (dispatcher refaz login e repete o job);
    - 400 com erro:true (validação do portal) e 5xx sem JSON (crash) → PermanentError
      com a mensagem do portal quando houver;
    - sucesso → corpo JSON. A confirmação final é por RE-LEITURA da grade (chamador)."""
    tem_token = bool(sess.headers.get("Authorization"))
    r = sess.post(f"{ACOES_URL}/{acao}/{agenda_id}", timeout=60, json=payload or {})
    if r.status_code == 401:
        if tem_token:
            raise SessaoExpirada(f"{acao} 401 — token expirado (aguardando login + retry)")
        raise RuntimeError(f"{acao} 401 — sessão sem o token do SPA")
    ctype = (r.headers.get("content-type") or "")
    if "json" not in ctype:
        # portal crashou (HTML) — 1 responsabilidade do chamador decidir retry;
        # aqui é PermanentError: recusa sem mensagem aproveitável
        raise PermanentError(f"{acao} HTTP {r.status_code} sem JSON (crash do portal): {r.text[:120]}")
    corpo = r.json()
    if not isinstance(corpo, dict):
        raise PermanentError(f"{acao} resposta não é objeto: {str(corpo)[:150]}")
    if r.status_code >= 400 or corpo.get("erro"):
        msgs = "; ".join(corpo.get("mensagenserro") or []) or corpo.get("mensagem") or ""
        raise PermanentError(f"{acao} recusado (HTTP {r.status_code}): {msgs or 'sem mensagem'}")
    return corpo


def executar_lote_escrita(scraper, job_data, acao: str, status_esperado: str,
                          rotulo: str, payload_extra: dict = None) -> dict:
    """Runner único das OPs de escrita (op10/11/12 — E-20/E-30/E-40, D-E1/D-E2/D-E3).

    Para cada descritor do lote: grade do dia → casa pela CHAVE COMPLETA →
    `ja_estava` (já no estado pedido) → `simulacao` sem `confirmar` →
    POST {acao}/{uuid} → RE-LEITURA da grade (cache do dia invalidado).
    401 PROPAGA (dispatcher refaz login e repete); recusa do portal → erro no item.
    `payload_extra` entra no corpo do POST (ex.: motivo da falta na OP11)."""
    job_id = job_data.get("job_id")
    sess = scraper.session
    agendamentos = job_data.get("agendamentos") or []
    confirmar = bool(job_data.get("confirmar"))

    if not agendamentos:
        return {"status": "erro", "erro": "nenhum agendamento no lote", "resultados": []}
    if acao == "registrar-falta" and not (payload_extra or {}).get("motivo"):
        return {"status": "erro", "erro": "tipo_falta_id é obrigatório (de-para motivo_falta)",
                "resultados": []}

    scraper.log(f"{rotulo}: {len(agendamentos)} agendamento(s) | modo={'EFETIVO' if confirmar else 'SIMULAÇÃO'}",
                job_id=job_id)

    grade_cache = {}

    def itens_do_dia(dia):
        if dia not in grade_cache:
            grade_cache[dia] = listar_grade(sess, dia, dia)
        return grade_cache[dia]

    resultados = []
    for a in agendamentos:
        rid = a.get("id")
        try:
            dt = datetime.strptime(f"{a.get('data')} {a.get('hora_inicio')}"[:16], "%Y-%m-%d %H:%M")
            chave = chave_completa(a.get("Nome_Paciente"), dt, a.get("sala"), a.get("Nome_profissional"))
        except Exception as e:  # noqa: BLE001 — descritor malformado é erro do item
            resultados.append({"id": rid, "ok": False, "erro": f"descritor inválido: {e}"})
            continue
        dia = str(a.get("data"))[:10]
        try:
            item = casar_na_grade(itens_do_dia(dia), chave)
        except SessaoExpirada:
            raise  # dispatcher refaz login e repete o job inteiro (itens prontos caem no ja_estava)
        except PermanentError as e:
            resultados.append({"id": rid, "ok": False, "erro": str(e)})
            continue
        except Exception as e:  # noqa: BLE001 — falha de rede/HTTP na leitura
            resultados.append({"id": rid, "ok": False, "erro": f"grade indisponível: {type(e).__name__}: {str(e)[:120]}"})
            continue

        if item is None:
            resultados.append({"id": rid, "ok": False,
                               "erro": "não encontrado na grade do portal pela chave completa "
                                       "(nome|data|hora|sala|profissional)"})
            continue

        portal_id = item.get("id")
        status_antes = item.get("status")
        if status_antes == status_esperado:
            resultados.append({"id": rid, "ok": True, "ja_estava": True,
                               "portal_id": portal_id, "status_antes": status_antes,
                               "status_depois": status_antes})
            continue

        payload = dict(payload_extra or {})
        if not confirmar:
            resultados.append({"id": rid, "ok": True, "status": "simulacao",
                               "portal_id": portal_id, "status_antes": status_antes,
                               "payload": payload})
            continue

        try:
            post_acao(sess, acao, portal_id, payload)
        except SessaoExpirada:
            raise
        except PermanentError as e:
            resultados.append({"id": rid, "ok": False, "portal_id": portal_id,
                               "status_antes": status_antes, "erro": str(e)})
            continue
        except Exception as e:  # noqa: BLE001 — rede/HTTP inesperado no POST
            resultados.append({"id": rid, "ok": False, "portal_id": portal_id,
                               "status_antes": status_antes,
                               "erro": f"POST falhou: {type(e).__name__}: {str(e)[:120]}"})
            continue

        # RE-LEITURA do dia (cache invalidado para este dia)
        grade_cache.pop(dia, None)
        try:
            item_depois = casar_na_grade(itens_do_dia(dia), chave)
        except SessaoExpirada:
            raise
        except Exception as e:  # noqa: BLE001
            resultados.append({"id": rid, "ok": False, "portal_id": portal_id,
                               "status_antes": status_antes,
                               "erro": f"POST aceito, mas re-leitura falhou: {type(e).__name__}: {str(e)[:120]}"})
            continue
        status_depois = item_depois.get("status") if item_depois else "<sumiu>"
        ok = status_depois == status_esperado
        resultados.append({"id": rid, "ok": ok, "portal_id": portal_id,
                           "status_antes": status_antes, "status_depois": status_depois,
                           **({} if ok else {"erro": f"status após POST não é '{status_esperado}'"})})

    no_estado = sum(1 for r in resultados if r.get("ok") and r.get("status_depois") == status_esperado)
    ja_estavam = sum(1 for r in resultados if r.get("ja_estava"))
    simulacoes = sum(1 for r in resultados if r.get("status") == "simulacao")
    erros = sum(1 for r in resultados if not r.get("ok"))
    scraper.log(f"{rotulo} concluída: {no_estado} no estado '{status_esperado}', {ja_estavam} já estavam, "
                f"{simulacoes} simulação(ões), {erros} erro(s).", level="WARN" if erros else "INFO",
                job_id=job_id)

    if erros == len(resultados) and erros:
        status = "erro"
    elif erros:
        status = "ok_parcial"
    else:
        status = "ok"
    return {"status": status, "confirmar": confirmar, "resultados": resultados,
            "contagem": {"no_estado": no_estado, "ja_estava": ja_estavam,
                         "simulacao": simulacoes, "erro": erros, "total": len(resultados)}}
