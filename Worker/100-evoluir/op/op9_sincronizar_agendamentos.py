"""OP9 do Evoluir (id_integrador=100) — onda 2, DEV-11: sincronizar_agendamentos.

V5 (2026-12-19) — a GRADE é a fonte; o relatório só empresta o plano.
  A legenda da Agenda do portal (job #32116, modo diag) é a contagem do campo
  `status` da grade — e é o que /api/obtem-indicadores-agenda devolve para a
  mesma janela: nova=Agendados, confirmada=Confirmados, concluida=Evoluídos,
  falta=Faltas, substituida=Substituições, reposicao=Reposições. A V4 casava
  relatório × grade por (paciente, horário) e, quando o horário constava nos
  dois, entregava o status DO RELATÓRIO ('Nova') — confirmados entravam como
  "A Confirmar" — e descartava como "duplicado" o 2º atendimento paralelo do
  mesmo paciente no mesmo horário (sala/profissional diferentes: 41 casos).
  Regras:
  - o status vem SEMPRE da grade; o relatório entra só com o plano (a grade
    não o traz), casando pela chave completa (chave de identidade do hub).
  - `reposicao` (marcador de reposição: o atendimento da reposição é um FILHO
    com status normal e continua entrando), `substituida` e cancelados não são
    agendamento: vão em `excluidos` para o hub marcar Excluído o que já gravou.
  - indicadores do portal vão no payload e no log: o hub confere o que gravou.
  - grade indisponível → relatório-only (só o que está em aberto), sem exclusão.
  - `diag: 1` nos params → modo de reconciliação (distribuição dos campos crus).

V5.1 (2026-12-19) — número da guia de cada atendimento (sondas #32120–#32123).
  A grade não traz `numero_guia`; o detalhe por UUID tem, mas custa 1–4 s cada.
  Fontes, nesta ordem:
  - Relatório PRÉ-FATURAMENTO /painel/relatorios/guias-subiram (sem filtro = todos
    os atendimentos com guia; `plano_saude_id` no filtro dá HTTP 500): 1 requisição
    por fatia de 7 dias (~3,5 MB / 30 s para 5 dias). Ele filtra pela DATA DE
    FATURAMENTO: atendimento cuja data de faturamento foi mexida para fora da
    janela não aparece (9 de 891).
  - Detalhe /api/agenda/{uuid} só para os concluídos/confirmados que ficaram de
    fora do relatório, até DETALHE_LIMITE.
  A GUIA É POR ITEM DE PROCEDIMENTO, não por atendimento: o Pré-Faturamento tem uma
  linha por item (célula "Guia" com data-id = UUID do agendamento e data-item-id =
  UUID do item; atendimento de 1 procedimento vem com o data-item-id vazio) e o
  detalhe traz `procedimentos_guias` [{id, numero_guia, ...}] só quando há mais de
  um (aí `numero_guia` do detalhe = o do 1º item). Em 14–18/12/2026: 913
  atendimentos, 14 com 2 itens.
  Cada item vivo sai com `numero_guia` = a 1ª guia do atendimento, ou '' quando o
  portal não tem número de guia (nova/pré-confirmada/falta fora do relatório,
  "Em Analise" e "Particular" na célula) — ambos autoritativos para o hub. Com mais
  de um procedimento sai também `guias_itens` [{item_id, numero_guia}] na ordem do
  portal (um objeto por item): é o que a agendamento_itens planejada vai receber.
  Sem a chave `numero_guia` = sem informação (relatório fora do ar e detalhe
  esgotado): o hub não mexe na guia.

V4 (2026-12-18) — fontes combinadas:
  - O RELATÓRIO /painel/relatorios/agendamentos só lista agendamentos EM ABERTO:
    concluídos saem dele ao longo do dia e dias passados ficam só com as sobras.
    Ele traz a coluna Plano (convênio).
  - A LISTAGEM da grade GET /api/obtem-agenda-calendario (1 chamada por fatia de
    7 dias, todos os status) é o esqueleto completo da janela — mas sem plano
    (mapa_agenda_2026-12.md). Detalhe por UUID segue abandonado (4s/detalhe).
  - Identidade: sem `id` — o hub usa a chave composta nome|data|sala|profissional
    (a grade não entra no id_externo para não duplicar as linhas já gravadas).

Retorno: {"agendamentos": [...], "excluidos": [...], "janela": {...}, "contagem": {...},
          "indicadores": {...}}.
"""
import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from html import unescape

from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.agenda import SessaoExpirada, chave_completa as _chave_completa, norm as _norm  # noqa: E402  (fonte única — E-20/D-E1)

BASE = "https://sistemaevoluir.com.br"
RELATORIO_URL = f"{BASE}/painel/relatorios/agendamentos"
LISTAGEM_URL = f"{BASE}/api/obtem-agenda-calendario"
INDICADORES_URL = f"{BASE}/api/obtem-indicadores-agenda"  # legenda da Agenda, por janela
GUIAS_URL = f"{BASE}/painel/relatorios/guias-subiram"  # Pré-Faturamento: atendimentos com guia
DETALHE_URL = f"{BASE}/api/agenda/{{uuid}}"
LISTAGEM_DIAS = 7  # fatias semanais: teto de janela do endpoint não mapeado (mapa_agenda_2026-12.md)
DETALHE_LIMITE = 150  # detalhe custa 1–4 s cada: acima disso o resto fica sem informação de guia
PLANO_DETALHE_LIMITE = 200  # V5.2: plano pelo detalhe para itens sem plano (grade não o traz)
FUSO_LOCAL = timezone(timedelta(hours=-3))  # America/Sao_Paulo sem DST; só entra se `data` vier em UTC

