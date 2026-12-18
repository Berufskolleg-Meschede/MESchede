# Unit-Test-Konventionen und Testkatalog

Diese Datei erfasst Unit Tests, die aus Specs entstehen oder durch deren Umsetzung angepasst werden. Sie stellt die Nachvollziehbarkeit zwischen Spec, Akzeptanzkriterium und Test sicher.

## Pflege-Regeln

- Für jedes testbare Verhalten einer neuen oder geänderten Spec wird geprüft, ob ein passender Unit Test existiert.
- Neu angelegte und fachlich angepasste Unit Tests werden in dieser Datei erfasst.
- Rein technische Refactorings bestehender Tests ohne Verhaltensänderung werden nicht aufgenommen.
- Ein Eintrag wird angelegt, sobald der Testbedarf aus der Spec bekannt ist.
- Der State wird nach Implementierung und erfolgreicher Ausführung aktualisiert.
- Nicht durch Unit Tests abdeckbare Kriterien erhalten eine Begründung und die vorgesehene andere Prüfart.
- Testnamen und Dateipfade werden ausschließlich aus der tatsächlichen Implementierung übernommen und nicht vorab erfunden.

## State-Werte

| State | Bedeutung |
|---|---|
| `Planned` | Der Testbedarf ist aus der Spec abgeleitet, aber noch nicht umgesetzt. |
| `Implemented` | Der Test ist implementiert, wurde jedoch noch nicht erfolgreich ausgeführt. |
| `Passed` | Der Test wurde in der aktuellen Implementierung erfolgreich ausgeführt. |
| `NotApplicable` | Ein Unit Test ist ungeeignet; Begründung und alternative Prüfung sind dokumentiert. |

## Eintragsformat

Für jeden durch eine Spec entstehenden oder geänderten Test wird dieser Block ergänzt:

```markdown
## {Fachliches Testziel}

- **Spec:** {relativer Pfad zur Bugfix-Spec}
- **Akzeptanzkriterium:** {eindeutige, kurze Wiedergabe}
- **State:** Planned | Implemented | Passed | NotApplicable
- **Testdatei:** {tatsächlicher relativer Pfad oder „Noch nicht vorhanden“}
- **Test:** {tatsächlicher Testname oder „Noch nicht vorhanden“}
- **Prüft:** {beobachtbares Verhalten}
- **Ausführung:** {ausgeführter Testbefehl und Ergebnis oder „Noch nicht ausgeführt“}
- **Hinweis:** {Randfall, Begründung oder „Keiner“}
```

## Testkatalog

## I29 – Auftragsidentität und wiederholte Annahme

- **Spec:** `../../docs/specs/issue-29-order-production-overview.md`
- **Akzeptanzkriterium:** AC-18, AC-19: identische Annahme ohne zweiten Lauf; abweichender Inhalt ist Konflikt.
- **State:** Passed
- **Testdatei:** `backend/tests/test_order_repository.py`
- **Test:** `test_duplicate_acceptance_returns_same_run_after_repository_restart`, `test_changed_payload_is_rejected_without_another_order`, `test_equal_business_ids_in_different_types_do_not_collide`, `test_concurrent_identical_acceptances_persist_one_order`
- **Prüft:** Gleiche fachliche ID bei unterschiedlichem Auftragstyp; gleiche und abweichende Payloads, auch nach Wiederanlauf.
- **Ausführung:** `cd backend; python3 -m pytest -q --tb=short --order-test-db-url=postgresql+psycopg2://mes_test:mes_test@127.0.0.1:55429/mes_test`: 130 Passed am 2026-10-13, einschließlich Start-/Lauf-/Resettimeout.
- **Hinweis:** Backend-Verhaltenstests; konkrete Testnamen erst aus der Implementierung übernehmen.

## I29 – Eindeutige Produkteinheiten und Ergebnismengen

- **Spec:** `../../docs/specs/issue-29-order-production-overview.md`
- **Akzeptanzkriterium:** AC-07 bis AC-11: getrennte Mengen, Korrelation, keine Doppelzählung und Erfolg bei bestätigtem Auftragsabschluss.
- **State:** Passed
- **Testdatei:** `backend/tests/test_order_services.py`, `backend/tests/test_order_reliability.py`
- **Test:** `test_repeated_product_results_do_not_increment_quantities`, `test_completed_order_assumes_success_when_result_codes_are_unmapped`, `test_foreign_order_does_not_change_product_results`, `test_unknown_verified_product_codes_assume_success_after_completion`, `test_later_plc_contradiction_preserves_facts_and_requires_new_review`
- **Prüft:** Wiederholte Resultate, wiederverwendete PLC-Slots, fremde Läufe, unbekannte Ergebnisse und gemischte Gut-/Fehlresultate.
- **Ausführung:** `cd backend; python3 -m pytest -q --tb=short --order-test-db-url=postgresql+psycopg2://mes_test:mes_test@127.0.0.1:55429/mes_test`: 130 Passed am 2026-10-13, einschließlich Start-/Lauf-/Resettimeout.
- **Hinweis:** Synthetische Fixtures 11/12 sind ausdrücklich kein Live-Vertragsnachweis; echte Codes bleiben offen.

## I29 – Globaler Startausschluss und FIFO

- **Spec:** `../../docs/specs/issue-29-order-production-overview.md`
- **Akzeptanzkriterium:** AC-16, AC-17: höchstens ein Dispatch; ältester angenommener Auftrag zuerst.
- **State:** Passed
- **Testdatei:** `backend/tests/test_order_repository.py`, `backend/tests/test_order_dispatch.py`, `backend/tests/test_order_reliability.py`
- **Test:** `test_oldest_delivery_precedes_new_production_regardless_of_priority`, `test_concurrent_dispatchers_reserve_only_one_run`, `test_production_and_delivery_complete_in_global_fifo_order`, `test_only_one_worker_leader_can_write_until_connection_released`
- **Prüft:** Gleichzeitige Anforderungen beider Worker, gemischte Reihenfolge, gleiche Annahmezeit und ignorierte Produktions-/Lieferpriorität.
- **Ausführung:** `cd backend; python3 -m pytest -q --tb=short --order-test-db-url=postgresql+psycopg2://mes_test:mes_test@127.0.0.1:55429/mes_test`: 130 Passed am 2026-10-13, einschließlich Start-/Lauf-/Resettimeout.
- **Hinweis:** Zusätzlich Integrationstest für konkurrierende API-Aufrufe und dauerhaft gespeicherte Reihenfolge.

