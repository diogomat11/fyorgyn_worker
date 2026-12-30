"""Teste OFFLINE da OP9 V5.1 do worker (op9_sincronizar_agendamentos) — sem rede.

Uso: python Local_worker/tests/test_op9_evoluir_worker_unit.py   (sai 1 se alguma falha)

Carrega a OP do disco do projeto (a mesma que o worker executa), com um scraper
de mentira cuja sessão devolve HTML do relatório, JSON da grade, os indicadores,
o Pré-Faturamento (gui as) e o detalhe do agendamento.
"""
import importlib.util
import json
import os
import sys
from collections import Counter

RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # raiz do workspace (vive em Local_worker/tests/ → 3 níveis)
OP = os.path.join(RAIZ, "Local_worker", "Worker", "100-evoluir", "op", "op9_sincronizar_agendamentos.py")
spec = importlib.util.spec_from_file_location("op9_under_test", OP)
op9 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(op9)

falhas = []


def check(nome, cond, detalhe=""):
    print(("  OK   " if cond else "  FAIL ") + nome + (f" — {detalhe}" if detalhe else ""))
    if not cond:
        falhas.append(nome)


# ── 1. _parse_data_hora: formatos que a grade pode devolver ───────────────────────────
print("== _parse_data_hora ==")
D = op9._parse_data_hora
casos = [
    ({"data": "2026-12-14", "hora": "07:20:00"}, "2026-12-14 07:20", "data + hora (HH:MM:SS)"),
    ({"data": "2026-12-14", "hora": "7:20"}, "2026-12-14 07:20", "hora sem zero"),
    ({"data": "2026-12-14", "hora": "07:20"}, "2026-12-14 07:20", "hora HH:MM"),
    ({"data": "2026-12-14T07:20:00"}, "2026-12-14 07:20", "ISO local sem hora"),
    ({"data": "2026-12-14 07:20:00"}, "2026-12-14 07:20", "espaço, sem hora"),
    ({"data": "14/12/2026", "hora": "07:20:00"}, "2026-12-14 07:20", "data BR"),
    ({"data": "2026-12-14T10:20:00.000Z", "hora": "07:20:00"}, "2026-12-14 07:20", "UTC + hora local"),
    ({"data": "2026-12-14T10:20:00.000Z"}, "2026-12-14 07:20", "UTC sem hora → converte"),
    ({"data": "2026-12-15T02:30:00.000Z"}, "2026-12-14 23:30", "UTC madrugada → dia anterior"),
    ({"data": "2026-12-14T07:20:00-03:00"}, "2026-12-14 07:20", "ISO com offset local"),
    ({"data": "2026-12-14"}, "2026-12-14 00:00", "só data"),
]
for item, esp, nome in casos:
    dt = D(item)
    check(f"data/hora: {nome}", dt is not None and dt.strftime("%Y-%m-%d %H:%M") == esp, f"veio {dt}")
check("data/hora: lixo → None", D({"data": "amanhã", "hora": "x"}) is None)
check("data/hora: vazio → None", D({}) is None)

# ── 2. _combinar: a grade é a fonte; o relatório só empresta o plano ──────────────────
print("\n== _combinar ==")
INI, FIM = "2026-12-14", "2026-12-18"
rel = [
    # relatório diz 'Nova' mas a grade já diz 'confirmada': vale a grade
    {"nome_paciente": "Maria da Silva", "data": "2026-12-18 08:00:00", "sala": "Sala 8B",
     "nome_profissional": "Ana Souza", "nome_plano_saude": "Bradesco Convencional", "status": "Nova"},
    {"nome_paciente": "João Pereira", "data": "2026-12-17 09:00:00", "sala": "Sala 8A",
     "nome_profissional": "Bia Lima", "nome_plano_saude": "Ipasgo", "status": "Reposicao"},
    # a grade mudou a sala/profissional deste: casa só por (paciente, horário) quando é 1×1
    {"nome_paciente": "Nina Alves", "data": "2026-12-16 11:00:00", "sala": "Sala 5",
     "nome_profissional": "Prof P", "nome_plano_saude": "Plano Y", "status": "Nova"},
]
grade = [
    {"id": "u1", "data": "2026-12-18", "hora": "08:00:00", "status": "confirmada",
     "nome_paciente": "  MARIA   DA SILVA ", "nome_profissional": "Ana Souza", "sala": "Sala 8B"},
    {"id": "u2", "data": "2026-12-17", "hora": "09:00:00", "status": "reposicao", "nome_paciente": "João Pereira",
     "nome_profissional": "Bia Lima", "sala": "Sala 8A"},
    {"id": "u3", "data": "2026-12-17", "hora": "10:00:00", "status": "concluida", "nome_paciente": "Carlos Dias",
     "nome_profissional": "Bia Lima", "sala": "TO"},
    # atendimento PARALELO do mesmo paciente no mesmo horário (sala/profissional diferentes): entra
    {"id": "u3b", "data": "2026-12-17", "hora": "10:00:00", "status": "nova", "nome_paciente": "Carlos Dias",
     "nome_profissional": "Davi Rai", "sala": "Sala 1"},
    {"id": "u4", "data": "2026-12-16", "hora": "07:20:00", "status": "concluida", "nome_paciente": "Dana Reis",
     "nome_profissional": "Cleo Mars", "sala": "Sala 9B"},
    {"id": "u5", "data": "2026-12-14", "hora": "13:20:00", "status": "confirmada", "nome_paciente": "Eva Nunes",
     "nome_profissional": "Cleo Mars", "sala": "Sala 13", "sala_id": "sala-uuid-13"},
    {"id": "u6", "data": "2026-12-15", "hora": "14:40:00", "status": "falta", "nome_paciente": "Fabio Luz",
     "nome_profissional": "Davi Rai", "sala": None, "sala_id": "sala-uuid-2"},
    {"id": "u7", "data": "2026-12-16", "hora": "15:00:00", "status": "Cancelado", "nome_paciente": "Gina Paz",
     "nome_profissional": "Davi Rai", "sala": "Sala 1"},
    {"id": "u7b", "data": "2026-12-17", "hora": "16:00:00", "status": "substituida", "nome_paciente": "Ivo Reis",
     "nome_profissional": "Davi Rai", "sala": "Sala 3"},
    {"id": "u7c", "data": "2026-12-15", "hora": "09:00:00", "status": "preconfirmada", "nome_paciente": "Lia Paz",
     "nome_profissional": "Davi Rai", "sala": "Sala 3"},
    {"id": "n1", "data": "2026-12-16", "hora": "11:00:00", "status": "concluida", "nome_paciente": "Nina Alves",
     "nome_profissional": "Prof Q", "sala": "Sala 6"},
    # mesma chave completa duas vezes: fica o status mais avançado
    {"id": "d1", "data": "2026-12-15", "hora": "08:00:00", "status": "falta", "nome_paciente": "Rui Sol",
     "nome_profissional": "Bia Lima", "sala": "TO"},
    {"id": "d2", "data": "2026-12-15", "hora": "08:00:00", "status": "concluida", "nome_paciente": "Rui Sol",
     "nome_profissional": "Bia Lima", "sala": "TO"},
    # não entram
    {"id": "u8", "data": "2026-12-19", "hora": "08:00:00", "status": "Concluído", "nome_paciente": "Hugo Souza",
     "nome_profissional": "Davi Rai", "sala": "Sala 1"},                                   # fora da janela
    {"id": "u9", "data": None, "hora": None, "status": "Nova", "nome_paciente": "Sem Data",
     "nome_profissional": "Davi Rai", "sala": "Sala 1"},                                   # não interpretável
    "lista-solta",                                                                            # não é dict
]
ags, exc, cont = op9._combinar(rel, grade, INI, FIM)
por = {(a["nome_paciente"], a["data"][:16], a["sala"]): a for a in ags}

