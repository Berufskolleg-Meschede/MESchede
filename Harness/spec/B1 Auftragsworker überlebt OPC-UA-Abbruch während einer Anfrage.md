# Auftragsworker überlebt OPC-UA-Abbruch während einer Anfrage

## Meta

- **State:** Implemented
- **Idee:** [I5 Auftragsworker überlebt OPC-UA-Abbruch](../harness/ideas/I5%20Auftragsworker%20ueberlebt%20OPC-UA-Abbruch%20Issue%20100.md)
- **Issue:** [#100](https://github.com/Berufskolleg-Meschede/MESchede/issues/100)
- **Branch:** `fix/issue-100-opcua-cancelled-request`

## User Story

Als Anlagenbediener möchte ich, dass die Auftragsabwicklung einen kurzen Verbindungsverlust zur SPS übersteht, auch wenn er mitten in einer laufenden Anfrage auftritt. So muss niemand das Backend neu starten, bevor wieder Aufträge angenommen und übergeben werden.

## Description

Der gemeinsame Produktions-/Lieferworker liest und schreibt die SPS über `PlcOrderGateway`. Der Lagerlesezugriff läuft über `PlcStorageGateway`. Ein Verbindungsabbruch zwischen zwei Anfragen wird bereits als vorübergehender Fehler behandelt. Dieser Bugfix gilt für einen Abbruch, während eine Anfrage noch auf Antwort wartet. Er ändert weder den Ablauf der Auftragsübergabe noch die Prüf- und Sperrlogik nach Verbindungsfehlern.

## Ist-Verhalten

- Bricht die OPC-UA-Verbindung während einer offenen Anfrage ab, beendet sich der Auftragsworker dauerhaft. Danach meldet `GET /productionorder/queue-status` `worker_running: false` und `worker_phase: "failed"`.
- `GET /orders/input-context` meldet „Der Auftragsworker ist nicht gestartet. Bitte den Backendstatus prüfen.“ Neue Aufträge werden nicht mehr angenommen oder an die SPS übergeben.
- Erst ein Neustart des Backends behebt den Zustand.
- Ein abgebrochener Lagerlesezugriff kommt als Taskabbruch statt als Verbindungsfehler beim Aufrufer an.

## Soll-Verhalten

- Ein Abbruch während einer laufenden Anfrage gilt als Verbindungsfehler, genau wie ein Abbruch zwischen zwei Anfragen.
- Der Auftragsworker läuft weiter, kennzeichnet die PLC-Quelle als fehlerhaft und baut die Verbindung in den folgenden Zyklen neu auf.
- Ein bewusstes Stoppen des Workers beendet ihn weiterhin, auch wenn eine gerade laufende Anfrage dabei an einem Verbindungsabbruch scheitert.

## Reproduktion

1. Das MES ist mit der SPS (oder einem simulierten OPC-UA-Server) verbunden, der Worker steht in `waiting_for_poll`.
2. Den OPC-UA-Server während einer offenen Anfrage einfrieren und hart beenden: `docker pause <plc>; sleep 1.5; docker kill <plc>`.
3. Nach wenigen Sekunden ist der Worker `failed`. Im Log steht „Der Auftragsworker wurde unerwartet beendet.“ mit `asyncio.exceptions.CancelledError`.

## Akzeptanzkriterien

- **AC-01:** Wird eine laufende OPC-UA-Anfrage des Auftragsgateways durch einen Verbindungsabbruch beendet, erhält der Aufrufer einen Verbindungsfehler (`ConnectionError`) und keinen Taskabbruch.
- **AC-02:** Wird ein laufender Auftragssnapshot durch einen Verbindungsabbruch beendet, erhält der Aufrufer einen `OSError`.
- **AC-03:** Wird ein laufender Lagerlesezugriff durch einen Verbindungsabbruch beendet, erhält der Aufrufer einen Verbindungsfehler (`ConnectionError`).
- **AC-04 (Regression):** Nach einem Abbruch mitten in einer Anfrage läuft der Auftragsworker weiter und steht nicht auf `failed`.
- **AC-05:** Nach einem Abbruch mitten in einer Anfrage fordert der Worker genau einmal einen Neuaufbau der Verbindung an und setzt das Polling fort.
- **AC-06:** Wird der aufrufende Task abgebrochen, während eine Anfrage läuft, endet er nach Abschluss dieser Anfrage als abgebrochen. Das gilt auch, wenn die Anfrage dabei an einem Verbindungsabbruch scheitert.
- **AC-07:** Wird der aufrufende Task abgebrochen, während eine Anfrage läuft, gibt er das Gateway erst nach Abschluss dieser Anfrage frei (bestehendes Verhalten).

## Angepasste Methoden

### `run_opc_ordered`

- **Datei:** `backend/app/clients/execution.py`
- **Typ:** Modulfunktion (neu)
- **Aufgabe:** Führt eine synchrone OPC-UA-Operation auf dem eigenen Single-Thread-Executor eines Gateways aus. Eine bereits begonnene Operation läuft bei einem Taskabbruch geordnet zu Ende.
- **Änderung:** Neu. Die Operation läuft über den vorhandenen `_invoke`. Dieser setzt `concurrent.futures.CancelledError`, Request-Timeouts, `OSError` und OPC-UA-Session-Fehler im I/O-Thread in `OpcUaConnectionError` um. Bei einem Taskabbruch wartet die Funktion mit `asyncio.wait` auf die laufende Operation. Ein Fehler der Operation wird nur protokolliert, danach wird das Cancel weitergereicht.
- **Erkenntnis:** asyncio wandelt ein `concurrent.futures.CancelledError` aus dem Executor beim Übertragen auf den awaitenden Task in `asyncio.CancelledError` um (`BaseException`). Ohne Umwandlung im Thread lässt sich ein abgebrochener Request nicht von einem Taskabbruch unterscheiden. Das ist unter Python 3.13 und 3.14 belegt. Umgekehrt darf ein Fehler, der während eines echten Abbruchs auftritt, das Cancel nicht ersetzen. Sonst fängt die Workerschleife den `OSError` ab und läuft trotz `stop()` weiter.
- **Bezug:** AC-01 bis AC-07

### `_invoke`

- **Datei:** `backend/app/clients/plc_order_gateway.py`
- **Typ:** `PlcOrderGateway`
- **Aufgabe:** Serialisiert alle Lese-, Schreib- und Quittierungsoperationen des Auftragsworkers auf genau einem I/O-Thread.
- **Änderung:** Delegiert an `run_opc_ordered` statt eine eigene Executor-/Shield-Logik zu verwenden.
- **Erkenntnis:** Die Gateways nutzen bewusst einen eigenen Executor für die Serialisierung. Deshalb griff der Schutz aus `run_opc` (Default-Executor) hier nicht. Ein unterbrochener Startbefehl (`write`) kommt jetzt als `OSError` an. Er wird wie andere Verbindungsfehler über `OrderWorkerHost._fail_active` in die Prüfung des aktiven Laufs überführt.
- **Bezug:** AC-01, AC-02, AC-04 bis AC-07

### `_invoke`

- **Datei:** `backend/app/clients/plc_storage_gateway.py`
- **Typ:** `PlcStorageGateway`
- **Aufgabe:** Serialisiert die Lesezugriffe auf die SPS-Lagerknoten auf genau einem I/O-Thread.
- **Änderung:** Delegiert an `run_opc_ordered` statt eine eigene Executor-/Shield-Logik zu verwenden.
- **Erkenntnis:** Hier lag dasselbe Fehlermuster vor wie im Auftragsgateway. Alle Aufrufer fangen `OSError` und `ua.UaError` gemeinsam ab, die umgewandelten Session-Fehler werden also unverändert behandelt.
- **Bezug:** AC-03

## Tests

- `harness/_unittest.md`, Eintrag „B1 – Abgebrochener OPC-UA-Request als Verbindungsfehler“

## UI-/UX-Erkenntnisse

- Keine

## Abgrenzung

- Kein Nachweis mit echter SPS oder simuliertem OPC-UA-Server. Die Prüfung erfolgt an der Executor-Grenze mit einer Operation, die sich wie python-opcua beim Verbindungsabbruch verhält.
- API-Vertrag, Datenmodell, Konfiguration und Deployment ändern sich nicht. README und Wiki bleiben deshalb unverändert.
