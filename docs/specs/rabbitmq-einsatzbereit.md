# RabbitMQ-Anbindung vollständig getestet und einsatzbereit

## Meta

- **State:** Draft
- **Stand:** 18.12.2026
- **Status:** Tagesziel 18.12.2026; Spec-Entwurf, Umsetzung folgt heute.
- **Issue:** noch anzulegen
- **Milestone:** wird gerade in GitHub angelegt (Name nachtragen)
- **Branch (Vorschlag):** `feature/rabbitmq-ready`

## User Stories

- **ERP/Lager:** Als Lager-/ERP-Gruppe möchte ich jede bestätigte gute Produkteinheit genau als eine Lagerbewegung (`+1` Produktion, `-1` Auslieferung) über RabbitMQ erhalten, auch wenn der Broker zwischenzeitlich ausfällt, damit mein Bestand stimmt.
- **MES-Betreiber:** Als Betreiber möchte ich Lagerbestände aus RabbitMQ dauerhaft im MES sehen und auf einen Blick erkennen, ob Ein- und Ausgang funktionieren, damit ich Störungen bemerke, bevor Bestände auseinanderlaufen.
- **Entwickler:** Als Entwickler möchte ich die RabbitMQ-Anbindung lokal und automatisiert gegen einen echten Broker testen können, damit Änderungen nicht unbemerkt die Integration brechen.

## Description

Die RabbitMQ-Anbindung besteht aus zwei unabhängigen Kanälen, die beide bereits im Code existieren, aber nur teilweise getestet und nicht betrieblich abgesichert sind:

1. **Ausgang (MES → ERP):** Bestätigte gute Produkteinheiten erzeugen in derselben Transaktion einen `StorageOutboxEvent`. Der `OrderWorkerHost` veröffentlicht offene Ereignisse auf die Queue `storage` und markiert sie erst nach Publisher-Confirm als gesendet.
2. **Eingang (ERP → MES):** Der `storage_consumer` liest Snapshot- und Delta-Ereignisse aus einer separat konfigurierten Queue, validiert sie und schreibt Bestände idempotent nach PostgreSQL.

Ziel heute: Beide Kanäle sind **durch automatisierte Tests gegen einen echten RabbitMQ-Broker abgedeckt**, haben ein **definiertes Fehlerverhalten** (kein stiller Nachrichtenverlust), sind **beobachtbar** (Status-Endpunkt) und lassen sich **per Docker Compose reproduzierbar starten**. Neue fachliche Ereignisse sind nicht Teil dieser Spec.

## Quellen und Entscheidungen

- Gelesener Code:
  - `backend/app/clients/rabbitmq/base.py` (`RabbitMQClient`, `send_storage_message`)
  - `backend/app/services/storage_outbox.py` (`publish_pending_storage_events`)
  - `backend/app/models/storage_outbox_event.py`
  - `backend/app/services/product_result_service.py:118-125` (Erzeugung der Outbox-Einträge, `event_id = mes-order:{run_id}:{queue_index}`)
  - `backend/app/workers/order_worker_host.py:103-110` (Outbox-Dispatch im Worker-Loop)
  - `backend/app/workers/storage_consumer.py` (Consumer, Parser, Persistenz, Status)
  - `backend/app/routers/storage_router.py` (`GET /storage/status`)
  - `backend/tests/test_storage_consumer.py`, `backend/tests/conftest.py`
  - `docker-compose.yaml`, `docker-compose.prod.yml`, `.github/workflows/docker-publish.yml`