check("9 vivos (1×1 com o relatório 2 + só da grade 7)", len(ags) == 9, f"veio {len(ags)}")
a = por[("Maria da Silva", "2026-12-18 08:00", "Sala 8B")]
check("relatório 'Nova' × grade 'confirmada' → status DA GRADE, com o plano do relatório",
      a["status"] == "confirmada" and a["nome_plano_saude"] == "Bradesco Convencional" and a.get("confirmed_at") == "portal",
      str(a))
check("texto é o do relatório (chave do hub continua a mesma) e sem acento/caixa da grade",
      a["nome_paciente"] == "Maria da Silva" and a["nome_profissional"] == "Ana Souza")
a = por[("Nina Alves", "2026-12-16 11:00", "Sala 5")]
check("sala/profissional mudaram: casa 1×1 por (paciente, horário), texto e plano do relatório",
      a["sala"] == "Sala 5" and a["nome_profissional"] == "Prof P" and a["nome_plano_saude"] == "Plano Y"
      and a["status"] == "concluida", str(a))
a = por[("Carlos Dias", "2026-12-17 10:00", "Sala 1")]
check("atendimento paralelo (mesmo paciente/horário, outra sala) NÃO é descartado",
      a["status"] == "nova" and a["nome_plano_saude"] is None and a.get("confirmed_at") is None, str(a))
a = por[("Rui Sol", "2026-12-15 08:00", "TO")]
check("mesma chave completa com falta + concluida → fica a concluída (e o UUID é o do item que ficou)",
      a["status"] == "concluida" and a["agenda_id"] == "d2", str(a))
check("'concluida' sem plano entra sem plano (hub fecha convênio pela carteirinha)",
      por[("Dana Reis", "2026-12-16 07:20", "Sala 9B")]["nome_plano_saude"] is None)
check("'confirmada' vem marcada p/ qualquer consumer do hub",
      por[("Eva Nunes", "2026-12-14 13:20", "Sala 13")].get("confirmed_at") == "portal")
check("'preconfirmada' entra (hub: A Confirmar)", por[("Lia Paz", "2026-12-15 09:00", "Sala 3")]["status"] == "preconfirmada")
check("item sem `id` (o hub usa a chave composta); o UUID da grade vai em agenda_id",
      all("id" not in a and a["agenda_id"] for a in ags), str([a.get("agenda_id") for a in ags]))
check("sala: nome quando existe, senão sala_id",
      por[("Fabio Luz", "2026-12-15 14:40", "sala-uuid-2")]["sala"] == "sala-uuid-2"
      and por[("Eva Nunes", "2026-12-14 13:20", "Sala 13")]["sala"] == "Sala 13")


def _status_hub_ANTIGO(it):  # réplica do consumer anterior ao fix (guias_sync_service)
    st = str(it.get("status") or "").lower()
    if "falta" in st:
        return "Falta"
    if st in ("concluida", "realizada") or it.get("confirmed_at"):
        return "Confirmado"
    return "A Confirmar"


def _status_hub(it):  # réplica do consumer atual
    st = op9._norm(it.get("status")).lower()
    if "falta" in st:
        return "Falta"
    if "conclu" in st:
        return "Confirmado"
    if st in ("realizada", "realizado") or st.startswith("confirmad") or it.get("confirmed_at"):
        return "Confirmado"
    return "A Confirmar"


st_hub = sorted(_status_hub(a) for a in ags)
check("mapeamento no hub = legenda: A Confirmar 2 (nova + pré), Confirmado 6 (2 confirmadas + 4 evoluídas), Falta 1",
      st_hub == ["A Confirmar", "A Confirmar", "Confirmado", "Confirmado", "Confirmado", "Confirmado",
                 "Confirmado", "Confirmado", "Falta"], str(st_hub))
st_antigo = sorted(_status_hub_ANTIGO(a) for a in ags)
check("consumer ANTIGO do hub também grava Confirmado para confirmados/evoluídos",
      st_antigo == st_hub, str(st_antigo))

check("descartados vão separado em `excluidos` (reposição, cancelada, substituída)",
      sorted((op9._norm(e["status"]), e["data"][:16]) for e in exc)
      == [("CANCELADO", "2026-12-16 15:00"), ("REPOSICAO", "2026-12-17 09:00"), ("SUBSTITUIDA", "2026-12-17 16:00")],
      str(exc))
check("nenhum descartado entre os vivos",
      all(not op9._eh_descartado(op9._norm(a["status"])) for a in ags))

