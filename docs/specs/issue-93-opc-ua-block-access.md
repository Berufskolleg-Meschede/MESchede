# Blockweises Lesen und Schreiben von OPC-UA-Bausteinen

## Meta

- **State:** Draft
- **Stand:** 04.12.2026
- **Status:** Spec-Entwurf zur Abstimmung; noch keine Umsetzung, keine Messung an der Anlage.
- **Issue:** [#93](https://github.com/Berufskolleg-Meschede/MESchede/issues/93)
- **Milestone:** v0.3 (fällig 31.12.2026)
- **Branch (Vorschlag):** `spec/issue-93-opc-ua-block-access`

## User Story

Als Betreiber der Anlage möchte ich, dass das MES Aufträge, Rückmeldungen, Lagerbestände und den Produktkatalog deutlich schneller mit der SPS austauscht, damit Statusänderungen zeitnah sichtbar werden und das Schreiben eines Auftrags den Ablauf nicht spürbar verzögert.

## Description

Der OPC-UA-Zugriff wird von „ein Node, mehrere Requests“ auf „ein Baustein, wenige Requests“ umgestellt. Dazu werden die Strukturen der genutzten Datenbausteine einmal je Verbindung aufgelöst und als NodeIds zwischengespeichert. Werte werden anschließend gebündelt mit einem OPC-UA-`Read` beziehungsweise `Write`-Service-Call übertragen. Das fachliche Protokoll (Handshake, Startkommando als letzte Schreiboperation, Readback-Prüfung, Konsistenzprüfung beim Lesen) bleibt unverändert.

## Quellen und Entscheidungen

- [GitHub-Issue #93](https://github.com/Berufskolleg-Meschede/MESchede/issues/93), am 04.12.2026 gelesen; keine Kommentare. Vorgabe: „Bitte hierfür vorher eine Spec schreiben.“
- [PLC-Vertrag](../opc-ua-integration.md), [Issue-29-Spec](issue-29-order-production-overview.md), [Issue-30-Spec](issue-30-manual-order-start.md).
- Gelesener Code: `backend/app/clients/opc_ua_client.py`, `plc_order_gateway.py`, `plc_storage_gateway.py`, `execution.py`, `backend/app/workers/order_worker_host.py`.
- Bibliothek: `opcua==0.98.13` (python-opcua, synchron, nicht mehr aktiv gepflegt).
- Benutzerantworten vom 04.12.2026: kein fester Zielwert, Ziel ist „einfach schneller“; der Umstieg auf `asyncua` erfolgt **getrennt** von diesem Issue.
- Verbleibende offene Punkte stehen unter [Offene Fragen](#offene-fragen).

## Ist-Verhalten vor der Umsetzung

### Ursache der Langsamkeit

Jeder fachliche Wert wird einzeln über die Hierarchie aufgelöst und gelesen. Dabei entstehen pro Wert mehrere Netzwerk-Roundtrips:

| Schritt | Code | Requests |
| --- | --- | --- |
| Kind suchen | `OpcUaClient._get_child` (`opc_ua_client.py:107`) | 1× `Browse` (`get_children`) **plus 1× `Read` je Geschwisterknoten** (`get_browse_name`) |
| Queue-Slot suchen | `_get_product_queue_item` (`opc_ua_client.py:195`) | wie oben, zusätzlich für den Container `Produktqueue` |
| Wert lesen | `node.get_value()` | 1× `Read` |
| Feld schreiben | `_prepare_field` + `set_data_value` | 1× `Read` (Datentyp) + 1× `Write` |

`_get_child` cached nichts. Pfade wie `root → Kopf → Auftragsnummer` werden bei jedem Polling-Zyklus neu gebrowst.

### Betroffene Abläufe

- **`PlcOrderGateway._read_sync`** (Polling, je Auftragsart): liest Auftragsnummer, Status, Kommando und Anzahl vorher und nachher sowie je Produkt bis zu fünf Felder über `_optional_value`. Bei 33 belegten Slots sind das mehrere hundert bis über tausend Requests pro Snapshot.
- **`OpcUaClient.write_order`**: löst alle Slots auf, liest pro Feld den Datentyp und schreibt jedes Feld einzeln. Der Readback läuft ebenfalls Feld für Feld.
- **`OpcUaClient.clear_product_queue`**: liest, schreibt und liest für 33 Slots × 5 Felder einzeln (etwa 500 Requests und mehr).
- **`PlcOrderGateway._read_input_catalog_sync`**: Katalog und Kapazität, Feld für Feld.
- **`PlcStorageGateway._read_sync`**: vier Lagerbausteine über `read_fields`, Feld für Feld.

Alle Zugriffe laufen in genau einem I/O-Thread je Gateway (`ThreadPoolExecutor(max_workers=1)`). Lange Snapshots verzögern damit auch Schreib- und Reset-Operationen.

## Soll-Verhalten

### 1. Strukturauflösung mit NodeId-Cache

- Je Gateway-Verbindung wird ein **Strukturverzeichnis** aufgebaut, das logische Pfade auf NodeIds und UA-Datentypen abbildet, zum Beispiel `("production", "Kopf", "Auftragsnummer") → (NodeId, VariantType)`.
- Die Auflösung erfolgt **einmal nach dem Verbinden** und bei geänderten Knoteneinstellungen. Grundlage sind `Browse`-Antworten (`get_children_descriptions`), weil sie BrowseName und NodeId bereits enthalten. Einzelnes `get_browse_name()` je Kind entfällt.
- Aliase (`_CHILD_NAME_ALIASES`, `_FIELD_NAME_MAP`) und beide Slot-Schreibweisen (`"0"` und `Produktqueue[0]`) werden bei der Auflösung angewendet. Die Logik für exakte Namen und Aliase bleibt identisch.
- Die Datentypen (`DataType` bzw. `VariantType` des aktuellen Werts) werden beim Aufbau **gebündelt** gelesen und gecacht. `_prepare_field` braucht dann keinen eigenen Read-Request mehr.
- **Invalidierung:** Der Cache wird bei Verbindungsabbruch (`_disconnect`), bei einer Änderung der OPC-UA-Knoteneinstellungen (`root_names` bzw. Settings-Vergleich) und bei einem `BadNodeIdUnknown`/`BadNodeIdInvalid` aus einem Batch-Request verworfen. Im letzten Fall wird genau einmal neu aufgelöst und wiederholt. Bleibt der Fehler bestehen, wird er wie bisher gemeldet.
- Fehlende Pflichtknoten liefern weiterhin einen `KeyError` mit Pfad und vorhandenen Kindnamen. Optionale Produktfelder (`Status`, `Fehlercode`, `Sequenznummer`) werden im Verzeichnis als „nicht vorhanden“ markiert und ergeben `None` wie heute.

### 2. Gebündeltes Lesen

- Lesen erfolgt über **einen `Read`-Service-Call** mit einer Liste von `ReadValueId` (Attribut `Value`), z. B. `client.uaclient.read(ua.ReadParameters)` oder der Bündel-API der Bibliothek.
- **`_read_sync` (Auftragssnapshot):** Kopf-, Feedback- und Anzahlfelder sowie die Produktfelder **aller exponierten Slots** werden in einem Request gelesen. Dass nur `count` Slots relevant sind, wird erst danach ausgewertet. So entfällt die Abhängigkeit „erst Anzahl lesen, dann Slots“.
- **Konsistenz:** Die heutige Vorher-/Nachher-Prüfung (Auftragsnummer, Anzahl, Status und Kommando unverändert) bleibt erhalten. Umgesetzt wird sie als **zweiter, kleiner Read** derselben vier Werte nach dem Hauptread. Ein einzelner Read-Request ist laut OPC UA nicht zwingend ein konsistenter Schnappschuss, deshalb bleibt die Prüfung bestehen.
- Statuscodes je Wert werden ausgewertet. Ein `Bad`-Status eines Pflichtwerts führt zu einem Fehler mit Knotenpfad. Bei optionalen Feldern ergibt er `None`.
- Lager (`PlcStorageGateway`) und Katalog (`_read_input_catalog_sync`) nutzen denselben Mechanismus mit je einem Request.

### 3. Gebündeltes Schreiben

- Schreiben erfolgt über **einen `Write`-Service-Call** mit einer Liste von `WriteValue`. Jeder Wert wird wie heute mit dem **gecachten exakten VariantType** kodiert und vorab mit `variant_to_binary` validiert. Ein Bündelhelfer, der Variants ohne expliziten Typ erzeugt, darf nicht verwendet werden, weil die S7 typstrikt ist.
- **`write_order`** in drei Phasen:
  1. **Datenblock:** alle Kopf-, Inhalt- und Slotfelder außer dem Startkommando in einem Write-Request.
  2. **Readback:** `Anzahl` sowie `ProduktID` und `Seriennummer` aller geschriebenen Slots in einem Read-Request, mit identischer Prüfung wie heute.
  3. **Start:** `Auftragssteuerung_MES = 1` als **eigener, letzter** Write-Request.
  Begründung: Ein OPC-UA-Server darf die Einträge eines Write-Requests in beliebiger Reihenfolge verarbeiten. Das Startkommando darf daher nie im selben Request wie die Auftragsdaten stehen.
- **`clear_product_queue`:** ein Read aller Slotfelder, ein Write nur der abweichenden Felder, ein Read als Verifikation. Die Idempotenz bleibt erhalten: Ist bereits alles leer, wird nichts geschrieben.
- **`acknowledge`:** Die Reihenfolge Identitätsprüfung → Queue leeren → `Anzahl = 0` verifizieren → `Auftragssteuerung_MES = 0` bleibt als getrennte Schritte erhalten. Gebündelt wird nur *innerhalb* eines Schritts.
- Statuscodes der Write-Response werden je Feld geprüft. Ein `Bad`-Code verhindert das Startkommando bzw. den Reset und meldet das betroffene Feld.

### 4. Server-Limits

- Beim Verbinden werden die `OperationLimits` des Servers gelesen (`MaxNodesPerRead`, `MaxNodesPerWrite`, Knoten `Server.ServerCapabilities.OperationLimits`). Fehlen sie oder sind sie `0`, gilt ein konfigurierbarer Standard (Vorschlag: 100).
- Größere Bündel werden in Teilrequests (Chunks) aufgeteilt. Beim Schreiben gilt die Datenblock-Phase erst dann als abgeschlossen, wenn alle Chunks erfolgreich waren. Erst danach folgen Readback und Start.

### 5. Architektur

- Neue interne Schicht im Client, z. B. `OpcUaNodeDirectory` (Auflösung und Cache) sowie `read_many(paths) -> dict[path, value]` und `write_many(list[(path, value)])` im `OpcUaClient`.
- `PlcOrderGateway` und `PlcStorageGateway` verwenden ausschließlich diese Methoden. Direkte Zugriffe der Gateways auf `client._get_child(...).get_value()` entfallen.
- Der Single-Thread-I/O-Executor und `run_opc`/`OpcUaConnectionError` bleiben unverändert.
- Das bestehende Logging bleibt fachlich gleich. Zusätzlich wird pro Operation `Requests` und `Dauer` auf DEBUG geloggt.

### 6. Messung

- Vor der Umsetzung wird eine **Baseline** erhoben, nach der Umsetzung derselbe Vergleich. Gemessen werden je 20 Wiederholungen von Snapshot lesen (Produktion, 0 und 33 Produkte), Lager lesen, Katalog lesen, Auftrag schreiben (ohne Startkommando, nur am Testserver) und Queue leeren.
- Messgrößen: Anzahl OPC-UA-Requests und Median/P95 der Dauer.
- Die Messung erfolgt am Offline-Testserver aus `backend/tests` bzw. `examples`. An der realen Anlage wird **nur lesend** gemessen, mit ausdrücklicher Freigabe.
- **Ziel:** Es gibt keinen festen Zielwert (Entscheidung 04.12.2026). Jede gemessene Operation muss weniger Requests brauchen und im Median schneller sein als die Baseline. Erwartet wird ein Auftragssnapshot mit ≤ 3 Requests und ein Auftragsschreiben mit ≤ 4 Requests (ohne Chunking); das ist eine Orientierung, kein Abnahmekriterium.

### Abgrenzung

- Keine Änderung des fachlichen PLC-Protokolls, der Knoteneinstellungen oder der Datenbank.
- **Nicht** Teil dieser Spec: das Lesen ganzer UDTs als ExtensionObject und OPC-UA-Subscriptions statt Polling (siehe Offene Fragen).
- **Nicht** Teil dieser Spec: der Wechsel von `opcua` auf `asyncua`. Er erfolgt laut Entscheidung vom 04.12.2026 in einem eigenen Issue. Die neue Schicht `read_many`/`write_many` kapselt den Bibliothekszugriff, damit der spätere Wechsel nur diese Schicht betrifft.

## Akzeptanzkriterien

| ID | Prüfaussage |
| --- | --- |
| AC-01 | Nach dem Verbinden werden die genutzten Pfade einmal aufgelöst; weitere Zyklen führen keine `Browse`-Requests aus. |
| AC-02 | Die Auflösung nutzt `Browse`-Antworten ohne zusätzliche `Read`-Requests je Geschwisterknoten. |
| AC-03 | Aliase und beide Slot-Schreibweisen werden wie bisher erkannt. |
| AC-04 | Verbindungsabbruch oder geänderte Knoteneinstellungen verwerfen den Cache. |
| AC-05 | Ein `BadNodeIdUnknown` führt zu genau einer Neuauflösung und Wiederholung. |
| AC-06 | Ein Auftragssnapshot liest alle Werte in einem Haupt-Read und einem Konsistenz-Read. |
| AC-07 | Eine Änderung von Auftragsnummer, Anzahl, Status oder Kommando zwischen den beiden Reads wird wie bisher als Fehler gemeldet. |
| AC-08 | Fehlende optionale Produktfelder ergeben `None`, fehlende Pflichtfelder einen Fehler mit Pfadangabe. |
| AC-09 | `write_order` schreibt alle Auftragsdaten vor dem Readback und das Startkommando in einem separaten letzten Request. |
| AC-10 | Ein Readback-Fehler oder `Bad`-Write-Status verhindert das Startkommando. |
| AC-11 | Alle geschriebenen Werte verwenden den exakten UA-Datentyp des Zielknotens. |
| AC-12 | `clear_product_queue` schreibt nur abweichende Felder und verifiziert alle Felder in einem Read. |
| AC-13 | Die Reihenfolge des Reset-Handshakes (`acknowledge`) bleibt unverändert. |
| AC-14 | Bündel oberhalb der Server-Limits werden in Chunks aufgeteilt; Start bzw. Reset erfolgt erst nach Erfolg aller Chunks. |
| AC-15 | Lager- und Katalogabfrage erfolgen mit je einem Read-Request (ohne Chunking). |
| AC-16 | Bestehende Tests in `backend/tests/test_opc_ua_client.py` und die Gateway-Tests laufen unverändert oder mit nur technisch angepassten Fakes grün. |
| AC-17 | Ein Messprotokoll belegt Request-Anzahl und Dauer vor und nach der Umsetzung. |
| AC-18 | Jede gemessene Operation braucht weniger Requests und ist im Median schneller als die Baseline. |

## Betroffene Methoden

| Methode / Funktion | Datei | Geplante Änderung | Bezug |
| --- | --- | --- | --- |
| `_get_child`, `_get_product_queue_item` | `backend/app/clients/opc_ua_client.py` | Nur noch beim Aufbau des Verzeichnisses verwendet; Namensauflösung über `get_children_descriptions`. | AC-01 bis AC-03 |
| neu: `OpcUaNodeDirectory`, `read_many`, `write_many` | `backend/app/clients/opc_ua_client.py` (oder `opc_ua_directory.py`) | Pfadauflösung, Typcache, Bündel-Read/Write, Chunking, Statusauswertung. | AC-01 bis AC-05, AC-11, AC-14 |
| `_prepare_field` | dieselbe Datei | Datentyp aus dem Cache statt Read je Feld. | AC-11 |
| `write_order`, `clear_product_queue`, `read_fields`, `read_anzahl`, `read_status_mes`, `read_auftragssteuerung`, `write_anzahl`, `write_auftragssteuerung` | dieselbe Datei | Auf Bündelzugriff umstellen; fachliche Reihenfolge unverändert. | AC-09 bis AC-13 |
| `_root`, `_disconnect`, `_read_sync`, `_optional_value`, `_read_input_catalog_sync`, `acknowledge` | `backend/app/clients/plc_order_gateway.py` | Verzeichnis je Verbindung aufbauen/verwerfen; Snapshot über `read_many`. | AC-04, AC-06 bis AC-08, AC-13, AC-15 |
| `_root`, `_read_sync` | `backend/app/clients/plc_storage_gateway.py` | Lagerwerte über `read_many`. | AC-15 |
| Tests | `backend/tests/test_opc_ua_client.py`, Gateway-Tests | Fakes zählen Requests; neue Fälle für Cache, Konsistenz, Chunking, Start-Reihenfolge. | AC-01 bis AC-17 |

## Risiken

- **Reihenfolge im Write-Request:** wird durch das separate Startkommando entschärft (AC-09).
- **Typkodierung:** Bündelhelfer der Bibliothek können Variants ohne expliziten Typ bauen und damit `BadTypeMismatch` an der S7 auslösen. Deshalb werden die Typen explizit gesetzt (AC-11).
- **Veralteter Cache nach SPS-Download:** Ein neuer DB-Download kann NodeIds ändern. Das wird über Fehlercode und Neuauflösung abgefangen (AC-05).
- **Partieller Write bei Chunking:** Wie heute kann ein Abbruch Daten teilweise schreiben, aber ohne Startkommando. Der nächste Versuch überschreibt vollständig.

## Entschiedene Fragen (04.12.2026)

- **Zielwerte:** Kein fester Wert; Abnahme über AC-17 und AC-18.
- **Bibliothek:** Der Umstieg auf `asyncua` erfolgt getrennt in einem eigenen Issue.

## Offene Fragen

1. **UDT/ExtensionObject:** Soll in einer späteren Stufe geprüft werden, ganze Strukturen (`Kopf`, `Produktqueue`) als ein ExtensionObject zu lesen? Das wäre schneller, hängt aber von der S7-Konfiguration ab („Strukturen als ExtensionObject bereitstellen“) und braucht eigene Kodierung.
2. **Subscriptions:** Soll das Polling von `StatusMES` und `Auftragssteuerung_MES` später durch Monitored Items ersetzt werden? Das wäre eine eigene Spec.
3. **Server-Limits der realen S7:** Welche `MaxNodesPerRead`/`MaxNodesPerWrite` meldet die Anlage? Das soll lesend ermittelt werden.
