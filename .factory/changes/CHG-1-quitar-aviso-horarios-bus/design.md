# CHG-1 — Remove the "orientativos" schedule disclaimer in the `bus` pack

## Context

The `bus` pack appends a configurable disclaimer line to the end of schedule-result
messages. It is driven by `BusConfig.schedule_disclaimer`
(`apps/backend/src/packs/bus/config.py:68`), defaulting to `DEFAULT_DISCLAIMER =
"Horarios orientativos; confirma con la compañía."` (`config.py:12`). `BusConfig` uses
`model_config = ConfigDict(extra="forbid")`, so an unknown key in a stored
`TenantDocument` makes that tenant fail validation and become `degraded` at load time
(`apps/backend/src/autobot/tenancy/registry.py`, ADR-009) — not a crash, but a tenant that
stops working with full config until fixed.

The disclaimer is added in `packs/bus/messages.py:231-254`:
- `msg_resultado` strips the configured text, reserves room for it (`MAX_TEXT - reserva`)
  so the body is trimmed first and the disclaimer always fits, then appends it unless
  `consulta.estado` is in `_SIN_AVISO` (`{"no_vendible", "sin_trayecto"}` — those two
  states don't talk about schedules).
- The real formatting lives in `_msg_resultado` (`messages.py:257+`), called by
  `msg_resultado` with the reduced limit.
- The only caller is `_resultado` in `apps/backend/src/packs/bus/conversation.py:529-536`,
  via `msg.msg_resultado(t.cfg, consulta, t.datos.horarios, ..., t.hoy())`.

Other places that know about the field:
- `apps/backend/src/packs/bus/template/document.yaml:19` — the demo seed document, has
  `schedule_disclaimer: Horarios orientativos; confirma con la compañía.` in `config`.
- `apps/backend/src/autobot/panel/services/forms.py:194` — lists
  `"config.schedule_disclaimer"` in the `bus` pack's "Horarios y búsqueda" panel section.
- `docs/referencia/packs/bus.md:29` (config table) and `:131` ("Horarios orientativos."
  bullet).
- `docs/desarrollo/anadir-un-pack.md:139` — cites `schedule_disclaimer` in `bus` as an
  example of a pack's own disclaimer pattern (the pattern itself, "the pack adds its own
  disclaimer if needed", stays valid for other packs; only the concrete example goes).
- `apps/backend/tests/packs/bus/test_legal.py` — besides the unrelated GDPR
  initial-notice and "persona/baja aren't commands anymore" (ADR-028) scenarios that must
  stay, it has 3 tests specific to this disclaimer:
  `test_el_resultado_lleva_el_aviso_de_horarios_orientativos`,
  `test_el_aviso_tambien_va_en_dias_sin_servicio`,
  `test_el_aviso_es_configurable_y_se_puede_quitar`, plus the `AVISO` constant and the
  `DEFAULT_DISCLAIMER` import that only they use.

Board idea I-1 asked to remove this phrase; the person confirmed (via
`/factory-design`'s clarifying question) that the whole feature should go, not just its
default text.

## Goal and scope

Remove the schedule-disclaimer feature from the `bus` pack entirely: the config field and
its default, the message-formatting logic, the panel section reference, the demo
template, and the documentation. Keep every other `bus` behavior (GDPR initial notice,
ADR-028's persona/baja handling, all other message formatting) unchanged.

Out of scope: any other pack, the platform-level initial privacy notice
(`core/conversation`), and touching any already-stored tenant document (see "Backward
compatibility" below — that is a manual, human step, not part of this change).

## Acceptance criteria

- AC-01: `BusConfig` has no `schedule_disclaimer` field and `config.py` has no
  `DEFAULT_DISCLAIMER` — verified by:
  `bash -c "! grep -rn 'schedule_disclaimer\|DEFAULT_DISCLAIMER' apps/backend/src/packs/bus apps/backend/src/autobot/panel/services/forms.py apps/backend/src/packs/bus/template"`
- AC-02: No schedule-result message ends with a disclaimer line, in any `Consulta.estado`
  (including the two states that never had one) — verified by:
  `bash -c "cd apps/backend && uv run pytest tests/packs/bus/test_legal.py tests/packs/bus/test_escenarios.py"`
- AC-03: The panel's `bus` "Horarios y búsqueda" section no longer lists
  `config.schedule_disclaimer` as a field — verified by:
  `bash -c "! grep -n 'schedule_disclaimer' apps/backend/src/autobot/panel/services/forms.py"`
  (the per-pack config schema shown in the panel is built at request time by
  `forms.document_schema()`, not baked into the static `apps/panel/openapi.json`; a stray
  entry in `forms.py`'s `SECTIONS` is otherwise silently dropped from the rendered UI
  without failing typecheck or `make api` — see `forms.py`'s `Section` docstring — so the
  grep is the only check that actually catches a forgotten edit there)
- AC-04: The disclaimer's row/bullet are gone from
  `docs/referencia/packs/bus.md` and `docs/desarrollo/anadir-un-pack.md`, and the docs
  still build clean — verified by:
  `bash -c "! grep -n 'schedule_disclaimer\|orientativ' docs/referencia/packs/bus.md docs/desarrollo/anadir-un-pack.md"`
  followed by the shared `build` check (`make docs-check`)

## Approach

Delete the field, its default, the formatting branch, and every reference, instead of
just emptying the default (the person explicitly chose full removal over a
configurable-but-empty default, since the latter leaves the field live for anyone who
wants to re-add the phrase and doesn't match "eliminar... la frase").

Simplify `messages.py` by merging `msg_resultado` into `_msg_resultado` (drop the
now-pointless wrapper, the `reserva`/`MAX_TEXT - reserva` arithmetic, and the now-unused
`_SIN_AVISO` set): rename `_msg_resultado` to `msg_resultado` with `limite: int = MAX_TEXT`
as its default, and update the one caller in `conversation.py` (its call already matches
the signature once `limite` is dropped as a required positional).

`docs/desarrollo/anadir-un-pack.md:139` keeps the general statement that a pack may add
"su propio descargo si lo necesita"; only the parenthetical concrete example
`(como schedule_disclaimer en bus)` is dropped, since `bus` no longer has one.

## Backward compatibility and rollback

`BusConfig` rejects unknown keys. Any tenant document already stored with
`schedule_disclaimer` in its `config` — the demo business "Autobuses de Prueba"
(seeded once from `template/document.yaml`, now living only in the database per ADR-009)
and any real `bus` client already configured with that field — will fail validation
after this change ships and the registry reloads, becoming `degraded` (serves generic
contact text, not a crash) until fixed.

This is an action on already-stored tenant data, which no agent performs
(`AGENTS.md`: "cualquier acción sobre datos de producción" needs explicit human
approval). It is **not** a task in this change. Noted here for the person: once this PR
is merged and deployed, re-save each affected `bus` tenant's config from the panel (now
without that field) — or, if a tenant is inaccessible because it is already degraded,
fix it directly with the `tenant_config` management command on the server. Until that
step is done, an affected tenant keeps working in a degraded state; nothing is lost.

Rollback: revert the commit. The field and its default text are restored; any tenant
already fixed by removing the key simply gets the default text back the next time its
config is saved, nothing breaks in the other direction.

## Implementation notes

- `apps/backend/src/packs/bus/config.py`: remove `DEFAULT_DISCLAIMER` and the
  `schedule_disclaimer` field from `BusConfig`.
- `apps/backend/src/packs/bus/messages.py`: remove the `msg_resultado` wrapper and
  `_SIN_AVISO`; rename `_msg_resultado` to `msg_resultado`, keeping `limite: int =
  MAX_TEXT` as the trailing default parameter so the existing call in `conversation.py`
  keeps working unchanged. Update the function's docstring (no more mention of the
  disclaimer).
- `apps/backend/src/packs/bus/template/document.yaml`: drop the
  `schedule_disclaimer: ...` line from `config`.
- `apps/backend/src/autobot/panel/services/forms.py`: drop `"config.schedule_disclaimer"`
  from the `bus` → `datasets` section's field tuple (line ~194).
- `apps/backend/tests/packs/bus/test_legal.py`: remove the `AVISO` constant, the
  `DEFAULT_DISCLAIMER` import, and the three disclaimer-specific tests; keep the GDPR
  initial-notice test and the ADR-028 persona/baja tests untouched. Double check
  `test_el_aviso_va_debajo_del_menu_cada_vez` is about the *platform's* privacy line
  (`LINEA`, unrelated) and must stay.
- `docs/referencia/packs/bus.md`: remove the `schedule_disclaimer` row from the config
  table (line ~29) and the "Horarios orientativos." bullet (line ~131).
- `docs/desarrollo/anadir-un-pack.md`: drop the `(como schedule_disclaimer en bus)`
  parenthetical from the checklist line (~139), keep the rest of the sentence.
- After backend changes land, `make api` regenerates `apps/panel/openapi.json` and the
  panel's generated types — run it as part of task 2, don't hand-edit those files
  (`AGENTS.md`).

## Tasks
```yaml
- id: CHG-1.1
  title: Remove schedule_disclaimer from BusConfig and message formatting
  depends_on: []
  complexity: normal
  review: [quality, conformance]
  scope:
    - "apps/backend/src/packs/bus/config.py"
    - "apps/backend/src/packs/bus/messages.py"
    - "apps/backend/src/packs/bus/template/document.yaml"
    - "apps/backend/tests/packs/bus/test_legal.py"
  integrate: pr
  acceptance:
    AC-01: bash -c "! grep -rn 'schedule_disclaimer\|DEFAULT_DISCLAIMER' apps/backend/src/packs/bus"
    AC-02: bash -c "cd apps/backend && uv run pytest tests/packs/bus/test_legal.py tests/packs/bus/test_escenarios.py"

- id: CHG-1.2
  title: Drop the panel field and update pack documentation
  depends_on: [CHG-1.1]
  complexity: trivial
  review: [quality]
  scope:
    - "apps/backend/src/autobot/panel/services/forms.py"
    - "apps/panel/openapi.json"
    - "docs/referencia/packs/bus.md"
    - "docs/desarrollo/anadir-un-pack.md"
  integrate: pr
  acceptance:
    AC-03: bash -c "! grep -n 'schedule_disclaimer' apps/backend/src/autobot/panel/services/forms.py"
    AC-04: bash -c "! grep -n 'schedule_disclaimer\|orientativ' docs/referencia/packs/bus.md docs/desarrollo/anadir-un-pack.md && make docs-check"
```

## Risks and open questions

- Risk: existing stored tenant documents (demo and any real `bus` client) keep
  `schedule_disclaimer` in their saved config and will degrade once this ships — see
  "Backward compatibility" above. Mitigation is a manual, human, post-deploy step; not a
  task in this change, and not something an agent should do.
