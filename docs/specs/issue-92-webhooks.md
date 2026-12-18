# Webhooks: MES-Ereignisse anbieten und ERP-Webhooks empfangen

## Meta

- **State:** Draft
- **Stand:** 04.12.2026
- **Status:** Spec-Entwurf zur Abstimmung; noch keine Umsetzung.
- **Issue:** [#92](https://github.com/Berufskolleg-Meschede/MESchede/issues/92)
- **Milestone:** v0.3 (fällig 31.12.2026). Laut Milestone-Text: „Webhook Funktionalität (Subscriben & Anbieten)“.
- **Branch (Vorschlag):** `spec/issue-92-webhooks`

## User Stories

- **Anbieten:** Als Betreiber eines Fremdsystems (z. B. ERP) möchte ich mich für Ereignisse des MES registrieren und bei neuen Aufträgen sowie Statusänderungen automatisch per HTTP benachrichtigt werden, damit mein System nicht pollen muss und zeitnah reagieren kann.
- **Empfangen:** Als MES-Betreiber möchte ich, dass sich das MES bei den Webhooks des ERP-Systems registriert und deren Änderungen empfängt, damit Änderungen im ERP ohne Polling im MES ankommen.

## Description

Das MES erhält eine **Webhook-Registrierung**: Externe Systeme hinterlegen eine Ziel-URL, die gewünschten Ereignistypen und ein gemeinsames Secret. Fachliche Zustandsänderungen erzeugen in **derselben Datenbanktransaktion** einen Outbox-Eintrag. Ein Hintergrund-Dispatcher stellt die Ereignisse asynchron, signiert und mit Wiederholungen zu. Die Zustellung blockiert weder die Auftragsannahme noch den PLC-Worker.

Umgekehrt registriert sich das MES bei den Webhooks des ERP-Systems. Eingehende ERP-Ereignisse kommen an einem eigenen Empfangsendpunkt an, werden auf ihre Signatur geprüft, dauerhaft in einer Inbox gespeichert und danach asynchron verarbeitet.

## Quellen und Entscheidungen

- [GitHub-Issue #92](https://github.com/Berufskolleg-Meschede/MESchede/issues/92), am 04.12.2026 gelesen; keine Kommentare. Mindestens gefordert: Statusaktualisierung eines Auftrags und neuer Produktions-/Lieferauftrag, „und weitere die Sinn ergeben“. Vorgabe: zuerst eine Spec.
- [Issue-29-Spec](issue-29-order-production-overview.md) (Laufphasen, Reviews), [Issue-30-Spec](issue-30-manual-order-start.md) (Annahme, Idempotenz).
- Gelesener Code: `backend/app/repositories/order_repository.py` (`admit`, `change_phase`, `mark_review`), `backend/app/domain/order_run.py` (`RunPhase`, Übergänge), `backend/app/services/product_result_service.py`, `run_review_service.py`, `backend/app/models/storage_outbox_event.py`, `backend/app/services/storage_outbox.py`, `backend/app/workers/order_worker_host.py`.
- Das vorhandene Muster **Storage-Outbox** (Tabelle `storage_outbox_event`, Dispatcher im `OrderWorkerHost`, `FOR UPDATE SKIP LOCKED`) wird als Vorlage übernommen.
- `httpx==0.28.1` ist bereits Abhängigkeit und wird für die Zustellung verwendet.
- Benutzerantworten vom 04.12.2026:
  - „Subscriben“ im Milestone bedeutet: Das **ERP-System bietet Webhooks an**, an die sich das MES hängt, um Änderungen zu empfangen. Beide Richtungen sind Teil dieser Spec.
  - Eine **Authentifizierung gibt es derzeit nicht**. Die Spec führt keine eigene Benutzer-Anmeldung ein (siehe Abschnitt 6).

## Ist-Verhalten vor der Umsetzung

- Es gibt keine Webhooks und keinen allgemeinen Event-Mechanismus.
- Fremdsysteme erfahren Auftragsänderungen nur durch Polling der REST-API (`/productionorder/`, `/deliveryorder/`, `/orders/...`).
- Lagerbewegungen gehen bereits über eine Outbox per RabbitMQ an das ERP (`storage_outbox_event` → `publish_pending_storage_events`). Das ist ein eigener Kanal und bleibt unverändert.
- Laufphasen werden überwiegend in `OrderRepository.change_phase` gesetzt. **Ausnahmen** setzen `run.phase` direkt:
  - `product_result_service.py:37` (→ `completion_observed`)
  - `product_result_service.py:47` (→ `completed`)
  - `run_review_service.py:40` (→ `completed` / `interrupted` nach Review)
  Ein Event-Hook nur in `change_phase` würde diese Übergänge verpassen.
- Die REST-API hat keine Authentifizierung, und eine solche ist derzeit nicht vorhanden. Das ist für Endpunkte relevant, die Secrets verwalten.
- Das MES empfängt keine Webhooks. Änderungen aus dem ERP kommen nur über die bestehenden POST-Routen für Aufträge oder über RabbitMQ (Lager) an.

## Soll-Verhalten

### 1. Ereigniskatalog (v1)

| Ereignistyp | Auslöser (Codestelle) | Wichtige Nutzdaten |
| --- | --- | --- |
| `order.accepted` | Erstannahme in `OrderRepository.admit` (nicht bei idempotenter Wiederholung) | `order_type`, `order_id`, `plc_order_number`, `accepted_sequence`, `accepted_at`, Produktanzahl, Produktzeilen (ID, Text, Seriennummer) |
| `order.phase_changed` | jede tatsächliche Änderung von `OrderRunRecord.phase` | `order_type`, `order_id`, `run_id`, `previous_phase`, `phase`, `phase_changed_at`, `started_at`, `ended_at` |
| `order.review_required` | `OrderRepository.mark_review` | wie oben plus `review_reason` |
| `order.review_resolved` | `RunReviewService.review` | `outcome`, bestätigte Mengen |
| `order.completed` | Übergang nach `completed` | Ergebniszusammenfassung: Anzahl `good`/sonstige Resultate je Produkt |

Begründung: `order.phase_changed` deckt die Forderung „Statusaktualisierung“ vollständig ab. `order.completed` und die Review-Ereignisse sind Komfortereignisse für das ERP, damit es keine eigene Phasenlogik nachbauen muss.

**Kandidaten für später (nicht v1):** `product.result_recorded` je Einheit, `plc.connection_changed`, `catalog.synchronized`, `storage.changed` (überschneidet sich mit RabbitMQ).

### 2. Nachrichtenformat

```json
{
  "event_id": "5f1c…-uuid",
  "event_type": "order.phase_changed",
  "event_version": 1,
  "occurred_at": "2026-12-04T09:15:02.123Z",
  "sequence": 1842,
  "data": {
    "order_type": "production",
    "order_id": "17",
    "run_id": "…",
    "previous_phase": "start_pending",
    "phase": "running",
    "phase_changed_at": "2026-12-04T09:15:02.120Z"
  }
}
```

- `event_id` ist global eindeutig und **stabil über Wiederholungen**. Empfänger deduplizieren damit.
- `sequence` steigt monoton über alle Ereignisse. Damit kann ein Empfänger die Reihenfolge prüfen.
- Zeiten sind ISO-8601 in UTC mit `Z`.
- `data` enthält einen Snapshot zum Ereigniszeitpunkt, keine Referenz auf den aktuellen Zustand.

HTTP-Request:

- `POST` auf die registrierte URL, `Content-Type: application/json`
- Header `X-MES-Event-Id`, `X-MES-Event-Type`, `X-MES-Delivery-Attempt`, `X-MES-Timestamp`
- `X-MES-Signature: sha256=<hex>` = HMAC-SHA256 über `"<timestamp>.<body>"` mit dem Secret der Registrierung
- Timeout 10 s (konfigurierbar). Jede `2xx`-Antwort gilt als zugestellt.

### 3. Registrierung (Subscriptions)

Neue Tabelle `webhook_subscription`:

| Feld | Bedeutung |
| --- | --- |
| `id` | UUID |
| `name` | Anzeigename, z. B. „ERP“ |
| `url` | Ziel, `https://` (`http://` nur bei aktivierter Einstellung für Testumgebungen) |
| `event_types` | Liste der abonnierten Typen; `*` = alle |
| `secret` | zufällig erzeugt, nur bei Anlage/Rotation einmalig angezeigt |
| `active` | bool |
| `created_at`, `updated_at` | Zeitstempel |
| `last_success_at`, `last_failure_at`, `last_error` | Betriebsstatus |

REST-Endpunkte unter `/webhooks`:

| Methode | Pfad | Zweck |
| --- | --- | --- |
| `GET` | `/webhooks` | Registrierungen auflisten (ohne Secret) |
| `POST` | `/webhooks` | Registrierung anlegen; Antwort enthält einmalig das Secret |
| `GET` | `/webhooks/{id}` | Detail inkl. Betriebsstatus |
| `PATCH` | `/webhooks/{id}` | URL, Typen, Name, `active` ändern |
| `DELETE` | `/webhooks/{id}` | Registrierung löschen; offene Zustellungen werden verworfen |
| `POST` | `/webhooks/{id}/rotate-secret` | neues Secret erzeugen |
| `POST` | `/webhooks/{id}/test` | Testereignis `webhook.ping` zustellen |
| `GET` | `/webhooks/{id}/deliveries` | letzte Zustellungen mit Status, Versuchen, HTTP-Code |
| `POST` | `/webhooks/{id}/deliveries/{delivery_id}/redeliver` | fehlgeschlagene Zustellung erneut einreihen |
| `GET` | `/webhooks/event-types` | Katalog der verfügbaren Ereignistypen |

**Frontend:** ein Bereich „Webhooks“ unter `/settings` mit Liste, Anlegen/Bearbeiten, Secret-Anzeige nach Anlage, Testbutton und Zustellhistorie. Es werden die bestehenden Dialog-, Formular- und Tabellenbausteine verwendet.

### 4. Erzeugung der Ereignisse (Outbox)

- Neue Tabelle `webhook_event` (`event_id`, `event_type`, `sequence`, `occurred_at`, `payload` JSONB).
- Neue Tabelle `webhook_delivery` (`id`, `event_id`, `subscription_id`, `status` = `pending|delivered|failed|dead`, `attempts`, `next_attempt_at`, `last_status_code`, `last_error`, `delivered_at`).
- Ereignisse werden **in derselben Transaktion** wie die fachliche Änderung geschrieben. Für jede zum Zeitpunkt aktive, passende Subscription entsteht dabei eine `webhook_delivery`. Ein Rollback verwirft also auch das Ereignis, und ein Commit garantiert die spätere Zustellung.
- **Zentraler Hook:** Alle Phasenänderungen laufen über `OrderRepository.change_phase`, das das Ereignis erzeugt. Die drei direkten Zuweisungen (siehe Ist-Verhalten) werden auf `change_phase` umgestellt. Dabei bleiben die heutigen Sonderregeln erhalten, z. B. das Erhöhen der Version im Reviewpfad und das Setzen von `ended_at`. Ein Test stellt sicher, dass `run.phase` außerhalb von `change_phase` nicht mehr direkt gesetzt wird.
- Idempotente Wiederholungen (`admit` mit identischem Inhalt) und Übergänge auf dieselbe Phase erzeugen **kein** Ereignis.

### 5. Zustellung (Dispatcher)

- Der Dispatcher läuft im `OrderWorkerHost` neben dem Storage-Outbox-Publisher, **nur auf der Instanz mit Worker-Leadership**. Er holt fällige Zustellungen per `FOR UPDATE SKIP LOCKED` und stellt sie mit `httpx.AsyncClient` außerhalb der DB-Transaktion zu.
- **Wiederholungen:** exponentielles Backoff, z. B. 10 s, 30 s, 2 min, 10 min, 30 min, 1 h, danach stündlich, bis zu insgesamt 24 h oder 15 Versuchen. Danach `dead`, mit manuellem Redeliver über API/UI.
- Retry gilt bei Timeout, Verbindungsfehler, `408`, `429` (unter Beachtung von `Retry-After`) und `5xx`. Andere `4xx` sind sofort `failed` und werden nicht wiederholt.
- **Reihenfolge:** Je Subscription werden Ereignisse in `sequence`-Reihenfolge zugestellt. Solange ein älteres Ereignis derselben Subscription auf einen Retry wartet, werden jüngere zurückgehalten (*head-of-line*). Begründung: Phasenwechsel ergeben nur in Reihenfolge Sinn. Eine dauerhaft gestörte Subscription blockiert keine andere.
- Garantie: **at-least-once**. Doppelte Zustellungen sind möglich, Empfänger deduplizieren über `event_id`.
- Die Zustellung beeinflusst niemals Auftragsannahme, Dispatch, PLC-Handshake oder Reviews.
- **Aufbewahrung:** Zugestellte Ereignisse und Zustellungen werden nach 30 Tagen gelöscht (konfigurierbar).

### 6. Sicherheit

- Die Signatur (HMAC) ist Pflicht. Empfänger prüfen sie und den Zeitstempel mit einer Toleranz von 5 min gegen Replay-Angriffe.
- Secrets werden nur einmal angezeigt. Logs enthalten weder Secrets noch vollständige Payloads.
- **SSRF-Schutz:** Ziele auf `localhost`, Link-Local- und Metadaten-Adressen werden abgelehnt. Private Netze (ERP im Schulnetz) sind über eine konfigurierbare Allowlist erlaubt.
- Keine Redirects folgen.
- **Ohne Authentifizierung (Entscheidung 04.12.2026):** Es gibt derzeit keine Anmeldung, und diese Spec führt keine ein. Die Verwaltungsendpunkte `/webhooks` sind daher wie die übrige API nur durch die Netzabschottung geschützt. Zur Schadensbegrenzung gilt:
  - Secrets werden nie über `GET` ausgegeben, nur einmalig bei Anlage bzw. Rotation.
  - Ziel-URLs müssen die Allowlist erfüllen. Damit lässt sich das MES nicht als Werkzeug für Requests in beliebige Netze missbrauchen.
  - Jede Änderung an Registrierungen wird mit Zeitpunkt und Quell-IP protokolliert.
  - Die Verwaltungsendpunkte sind so gekapselt, dass später eine Authentifizierung als einzelne FastAPI-Dependency ergänzt werden kann.
  - Dies ist ein **bekanntes Restrisiko** und wird in der Betriebsdokumentation genannt.
- Der **Empfangsendpunkt** für ERP-Webhooks ist unabhängig davon über die Signaturprüfung geschützt (Abschnitt 7).

### 7. ERP-Webhooks empfangen („Subscriben“)

Das ERP-System bietet Webhooks an. Das MES registriert sich dort und empfängt Änderungen.

**Anmeldung beim ERP**

- Die Empfangs-URL des MES lautet `POST /webhooks/inbound/erp`. Die von außen erreichbare Basis-URL des MES wird konfiguriert (`MES_PUBLIC_BASE_URL`), weil das Backend sie nicht selbst kennt.
- Bietet das ERP eine API zum Registrieren von Webhooks an, meldet sich das MES beim Start und bei Änderung der Einstellungen dort an, mit den gewünschten Ereignistypen. Ist die Anmeldung schon vorhanden, wird sie nicht doppelt angelegt.
- Bietet das ERP keine solche API an, wird die Empfangs-URL manuell im ERP eingetragen. Das MES zeigt dafür URL und Secret unter `/settings` an.
- Welche Variante gilt, hängt von der ERP-Schnittstelle ab (siehe Offene Fragen).

**Konfiguration** (neue Tabelle `webhook_inbound_source`, zunächst ein Eintrag `erp`):

| Feld | Bedeutung |
| --- | --- |
| `source` | Kennung, z. B. `erp` |
| `active` | Empfang aktiv |
| `secret` | gemeinsames Secret zur Signaturprüfung (vom ERP vorgegeben oder vom MES erzeugt) |
| `signature_scheme` | Verfahren, Standard HMAC-SHA256; anpassbar an das ERP-Format |
| `subscribed_event_types` | beim ERP abonnierte Ereignistypen |
| `remote_subscription_id` | ID der Registrierung im ERP, falls dieses eine liefert |
| `last_received_at`, `last_error` | Betriebsstatus |

**Empfang**

1. Signatur und Zeitstempel prüfen. Bei Fehler antwortet das MES mit `401` und speichert nichts.
2. Ereignis-ID des ERP lesen. Ist sie bereits in der Inbox, antwortet das MES mit `200` ohne erneute Verarbeitung (Deduplizierung).
3. Rohdaten und Header in der Tabelle `webhook_inbox` speichern (`source`, `remote_event_id`, `event_type`, `received_at`, `payload`, `status` = `received|processed|ignored|failed`, `error`).
4. Nach dem Commit sofort mit `202` antworten. Die fachliche Verarbeitung erfolgt **nicht** im Request.

**Verarbeitung**

- Ein Inbox-Prozessor im `OrderWorkerHost` (nur auf der Leader-Instanz) verarbeitet empfangene Einträge in Empfangsreihenfolge.
- Je Ereignistyp gibt es einen registrierten **Handler**. Unbekannte Typen werden als `ignored` markiert und protokolliert, nicht als Fehler.
- Handler nutzen ausschließlich die bestehenden Services. Ein neuer Auftrag aus dem ERP geht beispielsweise über `OrderAdmissionService.accept` mit derselben Validierung, Idempotenz und FIFO-Einreihung wie ein manueller Auftrag. Handler schreiben **nie** direkt auf die SPS.
- Fachliche Ablehnungen (z. B. Validierungsfehler, Konflikt) werden als `failed` mit Grund gespeichert und in der UI angezeigt. Technische Fehler (z. B. Datenbank nicht erreichbar) werden mit Backoff wiederholt.
- Inbox-Einträge werden 30 Tage aufbewahrt (konfigurierbar).

**Handler in v1:** Welche ERP-Ereignisse es gibt und welche das MES verarbeiten soll, ist noch offen (siehe Offene Fragen). v1 liefert daher den Empfangsweg vollständig (Endpunkt, Signatur, Inbox, Prozessor, UI). Fachliche Handler werden umgesetzt, sobald das ERP-Ereignisformat bekannt ist. Naheliegender erster Kandidat ist „neuer Produktions-/Lieferauftrag im ERP“ → Annahme im MES.

**UI:** Unter `/settings` zeigt der Bereich „Webhooks“ zusätzlich Empfangs-URL, Secret, Status der ERP-Anmeldung und die letzten empfangenen Ereignisse mit Status.

### Abgrenzung

- Keine Änderung an der RabbitMQ-Lagerkopplung.
- Keine Benutzer-/Rollenverwaltung und keine Authentifizierung der API (Entscheidung 04.12.2026).
- Keine fachlichen ERP-Handler, solange das ERP-Ereignisformat nicht feststeht.
- Keine Transformation von Payloads je Empfänger.

## Akzeptanzkriterien

| ID | Prüfaussage |
| --- | --- |
| AC-01 | Eine Registrierung mit URL, Ereignistypen und erzeugtem Secret kann angelegt, geändert, deaktiviert und gelöscht werden. |
| AC-02 | Das Secret wird nur in der Antwort auf Anlage bzw. Rotation ausgegeben. |
| AC-03 | Ungültige oder gesperrte Ziel-URLs werden mit `422` abgelehnt. |
| AC-04 | Eine Erstannahme erzeugt genau ein `order.accepted`; eine idempotente Wiederholung erzeugt keins. |
| AC-05 | Jede tatsächliche Phasenänderung eines Laufs erzeugt genau ein `order.phase_changed` mit vorheriger und neuer Phase. |
| AC-06 | Auch die Übergänge nach `completion_observed`, `completed` und `interrupted` aus Ergebnis- und Reviewservice erzeugen Ereignisse. |
| AC-07 | Ein Rollback der fachlichen Transaktion hinterlässt kein Ereignis. |
| AC-08 | Ereignisse werden nur an aktive Registrierungen mit passendem Typ zugestellt. |
| AC-09 | Jede Zustellung trägt eine gültige HMAC-SHA256-Signatur über Zeitstempel und Body. |
| AC-10 | Ein `5xx`, Timeout oder Verbindungsfehler führt zu Wiederholungen mit wachsendem Abstand und derselben `event_id`. |
| AC-11 | Ein `4xx` außer `408`/`429` wird nicht wiederholt und als `failed` angezeigt. |
| AC-12 | Ereignisse einer Registrierung werden in `sequence`-Reihenfolge zugestellt. |
| AC-13 | Eine nicht erreichbare Registrierung verzögert weder andere Registrierungen noch Auftragsannahme oder PLC-Worker. |
| AC-14 | Nach Ausschöpfen der Versuche ist eine Zustellung `dead` und kann manuell erneut eingereiht werden. |
| AC-15 | Der Dispatcher stellt bei mehreren Backend-Instanzen jedes Ereignis nur von der Leader-Instanz zu. |
| AC-16 | Nach Neustart des Backends werden offene Zustellungen fortgesetzt. |
| AC-17 | Ein Testereignis kann über API und UI ausgelöst werden; das Ergebnis ist in der Zustellhistorie sichtbar. |
| AC-18 | Die UI unter `/settings` erlaubt Verwaltung, Secret-Anzeige nach Anlage und Einsicht der letzten Zustellungen. |
| AC-19 | Zugestellte Ereignisse älter als die Aufbewahrungsfrist werden entfernt. |
| AC-20 | Bestehende Tests zu Annahme, Dispatch, Ergebnissen, Reviews und Storage-Outbox bleiben grün. |
| AC-21 | `GET`-Antworten der Verwaltungs-API enthalten nie ein Secret. |
| AC-22 | Änderungen an Registrierungen werden mit Zeitpunkt und Quell-IP protokolliert. |
| AC-23 | Ein eingehender ERP-Webhook mit ungültiger Signatur oder abgelaufenem Zeitstempel wird mit `401` abgelehnt und nicht gespeichert. |
| AC-24 | Ein gültiger ERP-Webhook wird vor der Antwort dauerhaft in der Inbox gespeichert und mit `202` bestätigt. |
| AC-25 | Ein erneut gesendeter ERP-Webhook mit bekannter Ereignis-ID wird nicht erneut verarbeitet. |
| AC-26 | Die Verarbeitung erfolgt asynchron auf der Leader-Instanz in Empfangsreihenfolge. |
| AC-27 | Unbekannte ERP-Ereignistypen werden als `ignored` gespeichert, ohne Fehler auszulösen. |
| AC-28 | ERP-Handler verwenden die bestehenden Services; ein ERP-Auftrag durchläuft dieselbe Validierung und Idempotenz wie ein manueller Auftrag. |
| AC-29 | Fachlich abgelehnte ERP-Ereignisse sind mit Grund in der UI sichtbar; technische Fehler werden wiederholt. |
| AC-30 | Bietet das ERP eine Registrierungs-API, meldet sich das MES dort ohne doppelte Registrierungen an. |

## Betroffene und neue Bestandteile

| Bestandteil | Datei | Änderung | Bezug |
| --- | --- | --- | --- |
| `WebhookSubscription`, `WebhookEvent`, `WebhookDelivery` | `backend/app/models/webhook_*.py` + Alembic-Migration | neue Tabellen | AC-01, AC-07, AC-14 |
| `admit` | `backend/app/repositories/order_repository.py` | `order.accepted` nur im Erstannahmezweig erzeugen | AC-04 |
| `change_phase`, `mark_review` | dieselbe Datei | `order.phase_changed` / `order.review_required` / `order.completed` erzeugen | AC-05, AC-06 |
| `observe` | `backend/app/services/product_result_service.py` | direkte `run.phase`-Zuweisungen über `change_phase` führen | AC-06 |
| `review` | `backend/app/services/run_review_service.py` | ebenso; zusätzlich `order.review_resolved` | AC-06 |
| neu: `webhook_events.py` | `backend/app/services/` | Ereignis bauen, passende Subscriptions ermitteln, Deliveries anlegen | AC-04 bis AC-08 |
| neu: `webhook_dispatcher.py` | `backend/app/services/` oder `workers/` | Zustellung, Signatur, Backoff, Reihenfolge, Aufräumen | AC-09 bis AC-16, AC-19 |
| Hauptschleife | `backend/app/workers/order_worker_host.py` | Dispatcher neben Storage-Outbox einhängen (nur Leader) | AC-13, AC-15 |
| neu: `webhooks_router.py` | `backend/app/routers/` | Verwaltungs-API | AC-01 bis AC-03, AC-14, AC-17 |
| Settings | `backend/app/settings.py` | Timeout, Backoff, Aufbewahrung, URL-Allowlist, `allow_http` | AC-03, AC-10, AC-19 |
| Webhook-Verwaltung | `frontend/app/settings/…`, `frontend/lib/…` | UI für ausgehende und eingehende Webhooks | AC-18, AC-29 |
| `WebhookInboundSource`, `WebhookInbox` | `backend/app/models/webhook_*.py` + Migration | Empfangskonfiguration und Inbox | AC-23 bis AC-25 |
| neu: Empfangsroute `POST /webhooks/inbound/{source}` | `backend/app/routers/webhooks_router.py` | Signaturprüfung, Deduplizierung, Speichern, `202` | AC-23 bis AC-25 |
| neu: `webhook_inbox.py` | `backend/app/services/` | Prozessor, Handler-Registry, Backoff | AC-26 bis AC-29 |
| neu: `erp_webhook_client.py` | `backend/app/clients/` | Anmeldung beim ERP (falls API vorhanden) | AC-30 |
| Settings | `backend/app/settings.py` | zusätzlich `MES_PUBLIC_BASE_URL`, ERP-Basis-URL und -Zugangsdaten | AC-30 |

## Entschiedene Fragen (04.12.2026)

- **Eingehende Webhooks:** Ja. Das ERP-System bietet Webhooks an; das MES hängt sich daran, um Änderungen zu empfangen (Abschnitt 7).
- **Authentifizierung:** Gibt es derzeit nicht und wird in dieser Spec nicht eingeführt; Schadensbegrenzung und Restrisiko siehe Abschnitt 6.

## Offene Fragen

1. **ERP-Webhook-Schnittstelle:** Welches ERP-System ist es, und wie sieht seine Webhook-Schnittstelle aus? Benötigt werden: Ereignistypen und Payloads, das Signaturverfahren, die Ereignis-ID für Deduplizierung und ob es eine API zum Registrieren gibt oder die URL manuell eingetragen wird.
2. **Fachliche Handler:** Welche ERP-Änderungen soll das MES verarbeiten (z. B. neuer Auftrag, Auftrag storniert, Stammdaten/Artikel geändert)? Wie geht das MES mit Änderungen an bereits angenommenen oder laufenden Aufträgen um? Heute sind angenommene Aufträge unveränderlich.
3. **Erreichbarkeit:** Kann das ERP das MES-Backend über das Netz erreichen (URL, Firewall, HTTPS-Zertifikat)?
4. **Ereigniskatalog (ausgehend):** Reicht der v1-Katalog dem ERP? Werden Ereignisse je Produkteinheit (`product.result_recorded`) gebraucht?
5. **ERP-Kanal:** Soll das ERP Auftragsereignisse per Webhook bekommen, während Lagerereignisse weiter über RabbitMQ laufen? Oder soll beides vereinheitlicht werden?
6. **Reihenfolge vs. Durchsatz:** Ist die strikte Reihenfolge je Subscription (head-of-line) gewünscht, oder reicht `sequence` im Payload und der Empfänger sortiert selbst?
7. **Payload-Umfang:** Soll `order.accepted` den vollständigen `mes_auftrag` enthalten oder nur die Zusammenfassung?
