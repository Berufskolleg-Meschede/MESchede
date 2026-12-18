# RabbitMQ-Lagersnapshot für das ERP

## Meta

- **State:** Implemented
- **Stand:** 18.12.2026
- **Status:** Umgesetzt und lokal geprüft (Unit Tests, Worker-Auslöser und Anfrage-Route mit simuliertem OPC-UA-Server und echtem RabbitMQ). Abnahme an der echten Anlage und mit dem ERP-Consumer im Betrieb steht aus.
- **Issue:** Kein GitHub-Issue; Anforderung aus dem Projekttag vom 18.12.2026 (ERP-Anbindung).
- **Bezug:** [RabbitMQ-Betrieb](../rabbitmq-betrieb.md), [SPS-Vertrag](../opc-ua-integration.md), ERP-Seite: Berufskolleg-Meschede/AZuBi-ERP, PR #15 (Lagerconsumer).

## User Story

Als ERP-Betreiber möchte ich den aktuellen Produktbestand der Anlage einmalig über RabbitMQ erhalten, damit das ERP seinen Bestand ohne manuelle Eingabe und ohne eigenen SPS-Zugriff auf die Anlage abgleichen und danach nur noch die Lagerbewegungen verbuchen kann.

## Description

Das ERP bucht den Bestand fertiger Produkte ausschließlich aus den Lagerbewegungen (`+1` je gutem Teil, `-1` je Lieferung). Ein Startbestand ist darin nicht enthalten. Das MES veröffentlicht deshalb zusätzlich einen **Snapshot** des SPS-Produktlagers im selben Nachrichtenformat, das die MES-Eingangsqueue bereits kennt (`event_type: "snapshot"`). Der Snapshot wird **nicht periodisch** veröffentlicht, sondern nur in drei Fällen: beim Start, wenn die SPS wieder erreichbar wird, und auf ausdrückliche Anfrage. Die Umsetzung ist rein additiv: keine Datenbankänderung, keine Änderung an Outbox, Lagerbewegungen, Consumer oder Auftragsverarbeitung.

## Quellen und Entscheidungen

- Gelesener Code: `backend/app/clients/rabbitmq/base.py` (Veröffentlichung, Nachrichtenformat v1), `backend/app/services/storage_outbox.py`, `backend/app/workers/storage_consumer.py` (Snapshot-Format der Eingangsqueue), `backend/app/clients/plc_storage_gateway.py`, `backend/app/domain/lager_snapshot.py`, `backend/app/routers/plc_storage_router.py`, `backend/app/workers/order_worker_host.py`, `backend/app/main.py`.
- [SPS-Vertrag](../opc-ua-integration.md), Produktkatalog: ID 1 Salzstreuer Rot, 2 Salzstreuer Silber, 3 Salzstreuer Schwarz, 4 Pfefferstreuer Rot, 5 Pfefferstreuer Silber, 6 Pfefferstreuer Schwarz. Das Lager liefert genau diese sechs Zähler (`produkte.salz_rot` … `produkte.pfeffer_schwarz`).
- Entscheidungen des Entwicklers vom 18.12.2026: Der Snapshot läuft über RabbitMQ (kein REST-Abruf der Daten durch das ERP); **keine periodische Veröffentlichung**; Auslöser sind Start/Wiederverbindung und eine Anfrage.
- Offene Annahme (nicht belegt): Der SPS-Produktlagerbestand entspricht fachlich der Summe der bestätigten Gutteile abzüglich Lieferungen. Die SPS-Ergebniscodes sind laut `README.md` noch nicht verifiziert.

## Ist-Verhalten vor der Umsetzung

- Das MES veröffentlicht nur `delta`-Ereignisse aus der Outbox (`storage_outbox_event`, `quantity_delta` ±1).
- Ein Empfänger kennt den Anfangsbestand nicht. Der aktuelle SPS-Bestand ist nur über `GET /plc-storage/` abrufbar (Namen statt Produkt-IDs, `503` bei SPS-Ausfall).
- Die MES-Eingangsqueue akzeptiert bereits `snapshot` mit `quantity`; die Ausgangsrichtung kennt das Format nicht.

## Soll-Verhalten

### Nachrichtenformat

Je Produkt eine Nachricht auf der Ausgangsqueue (`RABBITMQ_STORAGE_OUTBOUND_QUEUE`, Standard `storage`), persistent, mit Publisher-Confirm:

```json
{
  "event_type": "snapshot",
  "event_id": "snapshot-3f2a…-1",
  "product_id": 1,
  "quantity": 4,
  "occurred_at": "2026-12-18T09:00:00Z"
}
```

- `event_id` (auch als AMQP `message_id`) ist je Veröffentlichung eindeutig: `snapshot-<Veröffentlichungs-ID>-<product_id>`.
- `occurred_at` ist der Lesezeitpunkt der SPS (`observed_at`, UTC). Alle sechs Nachrichten einer Veröffentlichung tragen denselben Zeitpunkt.
- `quantity` ist der SPS-Zähler des Produkts (nicht negativ). Es gibt kein `quantity_delta`.

### Zuordnung Lagerfeld → `product_id`

Feste Zuordnung aus dem SPS-Vertrag: `salz_rot` → 1, `salz_silber` → 2, `salz_schwarz` → 3, `pfeffer_rot` → 4, `pfeffer_silber` → 5, `pfeffer_schwarz` → 6. Komponentenlager (Gehäuse, Deckel) und Summen (`gesamt`) werden nicht veröffentlicht.

### Auslöser

