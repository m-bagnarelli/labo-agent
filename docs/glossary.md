# Glossary — domain terms ↔ code

The laboratory, Mariano and the patient-facing copy speak rioplatense Spanish; the code speaks English. This maps one to the other so a search starts in the right file.

| Term (as said) | Meaning | In the code |
|---|---|---|
| **laboratorio**, tenant | One client laboratory (first: LAB DEMO, slug `labdemo`) | `Tenant` (`app/domain/tenant.py`), `tenants` table, `tenants*.json` |
| **agenda** | When a laboratory offers bookable slots: weekly rows, duration, notice, window (ADR 0107) | `Agenda` (`app/models.py`), `agendas` table, `AgendaRules`/`AgendaHours` (`app/domain/agenda.py`), «Configuración → Agendas» |
| **domicilio**, extracción a domicilio | The extraccionista goes to the patient's address; an agenda of kind `home_visit` | `HomeVisit` (`app/domain/agenda.py`), form fields `home_visit`/`address`/`slot`, `app/services/desk/home_visit.py` |
| **reserva**, turno de domicilio | One slot booked for one request, with its own copy of address and price | `AgendaBooking`, `agenda_bookings` table, `book` (`app/services/agendas.py`), panel «Reservas» |
| **tramo** | «Hasta N km → $ precio»: a home visit's price by distance | `DistanceBand`, `quote` (`app/services/agendas.py`) |
| **sede** | A branch of the laboratory; each has its own LabWin base | `Sede` (`app/domain/tenant.py`), `sedes` table, form slot `sede_id` (filled without asking when the lab has only one: `Tenant.sole_sede`) |
| **mostrador** | The front desk the bot plays; the current engine | `app/services/desk/` (`DeskEngine`, `app/prompts/desk.py`). The older «mostrador pipeline» (ADR 0029–0060) is gone |
| **orden** (médica) | The doctor's order, sent as a photo or PDF | `orders` table, `OrderExtraction` (`app/domain/order.py`), outbox `order_extract`, `app/services/extraction.py` |
| **pedido**, solicitud | One intake in flight (with or without an order) | `requests` table = `IntakeForm` (`app/domain/form.py`); `kind` `order_photo` or `estudio_sin_orden` (walk-in) |
| **preingreso** | The order is prepared but not written: the laboratory has no LabWin API, so reception loads it by hand and enters the protocol | `Tenant.has_labwin_api = false` + `Tenant.will_write()` (`app/domain/tenant.py`), `ConversationState.PREINGRESO`, `QueueGroup.PREINGRESO` («Para cargar en LabWin»), `templates.closing_preingreso`; ADR 0100 |
| **sin orden** | The patient has no order: told to come to the sede, no LabWin write (ADR 0060) | `RequestKind.WALK_IN` = `estudio_sin_orden` |
| **estudio** | What the patient or the doctor writes («hemograma», «UROCULTIVO») | form slot `practices`, each with `as_written` |
| **práctica** | A row of LabWin's nomenclator; an estudio resolves to one or several (ADR 0079) | `practice_catalog` table, `Practice` (`app/domain/form.py`), `Abrev` sent to LabWin |
| **Nomen**, nomenclador | LabWin's practice table; outside production with the mock, the imported catalog | `LabwinTables` (`app/services/labwin_tables.py`), `resolve_nomen` / `spelling_key` / `covered_by` (`app/services/gates.py`) |
| **renglón** (de la orden) | One line read off an order; may be ambiguous or unknown | a `practices` entry with `candidates`, `removed`; `unread_practice_count` for lines that could not be read |
| **sinónimos** (antes «nombres recordados»), «Guardar como sinónimo para próximas órdenes (todos los laboratorios)» (antes «Recordar para próximas órdenes», «Usar siempre esta») | How a study is written → its LabWin practices, for good: saved by an operator, added by an admin, or loaded from the laboratory's list (`scripts.seed_practice_aliases`) | `practice_aliases` table, `app/repositories/practice_aliases.py` (ADR 0073/0079) |
| **Elegí la práctica** (was «Resolver prácticas») | Panel picker at the top of the dossier where an operator settles ambiguous lines | `app/services/practice_resolution.py`, `app/admin/practice_choice.py`, `DossierPractices.tsx` / `NomenPicker.tsx` |
| **obra social**, cobertura, prepaga | The patient's health insurer | `coverage_entries` (`CoverageEntry`), `app/services/coverage.py` (`chat_insurer`), tool `lookup_coverage`, form slot `coverage` |
| **particular** | Pays out of pocket, no insurer | form slot `particular`; written «Particular» in summary and closing |
| **condiciones de atención** | Curated per-insurer text, quoted verbatim, never rewritten | `coverage_entries.conditions_text` |
| **ObraSoc**, código Mutual | LabWin's insurer table and code | `coverage_entries.labwin_code` / `mutual_code`; gates in `app/services/gates.py` |
| **DNI**, documento | The patient's ID; LabWin identity is `TipoDoc` + `HClin` | form slot `dni`; the model only sees `dni_last4` |
| **alta** | Registering the order in LabWin | `confirm_order` (tool) → outbox `labwin_create_order` → `POST /Pacientes` (`app/providers/labwin.py`, `app/services/intake.py`), audited in `labwin_writes` |
| **«¿Confirmás el alta?»**, resumen | The summary the patient confirms before the alta | `app/services/desk/templates.py`; guarded by `requests.confirmation_hash` |
| **protocolo** | The number LabWin assigns to the order | `orders.labwin_numero`, `case_resolutions.protocol` |
| **cierre** («quedó registrada» / «Acercate a») | The closing message after the alta or a walk-in | `app/services/desk/templates.py` |
| **compuertas** | Pre-write checks against LabWin's tables | `app/services/gates.py`; they always block — a critical finding derives (ADR 0012/0018, tightened by 0101) |
| **freno de escrituras**, `writes_paused` | Emergency stop: a paused laboratory writes nothing and the case goes to a person | `WRITES_PAUSED` / `WRITES_PAUSED_TENANTS`, `Settings.writes_paused_for(slug)`, `labwin_writes.status=paused` (ADR 0101) |
| **derivar**, derivado | Hand the conversation to a person | tool `hand_off`, `derive_to_human` (`app/services/handoff.py`), state `DERIVADO_HUMANO`; dead-lettered work calls `give_up` (`app/services/handoff.py`) |
| **tomar / devolver** (el control), «Tomada por vos / por Ana», «Quitarle la conversación», «Tomadas por vos / por otros» | An operator takes over the thread or gives it back. A taken conversation is one operator's; another takes it from them after a warning; the queue splits taken conversations by holder | `take_control` / `return_control` (`app/services/handoff.py`), state `CONTROLADO_POR_HUMANO`, `conversations.controlled_by_operator_id` (ADR 0085) |
| **Finalizar** | An operator closes a handed-off case with an outcome | `finalize_case` (`app/services/handoff.py`), `case_resolutions` (ADR 0065), `FinalizeDialog.tsx` |
| **caso** | The stretch of a conversation since the patient came back after 24 h without writing; the agent and the dossier see only the current one | `conversations.case_started_at`, `CASE_IDLE` (`app/domain/conversation.py`), ADR 0090 |
| **abandonado** | A request the bot held with no patient message for 24 h, closed by the system | `FormStatus.ABANDONED`, outcome `abandoned`, `app/services/case_expiry.py` (ADR 0090) |
| **Cerradas** | Queue group: cases that ended (alta, «Finalizar», abandoned) until the patient writes again | `closed_at`, `QueueGroup.CLOSED` (ADR 0065 amendment) |
| **Mi perfil**, nombre visible, contraseña temporal | An operator's own account page; the name the panel shows for them; a password an admin issued that must be replaced before the console opens | `app/admin/profile.py`, `Profile.tsx`, `ChangePasswordScreen.tsx`; `operators.display_name` / `must_change_password` (ADR 0085) |
| **Usuarios**, contraseña temporal nueva, desactivar, «Hacer / Quitar administrador», «Eliminar» (solo sin actividad) | Configuration page where a laboratory's admins create accounts (operator or admin), issue a new temporary password, rename, change the role or deactivate them — any account but their own | `app/admin/operators.py`, `OperatorsConfig.tsx`, `IssuedPasswordDialog.tsx` (ADR 0085) |
| **Vos / Ana / Operador** (thread labels) | Who wrote a human message in the thread: «Vos» for the logged-in operator, the author's display name otherwise, «Operador» for messages from before authors were recorded | `messages.operator_id`, `MessageOut.author`, `groupLabel` in `ThreadPane.tsx` (ADR 0085) |
| **Reportar** (un problema del agente) | An operator sends the team a conversation where the agent got something wrong, with an optional note | `agent_reports`, `app/services/agent_reports.py`, `ReportDialog.tsx`, Slack reports channel (ADR 0086) |
| **«No le llegó»**, no entregado | A text WhatsApp did not take: shown dimmed in the thread with the reason; the agent's also hands the conversation to a person, without telling the patient | `messages.type = undelivered` (`content` JSON `{text, reason}`), `MessageOut.undelivered_reason`, `send_failure_reason` (`app/services/handoff.py`), ADR 0093 |
| **Sin responder** | A taken conversation whose latest message is the patient's: nobody answered since | `ConversationOut.awaiting_reply_since`, `RowMeta` in `QueuePane.tsx` (ADR 0085) |
| **panel**, consola | The operator SPA | `admin-ui/` served at `/admin-ui/`; API in `app/admin/` |
| **cola / hilo / expediente** | The panel's three panes: queue, thread, dossier | `QueuePane.tsx`, `ThreadPane.tsx`, `DossierPane.tsx` (+ `Dossier*.tsx`); the dossier is composed by `app/admin/dossier.py` (ADR 0080) |
| **nombre legible** (de un estudio) | A Nomen name in reading order and sentence case for the patient | `readable_study` (`app/services/study_names.py`, ADR 0081) |
| **«Ya incluida»** | An order line whose practices came with an earlier line (LabWin gets each once) | `DossierStudyOut.status = included` (`app/admin/dossier.py`) |
| **precio particular**, «valores particulares» | What a study costs without coverage, from the laboratory's list; the bot quotes it verbatim, one per study, never a sum (ADR 0096) | `practice_prices` table, `lookup_price` tool, `templates.particular_prices`, `scripts.seed_practice_prices`, «Configuración → Precios» (`app/admin/prices.py`, `PricesConfig.tsx`) |
| **falta confirmar** (precio) | A study on the price list whose practices the laboratory has not confirmed: listed in the panel, never quoted (ADR 0097) | `practice_prices` row with empty `abbreviations` and null `practices_key`; `status: "pending"` |
| **Configuración** | Panel section behind the header gear: obras sociales, prácticas, sinónimos (admin-only writes; ADR 0082) | `app/admin/config.py`, `app/admin/practices.py`; `SettingsLayout.tsx`, `CoverageConfig.tsx`, `PracticesConfig.tsx`, `PracticeAliases.tsx` |
| **«Probar»** | Panel probe: what the bot does with an insurer name | `chat_insurer` via `app/admin/config.py`; `CoverageProbe.tsx` |
| **turno** (del motor) | One model run over the unhandled messages of a conversation | outbox `conversation_turn`, `DeskEngine.process_turn`. Not a medical appointment: the bot never promises a «turno» |
| **bienvenida** | Code-owned first message: the assistant by its name, or the laboratory's unnamed assistant (ADR 0072) | `app/services/desk/templates.py`, `assistant_name` in `tenants*.json` |
| **número de WhatsApp**, línea de sede / central, prestar el número | A number a laboratory is reached on; it may belong to a sede. In staging a number is lent to the laboratory under test (ADR 0089) | `whatsapp_numbers`, `wa_numbers` in `tenants*.json`, `conversations.whatsapp_number_id` |
| **coexistencia** | The same number in the reception's WhatsApp Business app and on the Cloud API (ADR 0089; not built yet) | Embedded Signup, `smb_message_echoes` |
| **botones / lista** | Options the patient answers with a tap (ADR 0078) | tool `ask`, `app/services/desk/choices.py`, `messages.type = tap`, `messages.reply_to_wa_id` |
| **golden** | Outcome-graded scripted conversations against the real model | `scripts/golden/` (`python -m scripts.golden`); see `docs/runbook.md` |
| **mock** (LabWin) | Staging's LabWin, invented data | `mock_labwin/` (ADR 0021) |
