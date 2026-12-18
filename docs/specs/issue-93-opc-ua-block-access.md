# OPC-UA-Nodes blockweise lesen und schreiben

**State** · Implemented

**Review** · Fachliche Abstimmung und Messung an der Ziel-SPS offen

[GitHub Issue #93](https://github.com/Berufskolleg-Meschede/MESchede/issues/93)

## Ziel und Umfang

Das MES tauscht Aufträge, Rückmeldungen, Lagerbestände und Produktkatalog mit weniger OPC-UA-Anfragen aus. Heute verursachen das Suchen von Kindern, die Typabfrage und die Wertzugriffe viele Einzelanfragen. Der Entwurf auf [docs/specs-webhooks-opcua](https://github.com/Berufskolleg-Meschede/MESchede/blob/docs/specs-webhooks-opcua/docs/specs/issue-93-opc-ua-block-access.md) hält zwei Entscheidungen fest. Es gibt keinen festen Laufzeitzielwert, und der Wechsel zu `asyncua` erfolgt separat. Für diesen Entwurf gilt der dort vorgeschlagene Umfang einschließlich Katalog und Lager. Der [SPS-Vertrag](../opc-ua-integration.md) gilt weiterhin.

## Lesezugriffe

- Das Backend verwendet die Namen und NodeIds aus den Browse-Antworten. Es hält die aufgelösten Kinder pro Verbindung vor und verwirft den Cache bei Verbindungswechsel oder Änderung der relevanten Knoteneinstellungen. Aliasnamen sowie flache und verschachtelte Produktqueues bleiben unterstützt.
- Ein Auftragssnapshot liest zunächst Auftragsnummer, Produktanzahl, Feedbackstatus und MES-Steuerwert gemeinsam. Danach liest er nur Felder der belegten Slots und prüft die vier Ausgangswerte nochmals gemeinsam. Eine Abweichung verwirft die Beobachtung. Optionale, unverfügbare Produktwerte ergeben `None`. Ein fehlender Pflichtwert bricht den Vorgang ab.
- Die Katalogabfrage liest ID und Text je Eintrag gemeinsam. Danach liest und validiert sie die Baupläne der belegten Einträge. Kapazität ergibt sich weiterhin aus den lückenlosen Queue-Slots ab null. Ein Lese- oder Validierungsfehler liefert keinen neuen Katalog.
- Die Lagerabfrage liest die Werte aller vier konfigurierten Lagerknoten gemeinsam. Der Lagerzugriff ist rein lesend.

## Schreibzugriffe

1. Alle Zielfelder einschließlich des Startfelds auflösen, ihre UA-Variantentypen gebündelt ermitteln und die Werte vor dem ersten Write kodieren. SIMATIC-Datum und Uhrzeit verwenden die bestehende Konvertierung.
2. Auftragsdaten blockweise schreiben und jeden Ergebnisstatus prüfen. Ein Block kann teilweise erfolgreich sein. [OPC UA Write](https://reference.opcfoundation.org/specs/OPC-10000-4/5.11.4)
3. `Anzahl`, `ProduktID` und `Seriennummer` der belegten Slots gemeinsam rücklesen und vergleichen. Erst danach `Auftragssteuerung_MES = 1` in einem eigenen letzten Write senden.
4. Eine fehlende oder fehlerhafte Antwort vor dem Start beendet den Vorgang. Ein unklarer Startausgang geht an die bestehende Wiederanlauflogik zur Klärung anhand frisch gelesener SPS-Werte.

Beim Quittieren eines bestätigten Abschlusses prüft der Gateway Auftragsidentität, Feedback und Steuerwert. Er liest die fünf MES-Eingabefelder aller Slots, schreibt nur abweichende Werte und prüft die Queue. Danach setzt und prüft er `Anzahl = 0`. Der einzelne Schreibzugriff auf `Auftragssteuerung_MES = 0` folgt zuletzt.

## Grenzen und Wiederanlauf

Lesen und Schreiben verwenden getrennte Obergrenzen. Es gilt jeweils die kleinere Grenze aus lokalem Limit (Standard 100 Nodes) und einem positiven Serverlimit. Bei einer eindeutigen Ablehnung der gesamten Anfrage mit `BadTooManyOperations` kann der Client den abgelehnten Block verkleinern. Bei einem Schreib-Timeout, einer verkürzten Antwort oder einem Fehler pro Node wird die Schreiboperation abgebrochen. [OPC UA Operation Limits](https://reference.opcfoundation.org/specs/OPC-10000-5/6.3.11)

Bei ungültigen oder unbekannten NodeIds verwerfen die Gateways die Verbindung samt Struktur- und Typcache. Rein lesende Vorgänge lösen die Nodes auf einer frischen Verbindung einmal erneut auf. Bei schreibenden Vorgängen entscheidet der bestehende Auftragsablauf über das weitere Vorgehen.

## Abnahme

| ID | Prüfung |
| --- | --- |
| AC-01 | Browse-Namen kommen aus der Antwort. Wiederholte Zugriffe auf dieselbe Struktur benötigen keine neuen Browse-Requests. |
| AC-02 | Chunks halten die Lese- und Schreibgrenzen ein. Feldzuordnung, Antwortlänge und Status bleiben pro Node überprüfbar. |
| AC-03 | Pflichtwerte, optionale Produktwerte und Änderungen der vier Kontrollwerte führen zur beschriebenen Behandlung. |
| AC-04 | Produktion und Lieferung behalten ihre Feldnamen, Variantentypen und Slotlayouts. Vor dem ersten Write werden alle Werte validiert. |
| AC-05 | Bei Datenfehler, unklarem Write-Ausgang oder Readback-Abweichung wird der Startwert nicht geschrieben. Bei Erfolg ist er der letzte eigene Write. |
| AC-06 | Beim Reset werden Queue, Anzahl und Steuerwert in der festgelegten Reihenfolge verarbeitet. Ein Fehler vor dem Steuerwert verhindert den letzten Write. |
| AC-07 | Katalog und Lager liefern dieselben fachlichen Werte. Bei einem unvollständigen Katalog liefert der Gateway keinen Ersatzstand. |
| AC-08 | Der Vergleich am lokalen OPC-UA-Testserver erfasst Requests und Laufzeiten vor und nach der Änderung. Die tatsächlichen Limits und der Zeitgewinn an der Ziel-SPS werden bei der Anlagenabnahme bestätigt. |

## Messung am lokalen OPC-UA-Server

Verglichen wurden `main` bei `0c5bf0f` und die Umsetzung für #93. Beide Läufe verwendeten denselben lokalen `python-opcua`-Simulator mit 33 Queue-Slots, sechs Katalogeinträgen und vier Lagerbereichen. Pro Vorgang gab es einen ersten Aufruf mit neuer Verbindung und 20 Wiederholungen mit offener Verbindung. Die Request-Zahlen summieren `Browse`, `BrowseNext`, `Read` und `Write`. Start und Reset wurden ausschließlich auf dem Simulator ausgeführt.

| Vorgang | Requests beim ersten Aufruf | Requests je Wiederholung | Median je Wiederholung (ms) | P95 je Wiederholung (ms) |
| --- | ---: | ---: | ---: | ---: |
| Snapshot mit 0 Produkten | 117 → 11 | 98 → 2 | 17,17 → 0,63 | 18,05 → 0,74 |
| Snapshot mit 33 Produkten | 2.493 → 47 | 2.474 → 4 | 442,41 → 3,92 | 487,40 → 4,12 |
| Auftrag mit 33 Produkten bis zum Start | 3.299 → 48 | 3.280 → 4 | 570,40 → 5,22 | 594,69 → 5,38 |
| Queue mit 33 belegten Slots quittieren | 2.119 → 55 | 2.100 → 10 | 351,02 → 10,69 | 395,96 → 10,95 |
| Katalog und Kapazität | 251 → 17 | 232 → 2 | 39,96 → 2,05 | 50,56 → 2,14 |
| Lagerbestand | 128 → 10 | 125 → 1 | 21,83 → 0,50 | 24,84 → 0,56 |

Die gesamte Backend-Suite lief mit isoliertem PostgreSQL und RabbitMQ durch. 252 Tests bestanden. Blockgrößen und Laufzeit an der Ziel-SPS sind noch zu messen.