- Idee [I2 Lagerbestände per RabbitMQ übernehmen](../../Harness/harness/ideas/I2%20Lagerbestände%20per%20RabbitMQ%20übernehmen.md), Projektwochen-Issue [inventory.md](../issues/projektwoche/inventory.md), README-Abschnitt „RabbitMQ behavior“.
- Feste Entscheidungen aus früheren Absprachen (14.10.2026): Produktion `+1`, Auslieferung `-1`; Ausgangsqueue `storage`; Eingangsqueue muss davon getrennt sein; Deduplizierung über die AMQP-`message_id`.
- Zustellgarantie bleibt **at-least-once**. Exactly-once wird nicht angestrebt; Empfänger deduplizieren.
- Benutzerantwort vom 18.12.2026: Das RabbitMQ-Environment läuft auf dem **Docker-Host** (externes Netzwerk `SmartFactory`, siehe `docker-compose.prod.yml`). **Wir haben darauf keinen Zugriff.** Daraus folgt:
  - Alle automatisierten Tests laufen gegen einen **eigenen, wegwerfbaren RabbitMQ** (lokal per Docker Compose, in der CI als Service-Container), nie gegen den Produktivbroker.
  - Queue-Namen, Zugangsdaten und Broker-Konfiguration (z. B. Dead-Letter-Exchange) des Produktivbrokers können wir nicht selbst prüfen oder ändern. Sie werden als **Übergabe an den Betreiber** dokumentiert (Abschnitt 5).
  - Der Code darf keine Broker-seitige Konfiguration voraussetzen, die wir nicht kontrollieren. Deshalb ist der Consumer-Fallback für die DLQ der Standard (Abschnitt 2).

## Ist-Verhalten vor der Umsetzung

### Ausgang

- `publish_pending_storage_events` hält eine DB-Transaktion mit `FOR UPDATE SKIP LOCKED` über bis zu 100 Ereignisse offen und ruft für **jedes Ereignis** `send_storage_message` auf. Das öffnet und schließt **pro Nachricht eine neue AMQP-Verbindung**.
- Schlägt Nachricht *n* fehl, rollt die gesamte Transaktion zurück. Die Nachrichten 1 … n-1 wurden vom Broker bereits bestätigt und werden beim nächsten Versuch **erneut gesendet** (Duplikate; durch `message_id` abfangbar, aber unnötig).
- Das Ausgangsformat enthält nur `product_id` und `quantity_delta`. `event_id` steht nur in der AMQP-Property `message_id`, ein Zeitstempel fehlt. Das Eingangsformat dagegen hat `event_id`, `event_type`, `occurred_at`.
- Pro Worker-Durchlauf wird höchstens ein Batch (100) veröffentlicht; ein Rückstau wird nur mit Poll-Intervall abgebaut.
- Es gibt **keine Sicht auf den Ausgang**: weder Anzahl offener Outbox-Ereignisse noch Alter des ältesten offenen Ereignisses noch letzter Fehler.
- **Keine Tests** für `RabbitMQClient`, `publish_pending_storage_events` oder den Outbox-Dispatch im Worker.

### Eingang

- Ungültige Nachrichten und Nachrichten mit unbekannter `product_id` werden mit `basic_nack(requeue=False)` verworfen. Ohne Dead-Letter-Exchange sind sie **endgültig verloren**; nur eine Log-Warnung bleibt.
- Fehler außerhalb von `ValueError`/`TypeError`/`JSONDecodeError` (z. B. Datenbank nicht erreichbar) fliegen aus dem Callback. Die Verbindung bricht ab, die Nachricht bleibt un-acked und wird erneut zugestellt. Das ist fachlich richtig, aber weder dokumentiert noch getestet.
- Ereignisse, die älter als `Storage.updated_at` sind, werden als verarbeitet markiert und **ignoriert**, auch Deltas. Ob ein verspätetes Delta ignoriert werden darf, ist fachlich nicht entschieden.
- Der Consumer setzt voraus, dass die Eingangsqueue existiert (`queue_declare(passive=True)`). Fehlt sie, folgt alle 5 s ein Reconnect-Versuch, und im Status steht nur `ChannelClosedByBroker`.
- Tests decken nur `_parse_event` und `_persist_event` mit SQLite ab. Nicht getestet sind Ack/Nack-Verhalten, Reconnect, Start/Stopp und der Status.

### Infrastruktur

