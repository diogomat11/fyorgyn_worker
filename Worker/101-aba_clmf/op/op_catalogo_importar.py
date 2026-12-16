"""
op_catalogo_importar — Importar catálogo do portal ABA_CLMF (101)
Convenio: ABA_CLMF (101) | Sistema antigo: https://abalarissamartinsferreira.com.br

IMPORTANTE — Ações AJAX de listagem do portal são DESCONHECIDAS:
varredura em Local_worker (101-aba_clmf + docs/fluxos), backend/docs e no repo
de origem clmf_hub_basic (clmf_scraper.py) não encontrou NENHUM
callback_action que liste unidades/áreas/convênios/procedimentos/profissionais.
Ações conhecidas do portal (todas verificadas em código):
  Schedule.ajax.php:            get_atendimentos_replicar_agenda,
                                tela_excluir_atendimentos_excluidos,
                                update_confirmar_atendimento,
                                gravarFaltaBloco, remove_falta_block
  RelatorioMensalIpasgo.ajax:   gravar, gerarRelatorio
  Aba/Evolution.ajax:           gravarNovaData, gravarHorario
  ReportsPDF.ajax:              filled_pdf, filled_pdf_month_evolution

Portanto o catálogo é DERIVADO (estratégia b):
  1. POST Schedule.ajax.php callback_action=get_atendimentos_replicar_agenda
     (mesmo payload/sessão do op1) com janela ampla: hoje-90d .. hoje+90d
     (ajustável por job_data.data_inicio/data_fim). Cada atendimento carrega
     unidade, especialidade (área), convênio (pagamento), profissional e
     código de faturamento (procedimento) — extraímos os únicos.
  2. GET /pagamentos/home (mesma extração regex do op1) → listagem REAL de
     convênios (pagamento id → nome), independente de haver agendamentos.

Sessão/login: não gerenciada aqui — AbaClmfScraper.process_job garante
login (sonda is_logged_in + login API/SSO) antes de execute_op; usamos
scraper.session exatamente como o op1.

Retorno (contrato com o Hub — não alterar):
    {"catalogo": [ {"entidade": "unidade"|"area"|"convenio"|"procedimento"|"profissional",
                    "id_externo": "<str>", "nome_externo": "<str>",
                    "payload": {...campos crus do item de origem...}}, ... ]}

Assunções para QA validar contra o portal real:
  - Nomes de campos auxiliares (ex.: nome da unidade, id da especialidade,
    nome do procedimento) são HEURÍSTICOS: se o payload do portal não tiver
    o campo, cai em fallback (nome = "Unidade <id>", id = nome da área, etc.).
  - Unidades filtradas por ALLOWED_UNIT_IDS {1,3,5} (Regra Geral do op1).
  - Janela ±90 dias pode não revelar entidades sem agendamento no período
    (convênios são a exceção: vêm da listagem /pagamentos/home).

Params opcionais em job_data (ou job_data['params']):
    data_inicio (str "YYYY-MM-DD") - default hoje-90d
    data_fim    (str "YYYY-MM-DD") - default hoje+90d
"""
import os
import re
import sys
import html as html_lib
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config.constants import AJAX_SCHEDULE_URL, ALLOWED_UNIT_IDS, PAGAMENTOS_HOME_URL

# Mesma URL e formato de payload do op1 (callback=Schedule, form-encoded).
CATALOG_ACTION = "get_atendimentos_replicar_agenda"  # única ação de leitura rica conhecida
CATALOG_WINDOW_DAYS = 90  # ± dias em torno de hoje (padrão)

AJAX_HEADERS = {
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    "X-Requested-With": "XMLHttpRequest",
}

# Ordem de saída das entidades no catálogo
ENTITY_ORDER = ("unidade", "area", "convenio", "procedimento", "profissional")

