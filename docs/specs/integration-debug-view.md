# Vernetzungsansicht (ERP-Anbindung aus Sicht des MES)

## Meta

- **State:** Implemented
- **Stand:** 18.12.2026
- **Status:** Umgesetzt; Sichtprüfung gegen die lokale Simulation (MES-Backend `main`, simulierte SPS, ERP-Simulation). Browsertests auf Wunsch des Benutzers ausgelassen. Störungsfälle und Prüfung gegen die Produktivumgebung stehen aus.
- **Issue:** Kein GitHub-Issue; Anforderung vom 18.12.2026 (Fehlersuche ERP-Anbindung).
- **Idee:** [I6 Vernetzungsansicht ERP-MES](../../Harness/harness/ideas/I6%20Vernetzungsansicht%20ERP-MES.md)

## User Story

Als Betreuer der Anlage möchte ich auf einer Seite sehen, welche Aufträge das ERP an das MES übergeben hat, wie weit sie gekommen sind, ob das MES neue Aufträge annehmen und starten kann und was das MES nach außen meldet, damit ich eine gestörte ERP-Anbindung ohne Swagger, Datenbank oder Logs eingrenzen kann.

## Description

Neue Seite `/integration` mit dem Navigationseintrag **Vernetzung**. Die Seite ist rein lesend und ruft ausschließlich bestehende `GET`-Endpunkte über die Frontend-Proxys auf. Prozess- und Backendlogik bleiben unverändert.

## Datenquellen