- Weder `docker-compose.yaml` noch `docker-compose.prod.yml` enthalten einen RabbitMQ-Dienst. Lokales Testen erfordert einen externen Broker.
- Die einzige CI-Pipeline (`docker-publish.yml`) baut Images und führt **keine Tests** aus.

## Soll-Verhalten

### 1. Ausgang robust machen

1. `publish_pending_storage_events` nutzt **eine** `RabbitMQClient`-Verbindung je Batch statt einer je Nachricht.
2. Jedes Ereignis wird **einzeln** als veröffentlicht markiert und committet (oder der Batch wird nach dem ersten Fehler bis dahin committet), damit bestätigte Nachrichten nach einem Teilfehler nicht erneut gesendet werden.
3. Der Worker baut einen Rückstau zügig ab: Er veröffentlicht weitere Batches, solange volle Batches zurückkommen (mit Obergrenze pro Durchlauf, damit die PLC-Beobachtung nicht verhungert).
4. Nachrichtenformat v1 (abwärtskompatibel, nur Felder ergänzen):

   ```json
   {
     "event_id": "mes-order:<run_id>:<queue_index>",
     "event_type": "delta",
     "product_id": 12,
     "quantity_delta": 1,
     "occurred_at": "2026-12-18T09:15:02.123Z"
   }
   ```

   Die AMQP-Properties `message_id` (= `event_id`), `content_type=application/json` und `delivery_mode=2` bleiben gesetzt. **Abstimmung mit der Lager-/ERP-Gruppe nötig** (siehe offene Fragen); bis dahin werden die bisherigen Felder nicht entfernt.

### 2. Eingang ohne stillen Datenverlust

1. Verworfene Nachrichten landen in einer **Dead-Letter-Queue** (Name per Env, z. B. `RABBITMQ_STORAGE_DEAD_LETTER_QUEUE`), statt zu verschwinden. Der Grund steht in einem Header (`x-mes-reject-reason`).
   - Standard (da kein Zugriff auf den Produktivbroker): Der Consumer veröffentlicht die Nachricht mit Publisher-Confirm selbst in die DLQ und bestätigt erst danach das Original. Die DLQ deklariert er selbst (`durable=True`), falls sie fehlt.
   - Optional, wenn der Betreiber zustimmt: broker-seitiges `x-dead-letter-exchange` an der Eingangsqueue.
2. Fehler der Datenbank führen zu **keinem** Verwerfen. Die Nachricht wird erneut zugestellt; der Status zeigt `last_error`.
3. Der Status unterscheidet „Queue fehlt“ von „Broker nicht erreichbar“ mit verständlichem `last_error`.

### 3. Beobachtbarkeit

`GET /storage/status` wird erweitert:

| Feld | Bedeutung |
| --- | --- |
| `inbound.configured`, `inbound.connected`, `inbound.last_error`, `inbound.last_message_at` | wie bisher (bisherige Top-Level-Felder bleiben für das Frontend erhalten) |
| `inbound.rejected_count` | seit Start verworfene Nachrichten |
| `outbound.pending_count` | offene `storage_outbox_event` |
| `outbound.oldest_pending_at` | `created_at` des ältesten offenen Ereignisses |
| `outbound.last_published_at`, `outbound.last_error` | letzter Erfolg bzw. Fehler des Dispatchers |

Die Lagerseite im Frontend zeigt einen Hinweis, wenn `outbound.pending_count > 0` und das älteste Ereignis älter als `STORAGE_STALE_AFTER_SECONDS` ist.

### 4. Lokale und CI-Infrastruktur