## I29 – Persistenz über Prozessneustart

- **Spec:** `../../docs/specs/issue-29-order-production-overview.md`
- **Akzeptanzkriterium:** AC-14, AC-15, AC-20: Aufträge, Reihenfolge und mögliche Übergabe bleiben nachvollziehbar.
- **State:** Passed
- **Testdatei:** `backend/tests/test_order_reliability.py`
- **Test:** `test_new_process_preserves_fifo_and_marks_uncertain_start_for_review`
- **Prüft:** Neustart mit wartenden Aufträgen und Unterbrechung zwischen möglichem Startschreiben und Bestätigung.
- **Ausführung:** `cd backend; python3 -m pytest -q --tb=short --order-test-db-url=postgresql+psycopg2://mes_test:mes_test@127.0.0.1:55429/mes_test`: 130 Passed am 2026-10-13, einschließlich Start-/Lauf-/Resettimeout.
- **Hinweis:** Durch echten neuen Pythonprozess mit unveränderter PostgreSQL-Testpersistenz geprüft; kein Anlagenneustartnachweis.

## I29 – Wiederanlaufabgleich ohne Doppelstart

- **Spec:** `../../docs/specs/issue-29-order-production-overview.md`
- **Akzeptanzkriterium:** AC-12, AC-13, AC-21: Annahme/Idle sind kein Abschluss; aktiver korrelierter Lauf wird nicht erneut gestartet.
- **State:** Passed
- **Testdatei:** `backend/tests/test_order_services.py`, `backend/tests/test_order_reliability.py`
- **Test:** `test_idle_after_unconfirmed_start_requires_review`, `test_active_correlated_run_is_preserved_on_recovery`, `test_recovery_finishes_partially_cleared_reset_without_losing_results`
- **Prüft:** Aktiver korrelierter Auftrag, sehr kurzer Lauf, fehlender Abschlussnachweis, fremder Auftrag und verlorene Verbindung.
- **Ausführung:** `cd backend; python3 -m pytest -q --tb=short --order-test-db-url=postgresql+psycopg2://mes_test:mes_test@127.0.0.1:55429/mes_test`: 130 Passed am 2026-10-13, einschließlich Start-/Lauf-/Resettimeout.
- **Hinweis:** Vorhandene Handshaketests bleiben Regressionseinstieg; simulierte PLC plus reale Abnahme erforderlich.

## I29 – Globale Reviewsperre und Bereitschaft

- **Spec:** `../../docs/specs/issue-29-order-production-overview.md`
- **Akzeptanzkriterium:** AC-22 bis AC-24: beide Startarten bei offenem Ausführungsreview oder fehlender PLC-Bereitschaft blockiert.
- **State:** Passed
- **Testdatei:** `backend/tests/test_order_repository.py`, `backend/tests/test_order_reliability.py`, `backend/tests/test_order_dispatch.py`
- **Test:** `test_uncertain_production_blocks_delivery_after_restart`, `test_manual_review_never_resets_active_plc_and_blocks_next_kind`, `test_status_zero_with_nonzero_count_is_not_ready`, `test_execution_timeout_preserves_reservation_and_requires_review`, `test_ready_order_starts_without_a_product_result_mapping`
- **Prüft:** Produktionsreview sperrt Lieferung und umgekehrt; mehrere offene Reviews; Review erledigt bei weiterhin aktiver oder unbekannter PLC.
- **Ausführung:** `cd backend; python3 -m pytest -q --tb=short --order-test-db-url=postgresql+psycopg2://mes_test:mes_test@127.0.0.1:55429/mes_test`: 130 Passed am 2026-10-13, einschließlich Start-/Lauf-/Resettimeout.
- **Hinweis:** Alle Aufrufwege müssen dieselbe backendseitige Sperre respektieren.

## I29 – Review ohne Pflichtnotiz und gültige Mengen

- **Spec:** `../../docs/specs/issue-29-order-production-overview.md`
- **Akzeptanzkriterium:** AC-27 bis AC-29: Bewertung und Mengen ohne Erklärung speicherbar; ungültige Angaben abgelehnt.
- **State:** Passed
- **Testdatei:** `backend/tests/test_order_services.py`, `backend/tests/test_orders_api.py`
- **Test:** `test_manual_review_without_note_keeps_unknown_quantities_unknown`, `test_review_rejects_total_above_plan_and_stale_version`, `test_review_http_rejects_invalid_quantities`, `test_http_review_without_note_is_idempotent_and_keeps_reservation`
- **Prüft:** Bekannte/unkannte Mengen, negative und gebrochene Werte, Sollmengenüberschreitung und Widerspruch zu belegten PLC-Mengen.
- **Ausführung:** `cd backend; python3 -m pytest -q --tb=short --order-test-db-url=postgresql+psycopg2://mes_test:mes_test@127.0.0.1:55429/mes_test`: 130 Passed am 2026-10-13, einschließlich Start-/Lauf-/Resettimeout.
- **Hinweis:** Unfertige Einheiten gelten nicht automatisch als Fehlteile; Erfolg setzt Gutmenge nicht automatisch auf Sollmenge.

## I29 – Review ohne Steuerungsbefehl oder Doppelzählung