| Abschnitt | Endpunkt (über Proxy) | Verwendete Felder |
| --- | --- | --- |
| ERP-Aufträge, SPS, Startsperre | `GET /api/mes/productionorder/?search=ERP-FA-&limit=200&offset=…` | `orders[]`, `filtered_total`, `total`, `dispatch`, `source`, `reviews`, `stale_after_s` |
| Auftragsworker | `GET /api/mes/productionorder/queue-status` | `worker_running`, `worker_phase`, `queue_size`, `current_order_id`, `last_error` |
| Auftragsannahme | `GET /api/mes/orders/input-context?order_type=production` | `available`, `error`, `products`, `capacity`, `observed_at` |
| RabbitMQ | `GET /api/storage/status` | `plc_storage.*` (ab #107), `outbound.*`, `inbound.*` |
| Webhooks | `GET /api/webhooks/event-types`, `/api/webhooks/subscriptions`, `/api/webhooks/subscriptions/{target_id}/deliveries?limit=10` | Ereignistypen, Abos, Zustellungen |

`/api/mes/*` nutzt `MES_BACKEND_URL`, `/api/*` nutzt `BACKEND_INTERNAL_URL`; beide sind im Produktions-Compose gesetzt.

## Soll-Verhalten

- **Zusammenfassung:** „ERP-Anbindung bereit“, „eingeschränkt“ oder „gestört“ mit allen auffälligen Prüfpunkten und deren Grund. Antworten alle Auftrags-Endpunkte nicht, lautet sie „MES-Backend nicht erreichbar“ mit der Proxymeldung.
- **Prüfpunkte:** Auftragsannahme (Störung bei `available: false`, Grund aus `error`), Auftragsworker (Störung, wenn nicht laufend; Warnung bei `last_error`), SPS-Verbindung (Störung bei `disconnected`, Warnung bei veralteten oder unbestätigten Daten), Auftragsstart (Warnung bei `dispatch.reason`). Offene Laufprüfungen verlinken wie im Dashboard auf die Auftragsseite.
- **ERP-Aufträge:** nur IDs mit Präfix `ERP-FA-`, neueste Annahme zuerst. Hervorgehoben: Zeitpunkt und Abstand des letzten Eingangs. Tabelle mit Eingang, beobachtetem Start (Abstand zum Eingang), beobachtetem Ende (Laufzeit), Status und Phase, Soll-/Gut-/Fehlmenge, Prüfgrund oder Warteposition. Clientseitiger Filter nach Text und Status. Die Auftrags-ID öffnet den bestehenden Detaildialog. Bei mehr als 200 Treffern lädt die Seite die neuesten 200 und kennzeichnet das.
- **Ausgehend:** SPS-Lagerbeobachtung, aus der seit #107 die Lagerereignisse entstehen (Störung bei `last_error`, Warnung ohne oder bei über 60 s alter Lesung, Hinweis „Nicht verfügbar“ bei älteren Backends ohne `plc_storage`), RabbitMQ-Ausgang (Störung bei `last_error`, Warnung bei offenen Ereignissen älter als 60 s oder unlesbarem Rückstau), RabbitMQ-Eingang (Hinweis „Nicht konfiguriert“, Störung bei fehlender Verbindung, Warnung bei abgewiesenen Nachrichten), Webhooks („Nicht konfiguriert“ bei leerer Abo-Liste, „Nicht verfügbar“ bei 404, sonst je Ziel Abo und letzte zehn Zustellungen mit Zustand, Versuchen, HTTP-Status und Fehler).
- **Aktualisierung:** automatisch alle 5 s und über **Aktualisieren**; „Zuletzt aktualisiert“ zeigt den Zeitpunkt. Fällt ein Endpunkt aus, zeigt nur sein Abschnitt den Fehler; zuletzt geladene Daten bleiben sichtbar, fehlende Werte erscheinen als „—“ oder „Unbekannt“, nie als 0.
- **Grenze:** Das MES protokolliert keine Abrufe des ERP. Die Seite nennt das und verwendet als letzten Kontakt nur den Eingang des neuesten ERP-Auftrags.

## Abgrenzung

- Keine Änderung an `backend/`, Proxys, Auftragsseiten oder Dashboard.
- Keine schreibenden Aufrufe: kein Katalogabgleich, kein Lager-Snapshot, keine Reviews, keine Webhook-Abos.
- Keine Lieferaufträge; das ERP übergibt nur Fertigungsaufträge.

## Akzeptanzkriterien

| ID | Prüfaussage |
| --- | --- |
| AC-01 | Die Navigation enthält **Vernetzung**; auf `/integration` ist der Eintrag als aktuelle Seite markiert. |
| AC-02 | Die Seite sendet ausschließlich `GET`-Anfragen. |
| AC-03 | Die ERP-Auftragsliste fragt mit `search=ERP-FA-` ab und zeigt nur Aufträge mit diesem Präfix, neueste Annahme zuerst. |
| AC-04 | Der letzte Eingang vom ERP ist mit Zeitpunkt, relativem Abstand und Auftrags-ID sichtbar. |
| AC-05 | Eine nicht verfügbare Auftragsannahme zeigt den Zustand **Störung** mit dem `error`-Text des Backends. |
| AC-06 | SPS-Fehler, Workerfehler, Startsperre und RabbitMQ-Ausgangsfehler erscheinen jeweils mit dem Backendwortlaut. |
| AC-07 | Ein ausgefallener Endpunkt zeigt seinen eigenen Fehler, ohne die übrigen Abschnitte zu verdecken. |
| AC-08 | Nach einem Ausfall bleiben zuletzt geladene ERP-Aufträge sichtbar und der Ausfall ist gekennzeichnet. |
| AC-09 | Ohne erreichbares Backend erscheinen keine erfundenen Werte (Kennzahlen „—“, Prüfpunkte „Unbekannt“). |
| AC-10 | Leere Webhook-Abos erscheinen als **Nicht konfiguriert**, ein 404 als **Nicht verfügbar**. |
| AC-11 | Konfigurierte Webhook-Ziele zeigen die letzten Zustellungen mit Zustand, Versuchen, HTTP-Status und Fehler. |
| AC-12 | Text- und Statusfilter grenzen die ERP-Aufträge ein; die Trefferzahl wird angekündigt; die Auftrags-ID öffnet den Detaildialog. |
| AC-13 | Bei mehr als 200 Treffern wird die neueste Seite geladen und die Kürzung angezeigt. |
| AC-14 | Bei 390 px Breite scrollt die Seite nicht horizontal; breite Tabellen scrollen in ihrem Container. |

## Tests

- Kein automatisierter Test (Browsertest auf Wunsch des Benutzers ausgelassen); manuelle Prüfung siehe „I6 – Vernetzungsansicht“ in `Harness/harness/_unittest.md`.

## UI-/UX-Erkenntnisse

- Abschnitt „Integration view“ in `Harness/harness/_uiux.md`.