esp = {"relatorio": 3, "grade_na_janela": 13,
       # contagem crua da grade (o que os indicadores do portal contam)
       "portal_agendados": 1, "portal_preconfirmados": 1, "portal_confirmados": 2, "portal_evolucoes": 4,
       "portal_faltas": 2, "portal_outros": 0,
       # o que vai ao hub (1 linha por chave completa: a falta repetida saiu)
       "entregue_agendados": 1, "entregue_preconfirmados": 1, "entregue_confirmados": 2, "entregue_evolucoes": 4,
       "entregue_faltas": 1, "entregue_outros": 0,
       "excluidos_no_portal": 3, "excluidos_status:reposicao": 1, "excluidos_status:cancelado": 1,
       "excluidos_status:substituida": 1, "com_plano_do_relatorio": 2, "repetidos_na_grade": 1,
       "fora_da_janela": 1, "nao_interpretados": 2}
check("contagem: crua da grade × entregue ao hub",
      all(cont[k] == v for k, v in esp.items()), {k: (cont[k], esp[k]) for k in esp if cont[k] != esp[k]})
check("contagem é JSON-serializável", json.dumps(dict(cont)) is not None)

ind_portal = {"qtdeagendados": 1, "qtdepreconfirmados": 1, "qtdeconfirmados": 2, "qtdeevolucoes": 4,
              "qtdesubstituicoes": 1, "qtdefaltas": 1, "qtdereposicoes": 1, "lista": [1, 2], "texto": "x"}
msg, diverge = op9._conferencia_indicadores(ind_portal, cont)
check("conferência: indicadores = contagem → batem (sem WARN)",
      not diverge and "batem" in msg and "agendados (nova) 1×1" in msg and "faltas 1×1" in msg, msg)
msg, diverge = op9._conferencia_indicadores({**ind_portal, "qtdeagendados": 2}, cont)
check("conferência: portal diferente do entregue → DIVERGEM", diverge and "DIVERGEM" in msg and "agendados (nova) 2×1" in msg, msg)
msg, diverge = op9._conferencia_indicadores({"qtdefaltas": 1}, cont)
check("conferência: indicador ausente não é comparado", not diverge and "faltas 1×1" in msg and "agendados" not in msg, msg)


# ── dublês de sessão HTTP ───────────────────────────────────────────────────────────────
class Resp:
    def __init__(self, status=200, text="", url="https://x/painel/relatorios/agendamentos", js=None):
        self.status_code, self.text, self.url, self._js = status, text, url, js

    def json(self):
        if self._js is None:
            raise ValueError("no json")
        return self._js


class Sessao:
    def __init__(self, respostas, token=True):
        self.headers = {"Authorization": "Bearer abc"} if token else {}
        self.respostas, self.chamadas = respostas, []

    def get(self, url, timeout=None, params=None):
        self.chamadas.append((url, params))
        if url not in self.respostas:
            # padrões: Pré-Faturamento vazio (ninguém com guia) e detalhe ausente (HTTP 404)
            if url == op9.GUIAS_URL:
                return Resp(200, text='<title>Evoluir - Pré-Faturamento</title>'
                                      '<table><thead></thead><tbody></tbody></table>', url=url)
            return Resp(404, text="não encontrado", url=url)
        r = self.respostas[url]
        return r(params) if callable(r) else r


class Scraper:
    def __init__(self, sess):
        self.session, self.logs = sess, []

    def log(self, msg, level="INFO", job_id=None):
        self.logs.append((level, msg))


# ── 2b. guias: Pré-Faturamento (relatório) + detalhe para o que ficou de fora ───────────
print("\n== _guias_do_relatorio / _guias_do_portal (v5.1) ==")
U1, U2, U3, U4, U5 = ("382e260f-4021-45d7-8010-7f7b924279b5", "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                      "11111111-2222-3333-4444-555555555555", "66666666-7777-8888-9999-000000000000",
                      "77777777-8888-9999-aaaa-bbbbbbbbbbbb")


def html_guia(uuid, guia, item_id=""):
    """Uma linha do Pré-Faturamento = um ITEM de procedimento do agendamento `uuid`."""
    return (f'<tr data-exige-guia-unica="0" data-plano-nome="IPASGO"><td></td>'
            f'<td>Paciente Qualquer</td><td>Ipasgo</td><td>PSICOLOGIA</td>'
            f'<td class="guia-cell editable-guia" data-id="{uuid}" data-item-id="{item_id}">{guia}</td>'
            f'<td class="switch-cell"></td><td class="switch-cell"></td><td class="switch-cell"></td>'
            f'<td>Seg - 14/12/2026 08:00-08:40</td>'
            f'<td class="editable-faturamento-date" data-date="2026-12-14" data-id="{uuid}">14/12/2026</td>'
            f'<td>2</td></tr>')


PAGINA = ('<title>Evoluir - Pré-Faturamento</title><table><thead><tr><th></th><th>Paciente</th><th>Guia</th></tr></thead><tbody>'
          + html_guia(U1.upper(), "2003868127")            # atendimento com 2 procedimentos: 2 linhas (UUID em maiúsculas)
          + html_guia(U1.upper(), "2009999999", "item-2")  #   2ª linha = 2º item, com data-item-id e a sua guia
          + html_guia(U2, "  27498425 &amp; co  ")         # 1 procedimento: espaços e entidade HTML
          + html_guia(U2, "  27498425 &amp; co  ")         #   a mesma linha repetida não duplica o item
          + html_guia("", "2000000001")                    # célula sem data-id: ignorada
          + html_guia(U3, "Em Analise")                    # situação no lugar do número
          + html_guia(U5, "Particular")                    # idem
          + '</tbody></table></html>')
sess = Sessao({op9.GUIAS_URL: Resp(200, text=PAGINA, url=op9.GUIAS_URL)})
por_uuid = op9._guias_do_relatorio(sess, "2026-12-14", "2026-12-14")
check("UUID → itens na ordem do portal (item_id + guia), com o UUID em caixa baixa",
      por_uuid == {
          U1: [{"item_id": "", "numero_guia": "2003868127"}, {"item_id": "item-2", "numero_guia": "2009999999"}],
          U2: [{"item_id": "", "numero_guia": "27498425 & co"}],
          U3: [{"item_id": "", "numero_guia": "Em Analise"}],
          U5: [{"item_id": "", "numero_guia": "Particular"}]}, str(por_uuid))