- **Spec:** `../../docs/specs/issue-29-order-production-overview.md`
- **Akzeptanzkriterium:** AC-30, AC-32, AC-40: Review steuert PLC nicht; Wiederholung/Konkurrenz überschreiben Ergebnisse nicht unbemerkt.
- **State:** Passed
- **Testdatei:** `backend/tests/test_order_services.py`, `backend/tests/test_order_reliability.py`
- **Test:** `test_repeated_review_does_not_change_version_or_count_twice`, `test_competing_reviews_allow_only_one_version_update`, `test_manual_review_never_resets_active_plc_and_blocks_next_kind`
- **Prüft:** Kein Start/Stop/Reset beim Review; wiederholtes Speichern und konkurrierende Änderung derselben Bewertung.
- **Ausführung:** `cd backend; python3 -m pytest -q --tb=short --order-test-db-url=postgresql+psycopg2://mes_test:mes_test@127.0.0.1:55429/mes_test`: 130 Passed am 2026-10-13, einschließlich Start-/Lauf-/Resettimeout.
- **Hinweis:** Konkurrierende Speicheraufrufe zusätzlich mit Datenbankintegration prüfen.

## I29 – Resultatsicherung vor Quittierung

- **Spec:** `../../docs/specs/issue-29-order-production-overview.md`
- **Akzeptanzkriterium:** AC-39: verfügbare Endresultate werden vor möglichem Verlust durch MES-Quittierung dauerhaft gesichert.
- **State:** Passed
- **Testdatei:** `backend/tests/test_order_reliability.py`, `backend/tests/test_plc_order_gateway.py`
- **Test:** `test_failed_result_commit_does_not_acknowledge_plc`, `test_recovery_finishes_partially_cleared_reset_without_losing_results`, `test_reset_clears_inputs_then_count_then_command`, `test_foreign_order_is_not_reset_even_with_end_signal`, `test_failed_count_readback_never_sends_reset_command`, `test_cancel_waits_for_inflight_io_before_closing_gateway`
- **Prüft:** Laufende mit nach Reset verschwindenden Resultaten; fehlgeschlagene Speicherung darf keinen stillen Datenverlust erzeugen.
- **Ausführung:** `cd backend; python3 -m pytest -q --tb=short --order-test-db-url=postgresql+psycopg2://mes_test:mes_test@127.0.0.1:55429/mes_test`: 130 Passed am 2026-10-13, einschließlich Start-/Lauf-/Resettimeout.
- **Hinweis:** PLC-Simulator für Reihenfolge, PostgreSQL-Integration für Speicherbestätigung und Anlagenprüfung für tatsächlichen Datenlebenszyklus.

## I29 – Quellenstatus und Aktualität

- **Spec:** `../../docs/specs/issue-29-order-production-overview.md`
- **Akzeptanzkriterium:** AC-33 bis AC-36: gültige Resultate bleiben erhalten; Fehllesen erneuert keine Aktualität; stale/unknown bleiben erkennbar.
- **State:** Passed
- **Testdatei:** `backend/tests/test_order_repository.py`, `backend/tests/test_order_services.py`, `backend/tests/test_plc_order_gateway.py`
- **Test:** `test_source_failure_preserves_last_successful_observation`, `test_missing_and_stale_sources_are_not_reported_as_fresh`, `test_changed_feedback_during_snapshot_is_rejected`
- **Prüft:** Fehllesen, Reconnect, Zeitüberschreitung der konfigurierten Grenze, fehlende Erstbeobachtung und teilweise verfügbare Quelle.
- **Ausführung:** `cd backend; python3 -m pytest -q --tb=short --order-test-db-url=postgresql+psycopg2://mes_test:mes_test@127.0.0.1:55429/mes_test`: 130 Passed am 2026-10-13, einschließlich Start-/Lauf-/Resettimeout.
- **Hinweis:** Kontrollierte Uhr; keine echte Wartezeit nötig. Sichtbare UI-Kennzeichnung zusätzlich im Browser prüfen.

## I29 – Seitenstruktur, Dashboard und Datenzustände

- **Spec:** `../../docs/specs/issue-29-order-production-overview.md`
- **Akzeptanzkriterium:** AC-01 bis AC-06, AC-25, AC-26, AC-31, AC-37: getrennte Seiten, lesendes Dashboard, persistenter Prüfhinweis und Quellenkennzeichnung.
- **State:** NotApplicable
- **Testdatei:** `frontend/tests/orders.spec.ts`
- **Test:** `production: getrennte Queues und Prüfung nach Reload`, `delivery: getrennte Queues und Prüfung nach Reload`, `Dashboard kombiniert beide Bereiche und bleibt lesend`, `API-Ausfall erhält letzte Daten und kennzeichnet deren Veraltung`, `Erstausfall zeigt keine erfundenen Aufträge`, `Suche und Status senden echte Backendfilter`
- **Prüft:** Produktions-/Lieferansicht, Warte-/Produktqueue-Trennung, Dashboardlinks, manuell markierte Mengen, Reload und API-Ausfall ohne stillen Mock-Fallback.
- **Ausführung:** `cd frontend; npm run test:e2e`: 22 Passed, Chromium bei 1440×1000 und 390×844. Produktions-/Liefer-Screenshots visuell geprüft.
- **Hinweis:** UI-/Browserprüfungen statt reiner Backend-Unit-Tests; bekannte/fehlende Daten jeweils prüfen.

## I29 – Tastatur und responsive Bedienung

- **Spec:** `../../docs/specs/issue-29-order-production-overview.md`
- **Akzeptanzkriterium:** AC-38: Prüfung, Navigation und Tabelleninteraktion sind per Tastatur bedienbar.
- **State:** NotApplicable
- **Testdatei:** `frontend/tests/orders.spec.ts`
- **Test:** `Tastaturprüfung speichert unbekannte Mengen ohne Notiz`, `Versionskonflikt erhält Eingaben und verlangt explizite Aktualisierung`, `unsichere Speicherantwort wird mit derselben Anfrage-ID wiederholt`
- **Prüft:** Fokusreihenfolge, Reviewdialog, Beschriftungen, Linkziele und Tabellen auf Projektgeräten.
- **Ausführung:** `cd frontend; npm run test:e2e`: 22 Passed, Chromium bei 1440×1000 und 390×844. Produktions-/Liefer-Screenshots visuell geprüft.
- **Hinweis:** Manuelle Browser-/Geräteprüfung; Unit Tests allein belegen Bedienbarkeit nicht.

