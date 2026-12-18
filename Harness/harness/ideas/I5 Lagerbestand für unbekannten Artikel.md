# Lagerbestand für unbekannten Artikel

## Meta

- **Typ:** Idee
- **State:** Specified
- **Geltungsbereich:** Backend (Storage-API `backend/app/routers/storage_router.py`)

## Zweck

Die Storage-API soll ungültige Artikelangaben mit einer verständlichen fachlichen Antwort ablehnen, statt mit einem unbehandelten Serverfehler abzubrechen.

## Kontext

`POST /storage/` und `PATCH /storage/{item_id}` übernehmen `article_id` ungeprüft. Die Tabelle `storage` besitzt einen Fremdschlüssel auf `article.id` und einen Unique-Constraint auf `article_id` (`backend/app/models/storage.py`). Existiert der Artikel nicht oder hat er bereits einen Bestand, löst PostgreSQL beim Commit einen `IntegrityError` aus, der nicht behandelt wird.

## Quellen

- Reproduzierbare Beobachtung vom 18.12.2026 in einer lokalen Produktionssimulation (Images `ghcr.io/berufskolleg-meschede/meschede-backend:latest`, Stand `v0.2.2`): `POST /storage/` mit `{"article_id": 1, "quantity": 120}` liefert HTTP 500; Backend-Log: `ForeignKeyViolationError: insert or update on table "storage" violates foreign key constraint "storage_article_id_fkey"`.
- `backend/app/routers/storage_router.py` (`post_storage`, `patch_storage`)
- `backend/app/models/storage.py`

## Inhalt

### Ursprünglicher Prompt

Beim Test der Anbindung von ERP und MES lieferte die Storage-API für einen im MES nicht angelegten Artikel HTTP 500. Der Fehler soll im MES behoben werden; die übrige ERP-Anbindung erfolgt ohne Änderungen am MES.

### Kritische Bewertung

#### 1. Welche Fehlersituation liegt vor und wie grenzt sie sich ab?

**Antwort:** Belegt ist: Ein Lagerbestand für eine nicht vorhandene `article_id` führt beim Commit zu einer Fremdschlüsselverletzung, die als HTTP 500 endet. Aus dem Unique-Constraint auf `storage.article_id` folgt dieselbe Fehlerklasse für einen zweiten Bestand desselben Artikels. Nicht betroffen sind `GET /storage/`, `GET /storage/{item_id}` und `PATCH /storage/{item_id}/{amount}`; diese verändern `article_id` nicht und behandeln unbekannte Bestände bereits mit 404. Der RabbitMQ-Consumer schreibt nicht über diese Route.

#### 2. Welches beobachtbare Verhalten wird erwartet?

**Antwort:** Ein unbekannter Artikel wird mit HTTP 404 und einer deutschen Meldung abgelehnt, die den Artikel nennt und die Behebung beschreibt. Ein zweiter Bestand für denselben Artikel wird mit HTTP 409 abgelehnt. Gültige Anfragen verhalten sich unverändert. Aufrufer können so zwischen Eingabefehlern und echten Serverfehlern unterscheiden.

#### 3. Welche Risiken für bestehendes Verhalten bestehen?

**Antwort:** Die Prüfung liest den Artikel vor dem Schreiben; erfolgreiche Anfragen erhalten dieselbe Antwort wie bisher. Bisher mit 500 abgebrochene Anfragen liefern jetzt 404 oder 409. Ein Aufrufer, der 500 erwartet, ist nicht bekannt (offen). Ein zwischen Prüfung und Commit gelöschter Artikel oder ein parallel angelegter Bestand endet weiterhin im `IntegrityError` und wird als 409 gemeldet.

### Entscheidung

Specified. Ursache, Soll-Verhalten und Abgrenzung sind belegt; keine offene Entscheidung verändert die Akzeptanzkriterien.

### Abgeleitete Specs

- `../../spec/B1 Lagerbestand für unbekannten Artikel.md`

## Beziehungen

- **Voraussetzung:** `harness/_idea.md`
- **Ergänzt:** `harness/_unittest.md`
- **Ergebnis:** `spec/B1 Lagerbestand für unbekannten Artikel.md`

## Offene Punkte

- Wie Artikel im MES angelegt werden, ist nicht Teil dieser Idee; die API bietet dafür derzeit keinen Endpunkt.

## Pflege

- **Aktualisierung:** Bei Änderungen an Storage-Modell oder Storage-API.
- **Ablösung:** Durch eine Spec, die Anlage und Pflege von Artikeln im MES regelt.