# Campos candidatos (heurística — payload real pode variar; QA validar)
UNIT_NAME_KEYS = ("schedule_local_name", "local_name", "local_nome", "unidade_nome", "schedule_local")
ESPECIALIDADE_ID_KEYS = ("especialidade_id", "schedule_especialidade_id")
ESPECIALIDADE_NAME_KEYS = ("especialidade_name", "especialidade", "schedule_especialidade")
CONVENIO_NAME_KEYS = ("schedule_pagamento_nome", "pagamento_nome", "pagamento_name", "convenio_nome", "convenio")
PROCEDIMENTO_ID_KEYS = ("schedule_codigo_faturamento", "codigo_faturamento", "procedimento_id")
PROCEDIMENTO_NAME_KEYS = ("schedule_procedimento_nome", "procedimento_nome", "procedimento_name",
                          "schedule_procedimento", "faturamento_nome", "procedimento")
PROFISSIONAL_NAME_KEYS = ("professional_name", "professional_nome", "user_fullname", "user_nome")


def _primeiro_valor(item, keys):
    """Primeiro campo não vazio do item entre as chaves candidatas (como str strip)."""
    if not isinstance(item, dict):
        return None
    for k in keys:
        v = item.get(k)
        if v is None:
            continue
        s = str(v).strip()
        if s:
            return s
    return None


def _registrar(tabela, entidade, id_externo, nome_externo, payload):
    """Insere/atualiza na tabela de dedup {(entidade, id): entrada}.
    Se já existe: mantém o payload do primeiro, mas preenche nome vazio.
    Nome pode ficar "" aqui — o fallback é aplicado no fim (nome real de
    outro item tem prioridade sobre 'Unidade <id>' etc.)."""
    chave = (entidade, str(id_externo))
    if chave in tabela:
        existente = tabela[chave]
        if not existente["nome_externo"] and nome_externo:
            existente["nome_externo"] = nome_externo
        return
    tabela[chave] = {
        "entidade": entidade,
        "id_externo": str(id_externo),
        "nome_externo": str(nome_externo or "").strip(),
        "payload": payload if isinstance(payload, dict) else {"raw": payload},
    }


def _mesclar_areas(tabela):
    """Mescla entradas de 'area' registradas sem id (chave = nome) na entrada
    irmã com id real e mesmo nome (normalizado) — evita duplicar a área quando
    o portal manda especialidade_id em alguns atendimentos e só o nome em
    outros. A entrada sem id é removida após a fusão."""
    por_nome = {}
    sem_id = []
    for chave, entrada in tabela.items():
        if chave[0] != "area":
            continue
        nome_norm = entrada["nome_externo"].strip().lower()
        if not nome_norm:
            continue
        tem_id_real = entrada["id_externo"] != entrada["nome_externo"]
        if tem_id_real:
            por_nome.setdefault(nome_norm, []).append(chave)
        else:
            sem_id.append((chave, nome_norm))
    for chave, nome_norm in sem_id:
        alvos = por_nome.get(nome_norm)
        if not alvos:
            continue
        # nome da área idêntico — a entrada sem id é redundante; remove
        del tabela[chave]


def _aplicar_fallbacks(tabela):
    """Preenche nome_externo vazio com fallback determinístico por entidade."""
    padroes = {
        "unidade": "Unidade {id}",
        "convenio": "Convênio {id}",
        "profissional": "{id}",
        "area": "{id}",
        "procedimento": "{id}",
    }
    for entrada in tabela.values():
        if not entrada["nome_externo"]:
            entrada["nome_externo"] = padroes[entrada["entidade"]].format(id=entrada["id_externo"])


