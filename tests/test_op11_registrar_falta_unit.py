"""QA-E01 (plano_evoluir_implantacao_ops.md §6) — unitários da OP11 registrar_falta.

Dublês sem rede: sessão falsa com grade programada (mutável p/ re-leitura) e
gravador de POSTs. Cobre: casamento por chave completa (inclusive atendimento
paralelo), ja_estava, modo simulacao, payload do POST, re-leitura, recusas do
portal (400 erro:true / 500 HTML) → PermanentError por item, 401 → SessaoExpirada
propagada, lote sem tipo_falta_id e item sem correspondência.

Uso: python tests/test_op11_registrar_falta_unit.py   (sai 1 se alguma falha)
"""
import importlib.util
import json
import os
import sys

RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # raiz do workspace (vive em Local_worker/tests/)
OP = os.path.join(RAIZ, "Local_worker", "Worker", "100-evoluir", "op", "op11_registrar_falta.py")
spec = importlib.util.spec_from_file_location("op11_under_test", OP)
op11 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(op11)

from core.agenda import PermanentError, SessaoExpirada  # noqa: E402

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
    """Grade programada por dia (mutável) + gravador/configurador de POSTs."""

    def __init__(self, grade_por_dia):
        self.headers = {"Authorization": "token-de-teste"}
        # cópia PROFUNDA por item: o sucesso do POST muta a grade programada desta
        # sessão, e o dict de fixture compartilhado não pode vazar entre testes
        self.grade = {d: [dict(i) for i in itens] for d, itens in grade_por_dia.items()}
        self.posts = []          # [(url, payload)]
        self.resposta_post = None  # Resp programada (senão sucesso padrão)

    def get(self, url, timeout=None, params=None):
        dia = str(params.get("data_inicial"))
        return Resp(json_data=self.grade.get(dia, []))

    def post(self, url, timeout=None, json=None):
        self.posts.append((url, json))
        acao, uid = url.rsplit("/", 2)[-2:]
        if self.resposta_post is not None:
            return self.resposta_post
        # sucesso padrão: marca falta na grade programada (re-leitura enxerga)
        for it in self.grade.get("2026-12-28", []):
            if it.get("id") == uid:
                it["status"] = "falta"
        return Resp(json_data={"mensagem": "Falta registrada", "erro": False,
                               "mensagenserro": [], "id": "0b947e1e", "codigoretorno": 200})


class FakeScraper:
    def __init__(self, session):
        self.session = session
        self.logs = []

    def log(self, msg, level="INFO", job_id=None):
        self.logs.append((level, str(msg)[:120]))


ITEM = {"id": "uuid-1", "data": "2026-12-28 08:00:00", "status": "nova",
        "nome_paciente": "Teste De Orelhinha E Linguinha", "sala": "Sala 12A",
        "nome_profissional": "Bruna Ferreira Lima"}
ITEM_PARALELO = dict(ITEM, id="uuid-2", data="2026-12-28 09:00:00")
DESCRITOR = {"id": 9001, "Nome_Paciente": "teste de orelhinha e linguinha",  # caixa diferente: normaliza
             "data": "2026-12-28", "hora_inicio": "08:00", "sala": "sala 12a",
             "Nome_profissional": "bruna ferreira lima"}
MOTIVO = "74790d5e-8ec8-4f95-8718-ac83268e88c1"


def rodar(grade, job):
    sess = FakeSession(grade)
    out = op11.run(FakeScraper(sess), job)
    return out, sess


# ── 1. casamento por chave completa (com atendimento paralelo e caixa/acento) ──
print("== casamento por chave completa ==")
out, sess = rodar({"2026-12-28": [ITEM, ITEM_PARALELO]},
                  {"agendamentos": [DESCRITOR], "tipo_falta_id": MOTIVO, "confirmar": True})
r = out["resultados"][0]
check("item certo (08:00, não o paralelo)", r.get("portal_id") == "uuid-1", str(r))
check("status_antes/status_depois", r.get("status_antes") == "nova" and r.get("status_depois") == "falta")
check("POST com payload exato", sess.posts and sess.posts[0][1] == {"motivo": MOTIVO})
check("URL do POST correta", sess.posts and sess.posts[0][0].endswith("/api/acoes-agenda/registrar-falta/uuid-1"))
check("contagem", out["contagem"] == {"no_estado": 1, "ja_estava": 0, "simulacao": 0, "erro": 0, "total": 1})
check("status do lote", out["status"] == "ok")

# ── 2. ja_estava ─────────────────────────────────────────────────────────────
print("\n== ja_estava ==")
out, sess = rodar({"2026-12-28": [dict(ITEM, status="falta")]},
                  {"agendamentos": [DESCRITOR], "tipo_falta_id": MOTIVO, "confirmar": True})