## I29 – Reale PLC-Korrelation und Laufabnahme

- **Spec:** `../../docs/specs/issue-29-order-production-overview.md`
- **Akzeptanzkriterium:** AC-08, AC-10, AC-13, AC-20, AC-21, AC-24, AC-39: verifizierte Identitäten, Übergänge und Resultatsicherung.
- **State:** NotApplicable
- **Testdatei:** Noch nicht vorhanden
- **Test:** Noch nicht vorhanden
- **Prüft:** Realer Produktions- und Lieferlauf, kurze Läufe, alte Resultate, Abbruch/Reconnect/Neustart sowie Bereitschaft beider Slots.
- **Ausführung:** Noch nicht ausgeführt
- **Hinweis:** Anlagenprotokoll mit erwarteten/tatsächlichen Werten erforderlich. Keine Live-Abnahme allein aufgrund simulierter Tests.

## I29 – Migration, HTTP und Proxy

- **Spec:** `../../docs/specs/issue-29-order-production-overview.md`
- **Akzeptanzkriterium:** AC-01 bis AC-04, AC-14 bis AC-19, AC-25 bis AC-30, AC-37, AC-40.
- **State:** Passed
- **Testdatei:** `backend/tests/test_order_migrations.py`, `backend/tests/test_orders_api.py`, `frontend/tests/proxy.spec.ts`.
- **Test:** `test_fresh_migration_creates_order_domain_and_initial_state`, `test_upgrade_preserves_existing_machine_and_user_rows`, `test_pages_filter_before_pagination_and_share_global_review`, `test_injected_app_lifespan_works_without_live_plc`, `Proxy erhält Pfad, Query, Reviewinhalt und Konfliktstatus`.
- **Prüft:** Upgrade ohne Verlust bestehender Daten, globaler Prüfhinweis, Filter vor Pagination, injizierter App-Lifecycle und echter Next-HTTP-Transport.
- **Ausführung:** Backendregression: 130 Passed. `npm run test:e2e`: 22 Passed, Proxy in beiden Browserprojekten erfolgreich.
- **Hinweis:** Jede DB-Prüfung verwendet ausschließlich ein isoliertes zufälliges PostgreSQL-Schema. Kein Laden produktiver env-Dateien. HTTP-Transportfixture ist im Frontend-Testordner.

## I29 – Beobachtungsintervalle und UI-Mengenvalidierung

- **Spec:** `../../docs/specs/issue-29-order-production-overview.md`
- **Akzeptanzkriterium:** AC-29, AC-35, AC-38.
- **State:** Passed
- **Testdatei:** `backend/tests/test_order_domain.py`, `frontend/tests/orders.spec.ts`.
- **Test:** `test_invalid_observation_intervals_are_rejected`, `ungültige Gesamtmenge bleibt im Dialog und sendet keine Bewertung`.
- **Prüft:** Nicht endliche/ungültige Pollingwerte werden abgelehnt; zu hohe Gesamtmenge bleibt als beschrifteter Fehler im Reviewdialog ohne HTTP-Speicherung.
- **Ausführung:** Backend: 130 Passed; Playwright: 22 Passed am 2026-10-13.
- **Hinweis:** Backend validiert Mengen weiterhin unabhängig von der Browserprüfung.

## Ausführungsstand Issue 29

- Backend: **130 Passed** in 7,24 s, echte isolierte PostgreSQL-Schemas und separater Prozess.
- Browser: **22 Passed** in 7,4 s, Chromium bei 1440×1000 und 390×844; Screenshots der beiden Seiten, des Dashboards und des Reviewdialogs visuell geprüft.
- Frontendbuild, TypeScript und ESLint der geänderten/neuen Dateien erfolgreich. `git diff --check` erfolgreich.
- Bestehender Toolhinweis: baseline-browser-mapping ist veraltet; kein aufgabenfremdes Dependency-Upgrade vorgenommen.
- Keine echte PLC kontaktiert oder geschrieben. Reale Produktstatuscodes/Identitäten, vollständiger Reset-Lebenszyklus, physische Laufabnahme sowie Projektgeräteprüfung bleiben offen.

## I29 – Expliziter Testdaten-Wrapper

- **Spec:** `../../docs/specs/issue-29-ui-preview.md`.
- **Akzeptanzkriterium:** PV-01 bis PV-07: bestehende UI, Kennzeichnung, globaler Lauf/FIFO, temporäre Bewertung/Reset und explizite Aktivierung ohne PLC-/DB-Zugriff.
- **State:** Passed
- **Testdatei:** `frontend/tests/preview/store.test.mjs`, `frontend/tests/preview/ui.spec.ts`, `frontend/tests/orders.spec.ts`.
- **Test:** `Vorschau besitzt einen reservierten Lauf und typspezifische FIFO-Ansichten`, `Bewertung ist idempotent und überschreibt keine neue Version`, `Unklar und widersprüchliche Mengen bleiben erkennbar`, `Zurücksetzen entfernt Bewertungen und alte Laufreferenzen`, `Suche und Status werden vor der Pagination kombiniert`, `bestehende UI zeigt gekennzeichnete Testdaten und temporäre Bewertungen`, `Dashboard kombiniert beide Bereiche und bleibt lesend`.
- **Prüft:** Rein lokaler API-Speicher, tatsächliche bestehende Seiten/Proxy, manuelle Mengen statt Doppelzählung, Reload, Reset und keine Vorschaukennzeichnung im normalen Modus.
- **Ausführung:** `cd frontend; npm run test:preview`: 5 Speichertests und 2 Browserfälle bestanden. TypeScript/ESLint und Produktionsbuild erfolgreich; normaler Browserregressionslauf einschließlich fehlender Vorschaukennzeichnung: 22 Passed.
- **Hinweis:** Wrapper braucht Node.js 22.14+ und bindet nur `127.0.0.1:3030`/`127.0.0.1:18030`. Kein echter PLC-/Persistenznachweis; Hauptspec bleibt wegen Anlagenabnahme Modified.