check("relatório de gui as consultado sem plano_saude_id (com ele o portal devolve 500)",
      [p for u, p in sess.chamadas if u == op9.GUIAS_URL] ==
      [{"paciente_id": "0", "data_inicial": "2026-12-14", "data_final": "2026-12-14"}],
      str(sess.chamadas))
sess = Sessao({op9.GUIAS_URL: Resp(200, text=PAGINA, url=op9.GUIAS_URL)})
op9._guias_do_relatorio(sess, "2026-12-01", "2026-12-20")
fatias_g = [(p["data_inicial"], p["data_final"]) for u, p in sess.chamadas if u == op9.GUIAS_URL]
check("guias em fatias semanais (7+7+6)",
      fatias_g == [("2026-12-01", "2026-12-07"), ("2026-12-08", "2026-12-14"), ("2026-12-15", "2026-12-20")],
      str(fatias_g))
for nome, resp, token in (("HTTP 500", Resp(500, text="erro", url=op9.GUIAS_URL), True),
                          ("página que não é o relatório", Resp(200, text="<html>outra tela</html>", url=op9.GUIAS_URL), True),
                          ("401 sem token", Resp(401, text="token", url=op9.GUIAS_URL), False)):
    try:
        op9._guias_do_relatorio(Sessao({op9.GUIAS_URL: resp}, token=token), "2026-12-14", "2026-12-14")
        check(f"relatório de gui as {nome} → levanta RuntimeError", False, "não levantou")
    except op9.SessaoExpirada:
        check(f"relatório de gui as {nome} → levanta RuntimeError", False, "levantou SessaoExpirada")
    except RuntimeError:
        check(f"relatório de gui as {nome} → levanta RuntimeError", True)
try:
    op9._guias_do_relatorio(Sessao({op9.GUIAS_URL: Resp(401, text="token", url=op9.GUIAS_URL)}), "2026-12-14", "2026-12-14")
    check("401 com token → SessaoExpirada", False, "não levantou")
except op9.SessaoExpirada:
    check("401 com token → SessaoExpirada (login + retry)", True)

_eh = [op9._eh_guia(x) for x in ("2003868127", " 27498425 ", "123456-7", "Em Analise", "EM ANÁLISE", "Particular",
                                 "PARTICULAR", "", None)]
check("é número de guia: dígitos e texto livre sim; 'Em Analise'/'Particular' (com ou sem acento/caixa) e vazio não",
      _eh == [True, True, True, False, False, False, False, False, False], str(_eh))


def item_g(uuid, status):
    return {"nome_paciente": "P", "data": "2026-12-14 08:00:00", "sala": "S", "nome_profissional": "Q",
            "status": status, "agenda_id": uuid}


def detalhe(guia, itens=None):
    js = {"id": "x", "status": "concluida", "numero_guia": guia, "outra": 1}
    if itens is not None:  # atendimento com mais de um procedimento
        js["procedimentos_guias"] = [{"id": i, "numero_guia": g, "nome_snapshot": "Psicologia"} for i, g in itens]
    return Resp(200, url="x", js=js)


RAIZ_DETALHE = op9.DETALHE_URL[:-len("{uuid}")]   # '.../api/agenda/'
check("detalhe de 1 procedimento: (guia, [])",
      op9._guia_do_detalhe(Sessao({op9.DETALHE_URL.format(uuid=U4): detalhe(" 99998888 ")}), U4) == ("99998888", []))
check("detalhe de 2 procedimentos: guia do 1º + um objeto por item em procedimentos_guias",
      op9._guia_do_detalhe(Sessao({op9.DETALHE_URL.format(uuid=U4): detalhe("27553440", [("i1", "27553440"), ("i2", " 27553389 ")])}), U4)
      == ("27553440", [{"item_id": "i1", "numero_guia": "27553440"}, {"item_id": "i2", "numero_guia": "27553389"}]))
check("detalhe ilegível → None", op9._guia_do_detalhe(Sessao({}), U4) is None)