def _pode_ter_guia(st_norm):
    """Status da grade que podem ter guia no portal (concluída/confirmada e variantes):
    são os que caem no detalhe quando o relatório de gui as não os lista. Nova,
    pré-confirmada e falta não têm guia (conferido no detalhe em 14–18/12/2026)."""
    return "CONCLU" in st_norm or ("CONFIRMAD" in st_norm and not st_norm.startswith("PRE"))
_RE_CELULA_GUIA = re.compile(r"<td\b([^>]*\bguia-cell\b[^>]*)>(.*?)</td>", re.S)
_RE_DATA_ID = re.compile(r'\bdata-id="([0-9A-Fa-f-]{36})"')
_RE_DATA_ITEM = re.compile(r'\bdata-item-id="([^"]*)"')
# o que o portal escreve na célula "Guia" quando NÃO há número de guia
_NAO_EH_GUIA = ("EM ANALISE", "PARTICULAR")


def _eh_guia(guia):
    return bool(guia) and _norm(guia) not in _NAO_EH_GUIA

# `status` da grade = categorias da legenda da Agenda (confirmado contra os
# indicadores do portal em 14–18/12/2026: 89/0/28/855/379).
CATEGORIA_DO_STATUS = {
    "NOVA": "agendados",
    "PRECONFIRMADA": "preconfirmados",
    "CONFIRMADA": "confirmados",
    "CONCLUIDA": "evolucoes",
    "FALTA": "faltas",
}
DESCARTADOS = ("SUBSTITUIDA", "REPOSICAO")  # (+ qualquer status com "CANCEL"): marcador, não atendimento
# mesma chave completa com mais de um item: fica o de status mais avançado
_PRECEDENCIA = {"FALTA": 0, "NOVA": 1, "PRECONFIRMADA": 1, "CONFIRMADA": 2, "CONCLUIDA": 3}
# indicadores do portal ↔ contagem do que é entregue ao hub
_INDICADORES = (
    ("agendados (nova)", "qtdeagendados", "entregue_agendados"),
    ("pré-confirmados", "qtdepreconfirmados", "entregue_preconfirmados"),
    ("confirmados", "qtdeconfirmados", "entregue_confirmados"),
    ("evoluídos", "qtdeevolucoes", "entregue_evolucoes"),
    ("faltas", "qtdefaltas", "entregue_faltas"),
    ("substituídas (descartadas)", "qtdesubstituicoes", "excluidos_status:substituida"),
    ("reposições (descartadas)", "qtdereposicoes", "excluidos_status:reposicao"),
)

_RE_FUSO = re.compile(r"(Z|[+-]\d{2}:?\d{2})$")


def _chave(nome, data_hm):
    """(paciente, 'YYYY-MM-DD HH:MM') — só para o modo diag."""
    return (_norm(nome), data_hm)


def _chave_completa(nome, dt, sala, nome_profissional):
    """A chave de identidade que o hub monta: nome|data|sala|profissional (texto normalizado)."""
    return (_norm(nome), dt.strftime("%Y-%m-%d %H:%M"), _norm(sala), _norm(nome_profissional))


def _parse_data_hora(item):
    """Data+hora do item da grade em relógio local, ou None se não interpretável.

    `data` aceita 'YYYY-MM-DD', 'DD/MM/YYYY' ou ISO (com ou sem fuso); `hora`
    'HH:MM[:SS]'. Se `data` vier em UTC converte para UTC-3 (sem tzdata no
    Windows da máquina do worker)."""
    d = str(item.get("data") or "").strip()
    h = str(item.get("hora") or "").strip()
    if not d:
        return None

    m_hora = re.match(r"^(\d{1,2}):(\d{2})", h)
    hm = f"{int(m_hora.group(1)):02d}:{m_hora.group(2)}" if m_hora else ""
    m_iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{1,2}):(\d{2}))?", d)
    m_br = re.match(r"^(\d{2})/(\d{2})/(\d{4})(?:[T ](\d{1,2}):(\d{2}))?", d)
    m = m_iso or m_br
    if not m:
        return None
    aaa, mm, dd = (m.group(1), m.group(2), m.group(3)) if m_iso else (m.group(3), m.group(2), m.group(1))
    if not hm and m.group(4):
        hm = f"{int(m.group(4)):02d}:{m.group(5)}"

    if m.group(4) and _RE_FUSO.search(d):
        # `data` em UTC (ISO com Z/offset): a data tem de ser a do relógio local
        try:
            local = datetime.fromisoformat(d.replace(" ", "T", 1).replace("Z", "+00:00")).astimezone(FUSO_LOCAL)
        except ValueError:
            local = None
        if local is not None:
            local = local.replace(tzinfo=None, second=0, microsecond=0)  # relógio local, naive como os demais
            if m_hora:  # `hora` é o relógio que o portal mostra: prevalece
                return datetime.combine(local.date(), datetime.strptime(hm, "%H:%M").time())
            return local

    try:
        return datetime.strptime(f"{aaa}-{mm}-{dd} {hm}", "%Y-%m-%d %H:%M") if hm else \
            datetime.strptime(f"{aaa}-{mm}-{dd}", "%Y-%m-%d")
    except ValueError:
        return None


def _sala(item):
    return str(item.get("sala") or "").strip() or str(item.get("sala_id") or "").strip()


def _eh_descartado(st_norm):
    return st_norm in DESCARTADOS or "CANCEL" in st_norm