## I30 – Erfassung und Queueaufbau

- **Spec:** `../../docs/specs/issue-30-manual-order-start.md`.
- **Akzeptanzkriterium:** AC-02, AC-16, AC-18 bis AC-20.
- **State:** Passed
- **Testdatei:** frontend/tests/manual-orders.spec.ts, backend/tests/test_order_input.py.
- **Test:** Queueaufbau und kompletter Inhaltsvergleich beachten alle wirksamen Werte; Ungültige Menge und Seriennummernüberlauf bleiben vor dem POST sichtbar; test_serial_range_overflow_is_rejected_before_admission.
- **Prüft:** Deterministische Zeilenexpansion, fortlaufende Seriennummern bis 65535, ungültige Bruchmengen und serverseitiger Seriennummernbereich.
- **Ausführung:** Siehe gemeinsamer Ausführungsstand unten.
- **Hinweis:** Synthetische Produkte und keine echten Anlagenwerte.

## I30 – Vorbelegung und Kopfvalidierung

- **Spec:** `../../docs/specs/issue-30-manual-order-start.md`.
- **Akzeptanzkriterium:** AC-06, AC-09 bis AC-12, AC-22.
- **State:** Passed
- **Testdatei:** backend/tests/test_order_input.py, frontend/tests/manual-orders.spec.ts.
- **Test:** test_header_rejects_values_before_plc_write; test_plant_time_is_local_and_has_no_offset; test_reserved_ids_cannot_hide_the_order_detail; production: gemischter Auftrag wird geprüft und angenommen; delivery: gemischter Auftrag wird geprüft und angenommen.
- **Prüft:** Anlagenzeitzone, offsetfreie Zeit, DATE-Grenzen, reservierte IDs, getrennte Identifikatoren, leere Kundennummer und editierte Prioritäts-/Parameterwerte.
- **Ausführung:** Siehe gemeinsamer Ausführungsstand unten.
- **Hinweis:** Browserfälle verwenden America/New_York, während die Anlagenzeit Europe/Berlin ist. Kein Live-Nachweis der Anlagenzeitzone.

## I30 – PLC-Katalog und nutzbare Kapazität

- **Spec:** `../../docs/specs/issue-30-manual-order-start.md`.
- **Akzeptanzkriterium:** AC-13 bis AC-15, AC-17, AC-21.
- **State:** Passed
- **Testdatei:** backend/tests/test_order_input.py, frontend/tests/manual-orders.spec.ts.
- **Test:** test_catalog_uses_record_ids_skips_zero_and_counts_contiguous_slots; test_capacity_and_product_text_are_authoritative; test_catalog_failure_blocks_first_admission; test_product_id_requires_plc_integer; Unbekannter Katalog sperrt die Erfassung ohne Ersatzprodukte; Während ausbleibender Aktualisierung sperren veraltete Katalogdaten den Prüfschritt.
- **Prüft:** Katalogindex 0 wird ausgelassen; ID 42 stammt aus Eintrag 1; Slotlücke begrenzt Kapazität; Texte und Ganzzahlen sind autoritativ; Quellenfehler und Veraltung sperren Annahme.
- **Ausführung:** Siehe gemeinsamer Ausführungsstand unten.
- **Hinweis:** Ausschließlich synthetische OPC-UA-Knoten. Reale Feldnamen und Slotgrenzen sind auf Benutzerwunsch noch ungeprüft.

## I30 – Vorschlagsrennen und dauerhafte Annahme

- **Spec:** `../../docs/specs/issue-30-manual-order-start.md`.
- **Akzeptanzkriterium:** AC-04, AC-05, AC-07, AC-08, AC-25, AC-26, AC-36.
- **State:** Passed
- **Testdatei:** backend/tests/test_order_input.py, backend/tests/test_order_repository.py, backend/tests/test_order_dispatch.py.
- **Test:** test_input_context_is_read_only_and_suggests_independently; test_concurrent_free_number_suggestions_are_rechecked_at_admission; test_valid_admission_and_complete_detail_without_second_run; test_concurrent_identical_acceptances_persist_one_order; test_oldest_delivery_precedes_new_production_regardless_of_priority.
- **Prüft:** Lesende unabhängige Vorschläge, gleichzeitiger Nummernkonflikt, beide POST-Wege, identische Wiederholung trotz Katalogausfall, Inhaltskonflikt und bestehendes globales FIFO.
- **Ausführung:** Siehe gemeinsamer Ausführungsstand unten.
- **Hinweis:** Echte PostgreSQL-Locks in isolierten Testschemas; keine echte PLC und keine Projektdatenbank.

## I30 – Vollständiger Inhaltsabgleich

- **Spec:** `../../docs/specs/issue-30-manual-order-start.md`.
- **Akzeptanzkriterium:** AC-27 bis AC-31.
- **State:** Passed
- **Testdatei:** frontend/tests/manual-orders.spec.ts.
- **Test:** Verlorene Antwort wird ohne zweiten POST aus gespeichertem Inhalt aufgeklärt; Nach 404 wiederholt die UI exakt denselben Inhalt nach vorherigem GET; Abgleichausfall und Reload erzeugen keinen weiteren POST; Abweichender gespeicherter Kopfwert wird nicht als Annahme übernommen; Unvollständiger Detailinhalt bleibt unklar und gibt keinen neuen Entwurf frei; Speicherfehler verhindert den ersten POST.
- **Prüft:** POST/GET-Reihenfolge, unveränderte Wiederholung, Reload ohne weiteren POST, Vollständigkeit des Inhalts und gesicherter Versuch vor dem ersten Senden.
- **Ausführung:** Siehe gemeinsamer Ausführungsstand unten.
- **Hinweis:** Browsernachweis mit simulierten HTTP-Antworten; keine echte verlorene PLC-Antwort provoziert.

## I30 – Bestätigung und Verfolgung im Browser