LIMITE, op9.DETALHE_LIMITE = op9.DETALHE_LIMITE, 2  # a partir do 3º item do detalhe fica sem informação
try:
    sess = Sessao({
        op9.GUIAS_URL: Resp(200, text=PAGINA, url=op9.GUIAS_URL),
        op9.DETALHE_URL.format(uuid=U4): detalhe(" 99998888 "),  # concluído fora do relatório → detalhe
        op9.DETALHE_URL.format(uuid="m-1"): detalhe("27553440", [("", "27553440"), ("i2", "Em Analise")]),  # multi fora do relatório
        op9.DETALHE_URL.format(uuid="err-1"): Resp(500, text="erro", url="x"),
    })
    ags_g = [item_g(U1, "concluida"),        # no relatório, com 2 procedimentos
             item_g(U2, "confirmada"),       # no relatório, 1 procedimento
             item_g(U3, "concluida"),        # 'Em Analise' → sem número de guia
             item_g(U5, "concluida"),        # 'Particular' → sem guia
             item_g(U4, "Concluído"),        # fora do relatório → detalhe (1º do limite)
             item_g("m-1", "concluida"),     # fora do relatório → detalhe, 2 itens (2º do limite)
             item_g("err-1", "confirmada"),  # detalhe HTTP 500 → nem consulta (3º: fora do limite)
             item_g("além-2", "confirmada"), # idem
             item_g(None, "concluida"),      # sem UUID → sem informação (não chama detalhe)
             item_g("n-1", "nova"),          # nova → sem guia, sem consultar nada
             item_g("f-1", "Falta"),         # falta → sem guia
             item_g("p-1", "preconfirmada")]  # pré-confirmada → sem guia
    cont = Counter()
    op9._guias_do_portal(sess, "2026-12-14", "2026-12-14", ags_g, cont)
    guias = [(a["status"], a.get("numero_guia", "«sem chave»"), a.get("guias_itens", "—")) for a in ags_g]
    check("guia por item: relatório / sem número / detalhe / sem informação / sem guia",
          guias == [("concluida", "2003868127", [{"item_id": "", "numero_guia": "2003868127"},
                                                 {"item_id": "item-2", "numero_guia": "2009999999"}]),
                    ("confirmada", "27498425 & co", "—"),
                    ("concluida", "", "—"), ("concluida", "", "—"),
                    ("Concluído", "99998888", "—"),
                    ("concluida", "27553440", [{"item_id": "", "numero_guia": "27553440"},
                                               {"item_id": "i2", "numero_guia": "Em Analise"}]),
                    ("confirmada", "«sem chave»", "—"), ("confirmada", "«sem chave»", "—"),
                    ("concluida", "«sem chave»", "—"),
                    ("nova", "", "—"), ("Falta", "", "—"), ("preconfirmada", "", "—")], str(guias))
    check("agenda_id (UUID da grade) não fica no item", all("agenda_id" not in a for a in ags_g))
    check("guias_itens só quando há mais de um procedimento",
          all("guias_itens" in a for a in (ags_g[0], ags_g[5]))
          and all("guias_itens" not in a for k, a in enumerate(ags_g) if k not in (0, 5)))
    detalhes = sorted(u[len(RAIZ_DETALHE):] for u, p in sess.chamadas if u.startswith(RAIZ_DETALHE))
    check("detalhe só para quem está fora do relatório, até DETALHE_LIMITE (U4 e m-1)",
          detalhes == sorted(["m-1", U4]), str(detalhes))
    check("contagem de gui as",
          (cont["guia_no_relatorio"], cont["guia_no_detalhe"], cont["sem_guia"], cont["guia_em_analise"],
           cont["guia_particular"], cont["guia_sem_informacao"], cont["guia_detalhe_falhou"],
           cont["guia_com_varios_procedimentos"]) == (2, 2, 3, 1, 1, 3, 0, 2), str(dict(cont)))

    # relatório de gui as fora do ar: tudo que pode ter guia cai no detalhe (até o limite), o resto segue
    class Sessao500(Sessao):
        def get(self, url, timeout=None, params=None):
            if url == op9.GUIAS_URL:
                self.chamadas.append((url, params))
                return Resp(500, text="fora do ar", url=url)
            return super().get(url, timeout, params)
    sess = Sessao500({op9.DETALHE_URL.format(uuid=U1): detalhe("2003868127"),
                      op9.DETALHE_URL.format(uuid=U4): detalhe(None)})
    ags_g = [item_g(U1, "concluida"), item_g(U4, "confirmada"), item_g("n-1", "nova")]
    cont = Counter()
    op9._guias_do_portal(sess, "2026-12-14", "2026-12-14", ags_g, cont)
    check("relatório fora do ar → detalhe cobre (com guia / sem guia), nova sem guia; o job segue",
          [a.get("numero_guia", "«sem chave»") for a in ags_g] == ["2003868127", "", ""]
          and cont["guia_relatorio_indisponivel"] == 1 and "fora do ar" in cont["_guia_relatorio_erro"]
          and cont["guia_com_varios_procedimentos"] == 0,
          str(dict(cont)))
    try:
        op9._guias_do_portal(Sessao({op9.GUIAS_URL: Resp(401, text="t", url=op9.GUIAS_URL)}), "2026-12-14",
                             "2026-12-14", [item_g(U1, "concluida")], Counter())
        check("401 no relatório de gui as → SessaoExpirada", False, "não levantou")
    except op9.SessaoExpirada:
        check("401 no relatório de gui as → SessaoExpirada (login + retry)", True)
finally:
    op9.DETALHE_LIMITE = LIMITE


# ── 3. run(): scraper de mentira ────────────────────────────────────────────────────────
def html_relatorio(linhas):
    trs = "".join(
        f"<tr><td>{n}</td><td>{d}</td><td>{s}</td><td>{p}</td><td>{pl}</td><td>{st}</td></tr>"
        for n, d, s, p, pl, st in linhas)
    return f"<html><table><thead><tr><th>Paciente</th></tr></thead><tbody>{trs}</tbody></table></html>"


LISTA = op9.LISTAGEM_URL
IND = op9.INDICADORES_URL
UMA = [("Maria da Silva", "18/12/2026 08:00", "Sala 8B", "Ana Souza", "Ipasgo", "Nova")]
IND_UMA = Resp(200, url=IND, js={"qtdeagendados": 0, "qtdeconfirmados": 1, "qtdeevolucoes": 0, "qtdefaltas": 0})


def grade_dia(params):
    ini = params["data_inicial"]
    return Resp(200, url=LISTA, js=[
        {"id": f"g-{ini}", "data": ini, "hora": "07:20:00", "status": "concluida",
         "nome_paciente": "Paciente Grade", "nome_profissional": "Prof", "sala": "Sala 1"}])


# ── 2c. planos pelo detalhe guiado pelo hub (V5.2b): o hub manda id_externo = CHAVE COMPOSTA ──
print("\n== _planos_do_detalhe: hub manda id_externo (chave composta), não UUID ==")


def _it(nome, data, sala, prof, uuid, plano=None, status="concluida"):
    return {"nome_paciente": nome, "data": data, "sala": sala, "nome_profissional": prof,
            "status": status, "agenda_id": uuid, "nome_plano_saude": plano}


def _chave_hub(a):
    # a fórmula do _chave_de do guias_sync_service: concatenação crua dos campos do payload
    return "|".join(str(a.get(k) or "") for k in ("nome_paciente", "data", "sala", "nome_profissional"))


D_URL = op9.DETALHE_URL.format
M1 = _it("Maria da Silva", "2026-12-18 08:00:00", "Sala 8B", "Ana Souza", "m-1")
M2 = _it("João Pereira", "2026-12-17 09:00:00", "Sala 8A", "Bia Lima", "m-2")
M3 = _it("Com Plano", "2026-12-16 07:00:00", "Sala 2", "Ana Souza", "m-3", plano="Ipasgo")