def _combinar(relatorio, listagem, data_inicio, data_fim):
    """Agendamentos da janela a partir da GRADE, com o plano do relatório quando existe.

    O status vem sempre da grade (o relatório só diz 'Nova'/'Reposicao' e perde
    o que saiu de aberto). Relatório × grade casa pela chave completa
    (paciente|data/hora|sala|profissional, texto normalizado); se a sala ou o
    profissional mudou no portal, aceita o casamento só por (paciente, horário)
    desde que seja o único item da grade e a única linha do relatório ali — e
    nesse caso o texto é o do relatório, para o hub atualizar a linha que já
    gravou em vez de criar outra.
    Descartados (substituída, reposição, cancelada) vão em `excluidos`: o hub
    marca Excluído a linha que já gravou e não cria linha nova."""
    itens = [it for it in listagem if isinstance(it, dict)]
    rel_completa, rel_horario = {}, {}
    for r in relatorio:
        dt = _parse_data_hora({"data": r["data"]})
        if dt is None:
            continue
        completa = _chave_completa(r["nome_paciente"], dt, r.get("sala"), r.get("nome_profissional"))
        rel_completa[completa] = r
        rel_horario.setdefault(completa[:2], []).append(r)
    grade_por_horario = Counter()
    for it in itens:
        dt = _parse_data_hora(it)
        if dt is not None:
            grade_por_horario[_chave(it.get("nome_paciente"), dt.strftime("%Y-%m-%d %H:%M"))] += 1

    vivos, descartados, cont = {}, {}, Counter(relatorio=len(relatorio))
    cont["nao_interpretados"] = len(listagem) - len(itens)
    for it in itens:
        dt = _parse_data_hora(it)
        nome = str(it.get("nome_paciente") or "").strip()
        status = str(it.get("status") or "").strip()
        st = _norm(status)
        if dt is None or not nome or not st:
            cont["nao_interpretados"] += 1
            continue
        if not (str(data_inicio) <= dt.strftime("%Y-%m-%d") <= str(data_fim)):
            cont["fora_da_janela"] += 1
            continue
        chave = _chave_completa(nome, dt, _sala(it), it.get("nome_profissional"))
        r = rel_completa.get(chave)
        if r is None and grade_por_horario[chave[:2]] == 1 and len(rel_horario.get(chave[:2]) or []) == 1:
            r = rel_horario[chave[:2]][0]
        item = {
            "nome_paciente": r["nome_paciente"] if r else nome,
            "data": dt.strftime("%Y-%m-%d %H:%M:%S"),
            "sala": r.get("sala") if r else _sala(it),
            "nome_profissional": (r.get("nome_profissional") if r
                                  else str(it.get("nome_profissional") or "").strip()),
            "nome_plano_saude": r.get("nome_plano_saude") if r else None,  # a grade não traz
            "status": status,
            "agenda_id": str(it.get("id") or "").strip().lower() or None,  # só até achar a guia (v5.1)
        }
        cont["grade_na_janela"] += 1
        if _eh_descartado(st):
            cont["excluidos_no_portal"] += 1
            cont[f"excluidos_status:{status.lower()}"] += 1
            descartados[chave] = item
            continue
        cont[f"portal_{CATEGORIA_DO_STATUS.get(st, 'outros')}"] += 1  # contagem crua da grade
        cont[f"status:{status.lower()}"] += 1
        if r:
            cont["com_plano_do_relatorio"] += 1
        if st == "CONFIRMADA":
            item["confirmed_at"] = it.get("confirmed_at") or "portal"  # consumers do hub sem o mapeamento novo
        anterior = vivos.get(chave)
        if anterior is not None:
            cont["repetidos_na_grade"] += 1
            if _PRECEDENCIA.get(_norm(anterior["status"]), -1) >= _PRECEDENCIA.get(st, -1):
                continue
        vivos[chave] = item
    # o que vai ao hub (1 linha por chave completa) — é isto que o hub confere com a legenda
    for item in vivos.values():
        cont[f"entregue_{CATEGORIA_DO_STATUS.get(_norm(item['status']), 'outros')}"] += 1
    return list(vivos.values()), list(descartados.values()), cont


def _indicadores(sess, data_inicio, data_fim):
    """Indicadores da Agenda do portal na janela (a legenda da tela). só os escalares."""
    r = sess.get(INDICADORES_URL, timeout=60, params={"dataInicial": data_inicio, "dataFinal": data_fim})
    if r.status_code != 200:
        raise RuntimeError(f"indicadores HTTP {r.status_code}: {r.text[:120]}")
    ind = r.json()
    if not isinstance(ind, dict):
        raise RuntimeError(f"indicadores não é objeto: {str(ind)[:120]}")
    return {k: v for k, v in ind.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}


def _conferencia_indicadores(indicadores, contagem):
    """(linha do log, divergentes) entre a legenda do portal e o que vai ao hub."""
    divergentes = []
    partes = []
    for nome, chave_portal, minha in _INDICADORES:
        if chave_portal not in indicadores:
            continue
        portal, meu = indicadores[chave_portal], contagem[minha]
        partes.append(f"{nome} {portal}×{meu}")
        if portal != meu:
            divergentes.append(f"{nome} {portal}×{meu}")
    texto = ", ".join(partes)
    if divergentes:
        return f"[Evoluir] Indicadores do portal × entregue ao hub (portal×entregue): {texto} — DIVERGEM: {'; '.join(divergentes)}.", True
    return f"[Evoluir] Indicadores do portal × entregue ao hub: {texto} — batem.", False