- **Spec:** `../../docs/specs/issue-30-manual-order-start.md`.
- **Akzeptanzkriterium:** AC-01, AC-03, AC-23, AC-24, AC-32 bis AC-35, AC-37, AC-40.
- **State:** NotApplicable
- **Testdatei:** frontend/tests/manual-orders.spec.ts, frontend/tests/orders.spec.ts, frontend/tests/proxy.spec.ts.
- **Test:** production: gemischter Auftrag wird geprüft und angenommen; delivery: gemischter Auftrag wird geprüft und angenommen; Doppelklick und Escape während des Sendens verändern keinen Request; Belegter Konflikt erhält bearbeitbare Eingaben; Detailausfall erhält bestätigte Annahme und letzte Fakten ohne neuen POST; Dashboard kombiniert beide Bereiche und bleibt lesend.
- **Prüft:** Zusammenfassung vor POST, Requestsperre, Annahme ohne behaupteten Start, Filterauflösung, gezieltes Detailpolling und Erhalt nach Nachladefehler.
- **Ausführung:** Siehe gemeinsamer Ausführungsstand unten.
- **Hinweis:** Unit Tests sind dafür nicht ausreichend. Alternative Browserprüfung erfolgreich; NotApplicable bezeichnet nur die Unit-Prüfart, nicht einen fehlenden Browsernachweis. Reale Anlagenläufe bleiben offen.

## I30 – Tastatur und schmale Dialoge

- **Spec:** `../../docs/specs/issue-30-manual-order-start.md`.
- **Akzeptanzkriterium:** AC-38, AC-39.
- **State:** NotApplicable
- **Testdatei:** frontend/tests/manual-orders.spec.ts.
- **Test:** Enter im Erfassungsschritt bestätigt keinen Auftrag und Abbrechen stellt Fokus wieder her; Ungültige Menge und Seriennummernüberlauf bleiben vor dem POST sichtbar; production: gemischter Auftrag wird geprüft und angenommen; delivery: gemischter Auftrag wird geprüft und angenommen.
- **Prüft:** Fokus auf Feldfehler, Enter ohne POST, Fokusrestauration, scrollbar erreichbare Bestätigung und Dialogbreite bei 390×844.
- **Ausführung:** Siehe gemeinsamer Ausführungsstand unten.
- **Hinweis:** Alternative Browserprüfung und visuelle Kontrolle erfolgt; keine vollständige Assistenztechnik-/Projektgeräte-Zertifizierung.

## Ausfuehrungsstand Issue 30

- **Backend:** `/private/tmp/meschede-issue30/venv/bin/python -m pytest tests -q --tb=short --order-test-db-url=postgresql+psycopg2://mes_test:mes_test@127.0.0.1:55429/mes_test`, ausgeführt im Backendverzeichnis: **211 bestanden, 2 fehlgeschlagen** in 9,42 s. Alle **22** neuen parametrierten Erfassungsfälle bestanden.
- **Bestehende Fehler:** `test_pages_filter_before_pagination_and_share_global_review` (aufgefüllte ID-Suche) und `test_message_id_can_supply_missing_event_id` (naiver Lagerzeitstempel). Beide gezielt gegen unveränderten HEAD in einer temporären Kopie reproduziert: dieselben zwei Fehler. Keine ungefragten Korrekturen daran.
- **Browserregression:** `npx playwright test tests/manual-orders.spec.ts tests/orders.spec.ts tests/proxy.spec.ts`: **56 bestanden** in 20,1 s, eigener webpack-Produktionsbuild, Desktop und 390×844, manuelle Erfassung mit Browserzeitzone America/New_York. Enthält Nachladefehler und expliziten Produktkatalogabgleich ohne Auftrag auf Desktop und schmalem Bildschirm.
- **TypeScript und Lint:** `npx tsc --noEmit` erfolgreich; ESLint auf den geänderten Frontenddateien erfolgreich. Bestehender Hinweis zu `baseline-browser-mapping`; keine aufgabenfremde Aktualisierung.
- **Build/Ansicht:** Separater Turbopack-Produktionsbuild erfolgreich; abschließender Browserlauf verwendet erfolgreich webpack-Produktionsbuild ohne Hot Reload. Zusammenfassung auf Desktop/schmalem Bildschirm geprüft; schmaler Dialog scrollt zu Tabelle und Bestätigung.
- **Testumgebung:** Bereits vorhandener isolierter Container `meschede-issue29-test-db`; keine Projektdaten als Testdatenbank. Das fehlende Paket `pika==1.3.2` wurde nur in einer temporären Python-Umgebung ergänzt.
- **Anlage:** Am 15.10.2026 auf ausdrücklichen Benutzerauftrag Katalog und beide Queue-Kapazitäten rein lesend bestätigt und DB-Import ausgeführt: sechs Produkte, je 33 Slots. Keine PLC-Schreibzugriffe oder Testaufträge. Standardwertsemantik und Abnahme echter Aufträge bleiben offen.

## I30 – Persistenter SPS-Produktkatalog

- **Spec:** `../../docs/specs/issue-30-manual-order-start.md`, Ergänzung vom 15.10.2026.
- **Akzeptanzkriterium:** CAT-01 bis CAT-07.
- **State:** Passed
- **Testdateien:** `backend/tests/test_product_catalog.py`, `test_order_input.py`, `test_order_migrations.py`, `test_worker_diagnostics.py`; `frontend/tests/manual-orders.spec.ts`.
- **Prüft:** Idempotente Persistenz über Repository-Neustart, Bauplandaten, Umbenennung/Deaktivierung ohne Löschen, verspätete Snapshots, typspezifische Kapazitäten, Erhalt bei Fehlern, Veraltung, getrennte Gateway-Lebensdauer ohne Blockierung der Auftragsbeobachtung, rein DB-gestützte Annahme/Vorbereitung, expliziter Abgleich ohne Start, additive Migration und Browserbutton ohne Auftrags-POST.
- **Ausführung:** Vollständige Backendregression: 211 bestanden, nur die beiden oben dokumentierten Bestandsfehler. Browser: 56 bestanden. TypeScript und ESLint auf geänderten Dateien erfolgreich. Migration zusätzlich auf lokaler Projektdatenbank angewendet; Katalogimport ohne Workerstart.
- **Abgrenzung:** Ein live ausgelesener Katalog bestätigt keine erfolgreiche Produktion über die neue UI.