1. `docker-compose.yaml` erhält einen Dienst `rabbitmq` (`rabbitmq:3-management`, Ports 5672/15672, Healthcheck `rabbitmq-diagnostics -q ping`) und eine Definitionsdatei, die `storage`, die Eingangsqueue und die DLQ anlegt.
2. `backend/.env.example` dokumentiert alle RabbitMQ-Variablen mit sinnvollen lokalen Werten.
3. Neue Workflow-Datei `.github/workflows/backend-tests.yml`: Sie startet PostgreSQL und RabbitMQ als Service-Container und führt `pytest` inklusive der Integrationstests aus (`TEST_ORDER_DATABASE_URL`, `TEST_RABBITMQ_URL`).
4. `docker-compose.prod.yml` bleibt ohne eigenen Broker; dort wird der vorhandene externe RabbitMQ im Netzwerk `SmartFactory` genutzt. Der README-Abschnitt beschreibt die nötige Queue-Konfiguration.
5. Der Compose-RabbitMQ bildet den Produktivbroker so gut wie bekannt nach (gleiche Queue-Namen per Env, `durable`). Abweichungen, die wir nicht prüfen können, stehen als offene Fragen im Spec.

### 5. Übergabe an den Betreiber des Produktivbrokers

Da wir keinen Zugriff haben, entsteht eine kurze Checkliste `docs/rabbitmq-betrieb.md` für den Betreiber:

- Welche Queues müssen existieren (`storage`, Eingangsqueue, DLQ), jeweils `durable`.
- Welche Rechte der MES-Benutzer braucht (configure/write/read je Queue).
- Welche Env-Variablen im MES-Backend zu setzen sind (`RABBITMQ_URL`, `RABBITMQ_STORAGE_INBOUND_QUEUE`, `RABBITMQ_STORAGE_DEAD_LETTER_QUEUE`).
- Wie der Betreiber nach dem Deployment prüft, ob die Anbindung läuft: `GET /storage/status` zeigt `inbound.connected=true`, eine Testnachricht in der Eingangsqueue verändert den Bestand, und `outbound.pending_count` sinkt auf 0.

Die abschließende Abnahme am Produktivbroker (Smoke-Test) führt der Betreiber oder jemand mit Zugriff durch. Sie ist **nicht** Teil unseres Tagesziels, wird aber als offener Punkt verfolgt.

## Testplan

Integrationstests mit echtem Broker sind **opt-in** wie die PostgreSQL-Tests: Fixture `isolated_rabbitmq` in `conftest.py` liest `TEST_RABBITMQ_URL`, legt Queues mit zufälligem Suffix an, räumt sie wieder ab und überspringt den Test ohne URL.

### Unit-Tests (ohne Broker)

| # | Test | Erwartung |
| --- | --- | --- |
| U1 | `publish_pending_storage_events` mit Fake-Client, 3 Ereignisse | 3 Publishes, alle `published_at` gesetzt, **eine** Verbindung |
| U2 | Fake-Client wirft bei Nachricht 2 | Nachricht 1 bleibt veröffentlicht, 2 und 3 offen, keine Doppelsendung von 1 beim nächsten Lauf |
| U3 | Fake-Client meldet `confirmed=False` | Ereignis bleibt offen, Fehler im Outbound-Status |
| U4 | `_on_message` mit ungültigem JSON | Nachricht wird in DLQ geleitet bzw. per Nack ohne Requeue abgewiesen, `rejected_count` +1 |
| U5 | `_on_message` mit unbekannter `product_id` | wie U4, Bestand unverändert |
| U6 | `_on_message`, Persistenz wirft `OperationalError` | **kein** Ack/Nack, Exception propagiert, `last_error` gesetzt |
| U7 | `_on_message` gültig | Ack, `last_message_at` gesetzt |
| U8 | Statusendpunkt | enthält `inbound`- und `outbound`-Felder sowie die alten Top-Level-Felder |
| U9 | Produktergebnis `good` in Produktion/Lieferung | Outbox-Eintrag `+1`/`-1` mit stabiler `event_id`; zweite identische Beobachtung erzeugt keinen zweiten Eintrag |

### Integrationstests (PostgreSQL + RabbitMQ)