def _guias_do_relatorio(sess, data_inicio, data_fim):
    """{UUID do agendamento: [itens]} do Pré-Faturamento na janela (fatias semanais).

    Uma linha por ITEM de procedimento: a célula "Guia" leva data-id = UUID do
    agendamento e data-item-id = UUID do item (vazio quando o atendimento tem um
    só procedimento). Atendimento com mais de um procedimento vem em mais de uma
    linha, cada uma com a sua guia, na ordem do portal."""
    ini = datetime.strptime(str(data_inicio), "%Y-%m-%d")
    fim = datetime.strptime(str(data_fim), "%Y-%m-%d")
    tem_token = bool(sess.headers.get("Authorization"))
    por_id = {}
    while ini <= fim:
        fatia_fim = min(ini + timedelta(days=LISTAGEM_DIAS - 1), fim)
        r = sess.get(GUIAS_URL, timeout=300, params={
            "paciente_id": "0",
            "data_inicial": ini.strftime("%Y-%m-%d"),
            "data_final": fatia_fim.strftime("%Y-%m-%d"),
        })
        if r.status_code == 401:
            if tem_token:
                raise SessaoExpirada("guias-subiram 401 — token expirado (aguardando login + retry)")
            raise RuntimeError("guias-subiram 401 — sessão sem o token do SPA")
        if r.status_code != 200 or "login" in str(r.url).lower():
            raise RuntimeError(f"guias-subiram HTTP {r.status_code}: {str(r.url)[:60]} {r.text[:100]}")
        achadas = 0
        for m in _RE_CELULA_GUIA.finditer(r.text or ""):
            did = _RE_DATA_ID.search(m.group(1))
            guia = " ".join(unescape(re.sub(r"<[^>]+>", "", m.group(2))).split())
            if not did or not guia:
                continue
            achadas += 1
            item_id = _RE_DATA_ITEM.search(m.group(1))
            item = {"item_id": item_id.group(1) if item_id else "", "numero_guia": guia}
            itens = por_id.setdefault(did.group(1).lower(), [])
            if item not in itens:
                itens.append(item)
        if achadas == 0 and not any(marca in (r.text or "") for marca in ("Pré-Faturamento", "guia-cell", "editable-guia")):
            raise RuntimeError("guias-subiram veio sem a tabela de gui as (tela mudou?): "
                               + re.sub(r"<[^>]+>", " ", r.text or "")[:100].strip())
        ini = fatia_fim + timedelta(days=1)
    return por_id


def _guia_do_detalhe(sess, agenda_id):
    """(numero_guia, [itens]) do detalhe do agendamento, ou None se não deu para ler.

    Com um só procedimento `procedimentos_guias` vem vazia e a guia é `numero_guia`;
    com mais de um vem um objeto por item ({id, numero_guia, ...}) e `numero_guia`
    é o do 1º item."""
    r = sess.get(DETALHE_URL.format(uuid=agenda_id), timeout=30)
    if r.status_code != 200:
        return None
    j = r.json()
    if not isinstance(j, dict):
        return None
    proc = j.get("procedimentos_guias")
    itens = [{"item_id": str(p.get("id") or "").strip(),
              "numero_guia": " ".join(str(p.get("numero_guia") or "").split())}
             for p in (proc if isinstance(proc, list) else []) if isinstance(p, dict)]
    return " ".join(str(j.get("numero_guia") or "").split()), itens


def _plano_do_detalhe(sess, agenda_id):
    """(nome_plano_saude, plano_saude_id) do detalhe do agendamento, ou (None, None).

    401 com token → SessaoExpirada (dispatcher refaz login e repete); demais falhas
    devolvem vazio — o item segue pendente de plano no hub."""
    r = sess.get(DETALHE_URL.format(uuid=agenda_id), timeout=30)
    if r.status_code == 401 and sess.headers.get("Authorization"):
        raise SessaoExpirada("detalhe 401 — token expirado (aguardando login + retry)")
    if r.status_code != 200:
        return None, None
    try:
        j = r.json()
    except ValueError:
        return None, None
    if not isinstance(j, dict):
        return None, None
    return (j.get("nome_plano_saude"), j.get("plano_saude_id"))


def _planos_do_detalhe(sess, agendamentos, cont, prioridade_ids=None):
    """V5.2: completa o plano dos itens que ficaram sem ele.

    A grade não traz plano — ele vem do relatório, que só lista o que está em aberto;
    itens Confirmados/Concluídos/Falta fora do relatório ficavam SEM plano e o hub
    não resolvia o convênio no de-para (virava pendente/NULL). O detalhe do
    atendimento traz nome_plano_saude + plano_saude_id: busca limitada a
    PLANO_DETALHE_LIMITE por job (1–4 s cada). O HUB diz o que ainda está pendente
    (`plano_detalhe_ids` no job — linhas com id_convenio NULL na janela). O hub NÃO
    guarda o UUID do portal (D-E1): a lista vem com id_externo = chave composta
    nome|data|sala|profissional — a mesma concatenação dos campos do payload
    (casamento norm: texto gravado antigo, com caixa/acento diferente, também casa).
    Sem a lista, pega os primeiros por data. O resto segue pendente para os syncs
    seguintes. Nunca derruba a sincronização. Loga progresso a cada 50 detalhes."""
    def _chave_do_hub(a):
        return "|".join(str(a.get(k) or "") for k in ("nome_paciente", "data", "sala", "nome_profissional"))

    faltando = sorted(
        (a for a in agendamentos if not a.get("nome_plano_saude") and a.get("agenda_id")),
        key=lambda a: str(a.get("data") or ""))
    cont["plano_sem_plano_na_grade"] = len(faltando)
    if prioridade_ids is not None:
        alvo = {_norm(x) for x in (str(p or "") for p in prioridade_ids)}
        selecionados = [a for a in faltando if _norm(_chave_do_hub(a)) in alvo]
        cont["plano_detalhe_ids_recebidos"] = len(prioridade_ids)
        cont["plano_detalhe_ids_casados"] = len(selecionados)
    else:
        selecionados = faltando
    busca = selecionados[:PLANO_DETALHE_LIMITE]
    cont["plano_limite"] = max(0, len(selecionados) - len(busca))
    ok = 0
    for i, a in enumerate(busca, 1):
        try:
            nome, plano_id = _plano_do_detalhe(sess, a["agenda_id"])
        except SessaoExpirada:
            raise
        except Exception:  # noqa: BLE001 — detalhe falhou: item segue sem plano
            nome, plano_id = None, None
        if nome:
            a["nome_plano_saude"] = nome
            if plano_id:
                a["plano_saude_id"] = plano_id
            ok += 1
        if i % 50 == 0:
            pass  # (log é do chamador — aqui só avança)
    cont["plano_no_detalhe"] = ok
    cont["plano_detalhe_erro"] = len(busca) - ok