def _busca_atendimentos(scraper, job_id, data_inicio, data_fim):
    """POST Schedule.ajax.php (callback_action=get_atendimentos_replicar_agenda),
    mesmo formato do op1 com schedule_local_id=0 / filtros '0' (todos).
    Retorna lista de dicts (itens crus) ou [] se resposta inesperada."""
    payload = {
        "callback": "Schedule",
        "callback_action": CATALOG_ACTION,
        "callback_folder": "../",
        "schedule_local_id": "0",
        "data_inicial": data_inicio,
        "data_final": data_fim,
        "fixed": "N",
        "especialidade_id[]": "0",
        "professional_id[]": "0",
        "pacient_id[]": "0",
    }
    scraper.log(f"Buscando atendimentos em Schedule.ajax.php ({CATALOG_ACTION}) de {data_inicio} a {data_fim}...", job_id=job_id)
    resp = scraper.session.post(AJAX_SCHEDULE_URL, data=payload, headers=AJAX_HEADERS)
    if resp.status_code != 200:
        raise ConnectionError(
            f"Erro na requisicao HTTP a Schedule.ajax.php ({resp.status_code}): {resp.text[:200]}"
        )
    try:
        items = resp.json()
    except Exception as e:
        raise ValueError(f"Resposta de Schedule.ajax.php nao e um JSON valido: {resp.text[:300]}") from e
    if not isinstance(items, list):
        scraper.log(f"Resposta inesperada (tipo {type(items).__name__}); catálogo via atendimentos ficará vazio.",
                    level="WARN", job_id=job_id)
        return []
    return [it for it in items if isinstance(it, dict)]


def _pagamentos_map(scraper, job_id):
    """GET /pagamentos/home → {pagamento_id(int): nome}.
    Mesma extração regex do op1 (linhas <tr> com link pagamentos/create/<id>;
    nome na 2a <td>). Falha não aborta: retorna {} com WARN."""
    mapa = {}
    try:
        scraper.log("Buscando listagem de convênios em /pagamentos/home...", job_id=job_id)
        resp = scraper.session.get(PAGAMENTOS_HOME_URL, timeout=15)
        if resp.status_code != 200:
            scraper.log(f"Erro ao obter /pagamentos/home: status={resp.status_code}", level="WARN", job_id=job_id)
            return mapa
        resp.encoding = resp.apparent_encoding or "utf-8"
        html_text = resp.text
        rows = re.findall(r'<tr[^>]*>.*?</tr>', html_text, re.DOTALL)
        for r in rows:
            id_match = re.search(r'pagamentos/create/(\d+)', r) or re.search(r'pagamentos/create_faturamento/(\d+)', r)
            if not id_match:
                continue
            pid = int(id_match.group(1))
            tds = re.findall(r'<td[^>]*>(.*?)</td>', r, re.DOTALL)
            if len(tds) < 2:
                continue
            name = re.sub(r'<[^<]+?>', '', tds[1]).strip()
            name = html_lib.unescape(name)
            name = ' '.join(name.split())
            if name:
                mapa[pid] = name
        scraper.log(f"Mapeados {len(mapa)} convênios de /pagamentos/home.", job_id=job_id)
    except Exception as e:
        scraper.log(f"Erro ao buscar mapeamento de pagamentos: {e}", level="WARN", job_id=job_id)
    return mapa


