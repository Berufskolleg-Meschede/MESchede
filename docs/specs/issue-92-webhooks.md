# Issue #92 · Ausgehende Webhooks für MESchede

**Abgestimmter Umfang für V1.** Grundlage ist [GitHub Issue #92](https://github.com/Berufskolleg-Meschede/MESchede/issues/92).

## Ziel und erster Umfang

Ein ERP oder ein anderer freigegebener Empfänger kann MES-Ereignisse abonnieren und erhält sie per HTTP POST. V1 umfasst die Annahme eines Produktions- oder Lieferauftrags und Änderungen seines Auftragsstatus. Eine zentrale Liste der unterstützten Ereignistypen bildet den Vertrag für Registrierung und Versand.

Das ERP bezieht Lagerbewegungen direkt aus RabbitMQ. Die vorhandene RabbitMQ-Outbox liefert bestätigte Lagerbewegungen. Die HTTP-Ereignisse ergänzen diese Integration um die Auftragsannahme und den fachlichen Auftragsstatus.

## Ereignisvertrag

| Ereignis | Auslöser | Ereignisspezifische Daten |
| --- | --- | --- |
| `order.created` | Ein Auftrag wird erstmals erfolgreich gespeichert. Gilt für Dashboard und externe Auftragseingänge. | Initialer Status `pending` |
| `order.status_changed` | Der fachliche Status unterscheidet sich vor und nach einer erfolgreich gespeicherten Änderung. | `previous_status`, `status` |

Beide Ereignisse enthalten die stabile MES-Auftragsreferenz `order_ref`, die fachliche `order_id`, `order_type` (`production` oder `delivery`), `run_id`, Auftragsversion und UTC-Zeitpunkt. Zur eindeutigen Zuordnung dient `order_ref`; dieselbe fachliche `order_id` kann je Auftragstyp vorkommen. Für weitere Details stehen die bestehenden Auftragsendpunkte `/productionorder/{order_id}` und `/deliveryorder/{order_id}` zur Verfügung. Derselbe Auftragseingang mit identischem Inhalt erzeugt bei Wiederholung kein zweites `order.created`. Die initiale Anlage erzeugt nur das Erstellungsereignis. Historische Aufträge nehmen ab der Aktivierung an künftigen Statusereignissen teil.

Webhooks verwenden denselben Status wie die Auftrags-API und das Dashboard. `in_progress` gilt bereits bei beginnender Vorbereitung. `completed` gilt ab `completion_observed`, also vor dem technischen SPS-Reset. `review_required` und `error` werden ebenfalls gemeldet. Auch der Rücksprung von `in_progress` auf `pending` bei der Wiederherstellung zählt. Technische Phasenwechsel mit identischem fachlichem Status, wiederholte PLC-Snapshots und Mengenänderungen lösen kein weiteres Statusereignis aus.

```json
{
  "id": "d5c9e142-e9a6-4711-a84a-52ef10dda623",
  "type": "order.status_changed",
  "schema_version": 1,
  "occurred_at": "2026-12-18T09:00:00Z",
  "data": {
    "order_ref": "11487c03-7937-458f-9551-c1be4b253cbd",
    "order_type": "production",
    "order_id": "ERP-4711",
    "run_id": "ed8ebf70-07a1-41c5-9617-6d28677029ae",
    "version": 2,
    "previous_status": "pending",
    "status": "in_progress"
  }
}
```

## Registrierung und Zugriff

Die V1-Registrierung ist im abgetrennten SmartFactory-Netz direkt über Swagger (`/docs`) erreichbar. Jeder Client mit Zugriff auf die MES-API kann die Abonnements verwalten. Die Deployment-Konfiguration hinterlegt pro `target_id` genau eine zugelassene Callback-URL und ein Signaturgeheimnis. Die Registrierungsstelle verwaltet je Ziel ein dauerhaft gespeichertes Abonnement und dessen Auswahl an Ereignistypen. Die ERP-URL und die benötigte TLS-Konfiguration hängen vom Betrieb im SmartFactory-Netz ab.

| Endpunkt | Verhalten |
| --- | --- |
| `GET /webhooks/event-types` | Unterstützte Ereignistypen und ihre Beschreibung abrufen. |
| `GET /webhooks/subscriptions` | Freigegebene Ziel-IDs und vorhandene Abonnements mit Aktivstatus und Ereignisauswahl abrufen. |
| `PUT /webhooks/subscriptions/{target_id}` | Abonnement für ein freigegebenes Ziel anlegen oder ändern. `event_types` enthält eine explizite Auswahl, `enabled` steuert die Zustellung. |
| `GET /webhooks/subscriptions/{target_id}/deliveries` | Zustellungen paginiert einsehen. Jede Zeile zeigt Ereignis-ID, Zustand, Versuchszahl und letzten HTTP-Status oder Fehlergrund. |

Ein unbekannter Ereignistyp oder eine unbekannte Ziel-ID wird abgelehnt. Der Worker verwendet die konfigurierte HTTPS-URL mit Zertifikatsprüfung. Ändert sich die URL unter derselben Ziel-ID, werden ausstehende Nachrichten für die alte URL mit `destination_changed` abgeschlossen. Der HTTP-Client folgt keinen Weiterleitungen und liest keine Proxy-Einstellungen aus der Prozessumgebung. Die Netzfreigabe für interne Ziele liegt beim Deployment. API und Anwendungslogs enthalten weder Geheimnisse noch Empfänger-Antwortkörper. [OWASP zu freigegebenen HTTP-Zielen und Netzwerkschutz](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html#case-1-application-can-send-request-only-to-identified-and-trusted-applications)

## Speicherung und Versand

1. PostgreSQL speichert Abonnements, unveränderliche Ereignisse und Zustellungen. Bei mindestens einem passenden Abonnement legt die Auftragstransaktion Ereignis und Zustellungen gemeinsam mit der fachlichen Änderung an. `(event_id, target_id)` ist eindeutig. Neue oder geänderte Filter wirken auf künftige Ereignisse. Eine Deaktivierung storniert offene Zustellungen. Ein HTTP-Versuch, für den bereits eine Reservierung vergeben wurde, kann noch ankommen.
2. `OrderRepository.admit` erzeugt das Erstellungsereignis im Zweig für erstmalige Annahmen. Für Statuswechsel verwenden Repository, `ProductResultService` und `RunReviewService` dieselbe Statusableitung wie die Auftrags-API. Jeder Schreibpfad vergleicht den Status vor der ersten Änderung mit dem finalen Status innerhalb derselben Transaktion. Das erfasst auch Auftragsreservierung, Wiederherstellung und manuelle Bewertung. Ein zwischenzeitlicher Status innerhalb derselben Transaktion wird außen nicht sichtbar.
3. Ein eigener FastAPI-Hintergrundtask beansprucht fällige Zustellungen kurz in PostgreSQL, etwa mit `FOR UPDATE SKIP LOCKED` und einer befristeten Reservierung. Der HTTP-Aufruf läuft außerhalb der DB-Transaktion und des SPS-Workers. Eine abgelaufene Reservierung wird erneut bearbeitbar. Nur der aktuelle Reservierungsinhaber darf das Versuchsergebnis speichern.
4. Der Sender begrenzt die Gesamtdauer eines HTTP-Versuchs. `webhook-id`, `webhook-timestamp` und `webhook-signature` folgen dem symmetrischen Signaturformat von Standard Webhooks. HMAC-SHA256 signiert die Ereignis-ID, den Unix-Zeitstempel und die unveränderten JSON-Bytes, jeweils durch einen Punkt getrennt. Der Signaturzeitpunkt wird je Versuch neu gesetzt, während Ereigniszeit, ID und Payload gleich bleiben. Der Empfänger prüft Signatur und Zeitfenster und dedupliziert anhand der stabilen Ereignis-ID. [Standard Webhooks, Signatur und Metadaten](https://github.com/standard-webhooks/standard-webhooks/blob/main/spec/standard-webhooks.md)
5. `2xx` schließt die Zustellung erfolgreich ab. Bei Zeitüberschreitung, Verbindungsfehlern, `408`, `429` oder `5xx` folgen nach dem Erstversuch bis zu fünf Wiederholungen mit Wartezeiten von 30 Sekunden, 2 Minuten, 10 Minuten, 1 Stunde und 6 Stunden. Andere HTTP-Antworten und ein geändertes Zustellziel gelten als endgültiger Fehler und sind im Zustellverlauf sichtbar. Ein Prozessabbruch nach Annahme beim Empfänger kann zu einem Duplikat führen. Die Reihenfolge über HTTP ist wegen verzögerter Wiederholungen offen. Ein Empfänger, der daraus den aktuellen Status ableitet, speichert je `order_ref` die höchste verarbeitete Statusversion und behandelt verspätete ältere Stände entsprechend.

## Implementierungsreihenfolge und Abnahme

| Schritt | Änderung | Abnahme |
| --- | --- | --- |
| WH-01 | Alembic-Migration und Modelle für Registrierung, Ereignisse und Zustellungen. Registry und Verwaltungsendpunkte anbinden. | Migration auf leerer und bestehender PostgreSQL-Datenbank. Registrierung direkt aus Swagger, Ereignisfilter, freigegebene Ziele und Deaktivierung prüfen. |
| WH-02 | Erzeugung in den transaktionalen Pfaden der Auftragsdomäne anbinden. | Erstannahme je Auftragsart, wiederholter Eingang, Rollback, Statuswechsel durch SPS-Beobachtung, Review und Wiederherstellung. Versions- oder Phasenwechsel bei gleichem Status erzeugen keine Zustellung. |
| WH-03 | Sender, Signatur und Wiederholungen im FastAPI-Lifecycle anbinden. | Erfolg, Timeout, dauerhafte Ablehnung, erneuter Versand nach Neustart und konkurrierende Worker prüfen. Eine fehlgeschlagene HTTP-Zustellung ändert keinen Auftragsstatus. |
| WH-04 | ERP-Onboarding mit Registrierung, Payload, Signaturprüfung und Zustellverlauf dokumentieren. | Ein Testempfänger erhält aus dem laufenden Backend Ereignisse zu einem simulierten Produktions- und Lieferauftrag. Wiederholungen verwenden dieselbe Ereignis-ID und denselben Payload. |

Die V1-Implementierung wurde gegen isoliertes PostgreSQL und einen simulierten HTTP-Empfänger geprüft. Die Abnahme mit dem ERP steht aus. Die [Wiki-Seite wurde lokal vorbereitet](../wiki/issue-92-webhooks.md).

## Empfänger einrichten

1. Für ein Ziel wie `erp` in `MES_WEBHOOK_TARGETS` eine HTTPS-URL und ein eigenes Signaturgeheimnis als JSON hinterlegen. Das Geheimnis hat das Format `whsec_` gefolgt von Base64-kodierten Zufallsbytes (24 bis 64 Bytes). Die URL unterstützt einen Pfad. Zugangsdaten, Query und Fragment sind unzulässig. Optional `MES_WEBHOOK_CA_FILE` auf das CA-Bundle der internen Zertifizierungsstelle im Backend setzen.
2. Das Backend mit der neuen Konfiguration starten und Swagger unter `/docs` öffnen. `GET /webhooks/subscriptions` zeigt die verfügbaren Ziel-IDs.
3. Das Ziel über `PUT /webhooks/subscriptions/{target_id}` aktivieren. Für `target_id` zum Beispiel `erp` eintragen und das Swagger-Beispiel `{"enabled":true,"event_types":["order.created","order.status_changed"]}` senden. Zum Deaktivieren dieselbe Auswahl mit `"enabled":false` senden.
4. Im Empfänger vor der Verarbeitung Signatur und Zeitfenster prüfen. Die Ereignis-ID atomar mit der fachlichen Verarbeitung als verarbeitet speichern. Auch bei einer bereits bekannten gültigen Ereignis-ID mit `2xx` quittieren.
5. Unter `GET /webhooks/subscriptions/erp/deliveries` prüfen, welche Zustellungen angekommen sind oder einen Fehler melden. Die Übersicht enthält den letzten Versuch, die Versuchszahl und das Ereignis. Für eine erste ERP-Anbindung braucht das Deployment dessen tatsächliche HTTPS-Adresse und gegebenenfalls das interne CA-Bundle.