def _guias_do_portal(sess, data_inicio, data_fim, agendamentos, cont):
    """Põe a guia do portal em cada item vivo de `agendamentos` (ver docstring do módulo).

    `numero_guia` = a 1ª guia do atendimento; com mais de um procedimento sai também
    `guias_itens` (um objeto por item). Item com a chave `numero_guia` é autoritativo
    para o hub ('' = o portal não tem guia); item sem a chave = sem informação. Nunca
    derruba a sincronização: relatório fora do ar cai no detalhe, e o que passar do
    limite fica sem informação."""
    try:
        por_uuid = _guias_do_relatorio(sess, data_inicio, data_fim)
    except SessaoExpirada:
        raise
    except Exception as e:
        por_uuid = {}
        cont["guia_relatorio_indisponivel"] = 1
        cont["_guia_relatorio_erro"] = f"{type(e).__name__}: {str(e)[:100]}"

    def _aplicar(a, itens, origem):
        primeiro = next((it["numero_guia"] for it in itens if _eh_guia(it["numero_guia"])), "")
        a["numero_guia"] = primeiro
        if len(itens) > 1:
            a["guias_itens"] = [dict(it) for it in itens]
        if primeiro:
            cont[origem] += 1
        elif any(_norm(it["numero_guia"]) == "EM ANALISE" for it in itens):
            cont["guia_em_analise"] += 1  # guia ainda em análise na operadora: sem número
        elif any(_norm(it["numero_guia"]) == "PARTICULAR" for it in itens):
            cont["guia_particular"] += 1
        else:
            cont["sem_guia"] += 1

    sobra = []
    for a in agendamentos:
        uid = a.pop("agenda_id", None)
        if uid and uid in por_uuid:
            _aplicar(a, por_uuid[uid], "guia_no_relatorio")
        elif _pode_ter_guia(_norm(a.get("status"))):
            sobra.append((uid, a))
        else:  # nova / pré-confirmada / falta fora do relatório: o portal não tem guia nesses
            a["numero_guia"] = ""
            cont["sem_guia"] += 1
    for uid, a in sobra[:DETALHE_LIMITE]:
        try:
            lido = _guia_do_detalhe(sess, uid) if uid else None
        except Exception:  # detalhe nunca derruba a sincronização
            lido = None
            cont["guia_detalhe_falhou"] += 1
        if lido is None:  # detalhe não leu: sem informação
            cont["guia_sem_informacao"] += 1
            continue
        guia, itens = lido
        _aplicar(a, itens or [{"item_id": "", "numero_guia": guia}], "guia_no_detalhe")
    cont["guia_sem_informacao"] += max(0, len(sobra) - DETALHE_LIMITE)
    cont["guia_com_varios_procedimentos"] = sum(1 for a in agendamentos if "guias_itens" in a)