sess = Sessao({
    D_URL(uuid="m-1"): Resp(200, url="d", js={"nome_plano_saude": "Ipasgo", "plano_saude_id": "p-6"}),
    D_URL(uuid="m-2"): Resp(200, url="d", js={"nome_plano_saude": "Bradesco Especial", "plano_saude_id": "p-1"}),
})
cont = Counter()
a1, a2, a3 = dict(M1), dict(M2), dict(M3)
# o hub manda id_externo = chave composta (o 2º com caixa/acento de um texto antigo gravado)
pend = [_chave_hub(M1), "joão pereira|2026-12-17 09:00:00|sala 8a|bia lima"]
op9._planos_do_detalhe(sess, [a1, a2, a3], cont, prioridade_ids=pend)
chamadas = {u for u, _ in sess.chamadas}
check("casa 2 de 2 pela chave composta (norm cobre texto antigo: caixa/acento)",
      cont.get("plano_detalhe_ids_casados") == 2, str(dict(cont)))
check("conta os recebidos do hub", cont.get("plano_detalhe_ids_recebidos") == 2)
check("plano preenchido nos casados (detalhe lido pelo agenda_id)",
      a1["nome_plano_saude"] == "Ipasgo" and a1.get("plano_saude_id") == "p-6"
      and a2["nome_plano_saude"] == "Bradesco Especial")
check("sem plano na grade conta 2 (o item com plano fica fora)", cont.get("plano_sem_plano_na_grade") == 2)
check("nenhum detalhe além dos casados", chamadas == {D_URL(uuid="m-1"), D_URL(uuid="m-2")}, str(chamadas))
check("preenchidos/erro no contador", cont.get("plano_no_detalhe") == 2 and cont.get("plano_detalhe_erro") == 0)

# regressão do bug original: lista com UUID não casa (o hub não guarda UUID — D-E1)
cont = Counter()
sess = Sessao({})
op9._planos_do_detalhe(sess, [dict(M1)], cont, prioridade_ids=["m-1"])
check("lista com UUID não casa nada e nada é lido",
      cont.get("plano_detalhe_ids_casados") == 0 and not sess.chamadas, str(dict(cont)))

# lista vazia: o hub diz que nada está pendente
cont = Counter()
sess = Sessao({})
op9._planos_do_detalhe(sess, [dict(M1)], cont, prioridade_ids=[])
check("lista vazia: nada lido", cont.get("plano_detalhe_ids_recebidos") == 0 and not sess.chamadas)

# sem lista: todos os sem plano (comportamento V5.2 original)
cont = Counter()
a = dict(M1)
sess = Sessao({D_URL(uuid="m-1"): Resp(200, url="d", js={"nome_plano_saude": "Ipasgo"})})
op9._planos_do_detalhe(sess, [a, dict(M3)], cont, prioridade_ids=None)
check("sem lista: lê o que está sem plano", cont.get("plano_no_detalhe") == 1 and a["nome_plano_saude"] == "Ipasgo")

# limite por job: só os primeiros PLANO_DETALHE_LIMITE (por data), o resto fica
_limite_velho = op9.PLANO_DETALHE_LIMITE
op9.PLANO_DETALHE_LIMITE = 1
try:
    cont = Counter()
    sess = Sessao({D_URL(uuid="m-2"): Resp(200, url="d", js={"nome_plano_saude": "Bradesco Especial"}),
                   D_URL(uuid="m-1"): Resp(200, url="d", js={"nome_plano_saude": "Ipasgo"})})
    a1, a2 = dict(M1), dict(M2)
    op9._planos_do_detalhe(sess, [a1, a2], cont, prioridade_ids=None)
    check("limite por job: 1 lido (o de data mais antiga), 1 fica para o próximo sync",
          cont.get("plano_no_detalhe") == 1 and cont.get("plano_limite") == 1
          and a2["nome_plano_saude"] == "Bradesco Especial" and not a1.get("nome_plano_saude"))
finally:
    op9.PLANO_DETALHE_LIMITE = _limite_velho

# detalhe 401 com token → SessaoExpirada (login + retry)
sess401 = Sessao({D_URL(uuid="m-1"): Resp(401, text="token", url="d")})
try:
    op9._planos_do_detalhe(sess401, [dict(M1)], Counter(), prioridade_ids=None)
    check("detalhe 401 com token → SessaoExpirada", False, "não levantou")
except op9.SessaoExpirada as e:
    check("detalhe 401 com token → SessaoExpirada (login + retry)", isinstance(e, ConnectionError))


print("\n== run(): fluxo normal ==")
sess = Sessao({
    op9.RELATORIO_URL: Resp(200, html_relatorio(UMA)),
    LISTA: lambda p: Resp(200, url=LISTA, js=[
        # a grade é a fonte: a linha do relatório que NÃO está na grade não vira agendamento
        {"id": "m1", "data": "2026-12-18", "hora": "08:00:00", "status": "confirmada",
         "nome_paciente": "Maria da Silva", "nome_profissional": "Ana Souza", "sala": "Sala 8B"}]),
    op9.DETALHE_URL.format(uuid="m1"): detalhe("27498425"),   # fora do Pré-Faturamento vazio → detalhe
    IND: IND_UMA,
})
scr = Scraper(sess)
res = op9.run(scr, {"job_id": 1, "data_inicio": "2026-12-14", "data_fim": "2026-12-18"})
check("envelope: agendamentos + excluidos + janela + contagem + indicadores",
      set(res) == {"agendamentos", "excluidos", "janela", "contagem", "indicadores"}, str(set(res)))
check("só o que está na grade (1), com o plano do relatório e status da grade",
      len(res["agendamentos"]) == 1 and res["agendamentos"][0]["status"] == "confirmada"
      and res["agendamentos"][0]["nome_plano_saude"] == "Ipasgo", str(res["agendamentos"]))
check("item leva a guia do portal (aqui do detalhe) e não vaza o UUID da grade",
      res["agendamentos"][0].get("numero_guia") == "27498425" and "agenda_id" not in res["agendamentos"][0],
      str(res["agendamentos"][0]))
check("janela devolvida igual à do job", res["janela"] == {"data_inicio": "2026-12-14", "data_fim": "2026-12-18"})
chamadas_grade = [p for u, p in sess.chamadas if u == LISTA]
check("grade consultada com data_inicial/data_final/plano_saude_id=Todas",
      chamadas_grade == [{"data_inicial": "2026-12-14", "data_final": "2026-12-18", "plano_saude_id": "Todas"}],
      str(chamadas_grade))