## B1 – Lagerbestand für unbekannten Artikel

- **Spec:** `../spec/B1 Lagerbestand für unbekannten Artikel.md`
- **Akzeptanzkriterium:** B1-01 bis B1-04.
- **State:** Passed
- **Testdatei:** `backend/tests/test_storage_api.py`
- **Test:** `test_post_storage_for_unknown_article_returns_404`, `test_post_storage_for_known_article_is_saved`, `test_post_second_storage_for_same_article_returns_409`, `test_patch_storage_to_unknown_article_returns_404`
- **Prüft:** 404 ohne Speichern für unbekannte Artikel beim Anlegen und Ändern, unverändertes Anlegen für vorhandene Artikel, 409 mit Rollback bei doppeltem Bestand.
- **Ausführung:** `DATABASE_URL=… python -m pytest tests/test_storage_api.py`: 4 bestanden; ohne die Korrektur schlagen 3 der 4 Tests fehl. Vollständige Backendregression: 151 bestanden, 69 übersprungen (PostgreSQL-Opt-in), 1 Bestandsfehler `test_storage_consumer.py::test_message_id_can_supply_missing_event_id`, der auf `main` identisch auftritt.
- **Hinweis:** Die Tests nutzen eine Fake-Sitzung; der echte Fremdschlüssel wurde zusätzlich in der lokalen Produktionssimulation reproduziert.

## I92 – Ausgehende Auftragsereignisse

- **Spec:** `../../docs/specs/issue-92-webhooks.md`
- **Akzeptanzkriterien:** WH-01 bis WH-04.
- **State:** Passed
- **Testdateien:** `backend/tests/test_webhooks.py`, `backend/tests/test_order_migrations.py`.
- **Tests:** `test_webhook_api_admission_filtering_and_dashboard_status`, `test_rollback_and_review_transitions`, `test_claim_expiry_retry_and_deactivation`, `test_retry_limit_preserves_the_order`, `test_sender_uses_standard_signature_and_never_follows_redirects`, `test_sender_retries_on_timeout`, `test_configuration_validates_fixed_https_targets`, `test_app_lifecycle_sends_order_events` und die Migrationstests.
- **Prüft:** Registrierung ohne Token, Ereignisfilter, transaktionale Erzeugung, Rollback, Statusübergänge für beide Auftragsarten, Reservierung mit konkurrierenden Workern, begrenzte Wiederholung, Deaktivierung, Signatur, HTTPS-Konfiguration und Hintergrundtask.
- **Ausführung:** `python -m pytest -q --tb=short` im Backendverzeichnis nach dem Rebase auf `main` (`0c5bf0f`). 255 Tests bestanden gegen isoliertes PostgreSQL und RabbitMQ. Der HTTP-Empfänger war simuliert.

## I93 – OPC-UA-Blockzugriffe und Schreibreihenfolge

- **Spec:** [Blockweises Lesen und Schreiben](../../docs/specs/issue-93-opc-ua-block-access.md)
- **Akzeptanzkriterien:** AC-01 bis AC-07
- **State:** Passed
- **Testdateien:** `backend/tests/test_opc_ua_client.py`, `backend/tests/test_plc_order_gateway.py`, `backend/tests/test_plc_storage_gateway.py`, `backend/tests/test_order_input.py`
- **Neue Tests:** `test_browse_caches_children_from_all_pages`, `test_server_limits_are_applied_independently_for_reads_and_writes`, `test_explicit_over_limit_rejection_shrinks_only_unprocessed_write_batch`, `test_unconfirmed_data_write_is_never_retried_or_followed_by_start`, `test_read_batch_distinguishes_optional_bad_status_from_required_value`, `test_stale_node_is_resolved_again_for_reads_but_writes_are_not_repeated`.
- **Prüft:** Wiederverwendung des Browse-Ergebnisses, getrennte Serverlimits, verkleinerte Blöcke nach eindeutiger Ablehnung, Startausschluss bei unbestätigten Schreibzugriffen und erneute Auflösung bei rein lesenden Zugriffen.
- **Ausführung:** `python3 -m pytest -q -rs --tb=short` im Backend mit isoliertem PostgreSQL und RabbitMQ. 252 bestanden.
- **Anlagenabnahme:** AC-08 misst den Zeitgewinn am lokalen Server. Die Prüfung der Ziel-SPS steht aus.

## B1 – Abgebrochener OPC-UA-Request als Verbindungsfehler

- **Spec:** `../spec/B1 Auftragsworker überlebt OPC-UA-Abbruch während einer Anfrage.md`
- **Akzeptanzkriterium:** AC-01 bis AC-07: Abbruch mitten in einer Anfrage ist ein Verbindungsfehler; der Worker überlebt und baut neu auf; echtes Taskcancel bleibt ein Cancel und wartet auf laufendes I/O.
- **State:** Passed
- **Testdatei:** `backend/tests/test_plc_order_gateway.py`, `backend/tests/test_plc_storage_gateway.py`, `backend/tests/test_worker_diagnostics.py`
- **Test:** `test_request_cancelled_by_connection_loss_is_reported_as_connection_error` (AC-01), `test_read_interrupted_mid_request_raises_connection_error` im Auftragsgateway (AC-02) und im Lagergateway (AC-03), `test_worker_survives_opc_ua_request_interrupted_by_connection_loss` (AC-04, AC-05), `test_task_cancel_stays_cancel_when_inflight_request_is_interrupted` (AC-06), bestehend `test_cancel_waits_for_inflight_io_before_closing_gateway` (AC-07)
- **Prüft:** Eine Operation wirft im Gateway-Executor `concurrent.futures.CancelledError` wie python-opcua beim Verbindungsabbruch. Geprüft werden Fehlerart beim Aufrufer, Workerstatus, Reconnect und fortgesetztes Polling sowie das Cancel beim gleichzeitigen Stoppen.
- **Ausführung:** Am 2026-12-18 mit Python 3.13.7 im Backendverzeichnis: `python -m pytest -q --tb=short tests --order-test-db-url=postgresql+psycopg2://mes_test:mes_test@127.0.0.1:55430/mes_test` (mit gleichem `DATABASE_URL`, isolierter Wegwerf-Container `postgres:18.3-alpine3.23`): 213 bestanden, 13 fehlgeschlagen. Dieselben 13 Fehler treten auf unverändertem `main` (c8dc7e5) auf (208 bestanden), sie hängen nicht mit dem Bugfix zusammen. Ohne Fix scheitern AC-01 bis AC-04. AC-06 bestand vorher nur, weil der Fehler selbst als Cancel ankam.
- **Hinweis:** Kein echter SPS- oder OPC-UA-Server-Abbruch. Kein Python-Linter im Projekt konfiguriert; `git diff --check` erfolgreich.

