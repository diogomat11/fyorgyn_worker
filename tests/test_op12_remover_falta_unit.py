"""QA-E01 (plano_evoluir_implantacao_ops.md §6) — unitários da OP12 remover_falta.

A mecânica do lote é a do runner `core.agenda.executar_lote_escrita` (já coberta
pelos unitários da OP11); aqui cobrem-se os pontos ESPECÍFICOS da OP12:
endpoint remover-falta com payload {} e SEM motivo, estado esperado 'nova',
ja_estava para item já em nova, e simulação sem POST.

Uso: python tests/test_op12_remover_falta_unit.py   (sai 1 se alguma falha)
"""
import importlib.util
import json
import os
import sys

RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # raiz do workspace
OP = os.path.join(RAIZ, "Local_worker", "Worker", "100-evoluir", "op", "op12_remover_falta.py")
spec = importlib.util.spec_from_file_location("op12_under_test", OP)
op12 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(op12)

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
    def __init__(self, grade_por_dia):
        self.headers = {"Authorization": "token-de-teste"}
        self.grade = {d: [dict(i) for i in itens] for d, itens in grade_por_dia.items()}
        self.posts = []

    def get(self, url, timeout=None, params=None):
        return Resp(json_data=self.grade.get(str(params.get("data_inicial")), []))

    def post(self, url, timeout=None, json=None):
        self.posts.append((url, json))
        acao, uid = url.rsplit("/", 2)[-2:]
        for it in self.grade.get("2026-12-28", []):
            if it.get("id") == uid:
                it["status"] = "nova"  # remover-falta sempre volta para nova
        return Resp(json_data={"mensagem": "Falta Removida", "erro": False,
                               "mensagenserro": [], "id": "x", "codigoretorno": 200})


class FakeScraper:
    def __init__(self, session):
        self.session = session
        self.logs = []

    def log(self, msg, level="INFO", job_id=None):
        self.logs.append((level, str(msg)[:120]))


ITEM_FALTA = {"id": "uuid-3", "data": "2026-12-28 08:00:00", "status": "falta",
              "nome_paciente": "Teste De Orelhinha E Linguinha", "sala": "Sala 12A",
              "nome_profissional": "Bruna Ferreira Lima"}
DESCRITOR = {"id": 9003, "Nome_Paciente": "Teste de orelhinha e linguinha",
             "data": "2026-12-28", "hora_inicio": "08:00", "sala": "sala 12a",
             "Nome_profissional": "bruna ferreira lima"}


def rodar(grade, job):
    sess = FakeSession(grade)
    scraper = FakeScraper(sess)
    out = op12.run(scraper, job)
    return out, sess, scraper


print("== remover falta: POST {} e status 'nova' ==")
out, sess, _scraper = rodar({"2026-12-28": [ITEM_FALTA]},
                            {"agendamentos": [DESCRITOR], "tipo_falta_id": "NÃO-DEVE-EXISTIR", "confirmar": True})
r = out["resultados"][0]
check("portal_id certo", r.get("portal_id") == "uuid-3")
check("status_depois nova", r.get("status_depois") == "nova" and r.get("ok") is True)
check("POST sem motivo (payload {})", sess.posts and sess.posts[0][1] == {})
check("POST no endpoint certo", sess.posts and "/remover-falta/uuid-3" in sess.posts[0][0])
check("tipo_falta_id do job é ignorado (não via no payload)", len(sess.posts[0][1]) == 0)
check("contagem no_estado", out["contagem"]["no_estado"] == 1 and out["status"] == "ok")

print("\n== ja_estava: item já em nova ==")
out, sess, _ = rodar({"2026-12-28": [dict(ITEM_FALTA, status="nova")]},
                     {"agendamentos": [DESCRITOR], "confirmar": True})
check("ja_estava True e sem POST", out["resultados"][0].get("ja_estava") is True and not sess.posts)

print("\n== simulacao ==")
out, sess, _ = rodar({"2026-12-28": [ITEM_FALTA]}, {"agendamentos": [DESCRITOR], "confirmar": False})
r = out["resultados"][0]
check("status simulacao com payload {}", r.get("status") == "simulacao" and r.get("payload") == {})
check("nenhum POST", not sess.posts)

print("\n== rotulo nos logs ==")
out, sess, scraper = rodar({"2026-12-28": [ITEM_FALTA]}, {"agendamentos": [DESCRITOR], "confirmar": True})
check("logs citam OP12", any("OP12" in msg for _, msg in scraper.logs))

print("\nRESULTADO:", "TUDO OK" if not falhas else f"{len(falhas)} FALHAS: {falhas}")
sys.exit(1 if falhas else 0)