check("Pré-Faturamento consultado na mesma janela, por fatia semanal",
      [p for u, p in sess.chamadas if u == op9.GUIAS_URL] ==
      [{"paciente_id": "0", "data_inicial": "2026-12-14", "data_final": "2026-12-18"}],
      str([p for u, p in sess.chamadas if u == op9.GUIAS_URL]))
check("indicadores consultados com dataInicial/dataFinal da janela",
      [p for u, p in sess.chamadas if u == IND] == [{"dataInicial": "2026-12-14", "dataFinal": "2026-12-18"}],
      str(sess.chamadas))
check("indicadores vão no payload (só escalares)", res["indicadores"] == IND_UMA._js, str(res["indicadores"]))
check("log do que foi entregue ao hub",
      any("Entregue ao hub: a confirmar 0 (nova 0, pré-confirmada 0) | confirmados 1 | já evoluídos 0 | faltas 0 | "
          "com plano do relatório 1" in m for _, m in scr.logs), str([m[:140] for _, m in scr.logs]))
check("log das gui as do portal (relatório + detalhe)",
      any("Guias do portal (Pré-Faturamento + detalhe): 1 com guia (relatório 0, detalhe 1) | 0 sem guia | "
          "0 sem informação." in m for _, m in scr.logs), str([m[:150] for _, m in scr.logs]))
check("log da conferência com o portal (batem)",
      any("Indicadores do portal × entregue ao hub" in m and "batem" in m for _, m in scr.logs))
check("sem WARN no fluxo normal", not any(l == "WARN" for l, _ in scr.logs), str(scr.logs))

print("\n== run(): guia pelo Pré-Faturamento (relatório) ==")
sess = Sessao({
    op9.RELATORIO_URL: Resp(200, html_relatorio(UMA)),
    LISTA: lambda p: Resp(200, url=LISTA, js=[
        {"id": U1, "data": "2026-12-18", "hora": "08:00:00", "status": "concluida",
         "nome_paciente": "Maria da Silva", "nome_profissional": "Ana Souza", "sala": "Sala 8B"},
        {"id": "n2", "data": "2026-12-18", "hora": "09:00:00", "status": "nova",
         "nome_paciente": "Nova Sem Guia", "nome_profissional": "Bia", "sala": "Sala 1"}]),
    op9.GUIAS_URL: Resp(200, text=PAGINA, url=op9.GUIAS_URL),   # data-id em maiúsculas = U1
    IND: IND_UMA,
})
scr = Scraper(sess)
res = op9.run(scr, {"job_id": 9, "data_inicio": "2026-12-14", "data_fim": "2026-12-18"})
por_nome = {a["nome_paciente"]: a for a in res["agendamentos"]}
check("quem está no Pré-Faturamento sai com a guia do relatório; nova sai com '' (sem guia)",
      por_nome["Maria da Silva"].get("numero_guia") == "2003868127" and por_nome["Nova Sem Guia"].get("numero_guia") == "",
      str({k: v.get("numero_guia", "«sem chave»") for k, v in por_nome.items()}))
check("detalhe só para o item sem plano (V5.2); os cobertos pelo relatório não são consultados",
      [u for u, _ in sess.chamadas if u.startswith(RAIZ_DETALHE)] == [op9.DETALHE_URL.format(uuid="n2")],
      str([u[-40:] for u, p in sess.chamadas]))
check("atendimento com 2 procedimentos: numero_guia = 1ª guia + guias_itens com os 2 itens",
      por_nome["Maria da Silva"].get("numero_guia") == "2003868127"
      and por_nome["Maria da Silva"].get("guias_itens") == [{"item_id": "", "numero_guia": "2003868127"},
                                                           {"item_id": "item-2", "numero_guia": "2009999999"}]
      and "guias_itens" not in por_nome["Nova Sem Guia"],
      str({k: (v.get("numero_guia"), v.get("guias_itens")) for k, v in por_nome.items()}))
check("log das gui as: 1 com guia (relatório 1, detalhe 0) | 1 sem guia | 1 atendimento com mais de um procedimento",
      any("1 com guia (relatório 1, detalhe 0) | 1 sem guia | 0 sem informação | 1 atendimentos com mais de um "
          "procedimento (uma guia por item: fica a 1ª; itens em guias_itens)" in m for _, m in scr.logs),
      str([m[:200] for _, m in scr.logs]))

print("\n== run(): portal diverge do entregue → WARN ==")
sess = Sessao({op9.RELATORIO_URL: Resp(200, html_relatorio(UMA)), LISTA: grade_dia,
               IND: Resp(200, url=IND, js={"qtdeagendados": 5, "qtdeconfirmados": 0, "qtdeevolucoes": 0, "qtdefaltas": 0})})
scr = Scraper(sess)
res = op9.run(scr, {"job_id": 9, "data_inicio": "2026-12-14", "data_fim": "2026-12-18"})
check("divergência vira WARN e o job segue",
      any(l == "WARN" and "DIVERGEM" in m and "agendados (nova) 5×0" in m for l, m in scr.logs)
      and len(res["agendamentos"]) == 1, str(scr.logs))

print("\n== run(): indicadores com HTTP 500 → só WARN, o job segue ==")
sess = Sessao({op9.RELATORIO_URL: Resp(200, html_relatorio(UMA)), LISTA: grade_dia,
               IND: Resp(500, text="erro", url=IND)})
scr = Scraper(sess)
res = op9.run(scr, {"job_id": 10, "data_inicio": "2026-12-14", "data_fim": "2026-12-18"})
check("indicadores None + WARN", res["indicadores"] is None
      and any(l == "WARN" and "Indicadores do portal indisponíveis" in m for l, m in scr.logs))

print("\n== run(): Pré-Faturamento com HTTP 500 → cai no detalhe (até o limite) e segue ==")
sess = Sessao({op9.RELATORIO_URL: Resp(200, html_relatorio(UMA)), LISTA: grade_dia,
               op9.GUIAS_URL: Resp(500, text="fora do ar", url=op9.GUIAS_URL), IND: IND_UMA})