| # | Test | Erwartung |
| --- | --- | --- |
| I1 | Outbox → Broker | Nachricht liegt in `storage`, Body und `message_id` entsprechen Format v1 |
| I2 | Broker nicht erreichbar (falscher Port), danach erreichbar | Ereignis bleibt offen, wird danach genau einmal veröffentlicht |
| I3 | Consumer: Snapshot, dann Delta über echten Broker | Bestand korrekt, beide Nachrichten acked, Queue leer |
| I4 | Consumer: dieselbe Nachricht zweimal | Bestand nur einmal verändert |
| I5 | Consumer: ungültige Nachricht | landet in DLQ, Eingangsqueue leer |
| I6 | Consumer: Eingangsqueue fehlt | `configured=True`, `connected=False`, verständlicher `last_error`; nach Anlegen der Queue verbindet er sich selbst |
| I7 | `start_storage_consumer` / `stop_storage_consumer` | Thread endet innerhalb von 10 s, Verbindung geschlossen |
| I8 | Zwei Worker-Instanzen, eine hat Leadership | Outbox wird nur von einer Instanz veröffentlicht, keine Duplikate |

### Manueller Abnahmetest (Docker Compose)

1. `docker compose up` startet DB, RabbitMQ und Backend gesund.
2. Snapshot per RabbitMQ-Management-UI in die Eingangsqueue publizieren → Bestand erscheint auf der Lagerseite.
3. Produktionsauftrag mit simulierter PLC fertigstellen → `+1` in `storage` sichtbar.
4. RabbitMQ stoppen → Status zeigt getrennte Verbindung und wachsendes `pending_count`; nach Neustart wird der Rückstau abgebaut.

## Akzeptanzkriterien

- [ ] Alle Unit-Tests U1–U9 sind grün.
- [ ] Alle Integrationstests I1–I8 laufen lokal gegen den Compose-RabbitMQ grün.
- [ ] Die CI-Pipeline führt Unit- und Integrationstests bei jedem PR aus und ist grün.
- [ ] Keine Nachricht geht bei ungültigem Inhalt still verloren (DLQ).
- [ ] Nach einem Broker-Ausfall werden alle offenen Outbox-Ereignisse ohne manuellen Eingriff nachgeliefert.
- [ ] `GET /storage/status` zeigt den Zustand von Ein- und Ausgang.
- [ ] Manueller Abnahmetest 1–4 erfolgreich durchgeführt.
- [ ] README-Abschnitt „RabbitMQ behavior“ und `.env.example` sind aktualisiert (Queues, DLQ, Format v1, Betrieb).
- [ ] Betreiber-Checkliste `docs/rabbitmq-betrieb.md` liegt vor und ist an den Betreiber des Produktivbrokers übergeben.
- [ ] *(nach Tagesziel, durch Betreiber)* Smoke-Test am Produktivbroker gemäß Checkliste erfolgreich.

## Nicht-Ziele

- Neue Ereignistypen über RabbitMQ (z. B. Auftragsstatus): Diese laufen über die Webhooks aus [#92](issue-92-webhooks.md).
- Wechsel von `pika` auf eine asynchrone Bibliothek.
- Exactly-once-Zustellung.
- TLS/`amqps` und eigene Broker-Benutzer: wird nur dokumentiert, falls der Produktivbroker es verlangt.

## Offene Fragen

1. **Ausgangsformat v1:** Akzeptiert die Lager-/ERP-Gruppe die zusätzlichen Felder `event_id`, `event_type`, `occurred_at`? Werten sie heute schon die `message_id` aus?
2. **Produktivbroker (kein Zugriff):** Wer betreibt den RabbitMQ auf dem Docker-Host? Wie heißen die Queues dort, und darf der MES-Benutzer die DLQ selbst anlegen? Ansprechpartner eintragen.
3. **Verspätete Deltas:** Soll ein Delta, dessen `occurred_at` vor dem letzten Snapshot liegt, ignoriert werden (heutiges Verhalten)? Und ein Delta, das nur vor dem letzten *Delta* liegt? Vorschlag: nur gegenüber dem letzten **Snapshot** ignorieren, Deltas untereinander immer anwenden.
4. **Unbekannte `product_id`:** DLQ (Vorschlag) oder Zwischenspeichern, bis der Artikel per Katalog-Sync existiert?