1. **Start und Wiederverbindung:** Der Auftragsworker erkennt den Übergang „SPS nicht lesbar → beide Slots lesbar“. Der erste Erfolg nach dem Start zählt ebenfalls. Der Worker läuft nur auf der Leader-Instanz, daher veröffentlicht höchstens eine Instanz. Die Veröffentlichung läuft in einem eigenen Task, blockiert den Worker nicht und wird bei Fehlern (Broker oder SPS-Lesen) bis zu 10 Mal im Abstand von 15 Sekunden wiederholt; jede Wiederholung liest die SPS neu. Läuft bereits ein Task, wird kein zweiter gestartet.
2. **Anfrage:** `POST /storage/snapshot` liest den Bestand und veröffentlicht ihn sofort. Antwort `200` mit `{"published": 6, "observed_at": "…"}`. `503`, wenn die SPS nicht lesbar ist, der Broker die Nachrichten nicht bestätigt oder RabbitMQ nicht konfiguriert ist. Die Anfrage ist idempotent und ändert keinen MES-Zustand.
3. Sonst nie. Insbesondere keine periodische Veröffentlichung.

Ohne `RABBITMQ_URL` bleibt Auslöser 1 aus; das MES verhält sich wie bisher.

### Empfängerregel (für das ERP)

Ein Snapshot setzt den Bestand des Produkts, wenn sein `occurred_at` nicht älter ist als der zuletzt angewendete Snapshot. Lagerbewegungen mit `occurred_at` nicht nach dem Snapshot sind darin bereits enthalten und werden ignoriert. Die Regel gilt unabhängig von der Reihenfolge in der Queue, weil der SPS-Lesezeitpunkt die Ordnung festlegt. Wiederholte Veröffentlichungen mit gleichem Zustand sind harmlos.

## Abgrenzung

- Keine Änderung an Outbox, Tabellen, Migrationen, Lagerbewegungen, Eingangsconsumer, Auftragsdispatch oder an den Gateway-Klassen.
- Keine periodische oder dauerhaft gespeicherte Veröffentlichung. Ein Snapshot, der nicht bestätigt wurde, wird bei der nächsten Auslösung neu gelesen.
- Keine Komponentenbestände, keine Authentifizierung der Anfrage (wie die übrige API; Schutz nur durch die Netzabschottung). Ein Aufruf löst genau einen SPS-Lesezugriff aus.

## Akzeptanzkriterien

| ID | Prüfaussage |
| --- | --- |
| AC-01 | Eine Veröffentlichung erzeugt genau sechs Nachrichten (Produkt-IDs 1–6) im Format `snapshot` mit `quantity`, `occurred_at` = SPS-Lesezeitpunkt und je eindeutiger `event_id`. |
| AC-02 | Die Mengen entsprechen dem SPS-Produktlager nach der festen Feld-Zuordnung. |
| AC-03 | Die Nachrichten enthalten kein `quantity_delta` und werden mit Publisher-Confirm und `mandatory` über dieselbe Verbindung veröffentlicht. |
| AC-04 | Der Übergang „SPS nicht lesbar → lesbar“ und der erste Erfolg nach dem Start lösen genau eine Veröffentlichung aus; weitere erfolgreiche Beobachtungen lösen keine aus. |
| AC-05 | Die Veröffentlichung wiederholt sich bei Lese- oder Brokerfehler bis zum Erfolg oder zur Obergrenze und läuft höchstens einmal gleichzeitig. |
| AC-06 | `POST /storage/snapshot` liefert `200` mit der Anzahl und dem Lesezeitpunkt, `503` bei SPS-, Broker- oder Konfigurationsfehler. |
| AC-07 | Ohne `RABBITMQ_URL` wird der Worker-Auslöser nicht registriert; bestehende Abläufe sind unverändert. |
| AC-08 | Bestehende Tests zu Outbox, Eingangsconsumer, Lagerrouten und Auftragsworker bleiben grün. |

## Betroffene und neue Bestandteile

| Bestandteil | Datei | Änderung | Bezug |
| --- | --- | --- | --- |
| `RabbitMQClient.publish_storage_snapshot` | `backend/app/clients/rabbitmq/base.py` | neue Methode, bestehende Methoden unverändert | AC-01, AC-03 |
| Snapshot-Veröffentlichung | `backend/app/services/storage_snapshot.py` | neu: Zuordnung, Veröffentlichung, Wiederholung | AC-01, AC-02, AC-05 |
| Auslöser im Worker | `backend/app/workers/order_worker_host.py` | optionaler Rückruf `on_plc_online` beim Übergang auf lesbar | AC-04, AC-07 |
| Anbindung | `backend/app/main.py` | Rückruf nur bei konfiguriertem RabbitMQ setzen, Router einbinden | AC-06, AC-07 |
| Anfrage-Route | `backend/app/routers/storage_snapshot_router.py` | neu: `POST /storage/snapshot` | AC-06 |
| Betriebsdoku | `README.md`, `docs/rabbitmq-betrieb.md` | Format, Auslöser, Anfrage | — |

## Tests

Siehe `Harness/harness/_unittest.md`, Abschnitt „RabbitMQ-Lagersnapshot“.

## Offene Punkte

- Fachliche Bedeutung der SPS-Zahl (physischer Bestand oder bestätigte Gutteile) ist mit dem Anlagenbetreiber zu bestätigen.
- Zeitfenster: Ein Produkt, das die SPS schon gezählt, das MES aber erst nach dem Lesen als Lagerbewegung gemeldet hat, wird vom Empfänger einmal doppelt gezählt. Das betrifft nur laufende Aufträge während der Veröffentlichung.
