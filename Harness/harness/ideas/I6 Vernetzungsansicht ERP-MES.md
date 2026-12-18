# Vernetzungsansicht ERP-MES

## Meta

- **Typ:** Idee
- **State:** Specified
- **Geltungsbereich:** Frontend (neue lesende Seite `/integration`, Navigation); kein Backend

## Zweck

Bei einer gestörten ERP-Anbindung soll im MES ohne Swagger, Datenbank oder Logs erkennbar sein, welche Aufträge vom ERP angekommen sind, wie weit sie gekommen sind, ob das MES neue Aufträge annehmen und starten kann und was das MES nach außen meldet.

## Kontext

Das ERP (AZuBi-ERP) liest `GET /orders/input-context?order_type=production` und `GET /productionorder/{order_id}` und übergibt Fertigungsaufträge mit `POST /productionorder/` als `ERP-FA-{id}` beziehungsweise `ERP-FA-{id}-{n}`. Das ERP sendet nur, wenn `available` im Input-Kontext `true` ist. Das MES meldet Bestandsänderungen der SPS-Lager (seit #107 über die Lagerbeobachtung `plc_storage`) über die RabbitMQ-Outbox und Auftragsereignisse über Webhooks (#104).

Alle dafür nötigen Daten liefert das Backend bereits lesend: Auftragsliste mit `dispatch` und `source`, `queue-status`, Input-Kontext, `GET /storage/status` sowie die Webhook-Endpunkte. Bisher zeigt keine Seite diese Daten zusammen; Dashboard und Auftragsseiten trennen nicht nach ERP-Herkunft und zeigen weder RabbitMQ noch Webhooks.

Das MES protokolliert keine eingehenden HTTP-Abrufe des ERP. Der letzte Kontakt ist nur über den spätesten `accepted_at` eines `ERP-FA-*`-Auftrags annäherbar.

## Quellen

- Prompt vom 18.12.2026 (Debugseite „Vernetzung“, Produktion meldet „funktioniert nicht“)
- `backend/app/routers/productionorders_router.py`, `backend/app/routers/orders_router.py`, `backend/app/routers/storage_router.py`, `backend/app/routers/webhooks_router.py`
- `backend/app/repositories/order_repository.py` (`page_snapshot`: Suche per `like`, Sortierung aufsteigend nach `accepted_sequence`, `limit` ≤ 200)
- `backend/app/workers/order_worker_host.py` (`diagnostics`, Workerphasen)
- `backend/app/services/storage_outbox.py`, `backend/app/services/plc_storage_events.py` (#107), `backend/app/workers/storage_consumer.py`
- `backend/app/repositories/webhook_repository.py` (`subscriptions` liefert bei leerem `MES_WEBHOOK_TARGETS` eine leere Liste)
- AZuBi-ERP `README.md` (Kennung `ERP-FA-{id}`, Abhängigkeit vom Input-Kontext)
- Reproduzierbare Beobachtung in der lokalen Simulation (`http://localhost:51031`): 8 abgeschlossene `ERP-FA-*`-Aufträge, Outbox konfiguriert, Webhooks leer

## Inhalt

### Ursprünglicher Prompt

Im MES-Frontend soll eine rein lesende Debugseite die MES-Seite der ERP-Anbindung zeigen: welche Aufträge vom ERP wann angekommen sind, wie weit sie gekommen sind, ob SPS und Worker sie verarbeiten können und was das MES über RabbitMQ und Webhooks sendet. Probleme sollen sofort sichtbar sein. Prozess- und Backendlogik bleiben unverändert.

### Kritische Bewertung

#### 1. Was genau fehlt und wie grenzt sich die Ansicht ab?

**Antwort:** Es fehlt eine Zusammenschau. Die Daten existieren bereits einzeln in der API; die Seite fügt nur Anzeige hinzu. Abgrenzung: keine schreibenden Aufrufe (kein Katalogabgleich, kein Snapshot, keine Reviews, keine Webhook-Abos), keine Lieferaufträge (das ERP sendet nur Fertigungsaufträge), keine Backendänderung. Wo die API keine Daten liefert (Abrufe des ERP, Outbound-Konfiguration), zeigt die Seite das als Grenze statt einen Wert zu erfinden.

#### 2. Welches beobachtbare Verhalten wird erwartet und welchen Nutzen bringt es?

**Antwort:** Eine Zusammenfassung oben nennt „bereit“, „eingeschränkt“ oder „gestört“ samt dem ersten Grund im Backendwortlaut. Prüfpunkte zeigen Auftragsannahme (Katalog), Auftragsworker, SPS-Verbindung und Startsperre. Die ERP-Aufträge erscheinen neueste zuerst mit Eingang, beobachtetem Start/Ende, Status, Phase, Mengen und Prüfgrund; der letzte Eingang steht hervorgehoben. Darunter stehen SPS-Lagerbeobachtung, RabbitMQ-Ausgang/-Eingang und Webhooks mit den letzten Zustellungen. Nutzen: Ursache einer Störung (ERP sendet nicht, MES nimmt nicht an, SPS startet nicht, Meldungen bleiben hängen) ist ohne Werkzeugwechsel eingrenzbar.

#### 3. Welche Risiken und Randfälle bestehen?

**Antwort:** Mehr als 200 ERP-Aufträge: Die API sortiert aufsteigend; die Seite lädt dann die letzte Seite und kennzeichnet die Kürzung. Die Suche `ERP-FA-` kann über Produkttexte auch fremde Aufträge treffen; die Seite filtert zusätzlich auf das Präfix. Einzelne Endpunkte können fehlen (ältere Backendversion ohne Webhooks → 404) oder ausfallen; jeder Abschnitt zeigt dann seinen eigenen Fehler und behält den zuletzt geladenen Stand, ohne Nullwerte zu erfinden. `last_published_at` der Outbox liegt nur im Speicher und ist nach einem Backendneustart leer. Polling alle 5 s erzeugt etwa sieben lesende Anfragen je Zyklus; kein Endpunkt kontaktiert dabei die SPS. Regressionsrisiko: Die gemeinsame `StatusBadge` erhält drei zusätzliche Webhook-Zustände; bestehende Werte bleiben unverändert.

### Entscheidung

Specified. Alle angezeigten Daten sind belegt; die Grenzen (keine ERP-Abrufprotokolle, kein Outbound-Konfigurationsflag) werden auf der Seite benannt. Keine offene Entscheidung verändert die Akzeptanzkriterien.

### Abgeleitete Specs

- `../../../docs/specs/integration-debug-view.md`

## Beziehungen

- **Voraussetzung:** `harness/_idea.md`, `harness/_uiux.md`
- **Ergänzt:** `harness/_unittest.md`, `harness/_uiux.md`
- **Ergebnis:** `docs/specs/integration-debug-view.md`, `frontend/app/integration/page.tsx`

## Offene Punkte

- Das Backend protokolliert keine Abrufe des ERP (`GET /orders/input-context`, `GET /productionorder/{id}`). Ein echter „letzter Kontakt“ bräuchte einen neuen lesenden Endpunkt oder ein Zugriffsprotokoll im Backend.
- `GET /storage/status` meldet für den Ausgang kein `configured`-Flag. Ob `RABBITMQ_URL` gesetzt ist, ist nur indirekt über `last_error` oder ausbleibende Veröffentlichungen erkennbar.

## Pflege

- **Aktualisierung:** Bei Änderungen an den genutzten Endpunkten, am ERP-Auftragspräfix oder an Workerphasen.
- **Ablösung:** Durch eine Spec, die ERP-Abrufe im Backend protokolliert.
