# Lagerbestand für unbekannten Artikel

## Meta

- **State:** Implemented
- **Idee:** `../harness/ideas/I5 Lagerbestand für unbekannten Artikel.md`

## User Story

Als Aufrufer der Storage-API möchte ich bei einem unbekannten Artikel oder einem doppelten Bestand eine verständliche Fehlermeldung erhalten, damit ich meine Anfrage korrigieren kann, statt einen Serverfehler zu untersuchen.

## Description

Betrifft das Anlegen (`POST /storage/`) und Ändern (`PATCH /storage/{item_id}`) eines Lagerbestands. Lesende Routen und die relative Mengenänderung `PATCH /storage/{item_id}/{amount}` sind nicht betroffen.

## Ist-Verhalten

Ein Lagerbestand für eine im MES nicht vorhandene `article_id` und ein zweiter Bestand für denselben Artikel enden mit HTTP 500 („Internal Server Error“). Im Log erscheint eine Fremdschlüssel- bzw. Unique-Verletzung der Tabelle `storage`.

## Soll-Verhalten

- Unbekannte `article_id` beim Anlegen oder Ändern: HTTP 404 mit der Meldung „Der Artikel {id} ist im MES nicht vorhanden. Bitte zuerst den Artikel anlegen.“; es wird nichts gespeichert.
- Zweiter Bestand für einen Artikel: HTTP 409 mit der Meldung „Für den Artikel {id} existiert bereits ein Lagerbestand. Bitte den vorhandenen Eintrag ändern.“; die Transaktion wird zurückgesetzt.
- Gültige Anfragen liefern unverändert HTTP 200 mit dem gespeicherten Bestand.

## Reproduktion

1. MES-Datenbank ohne Eintrag in `article` mit `id = 1`.
2. `POST /storage/` mit `{"article_id": 1, "quantity": 120}`.
3. Antwort HTTP 500; Log: `ForeignKeyViolationError … storage_article_id_fkey`.

## Akzeptanzkriterien

- B1-01: `POST /storage/` mit unbekannter `article_id` liefert 404 und speichert nichts.
- B1-02: `POST /storage/` mit vorhandenem Artikel speichert den Bestand und liefert 200.
- B1-03: Ein zweiter Bestand für denselben Artikel liefert 409 und setzt die Transaktion zurück.
- B1-04: `PATCH /storage/{item_id}` auf eine unbekannte `article_id` liefert 404 und verändert den Bestand nicht.

## Angepasste Methoden

### `_require_article`

- **Datei:** `backend/app/routers/storage_router.py`
- **Typ:** Modulfunktion der Storage-Route
- **Aufgabe:** Prüft vor dem Schreiben, ob der referenzierte Artikel existiert.
- **Änderung:** Neu; wirft `HTTPException(404)` mit fachlicher Meldung.
- **Erkenntnis:** Der Fremdschlüssel `storage.article_id → article.id` wird erst beim Commit geprüft; ohne Vorabprüfung ist der Fehler nicht von einem Serverfehler unterscheidbar.
- **Bezug:** B1-01, B1-04

### `_commit_storage`

- **Datei:** `backend/app/routers/storage_router.py`
- **Typ:** Modulfunktion der Storage-Route
- **Aufgabe:** Speichert einen Bestand und lädt ihn neu.
- **Änderung:** Neu; übersetzt einen `IntegrityError` nach Rollback in `HTTPException(409)`.
- **Erkenntnis:** `storage.article_id` ist eindeutig; derselbe Fehler deckt auch parallele Anlagen und zwischenzeitlich gelöschte Artikel ab.
- **Bezug:** B1-02, B1-03

### `post_storage`

- **Datei:** `backend/app/routers/storage_router.py`
- **Typ:** FastAPI-Route `POST /storage/`
- **Aufgabe:** Legt einen Lagerbestand an.
- **Änderung:** Prüft den Artikel vorab und speichert über `_commit_storage`.
- **Erkenntnis:** Keine über die oben genannten hinaus.
- **Bezug:** B1-01, B1-02, B1-03

### `patch_storage`

- **Datei:** `backend/app/routers/storage_router.py`
- **Typ:** FastAPI-Route `PATCH /storage/{item_id}`
- **Aufgabe:** Ersetzt Menge und Artikel eines vorhandenen Bestands.
- **Änderung:** Prüft den Zielartikel vor dem Übernehmen der Werte und speichert über `_commit_storage`.
- **Erkenntnis:** Die Prüfung erfolgt vor `setattr`, damit ein abgelehnter Request das geladene Objekt nicht verändert.
- **Bezug:** B1-04

## Tests

- `harness/_unittest.md`, Abschnitt „B1 – Lagerbestand für unbekannten Artikel“

## UI-/UX-Erkenntnisse

- Keine
