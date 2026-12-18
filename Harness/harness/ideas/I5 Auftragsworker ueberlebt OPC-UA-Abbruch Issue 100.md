# Auftragsworker überlebt OPC-UA-Abbruch während einer Anfrage

## Meta

- **Typ:** Idee
- **State:** Specified
- **Geltungsbereich:** GitHub Issue #100; Verbindungsabbrüche zur SPS während einer laufenden OPC-UA-Anfrage im Auftragsworker und im Lagerlesezugriff.
- **Stand:** 18.12.2026
- **Branch:** `fix/issue-100-opcua-cancelled-request`

## Zweck

Bewertet Issue #100 und überführt es in eine Bugfix-Spec.

## Kontext

`PlcOrderGateway` und `PlcStorageGateway` führen synchrone python-opcua-Aufrufe in je einem eigenen Single-Thread-Executor aus (`_invoke`). Der gemeinsame Helfer `run_opc` in `backend/app/clients/execution.py` setzt abgebrochene OPC-UA-Requests bereits in `OpcUaConnectionError` um. Die beiden Gateways nutzen ihn jedoch nicht.

## Quellen

- [GitHub Issue #100](https://github.com/Berufskolleg-Meschede/MESchede/issues/100), am 18.12.2026 gelesen; keine Kommentare vorhanden.
- `backend/app/clients/plc_order_gateway.py`, `backend/app/clients/plc_storage_gateway.py`, `backend/app/clients/execution.py`, `backend/app/workers/order_worker_host.py`.
- `backend/tests/test_plc_order_gateway.py`, `backend/tests/test_worker_diagnostics.py`.
- Lokale Reproduktion am 18.12.2026 mit Python 3.13.7: Eine Executor-Operation, die `concurrent.futures.CancelledError` wirft, kommt beim awaitenden Task als `asyncio.CancelledError` an.

## Inhalt

### Ursprünglicher Prompt

„Schaue dir das Issue 100 an“, danach: „Schreibe einen Spec und setze um“.

### Kritische Bewertung

#### 1. Welche Ursache und Abgrenzung liegt vor?

**Antwort:** Bricht die Verbindung während eines Requests ab, beendet python-opcua die offene Anfrage. `future.result()` wirft dann im Executor-Thread `concurrent.futures.CancelledError` (eine `Exception`). asyncio setzt diese beim Übertragen auf den awaitenden Task in `asyncio.CancelledError` um (eine `BaseException`). `_invoke` hält das für einen Abbruch des eigenen Tasks. `OrderWorkerHost._run` fängt keine `BaseException`, deshalb endet der Workertask mit `failed`. Das ist lokal reproduziert. Abbrüche zwischen zwei Requests sind nicht betroffen, sie kommen bereits als `OSError` an. Betroffen sind beide Gateways. Der Pfad über `run_opc` ist bereits geschützt.

#### 2. Welches Verhalten wird erwartet?

**Antwort:** Ein Abbruch mitten in einer Anfrage gilt wie jeder andere Verbindungsverlust als vorübergehender PLC-Fehler. Der Worker läuft weiter, kennzeichnet die Quelle als fehlerhaft, blockiert neue Starts und baut die Verbindung im nächsten Zyklus neu auf. Ein Backend-Neustart ist nicht mehr nötig.

#### 3. Welche Auswirkungen und Regressionsrisiken gibt es?

**Antwort:**
- Ein Abbruch beim Schreiben eines Startbefehls wird künftig als `OSError` über `_fail_active` behandelt. Ein aktiver Lauf landet damit wie bei anderen Verbindungsfehlern in der Prüfung. Er wird nicht verloren und nicht doppelt gestartet.
- Echtes Taskcancel beim Stoppen muss ein Cancel bleiben. Würde eine gleichzeitig scheiternde Operation stattdessen als `ConnectionError` weitergereicht, finge die Workerschleife sie ab und liefe trotz `stop()` weiter. Dieses Risiko bestand schon vorher bei anderen `OSError`n. Durch die Umwandlung würde es häufiger auftreten, daher wird es mitbehoben.
- Die Umwandlung erfasst auch OPC-UA-Session-Fehler (`BadSessionClosed` u. a.). Sie werden zu `OSError`. Alle Aufrufer fangen `OSError` und `ua.UaError` gemeinsam ab, deshalb ändert sich deren Behandlung nicht.

### Entscheidung

Specified. Ursache, Soll-Verhalten und Risiken sind belegt. Die Lösung verwendet die vorhandene Umwandlung aus `execution.py` wieder.

### Abgeleitete Specs

- [B1 Auftragsworker überlebt OPC-UA-Abbruch während einer Anfrage](../../spec/B1%20Auftragsworker%20überlebt%20OPC-UA-Abbruch%20während%20einer%20Anfrage.md)

## Beziehungen

- **Voraussetzung:** Keine
- **Ergänzt:** Keine
- **Ergebnis:** `spec/B1 Auftragsworker überlebt OPC-UA-Abbruch während einer Anfrage.md`

## Offene Punkte

- Keine echte SPS und kein simulierter OPC-UA-Server wurden für den Nachweis verwendet. Die Prüfung erfolgt über Unit-Tests an der Executor-Grenze.

## Pflege

- **Aktualisierung:** Bei weiteren Befunden zu Verbindungsabbrüchen im Auftragsworker.
- **Ablösung:** Keine vorgesehen.