def _diagnostico(scraper, job_id, sess, data_inicio, data_fim, relatorio, listagem, paciente_exemplo=""):
    """Modo de reconciliação (param `diag` do job): distribuição dos campos crus da
    grade no log do job, para casar os indicadores do hub com a legenda da Agenda
    do portal. Sem nomes de pacientes, exceto `diag_paciente` (conferência pontual)."""
    import json

    itens = [it for it in listagem if isinstance(it, dict)]
    chaves_rel = {_chave(r["nome_paciente"], r["data"][:16]): r["status"] for r in relatorio}
    altos = {"id", "nome_paciente", "nome_profissional", "sala_id", "data", "data_fim", "data_formatada",
             "hora", "tempo_consulta_minutos", "sala", "especialidade", "nome_tipoagendamento"}

    def _dist(valores, topo=8):
        c = Counter("null" if v is None else (f"<{type(v).__name__}>" if isinstance(v, (list, dict)) else str(v)[:40])
                    for v in valores)
        d = dict(c.most_common(topo))
        if len(c) > topo:
            d["_outros_valores_"] = len(c) - topo
        return d

    blocos = {}
    # 1) chaves presentes na grade (inclusive as que só alguns itens trazem)
    blocos["chaves"] = {k: {"itens": sum(1 for it in itens if k in it),
                            "valores": _dist([it.get(k) for it in itens]) if k not in altos else "(alto)"}
                        for k in sorted({k for it in itens for k in it})}
    # 2) por status: contagem e distribuição dos campos baixos
    por_status = {}
    for it in itens:
        por_status.setdefault(str(it.get("status") or ""), []).append(it)
    blocos["por_status"] = {}
    for st, grupo in sorted(por_status.items()):
        blocos["por_status"][st] = {"n": len(grupo)}
        for k in sorted({k for it in grupo for k in it}):
            if k not in altos:
                blocos["por_status"][st][k] = _dist([it.get(k) for it in grupo])
    # 3) cruzamento relatório × grade no mesmo (paciente, data/hora)
    cruz = Counter()
    por_chave = {}
    for it in itens:
        dt = _parse_data_hora(it)
        if dt is None:
            continue
        ch = _chave(str(it.get("nome_paciente") or ""), dt.strftime("%Y-%m-%d %H:%M"))
        por_chave.setdefault(ch, []).append(it)
        cruz[(str(it.get("status") or ""), chaves_rel.get(ch, "(fora do relatório)"))] += 1
    blocos["cruzamento_grade_x_relatorio"] = {f"grade={a} | relatorio={b}": n for (a, b), n in sorted(cruz.items())}
    blocos["relatorio_sem_item_na_grade"] = sum(1 for ch in chaves_rel if ch not in por_chave)
    # 4) chaves com mais de um item na grade (ex.: reposição + agendamento no mesmo horário)
    dupes = Counter()
    for ch, grupo in por_chave.items():
        if len(grupo) > 1:
            dupes[" + ".join(sorted(str(g.get("status") or "") for g in grupo))] += 1
    blocos["mesmo_horario_varios_itens"] = dict(dupes)
    # 6) vínculos pai/filho (reposição e substituição criam um filho apontando pro original)
    por_id = {it.get("id"): it for it in itens}
    lig, pais_falta = Counter(), set()
    for ch in itens:
        pai = por_id.get(ch.get("parent_id")) if ch.get("parent_id") else None
        if pai is None:
            if ch.get("parent_id"):
                lig[f"filho={ch.get('status')} | status_pai={ch.get('status_pai')} | pai FORA da janela"] += 1
            continue
        lig[f"filho={ch.get('status')} | status_pai={ch.get('status_pai')} | pai={pai.get('status')}"] += 1
        if pai.get("status") == "falta":
            pais_falta.add(pai.get("id"))
    blocos["vinculo_pai_filho"] = dict(sorted(lig.items()))
    faltas = [it for it in itens if it.get("status") == "falta"]
    blocos["faltas"] = {
        "total": len(faltas),
        "por_data": dict(Counter(str(it.get("data"))[:10] for it in faltas)),
        "pai_de_algum_item_na_janela": len(pais_falta),
        "sem_filho_na_janela": len(faltas) - len(pais_falta),
        "com_parent_id": sum(1 for it in faltas if it.get("parent_id")),
    }
    # 7) pares no mesmo (paciente, data/hora): mesma sala/profissional ou atendimentos paralelos?
    pares = Counter()
    for grupo in por_chave.values():
        if len(grupo) > 1:
            iguais = len({(_norm(g.get("sala")), _norm(g.get("nome_profissional"))) for g in grupo}) == 1
            pares[f"{'mesma sala/prof' if iguais else 'sala/prof DIFERENTES'}: "
                  + " + ".join(sorted(str(g.get("status") or "") for g in grupo))] += 1
    blocos["pares_mesmo_horario"] = {" | ".join(k): v for k, v in sorted(pares.items())}
    # 8) casamento relatório × grade pela chave completa (nome|data/hora|sala|profissional)
    def _comp(nome, dh, sala, prof):
        return (_norm(nome), dh, _norm(sala), _norm(prof))
    comp_rel = {}
    for r in relatorio:
        dt = _parse_data_hora({"data": r["data"]})
        comp_rel.setdefault(_comp(r["nome_paciente"], dt.strftime("%Y-%m-%d %H:%M"), r["sala"], r["nome_profissional"]), []).append(r)
    dh_rel = {}
    for c in comp_rel:
        dh_rel.setdefault(c[:2], []).append(c)
    cas = Counter()
    difsala = Counter()
    for it in itens:
        dt = _parse_data_hora(it)
        if dt is None:
            continue
        dh = dt.strftime("%Y-%m-%d %H:%M")
        comp = _comp(it.get("nome_paciente"), dh, _sala(it), it.get("nome_profissional"))
        if comp in comp_rel:
            cas["chave completa"] += 1
            continue
        if comp[:2] in dh_rel:
            cas["só paciente+horário"] += 1
            for c in dh_rel[comp[:2]]:
                difsala[f"relatorio[sala={c[2][:18]} prof={c[3][:18]}] x grade[sala={comp[2][:18]} prof={comp[3][:18]}]"] += 1
        else:
            cas["sem linha no relatório"] += 1
    blocos["casamento_relatorio"] = dict(cas)
    blocos["casamento_so_por_horario_exemplos"] = dict(difsala.most_common(12))
    cas_rel = Counter()
    for c in comp_rel:
        achou = any(_comp(i.get("nome_paciente"), _parse_data_hora(i).strftime("%Y-%m-%d %H:%M"), _sala(i),
                          i.get("nome_profissional")) == c for i in itens if _parse_data_hora(i))
        cas_rel["linha do relatório com item na grade" if achou else "linha do relatório SEM item na grade (chave completa)"] += len(comp_rel[c])
    blocos["linhas_do_relatorio"] = dict(cas_rel)
    # 9) indicadores da Agenda (a legenda da tela vem daqui): forma e valores escalares
    try:
        blocos["indicadores"] = _indicadores(sess, data_inicio, data_fim)
    except Exception as e:
        blocos["indicadores"] = {"erro": f"{type(e).__name__}: {str(e)[:160]}"}
    # 10) faltas por sala / tipo / especialidade / profissional
    for campo in ("sala", "nome_tipoagendamento", "especialidade", "nome_profissional"):
        blocos[f"falta_por_{campo}"] = dict(Counter(str(it.get(campo))[:40] for it in faltas).most_common(25))
    # 5) paciente de exemplo: itens completos
    if paciente_exemplo:
        alvo = _norm(paciente_exemplo)
        blocos["paciente_exemplo"] = {
            it.get("id"): {k: v for k, v in it.items() if k != "id"}
            for it in itens if alvo in _norm(it.get("nome_paciente"))
        }

    texto = json.dumps(blocos, ensure_ascii=False, default=str)
    tamanho = 1800
    pedacos = [texto[i:i + tamanho] for i in range(0, len(texto), tamanho)] or [""]
    for i, pedaco in enumerate(pedacos, 1):
        scraper.log(f"[Evoluir] DIAG {i}/{len(pedacos)} {pedaco}", job_id=job_id)
    return blocos