r = out["resultados"][0]
check("ja_estava True e sem POST", r.get("ja_estava") is True and not sess.posts)

# ── 3. simulacao sem confirmar ───────────────────────────────────────────────
print("\n== simulacao ==")
out, sess = rodar({"2026-12-28": [ITEM]},
                  {"agendamentos": [DESCRITOR], "tipo_falta_id": MOTIVO, "confirmar": False})
r = out["resultados"][0]
check("status simulacao", r.get("status") == "simulacao")
check("payload previsto no resultado", r.get("payload") == {"motivo": MOTIVO})
check("nenhum POST em simulação", not sess.posts)
check("lote ok", out["status"] == "ok")

# ── 4. recusa 400 erro:true → PermanentError no item, lote segue ────────────
print("\n== recusa do portal (400 erro:true) ==")
sess_r = FakeSession({"2026-12-28": [ITEM]})
sess_r.resposta_post = Resp(status_code=400, json_data={
    "mensagem": "Um erro inesperado acabou de acontecer", "erro": True,
    "mensagenserro": ["Necessário informar o tipo de falta"]})
out = op11.run(FakeScraper(sess_r), {"agendamentos": [DESCRITOR], "tipo_falta_id": MOTIVO, "confirmar": True})
r = out["resultados"][0]
check("item com erro", r.get("ok") is False and "Necessário informar o tipo de falta" in (r.get("erro") or ""))
check("lote status erro", out["status"] == "erro")

# ── 5. 500 sem JSON → PermanentError ────────────────────────────────────────
print("\n== 500 HTML (crash) ==")
sess_r = FakeSession({"2026-12-28": [ITEM]})
sess_r.resposta_post = Resp(status_code=500, text="<!DOCTYPE html><html>erro</html>",
                            headers={"content-type": "text/html"})
out = op11.run(FakeScraper(sess_r), {"agendamentos": [DESCRITOR], "tipo_falta_id": MOTIVO, "confirmar": True})
check("item com erro (500)", out["resultados"][0].get("ok") is False)

# ── 6. 401 na grade → SessaoExpirada propagada ──────────────────────────────
print("\n== 401 → SessaoExpirada ==")
sess_401 = FakeSession({"2026-12-28": [ITEM]})
def get_401(self, url, timeout=None, params=None):
    return Resp(status_code=401, json_data={"message": "Unauthenticated."})
get_original = FakeSession.get  # salvar: atribuir sobrescreve o método do corpo da classe
FakeSession.get = get_401
try:
    op11.run(FakeScraper(sess_401), {"agendamentos": [DESCRITOR], "tipo_falta_id": MOTIVO, "confirmar": True})
    check("SessaoExpirada levantada", False)
except SessaoExpirada:
    check("SessaoExpirada levantada", True)
except Exception as e:  # noqa: BLE001
    check("SessaoExpirada levantada", False, f"veio {type(e).__name__}: {e}")
FakeSession.get = get_original  # restaura para os próximos testes

# ── 7. validações do lote ────────────────────────────────────────────────────
print("\n== validações ==")
out, _ = rodar({"2026-12-28": [ITEM]}, {"agendamentos": [DESCRITOR], "confirmar": True})
check("sem tipo_falta_id → erro", out["status"] == "erro" and "tipo_falta_id" in out["erro"])
out, _ = rodar({"2026-12-28": [ITEM]}, {"agendamentos": [], "tipo_falta_id": MOTIVO, "confirmar": True})
check("lote vazio → erro", out["status"] == "erro")
out, _ = rodar({"2026-12-28": [ITEM]}, {"agendamentos": [{"id": 1, "Nome_Paciente": "Outro Paciente",
                                                          "data": "2026-12-28", "hora_inicio": "08:00",
                                                          "sala": "Sala 12A", "Nome_profissional": "Bruna Ferreira Lima"}],
                                        "tipo_falta_id": MOTIVO, "confirmar": True})
check("sem correspondência → erro no item, nada escrito",
      out["resultados"][0].get("ok") is False and "chave completa" in out["resultados"][0]["erro"])

# ── 8. lote misto: um ok + um sem correspondência → ok_parcial ──────────────
print("\n== lote misto ==")
out, _ = rodar({"2026-12-28": [ITEM]},
               {"agendamentos": [DESCRITOR, dict(DESCRITOR, id=9002, Nome_Paciente="Fulano Inexistente")],
                "tipo_falta_id": MOTIVO, "confirmar": True})
check("ok_parcial", out["status"] == "ok_parcial")
check("1 falta gravada + 1 erro", out["contagem"]["no_estado"] == 1 and out["contagem"]["erro"] == 1)

print("\nRESULTADO:", "TUDO OK" if not falhas else f"{len(falhas)} FALHAS: {falhas}")
sys.exit(1 if falhas else 0)