def run(scraper, job_data):
    job_id = job_data.get("job_id") or job_data.get("id")
    scraper.log("Iniciando op_catalogo_importar - catálogo do portal ABA_clmf...", job_id=job_id)

    # Janela ampla (default ±90 dias; params podem estreitar/alargar)
    hoje = date.today()
    data_inicio = str(job_data.get("data_inicio") or (hoje - timedelta(days=CATALOG_WINDOW_DAYS)).isoformat()).strip()
    data_fim = str(job_data.get("data_fim") or (hoje + timedelta(days=CATALOG_WINDOW_DAYS)).isoformat()).strip()

    items = _busca_atendimentos(scraper, job_id, data_inicio, data_fim)
    pagamentos_map = _pagamentos_map(scraper, job_id)

    tabela = {}  # {(entidade, id_externo): entrada}

    unidades_fora = set()
    for item in items:
        # ── Unidade (Regra Geral: só ALLOWED_UNIT_IDS, como no op1) ──
        local_id_str = str(item.get("schedule_local_id", "")).strip()
        if local_id_str:
            try:
                local_id = int(local_id_str)
            except ValueError:
                local_id = None
            if local_id is not None:
                if local_id in ALLOWED_UNIT_IDS:
                    nome = _primeiro_valor(item, UNIT_NAME_KEYS)
                    _registrar(tabela, "unidade", local_id, nome, item)
                else:
                    unidades_fora.add(local_id)

        # ── Área / Especialidade ──
        esp_nome = _primeiro_valor(item, ESPECIALIDADE_NAME_KEYS)
        esp_id = _primeiro_valor(item, ESPECIALIDADE_ID_KEYS)
        if esp_id or esp_nome:
            # Sem id no payload: usa o próprio nome como chave provisória —
            # _mesclar_areas funde na entrada com id real de mesmo nome.
            _registrar(tabela, "area", esp_id or esp_nome, esp_nome or esp_id, item)

        # ── Convênio (pagamento visto em atendimento; nomes de /pagamentos/home) ──
        pag_id_str = str(item.get("schedule_pagamento_id", "")).strip()
        if pag_id_str:
            try:
                pag_id = int(pag_id_str)
            except ValueError:
                pag_id = None
            if pag_id is not None:
                nome = pagamentos_map.get(pag_id) or _primeiro_valor(item, CONVENIO_NAME_KEYS)
                _registrar(tabela, "convenio", pag_id, nome, item)

        # ── Procedimento (código de faturamento do atendimento) ──
        proc_id = _primeiro_valor(item, PROCEDIMENTO_ID_KEYS)
        if proc_id:
            proc_nome = _primeiro_valor(item, PROCEDIMENTO_NAME_KEYS)
            _registrar(tabela, "procedimento", proc_id, proc_nome, item)

        # ── Profissional ──
        prof_id = str(item.get("professional_id", "")).strip()
        if prof_id:
            user_name = str(item.get("user_name", "")).strip()
            user_lastname = str(item.get("user_lastname", "")).strip()
            prof_nome = f"{user_name} {user_lastname}".strip()
            if not prof_nome:
                prof_nome = _primeiro_valor(item, PROFISSIONAL_NAME_KEYS)
            _registrar(tabela, "profissional", prof_id, prof_nome, item)

    # ── Convênios da listagem /pagamentos/home (fonte completa, mesmo sem agendamento) ──
    for pid, nome in pagamentos_map.items():
        _registrar(tabela, "convenio", pid, nome, {"pagamento_id": pid, "nome": nome, "fonte": "pagamentos/home"})

    if unidades_fora:
        scraper.log(f"Unidades fora de ALLOWED_UNIT_IDS ignoradas: {sorted(unidades_fora)}", level="WARN", job_id=job_id)

    # Pós-processamento: fusão de áreas registradas só por nome + fallbacks de nome
    _mesclar_areas(tabela)
    _aplicar_fallbacks(tabela)

    # Saída ordenada por entidade (ordem canônica) e id numérico quando possível
    def _sort_key(entrada):
        ent_rank = ENTITY_ORDER.index(entrada["entidade"])
        try:
            return (ent_rank, 0, int(entrada["id_externo"]), "")
        except ValueError:
            return (ent_rank, 1, 0, entrada["id_externo"])

    catalogo = sorted(tabela.values(), key=_sort_key)
    por_entidade = {}
    for e in catalogo:
        por_entidade[e["entidade"]] = por_entidade.get(e["entidade"], 0) + 1
    scraper.log(
        f"op_catalogo_importar concluída: {len(catalogo)} entradas "
        f"({', '.join(f'{k}={v}' for k, v in sorted(por_entidade.items()))}).",
        job_id=job_id,
    )

    # Contrato com o Hub — NÃO alterar a forma do retorno.
    return {"catalogo": catalogo}


# Alias para compat com execute_op (que procura run ou execute)
execute = run