## RabbitMQ-Lagersnapshot

- **Spec:** `../../docs/specs/rabbitmq-lagersnapshot.md`
- **Akzeptanzkriterium:** AC-01 bis AC-07: sechs Snapshot-Nachrichten mit Lesezeitpunkt, feste Zuordnung, Publisher-Confirm, genau ein Auslöser je Übergang auf lesbar, Wiederholung höchstens einmal gleichzeitig, Anfrage-Route mit `200`/`503`, kein Auslöser ohne `RABBITMQ_URL`.
- **State:** Passed
- **Testdatei:** `backend/tests/test_storage_snapshot.py`
- **Test:** `test_product_fields_cover_the_six_catalog_products_and_exist_on_the_snapshot` (AC-02), `test_publish_sends_one_snapshot_per_product_over_one_connection`, `test_each_publication_gets_new_event_ids` (AC-01), `test_client_publishes_snapshot_with_quantity_and_without_delta` (AC-03), `test_read_failure_reconnects_the_gateway_and_raises`, `test_trigger_retries_until_the_publication_succeeds`, `test_trigger_gives_up_after_the_maximum_number_of_attempts`, `test_trigger_retries_after_a_broker_error`, `test_trigger_runs_at_most_once_at_a_time` (AC-05), `test_worker_reports_the_transition_to_online_once`, `test_worker_without_callback_and_with_failing_callback_keeps_running` (AC-04), `test_request_publishes_the_snapshot`, `test_request_returns_503_when_the_plc_cannot_be_read`, `test_request_returns_503_when_the_broker_does_not_confirm`, `test_request_returns_503_without_a_configured_broker` (AC-06, AC-07)
- **Prüft:** Format und Zuordnung ohne echten Broker (Fake-Client und Fake-Channel), Auslöser, Wiederholungs- und Einmal-Logik mit Fake-Gateway, HTTP-Vertrag der Route.
- **Ausführung:** Am 2026-12-18 mit Python 3.14 im Backendcontainer: `python -m pytest tests/test_storage_snapshot.py -q`: 15 bestanden. Gesamtlauf `python -m pytest -q` im Backendcontainer gegen Wegwerf-PostgreSQL und -RabbitMQ: 260 bestanden, 3 fehlgeschlagen (`tests/test_startup_script.py`); dieselben 3 Fehlschläge treten auf unverändertem `main` (c76d411) auf (245 bestanden).
- **Hinweis:** Kein echter SPS- und kein echter Broker-Test in dieser Datei; der Ablauf Worker-Auslöser → Snapshot → Broker und die Anfrage-Route wurden lokal mit simuliertem OPC-UA-Server (nur Lagerknoten) und echtem RabbitMQ geprüft; der Auftragsworker selbst lief dabei nicht gegen die Simulation.

## I6 – Vernetzungsansicht

- **Spec:** `../../docs/specs/integration-debug-view.md`
- **Akzeptanzkriterium:** AC-01 bis AC-14.
- **State:** NotApplicable
- **Testdatei:** Keine; ein Playwright-Browsertest wurde auf Wunsch des Benutzers ausgelassen.
- **Test:** Keiner.
- **Prüft:** Die Seite ist reine Anzeige ohne Fachlogik; ein Unit Test ist ungeeignet, der vorgesehene Browsertest wurde auf Wunsch des Benutzers ausgelassen. Stattdessen manuelle Prüfung gegen die lokale Simulation (MES-Backend `main` auf Port 51031, simulierte SPS, ERP-Simulation): Bereitschaft „ERP-Anbindung bereit“ mit allen vier Prüfpunkten, 10 ERP-Aufträge neueste zuerst, live angelegter Auftrag `ERP-FA-11` erscheint als letzter Eingang (Eingang → Start 6 s, Laufzeit 2 s), RabbitMQ-Ausgang ohne offene Ereignisse, Eingang „Nicht konfiguriert“, Webhooks „Nicht konfiguriert“; ausschließlich `GET`-Anfragen; keine horizontale Seitenverschiebung bei 1400 und 390 px.
- **Ausführung:** Am 18.12.2026: `npx tsc --noEmit` und `npx eslint` auf geänderte Dateien erfolgreich, `next build` erfolgreich; manuelle Sichtprüfung per Screenshot (Desktop 1400 px, Mobil 390 px).
- **Hinweis:** Störungs-, Ausfall-, Webhook-Zustellungs- und >200-Fälle (AC-05 bis AC-11, AC-13) wurden nicht im Browser nachgestellt, da die Simulation diese Zustände nicht zeigt; sie sind nur durch Codeprüfung belegt. Das Simulationsbackend enthält #107 noch nicht; die SPS-Lagerbeobachtung erschien dort erwartungsgemäß als „Nicht verfügbar“, der Zustand mit `plc_storage` ist nur durch Codeprüfung belegt.
