# Mapa de telas do sistema antigo (CLMF) — 2026-12-16

> **Fonte:** menu real do painel novo (atributos `data-antigo` de `js/app.js`,
> extraídos com sessão logada). **Causa do incidente de login:** o portal
> renomeou as telas — `/prontuarios/...` saiu do menu (virou `/evolution/...`);
> a agenda virou `/schedule/...`. O SSO valida o destino contra este menu
> (422 "Tela não encontrada no seu menu" para destino fora dele).
> **Fix:** `SSO_DESTINO` default → `/schedule/home/1` (constants.py; env `CLMF_SSO_DESTINO` sobrepõe).

## Telas ↔ OPs do scraper

| OP | Tela do sistema antigo (`data-antigo`) | Endpoint AJAX | Status 2026-12-16 |
|---|---|---|---|
| op1 importar agendamentos | `/schedule/replicar_agenda` | `_ajax/Schedule.ajax.php` `callback_action=get_atendimentos_replicar_agenda` | ✅ **validado ao vivo** (200, 7.773 itens, mesmo schema) |
| op3 confirmar atendimento | `/schedule/confirmar_atendimento` | `update_confirmar_atendimento` | endpoint intacto (testar OP real) |
| op4 registrar falta | `/schedule/faltas_bloco` | `gravarFaltaBloco` | endpoint intacto (testar OP real) |
| op5 remover falta | `/schedule/faltas_bloco` | `remove_falta_block` | endpoint intacto (testar OP real) |
| op6 atualizar RC | `/evolution/home/status/1` (era `/prontuarios/home/...`) | `RelatorioMensalIpasgo.ajax.php` | validar na OP real |
| op8 relatórios médicos | `/medical_report/home` | página HTML | validar na OP real |
| — sessão/sonda | `/schedule/home/1` | — | ✅ **validado ao vivo** (SSO 3 etapas + PHPSESSID) |

## Menu completo (`data-antigo`, 86 itens; duplicados do menu = 43 únicos)

**Agenda:** `/schedule/home/1`, `/schedule/home/1/f`, `/schedule/rooms`, `/schedule/professionals`,
`/schedule/pacients`, `/schedule/replicar_agenda`, `/schedule/replicar_agenda_bloqueada`,
`/schedule/faltas_bloco`, `/schedule/excluir_atendimentos`, `/schedule/excluir_atendimentos_bloco`,
`/schedule/confirmar_atendimento`, `/schedule/indicadores_agenda`, `/schedule/coordenacao_casos`

**WhatsApp:** `/whatsapp/mudanca_horario`, `/whatsapp/lista_espera`

**Admin:** `/adm/faltas_demarcacoes_pacientes`, `/adm/faltas_demarcacoes`, `/adm/analise_tipo_falta`,
`/adm/salas_disponiveis`, `/adm/profissionais_disponiveis`, `/adm/tipo_falta_demarcacao_paciente`,
`/adm/atendimentos_semanais`, `/adm/careprof`, `/adm/care`, `/adm/unimed`

**Guias:** `/guias/registros_guias`, `/guias/acompanhamento_guia`, `/guias/reports`

**Prontuários/Evolução:** `/evolution/home/status/1`, `/medical_report/home`

**Relatórios:** `/reports/quadro_horario_fixo`, `/reports/home_area`, `/reports/home_area_anual`,
`/reports/home_area_average`, `/reports/home`, `/reports/access`, `/reports/most_activities`,
`/reports/most_programs`, `/reports/answers/1`, `/reports/verificacao_de_atendimentos`,
`/reports/evolucoes_realizadas_profissional`

**Outros:** `/videostutorial/home`, `/videostutorial/create`

## Painel novo (app.) — telas do SPA (`/views/`, rotas hash)

`#dashboard` (Início), `#pacientes` (1.034), `#usuarios` (Nossa Equipe),
`#pi_aprovar` (Aprovar PI), `#pi_painel?meu=1` (Painel PI), `#usuario?id=N` (perfil).
APIs do painel novo observadas: `/api/auth/eu` (sonda de sessão), `/api/auth/login`,
`/api/sso/emitir`, `/api/dashboard`, `/api/dashboard/terapeutas`, `/api/pi/aprovacoes`,
`/api/usuarios/minha-foto`, `/api/pacientes`, `/api/usuarios`.

## Como re-mapear no futuro (quando o portal mudar de novo)

1. Logar no painel novo e extrair `[data-antigo]` do DOM (script:
   `scratch/rae_clmf/explorar_telas.py` padrão — Chrome dedicado headless + login automático).
2. Atualizar `SSO_DESTINO` default em `constants.py` se a tela da sonda mudou.
3. Testar cada OP contra o endpoint AJAX correspondente antes de habilitar.
