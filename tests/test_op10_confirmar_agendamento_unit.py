"""QA-E01 (plano_evoluir_implantacao_ops.md §6) — unitários da OP10 confirmar_agendamento.

A mecânica do lote é a do runner `core.agenda.executar_lote_escrita` (coberta nos
unitários da OP11/OP12); aqui cobrem-se os pontos ESPECÍFICOS da OP10: as duas
ações (confirmar → `confirmada`; remover=true → `remover-confirmacao` → `nova`),
payloads `{}`, ja_estava em cada modo e simulação sem POST.

Uso: python tests/test_op10_confirmar_agendamento_unit.py   (sai 1 se alguma falha)
"""
import importlib.util
import json
import os
import sys

RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # raiz do workspace
OP = os.path.join(RAIZ, "Local_worker", "Worker", "100-evoluir", "op", "op10_confirmar_agendamento.py")
spec = importlib.util.spec_from_file_location("op10_under_test", OP)
op10 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(op10)

falhas = []


def check(nome, cond, detalhe=""):
    print(("  OK   " if cond else "  FAIL ") + nome + (f" — {detalhe}" if detalhe else ""))
    if not cond:
        falhas.append(nome)


class Resp:
    def __init__(self, status_code=200, json_data=None, text="", headers=None):
        self.status_code = status_code
        self._json = json_data
        self.text = text if text else (json.dumps(json_data, ensure_ascii=False) if json_data is not None else "")
        self.headers = headers if headers is not None else {"content-type": "application/json"}

    def json(self):
        return self._json


class FakeSession:
    """Grade programada por dia (mutável); POST aplica o efeito da ação chamada."""

    def __init__(self, grade_por_dia):
        self.headers = {"Authorization": "token-de-teste"}
        self.grade = {d: [dict(i) for i in itens] for d, itens in grade_por_dia.items()}
        self.posts = []  # (url, payload)
        self.resposta_post = None  # Resp programada (senão sucesso padrão com efeito real)

    def get(self, url, timeout=None, params=None):
        return Resp(json_data=self.grade.get(str(params.get("data_inicial")), []))

    def post(self, url, timeout=None, json=None):
        self.posts.append((url, json))
        if self.resposta_post is not None:
            return self.resposta_post
        acao, uid = url.rsplit("/", 2)[-2:]
        efeito = "nova" if acao == "remover-confirmacao" else "confirmada"
        for it in self.grade.get("2026-12-28", []):
            if it.get("id") == uid:
                it["status"] = efeito
        return Resp(json_data={"mensagem": "OK", "erro": False, "mensagenserro": [],
                               "id": "mov-1", "codigoretorno": 200})


class FakeScraper:
    def __init__(self, session):
        self.session = session
        self.logs = []

    def log(self, msg, level="INFO", job_id=None):
        self.logs.append((level, str(msg)[:120]))


ITEM_NOVA = {"id": "uuid-1", "data": "2026-12-28 08:00:00", "status": "nova",
             "nome_paciente": "Teste De Orelhinha E Linguinha", "sala": "Sala 12A",
             "nome_profissional": "Bruna Ferreira Lima"}
DESCRITOR = {"id": 9001, "Nome_Paciente": "Teste de orelhinha e linguinha",
             "data": "2026-12-28", "hora_inicio": "08:00", "sala": "sala 12a",
             "Nome_profissional": "bruna ferreira lima"}


def rodar(grade, job):
    sess = FakeSession(grade)
    return op10.run(FakeScraper(sess), job), sess


print("== confirmar (remover=false): POST {} e status 'confirmada' ==")
out, sess = rodar({"2026-12-28": [ITEM_NOVA]}, {"agendamentos": [DESCRITOR], "confirmar": True})
r = out["resultados"][0]
check("portal_id certo", r.get("portal_id") == "uuid-1")
check("status_depois confirmada", r.get("ok") is True and r.get("status_depois") == "confirmada")
check("POST payload {}", sess.posts and sess.posts[0][1] == {})
check("POST no endpoint certo", sess.posts and "/confirmar/uuid-1" in sess.posts[0][0])
check("contagem no_estado", out["contagem"]["no_estado"] == 1 and out["status"] == "ok")

print("\n== remover=true: POST remover-confirmacao e status 'nova' ==")
out, sess = rodar({"2026-12-28": [dict(ITEM_NOVA, status="confirmada")]},
                  {"agendamentos": [DESCRITOR], "confirmar": True, "remover": True})
r = out["resultados"][0]
check("status_depois nova", r.get("ok") is True and r.get("status_depois") == "nova")
check("POST remover-confirmacao {}", sess.posts and sess.posts[0][0].endswith("/remover-confirmacao/uuid-1")
      and sess.posts[0][1] == {})
check("contagem no_estado (nova)", out["contagem"]["no_estado"] == 1)

print("\n== ja_estava em cada modo ==")
out, sess = rodar({"2026-12-28": [dict(ITEM_NOVA, status="confirmada")]},
                  {"agendamentos": [DESCRITOR], "confirmar": True})
check("confirmar: já confirmada → ja_estava sem POST",
      out["resultados"][0].get("ja_estava") is True and not sess.posts)
out, sess = rodar({"2026-12-28": [ITEM_NOVA]},
                  {"agendamentos": [DESCRITOR], "confirmar": True, "remover": True})
check("remover: já nova → ja_estava sem POST",
      out["resultados"][0].get("ja_estava") is True and not sess.posts)

print("\n== simulacao nos dois modos ==")
out, sess = rodar({"2026-12-28": [ITEM_NOVA]}, {"agendamentos": [DESCRITOR], "confirmar": False})
check("confirmar: simulacao sem POST", out["resultados"][0].get("status") == "simulacao" and not sess.posts)
out, sess = rodar({"2026-12-28": [dict(ITEM_NOVA, status="confirmada")]},
                  {"agendamentos": [DESCRITOR], "confirmar": False, "remover": True})
check("remover: simulacao sem POST", out["resultados"][0].get("status") == "simulacao" and not sess.posts)

print("\n== recusa do portal → erro no item ==")
sess_r = FakeSession({"2026-12-28": [ITEM_NOVA]})
sess_r.resposta_post = Resp(status_code=400, json_data={"mensagem": "erro", "erro": True,
                                                        "mensagenserro": ["recusado"]})
out = op10.run(FakeScraper(sess_r), {"agendamentos": [DESCRITOR], "confirmar": True})
check("item com erro (400)", out["resultados"][0].get("ok") is False and "recusado" in out["resultados"][0]["erro"])

print("\nRESULTADO:", "TUDO OK" if not falhas else f"{len(falhas)} FALHAS: {falhas}")
sys.exit(1 if falhas else 0)
