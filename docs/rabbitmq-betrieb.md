# RabbitMQ: Checkliste für den Broker-Betreiber

Das MES nutzt den RabbitMQ auf dem Docker-Host (Netzwerk `SmartFactory`). Das MES-Team hat **keinen Zugriff** auf diesen Broker. Diese Checkliste beschreibt, was der Betreiber einrichten und nach dem Deployment prüfen muss.

## 1. Queues

| Queue | Richtung | Eigenschaften | Wer liest / schreibt |
| --- | --- | --- | --- |
| `storage` (oder Wert von `RABBITMQ_STORAGE_OUTBOUND_QUEUE`) | MES → ERP | `durable`, keine Zusatzargumente | MES schreibt, ERP/Lager liest |
| Eingangsqueue, z. B. `storage.inbound` | ERP → MES | `durable`, muss **vor** dem Start existieren | ERP schreibt, MES liest |
| Dead-Letter-Queue, z. B. `storage.inbound.dead-letter` | MES → Betreiber | `durable`; wird vom MES angelegt, falls sie fehlt | MES schreibt, Betreiber prüft |

Hinweis: Das MES deklariert `storage` und die Dead-Letter-Queue mit `durable=True` und ohne Argumente. Existieren sie mit **anderen** Argumenten (z. B. `x-queue-type=quorum`), lehnt der Broker die Deklaration ab (`PRECONDITION_FAILED`). Dann bitte das MES-Team informieren.

## 2. Benutzer und Rechte

Ein eigener Benutzer für das MES (nicht `guest`) mit Rechten im verwendeten vhost:

- **configure:** `^(storage|storage\.inbound\.dead-letter)$`
- **write:** `^(storage|storage\.inbound\.dead-letter)$`
- **read:** `^storage\.inbound$`

(Queue-Namen bei abweichender Konfiguration anpassen.)

Das ERP holt sich die Lagerbewegungen selbst aus `storage` ab (Pull). Es braucht einen eigenen Benutzer, der nur lesen darf:

- **configure:** `^$`
- **write:** `^storage\.inbound$` (nur falls das ERP auch Bestände an das MES meldet, sonst `^$`)
- **read:** `^storage$`

Die Management-Oberfläche ist im Image `rabbitmq:*-management` enthalten (Port 15672); ein eigener Container ist dafür nicht nötig.

### Lagersnapshot (MES → ERP)

Zusätzlich zu den Lagerbewegungen veröffentlicht das MES den SPS-Produktbestand als sechs `snapshot`-Nachrichten (je Produkt-ID 1–6) auf dieselbe Queue (`storage`): beim Start des MES, wenn die SPS wieder lesbar wird, und auf Anfrage (`POST /storage/snapshot`). Es gibt keine periodische Veröffentlichung. Das ERP braucht dafür keine zusätzlichen Rechte. Empfänger müssen `event_type` unterscheiden und Snapshots nach `occurred_at` einordnen; Details in `docs/specs/rabbitmq-lagersnapshot.md`.

## 3. Konfiguration im MES-Backend (`backend/.env`)

```env
RABBITMQ_URL=amqp://<benutzer>:<passwort>@<broker-host>:5672/<vhost>
RABBITMQ_STORAGE_OUTBOUND_QUEUE=storage
RABBITMQ_STORAGE_INBOUND_QUEUE=storage.inbound
RABBITMQ_STORAGE_DEAD_LETTER_QUEUE=storage.inbound.dead-letter
```

## 4. Prüfung nach dem Deployment

1. `GET /storage/status` aufrufen:
   - `inbound.configured = true` und `inbound.connected = true`
   - `inbound.last_error = null`
   - `outbound.last_error = null`
2. Testnachricht in die Eingangsqueue legen (Management-UI → Queue → *Publish message*):

   ```json
   {"event_id": "smoke-<datum>", "event_type": "snapshot", "product_id": <existierende Artikel-ID>,
    "quantity": 5, "occurred_at": "<jetzt, ISO-8601 mit Z>"}
   ```

   Danach ist die Eingangsqueue leer, `inbound.last_message_at` ist gesetzt und `GET /storage/` zeigt Bestand 5 für den Artikel.
3. Ungültige Testnachricht (z. B. `kein json`) senden. Sie liegt danach in der Dead-Letter-Queue mit dem Header `x-mes-reject-reason`, und `inbound.rejected_count` ist gestiegen.
4. Nach dem ersten Start liegen in `storage` elf `snapshot`-Nachrichten (eine je Lagerplatz). Danach erzeugt jede Bestandsänderung an der Anlage (Gehäuse, Deckel, Hochregallager) eine `delta`-Nachricht. `plc_storage.last_observed_at` wird alle paar Sekunden aktualisiert, `outbound.pending_count` geht auf `0` zurück.

## 5. Betrieb

- **Rückstau im Ausgang:** `outbound.pending_count > 0` über längere Zeit bedeutet, dass der Broker nicht erreichbar ist oder Nachrichten ablehnt. Ursache steht in `outbound.last_error`. Ereignisse gehen nicht verloren und werden automatisch nachgeliefert.
- **Dead-Letter-Queue** regelmäßig prüfen. Nachrichten dort wurden **nicht** verbucht. Nach der Korrektur (z. B. Artikel angelegt) können sie in die Eingangsqueue zurückgeschoben werden.
- **Duplikate:** Zustellung ist at-least-once. Empfänger von `storage` müssen anhand der `message_id` deduplizieren.
