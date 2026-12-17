# crelala Reels

Jeden Abend (zwischen 18 und 20 Uhr) entsteht automatisch ein Kurzvideo (Reel, 1080×1920, ca. 14 s) aus einem Werk von
[crelala.de](https://crelala.de). Je nach Einstellung wird es auf Instagram und Facebook gepostet.
Ausführliche Anleitung: Doc 139 im Website-Projekt.

## So läuft es
1. **18:40 Uhr** startet GitHub den Workflow *Reel des Tages* (`.github/workflows/reel.yml`).
2. `reels.py` holt den Werke-Feed von crelala.de, wählt Vorlage und Werk(e), sucht passende Musik, schneidet im Takt
   und schreibt Text und Hashtags.
3. Je nach `POST_MODE`:
   - `vorschau`: Video liegt unter **Actions → Lauf → Artifacts** zum Herunterladen.
   - `live`: zusätzlich Post auf Instagram + Facebook um **19:00** (`post_meta.py`).
   - `aus`: nichts passiert.
4. `state.json` merkt sich, was gezeigt wurde: kein Werk zweimal in 90 Tagen, kein Musikstück zweimal in 10 Videos.
   - **Lernschleife** (`insights.py`, vor jedem Live-Lauf): holt Aufrufe, Schauzeit, Teilen, Speichern, Likes der
     eigenen Reels und lernt daraus, welche Vorlage, Musik, Stimmung und welcher Anfangssatz besser laufen. Die werden
     öfter genommen, nichts verschwindet ganz. Zahlen ansehen: in der Instagram-App (Statistik).
   - **Qualitätsprüfung**: Werke mit zu kleinen, dunklen oder flauen Bildern, zu langen Titeln oder ohne erkennbares
     Werk in der Raumansicht werden übersprungen (Liste in der Zusammenfassung des Laufs).
   - **Erste Sekunde**: stärkstes Bild zuerst, Text ab dem ersten Bild, erster Schnitt nach ca. 2 s.
   - **Posten**: Reel + Story auf Instagram und Facebook, Ort = Facebook-Seite (falls Adresse hinterlegt) oder
     Variable `IG_LOCATION_ID`. Erste Textzeile mit Suchwörtern („Blumenbild in Acryl – Original kaufen“).
5. **Uhrzeit**: Testplan mit 18:00, 18:30, 19:00, 19:30, 20:00 (jeder Wochentag bekommt jede Zeit einmal in 5 Wochen).
   Ab 35 ausgewerteten Posts wird die beste Zeit je Tagesgruppe (Mo–Do, Fr, Sa–So) genommen, jeder ~4. Tag testet weiter.
   Gestartet wird vom Wecker auf cron-job.org (17:35, Reserve 18:35/19:35/20:35), der Lauf wartet bis zur Uhrzeit.
6. Sonntags gibt es zusätzlich ein **Wochenpaket** (alle Videos der Woche) für TikTok und YouTube.

7. **Sätze am Anfang**: jeder Satz höchstens einmal in 30 Tagen, Reels und Karussells zusammen gezählt (`common.py`).
8. **Collab**: Steht ein Künstler in `collab.json`, wird er auf Instagram als Collab-Partner eingeladen (höchstens 3 je
   Post, so will es Instagram). Geht das nicht, kommt der Post ohne Collab. Der Lauf wird danach absichtlich rot,
   damit GitHub eine Mail schickt.
9. **Neue Künstler**: Eine Woche nachdem das Profil online ist (und mindestens 1 Werk im Shop), kommt statt des normalen
   Reels „Wir begrüßen …“ mit bis zu 3 Werken. Vorher taucht der Künstler in keinem Post auf. Wer in `state.json` unter
   `welcome_hold` steht, wartet, bis der Name dort gelöscht wird.
   Neue Künstler mit altem Profildatum von Hand unter `welcome_extra` eintragen (Name + Datum).
   Wer unter `only_new_works` steht, bekommt „Neue Werke von …“ statt einer Begrüßung.

## Bedienung
| Ich will … | So geht's |
|---|---|
| sofort ein Video | **Actions** → *Reel des Tages* → **Run workflow** (optional Vorlage eintragen) |
| Pause | Settings → Secrets and variables → Actions → Variables → `POST_MODE` = `aus` |
| live gehen | `POST_MODE` = `live` (Secrets `META_TOKEN` und `MUSIC_KEY` nötig) |
| ein Musikstück loswerden | in `music/tracks.json` beim Stück `"enabled": false` setzen |
| Videos ansehen | **Actions** → Lauf anklicken → unten **Artifacts** → ZIP |

## Vorlagen
- **groesse:** Detail → ganzes Werk → Kamera fährt aus dem Bild in den Raum, Größe wird aufgelöst.
- **detail:** Nahaufnahmen („Schauen Sie mal ganz genau hin …“), dann Werk, Raum, Preis.
- **kuenstler3:** 3 Werke eines Künstlers, Endkarte „Alle Werke im Shop“.
- **geschenk:** 3 Originale bis 400 € von 3 Künstlern (nur bis 22.12.).

Alle Texte im Video und unter dem Post sprechen die Zuschauer mit **Sie** an.

- **willkommen:** Begrüßung neuer Künstler mit 1–3 Werken und Preisen.

## Musik
41 Stücke von [Mixkit](https://mixkit.co/free-stock-music/), *Mixkit Stock Music Free License*: erlaubt in
Social-Media-Videos, auch gewerblich, ohne Namensnennung. **Nicht** erlaubt: die Musik allein weitergeben oder in TV/Radio
nutzen. Dieses Repo ist **öffentlich** (nur dann führt GitHub Zeitpläne kostenlos zuverlässig aus). Deshalb liegt die
Musik hier nur **verschlüsselt** (`music-enc/`); der Schlüssel ist das Secret `MUSIC_KEY`. Nach `tools/music_pool.py`:
`sh tools/encrypt_music.sh`.

Stimmungen: ruhig, elegant, modern, spannend, weihnachten. Gespeichert sind jeweils 30-s-Ausschnitte, die auf einem
Beat beginnen. Neu zusammenstellen: `python tools/music_pool.py`. Anhören: `hoerliste.html` (nur lokal) im Browser öffnen.

## Was öffentlich ist und was nicht
- Öffentlich: Programmcode, Liste der geposteten Werke (`state.json`), Lauf-Protokolle, fertige Videos (Artifacts).
- **Nie** öffentlich: Meta-Token, Musik-Schlüssel (nur als GitHub-Secrets), Instagram-Statistik (wird jeden Tag
  frisch geholt und nur als Gewichte wie „groesse 1.3“ gespeichert, Zahlen erscheinen nicht im Protokoll).

## Dateien
- `reels.py`: Auswahl, Bildanalyse, Schnitt, Texte (nur Python-Standardbibliothek + ffmpeg)
- `post_meta.py`: Posten über die Meta Graph API (Reel + Story auf Instagram und der Facebook-Seite)
- `insights.py`: Lernschleife (Instagram-Statistik → Gewichte in `state.json`)
- `music/tracks.json`: Stimmung, Tempo, Quelle, Lizenz; `music-enc/`: die Musik, verschlüsselt
- `fonts/`: Playfair Display + Lato (SIL Open Font License, `fonts/OFL.txt`), wie auf crelala.de
- `tools/`: Musik-Werkzeug, Schrift-Umwandlung