scr = Scraper(sess)
res = op9.run(scr, {"job_id": 12, "data_inicio": "2026-12-14", "data_fim": "2026-12-18"})
check("relatório de gui as fora do ar → WARN no log, item sem informação de guia, job segue",
      any(l == "WARN" and "Relatório de gui as fora do ar" in m and "fora do ar" in m for l, m in scr.logs)
      and all("numero_guia" not in a for a in res["agendamentos"]) and len(res["agendamentos"]) == 1,
      str([m[:160] for l, m in scr.logs]))

print("\n== run(): janela de 20 dias → fatias semanais ==")
sess = Sessao({op9.RELATORIO_URL: Resp(200, html_relatorio(UMA)), LISTA: grade_dia, IND: IND_UMA})
scr = Scraper(sess)
res = op9.run(scr, {"job_id": 2, "data_inicio": "2026-12-01", "data_fim": "2026-12-20"})
fatias = [p for u, p in sess.chamadas if u == LISTA]
check("3 chamadas à grade (7+7+6 dias)",
      [(p["data_inicial"], p["data_final"]) for p in fatias] ==
      [("2026-12-01", "2026-12-07"), ("2026-12-08", "2026-12-14"), ("2026-12-15", "2026-12-20")], str(fatias))
check("log do que foi entregue traz as contagens das 3 fatias (a linha do relatório fora da grade não conta)",
      any("confirmados 0 | já evoluídos 3 | faltas 0 | com plano do relatório 0" in m for _, m in scr.logs),
      str([m[:120] for _, m in scr.logs]))

print("\n== run(): grade com HTTP 500 → cai no relatório-only (aberto, sem exclusão) ==")
DOIS = UMA + [("João Pereira", "17/12/2026 09:00", "Sala 8A", "Bia Lima", "Ipasgo", "Reposicao")]
sess = Sessao({op9.RELATORIO_URL: Resp(200, html_relatorio(DOIS)),
               LISTA: Resp(500, text="erro interno", url=LISTA)})
scr = Scraper(sess)
res = op9.run(scr, {"job_id": 3, "data_inicio": "2026-12-14", "data_fim": "2026-12-18"})
check("devolve só o relatório em aberto (1 item) e a reposição em excluidos",
      len(res["agendamentos"]) == 1 and len(res["excluidos"]) == 1 and res["contagem"].get("grade") is None
      and res["indicadores"] is None, str(res["contagem"]))
check("fallback não traz informação de guia (item sem a chave numero_guia)",
      all("numero_guia" not in a for a in res["agendamentos"]))
check("WARN explica que concluídos NÃO entram e nada é excluído",
      any(lvl == "WARN" and "concluídos NÃO entram" in m and "nada é excluído" in m for lvl, m in scr.logs),
      str([m[:80] for l, m in scr.logs]))

print("\n== run(): grade 401 com token → SessaoExpirada (login + retry) ==")
sess = Sessao({op9.RELATORIO_URL: Resp(200, html_relatorio(UMA)),
               LISTA: Resp(401, text='{"erro":"token"}', url=LISTA)})
try:
    op9.run(Scraper(sess), {"job_id": 4, "data_inicio": "2026-12-14", "data_fim": "2026-12-18"})
    check("401 com token levanta SessaoExpirada", False, "não levantou")
except op9.SessaoExpirada as e:
    check("401 com token levanta SessaoExpirada (ConnectionError)", isinstance(e, ConnectionError))

print("\n== run(): grade 401 sem token → relatório-only (não derruba o job) ==")
sess = Sessao({op9.RELATORIO_URL: Resp(200, html_relatorio(UMA)), LISTA: Resp(401, text="token", url=LISTA)},
              token=False)
scr = Scraper(sess)
res = op9.run(scr, {"job_id": 5, "data_inicio": "2026-12-14", "data_fim": "2026-12-18"})
check("segue com o relatório e registra WARN", len(res["agendamentos"]) == 1 and any(l == "WARN" for l, _ in scr.logs))

print("\n== run(): grade devolve dict em vez de lista → relatório-only ==")
sess = Sessao({op9.RELATORIO_URL: Resp(200, html_relatorio(UMA)),
               LISTA: Resp(200, url=LISTA, js={"data": []})})
scr = Scraper(sess)
res = op9.run(scr, {"job_id": 6, "data_inicio": "2026-12-14", "data_fim": "2026-12-18"})
check("lista dentro de dict não é aceita como grade → relatório-only",
      len(res["agendamentos"]) == 1 and any(l == "WARN" for l, _ in scr.logs))

print("\n== run(): modo diag (param diag) não muda o resultado ==")
sess = Sessao({op9.RELATORIO_URL: Resp(200, html_relatorio(UMA)), LISTA: grade_dia, IND: IND_UMA})
scr = Scraper(sess)
res = op9.run(scr, {"job_id": 11, "data_inicio": "2026-12-14", "data_fim": "2026-12-18", "diag": 1})
check("DIAG sai no log e o payload é o mesmo do fluxo normal",
      any("DIAG 1/" in m for _, m in scr.logs) and len(res["agendamentos"]) == 1
      and res["indicadores"] == IND_UMA._js, str([m[:60] for _, m in scr.logs]))

print("\n== run(): janela invertida e default (sem datas) ==")
sess = Sessao({op9.RELATORIO_URL: Resp(200, html_relatorio(UMA)), LISTA: grade_dia, IND: IND_UMA})
res = op9.run(Scraper(sess), {"job_id": 7, "data_inicio": "2026-12-18", "data_fim": "2026-12-14"})
check("janela invertida é trocada", res["janela"] == {"data_inicio": "2026-12-14", "data_fim": "2026-12-18"}, str(res["janela"]))
import datetime as _dt
antes = _dt.datetime.now().strftime("%Y-%m-01")
res = op9.run(Scraper(sess), {"job_id": 8})
check("sem datas: default = dia 1 do mês .. hoje+7", res["janela"]["data_inicio"] == antes, str(res["janela"]))

print("\nRESULTADO:", "TUDO OK" if not falhas else f"{len(falhas)} FALHA(S): {falhas}")
sys.exit(1 if falhas else 0)