def _listar_grade(sess, data_inicio, data_fim):
    """Itens crus da grade na janela, em fatias semanais (dedupe por id)."""
    ini = datetime.strptime(str(data_inicio), "%Y-%m-%d")
    fim = datetime.strptime(str(data_fim), "%Y-%m-%d")
    tem_token = bool(sess.headers.get("Authorization"))
    itens, vistos = [], set()
    while ini <= fim:
        fatia_fim = min(ini + timedelta(days=LISTAGEM_DIAS - 1), fim)
        r = sess.get(LISTAGEM_URL, timeout=60, params={
            "data_inicial": ini.strftime("%Y-%m-%d"),
            "data_final": fatia_fim.strftime("%Y-%m-%d"),
            "plano_saude_id": "Todas",
        })
        if r.status_code == 401:
            if tem_token:
                raise SessaoExpirada("obtem-agenda-calendario 401 — token expirado (aguardando login + retry)")
            raise RuntimeError("obtem-agenda-calendario 401 — sessão sem o token do SPA")
        if r.status_code != 200:
            raise RuntimeError(f"listagem HTTP {r.status_code}: {r.text[:200]}")
        lote = r.json()
        if not isinstance(lote, list):
            raise RuntimeError(f"listagem não é lista: {str(lote)[:150]}")
        for it in lote:
            uid = str(it.get("id") or "") if isinstance(it, dict) else ""
            if uid and uid in vistos:
                continue
            if uid:
                vistos.add(uid)
            itens.append(it)
        ini = fatia_fim + timedelta(days=1)
    return itens


def _relatorio_em_aberto(relatorio):
    """Grade indisponível: só o que está em aberto no relatório (status dele mesmo:
    'Nova' → o hub grava A Confirmar). Reposição/cancelado continua descartado."""
    agendamentos, excluidos = [], []
    for r in relatorio:
        if _eh_descartado(_norm(r.get("status"))):
            excluidos.append(r)
        else:
            agendamentos.append(r)
    return agendamentos, excluidos


def run(scraper, job_data):
    job_id = job_data.get("job_id")
    sess = scraper.session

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

    # ── 1 requisição: relatório server-side (agendamentos em aberto, com Plano) ──
    resp = sess.get(RELATORIO_URL, timeout=120)
    if resp.status_code == 401 or "login" in resp.url.lower():
        raise ConnectionError("sessão expirada no relatório de agendamentos (aguardando login + retry)")
    if resp.status_code != 200:
        raise ConnectionError(f"relatório HTTP {resp.status_code}: {resp.text[:200]}")

    soup = BeautifulSoup(resp.text, "html.parser")
    linhas = soup.select("table tbody tr")
    if not linhas:
        raise ConnectionError("relatório veio sem linhas — verificar tela/título: "
                              f"{resp.url[:100]} ({len(resp.text)} bytes)")

    relatorio = []
    for tr in linhas:
        tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
        if len(tds) < 6:
            continue
        nome_paciente, data_str, sala, nome_profissional, plano, status = tds[0], tds[1], tds[2], tds[3], tds[4], tds[5]
        try:
            data_iso = datetime.strptime(data_str, "%d/%m/%Y %H:%M").strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if not (str(data_inicio) <= data_iso[:10] <= str(data_fim)):
            continue
        relatorio.append({
            "nome_paciente": nome_paciente,
            "data": data_iso,
            "sala": sala,
            "nome_profissional": nome_profissional,
            "nome_plano_saude": plano,
            "status": status,
        })

    scraper.log(f"Acervo do relatório: {len(linhas)} linhas | na janela {data_inicio}..{data_fim}: {len(relatorio)}.",
                job_id=job_id)

    # ── grade completa da janela (todos os status, sem plano): a fonte ──────────────
    try:
        listagem = _listar_grade(sess, data_inicio, data_fim)
    except SessaoExpirada:
        raise
    except Exception as e:
        scraper.log(f"[Evoluir] Grade da agenda indisponível ({type(e).__name__}: {str(e)[:120]}) — "
                    "ficam só os agendamentos em aberto do relatório (concluídos NÃO entram, nada é excluído).",
                    level="WARN", job_id=job_id)
        listagem = None

    indicadores = None
    if listagem is None:
        agendamentos, excluidos = _relatorio_em_aberto(relatorio)
        contagem = Counter(relatorio=len(relatorio), em_aberto=len(agendamentos), excluidos_no_portal=len(excluidos))
    else:
        scraper.log(f"[Evoluir] Grade da agenda: {len(listagem)} itens na janela {data_inicio}..{data_fim}.",
                    job_id=job_id)
        if job_data.get("diag"):
            try:
                _diagnostico(scraper, job_id, sess, data_inicio, data_fim, relatorio, listagem,
                             str(job_data.get("diag_paciente") or ""))
            except Exception as e:  # diagnóstico nunca derruba a sincronização
                scraper.log(f"[Evoluir] DIAG falhou: {type(e).__name__}: {str(e)[:160]}", level="WARN", job_id=job_id)
        agendamentos, excluidos, contagem = _combinar(relatorio, listagem, data_inicio, data_fim)
        # plano dos itens sem plano (detalhe, V5.2): sem isso o hub não resolve o convênio.
        # O HUB diz o que está pendente (plano_detalhe_ids) — o heal progride sem repetir
        # sempre os mesmos itens.
        scraper.log(f"[Evoluir] Planos: buscando detalhe de até {PLANO_DETALHE_LIMITE} itens sem plano "
                    f"(pendentes no hub: {len(job_data.get('plano_detalhe_ids') or [])}).", job_id=job_id)
        _planos_do_detalhe(sess, agendamentos, contagem, prioridade_ids=job_data.get("plano_detalhe_ids"))
        scraper.log(f"[Evoluir] Planos: {contagem.get('plano_no_detalhe', 0)} preenchidos no detalhe, "
                    f"{contagem.get('plano_sem_plano_na_grade', 0)} itens sem plano na grade, "
                    f"{contagem.get('plano_limite', 0)} ficaram para o próximo sync"
                    + (f" — pendentes do hub: {contagem.get('plano_detalhe_ids_casados', 0)} de "
                       f"{contagem.get('plano_detalhe_ids_recebidos', 0)} casaram na grade."
                       if "plano_detalhe_ids_recebidos" in contagem else "") + ".", job_id=job_id)
        # número da guia de cada atendimento (Pré-Faturamento + detalhe) — v5.1
        _guias_do_portal(sess, data_inicio, data_fim, agendamentos, contagem)
        for e in excluidos:
            e.pop("agenda_id", None)
        msg_guias = (
            f"[Evoluir] Guias do portal (Pré-Faturamento + detalhe): "
            f"{contagem['guia_no_relatorio'] + contagem['guia_no_detalhe']} com guia "
            f"(relatório {contagem['guia_no_relatorio']}, detalhe {contagem['guia_no_detalhe']}) | "
            f"{contagem['sem_guia']} sem guia"
            + (f" | {contagem['guia_em_analise']} com guia em análise no portal (sem número)"
               if contagem["guia_em_analise"] else "")
            + (f" | {contagem['guia_particular']} particular (sem guia)" if contagem["guia_particular"] else "")
            + f" | {contagem['guia_sem_informacao']} sem informação"
            + (f" | {contagem['guia_com_varios_procedimentos']} atendimentos com mais de um procedimento "
               f"(uma guia por item: fica a 1ª; itens em guias_itens)"
               if contagem["guia_com_varios_procedimentos"] else "") + ".")
        if contagem["guia_relatorio_indisponivel"]:
            scraper.log(msg_guias + f" Relatório de gui as fora do ar ({contagem['_guia_relatorio_erro']}).",
                        level="WARN", job_id=job_id)
        else:
            scraper.log(msg_guias, job_id=job_id)
        desconhecidos = ", ".join(f"{k.split(':', 1)[1]}={v}" for k, v in sorted(contagem.items())
                                  if k.startswith("status:") and _norm(k.split(":", 1)[1]) not in CATEGORIA_DO_STATUS)
        scraper.log(
            f"[Evoluir] Entregue ao hub: a confirmar {contagem['entregue_agendados'] + contagem['entregue_preconfirmados']} "
            f"(nova {contagem['entregue_agendados']}, pré-confirmada {contagem['entregue_preconfirmados']}) | "
            f"confirmados {contagem['entregue_confirmados']} | já evoluídos {contagem['entregue_evolucoes']} | "
            f"faltas {contagem['entregue_faltas']} | com plano do relatório {contagem['com_plano_do_relatorio']} | "
            f"descartados {contagem['excluidos_no_portal']} (substituídas {contagem['excluidos_status:substituida']}, "
            f"reposições {contagem['excluidos_status:reposicao']})"
            + (f" | status desconhecidos {contagem['entregue_outros']} ({desconhecidos})" if contagem["entregue_outros"] else "")
            + f" | não interpretados {contagem['nao_interpretados']} | fora da janela {contagem['fora_da_janela']}"
            + (f" | repetidos na grade {contagem['repetidos_na_grade']}" if contagem["repetidos_na_grade"] else "")
            + ".",
            job_id=job_id)
        # legenda do portal (indicadores da Agenda) para a conferência — informativo, nunca derruba o job
        try:
            indicadores = _indicadores(sess, data_inicio, data_fim)
        except Exception as e:
            scraper.log(f"[Evoluir] Indicadores do portal indisponíveis ({type(e).__name__}: {str(e)[:120]}).",
                        level="WARN", job_id=job_id)
        if indicadores:
            msg, divergem = _conferencia_indicadores(indicadores, contagem)
            scraper.log(msg, level="WARN" if divergem else "INFO", job_id=job_id)

    for a in agendamentos:
        a.pop("agenda_id", None)  # UUID da grade é interno: a identidade do hub é a chave composta
    return {"agendamentos": agendamentos,
            "excluidos": excluidos,  # substituídas/reposições/canceladas: o hub marca Excluído o que já existir
            "janela": {"data_inicio": data_inicio, "data_fim": data_fim},
            "contagem": dict(contagem),
            "indicadores": indicadores}


execute = run
