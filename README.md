# Kleiderschrank für Home Assistant

Verbindet Home Assistant mit der Web-App „Kleiderschrank“. Ohne eine solche App, in der du ein Konto hast, bringt dir diese Integration nichts.

Danach macht Home Assistant für jede verbundene Person fünf Dinge:

- Es schickt der App alle 30 Minuten das Wetter von heute und morgen und die Termine der nächsten sieben Tage.
- Es schickt morgens einen Outfit-Vorschlag aufs Handy, mit Bild und den Knöpfen „Zieh ich an“ und „Was anderes“.
- Es fragt nach der Wäsche, ob das der eigene Wäschekorb war.
- Es zeigt, was in der App sonst auf dich wartet, zum Beispiel abends die Frage, wie dein Outfit war. Ob und wann, stellst du in der App ein.
- Es gibt die Antworten an die App weiter.

Mit einem [Leser am Wäschekorb](esphome/README.md) erkennt die App außerdem, welche getragenen Teile mit Tag in den Korb gekommen sind. Das ist freiwillig.

## Voraussetzungen

- Home Assistant 2026.12 oder neuer
- eine Wetter-Entität mit stündlicher oder täglicher Vorhersage
- auf dem Handy die App „Home Assistant“, angemeldet und mit erlaubten Mitteilungen

## Installieren

1. In Home Assistant **Einstellungen → Marketplace** öffnen und **Über Link hinzufügen** wählen.
2. `https://github.com/Hubi7386/kleiderschrank-homeassistant` einfügen, als Typ **Integration** wählen, falls danach gefragt wird, und installieren. Dafür verlangt Home Assistant einmal die Anmeldung mit einem GitHub-Konto. Beim ersten Mal ist kein Neustart nötig, nach einem Update schon.

## Aktualisieren

1. In Home Assistant unter **Einstellungen** das Update für **Kleiderschrank** installieren. Wird es noch nicht angezeigt, öffne den **Marketplace** und dort **Kleiderschrank**.
2. Home Assistant neu starten.

Kopplung und Einstellungen bleiben. Ältere Versionen funktionieren weiter, ihnen fehlt nur das Neue.

**1.2.0:** Gibt weiter, was der Leser am Wäschekorb sieht. Einzustellen ist dafür nichts.

**1.1.0:** Mitteilungen, die in der App warten, zuerst die Frage am Abend. Kommt später eine andere Art dazu, braucht es dafür keine neue Version.

## Einrichten

1. In der Kleiderschrank-App **Mehr → Home Assistant** öffnen, einen Kopplungscode erzeugen und kopieren. Er sieht so aus: `https://example.vercel.app#K7QM-2XRD`, gilt 10 Minuten und nur einmal.
2. In Home Assistant **Einstellungen → Geräte & Dienste → Integration hinzufügen** wählen, nach **Kleiderschrank** suchen und den Code einfügen.
3. Wetter und Handy wählen, dazu nach Wunsch Kalender, Uhrzeit für den Vorschlag und Waschmaschine.
4. Beim neuen Gerät **Verbindung prüfen** drücken. Das Ergebnis steht in den Benachrichtigungen von Home Assistant.

**Vorschlag senden** schickt den Vorschlag sofort aufs Handy, zum Ausprobieren oder wenn Home Assistant am Morgen aus war.

Wenn du dich neu koppelst, widerrufe danach die alte Verbindung in der App unter **Mehr → Home Assistant**. Mehr als fünf nimmt sie nicht an.

Weitere Personen fügen die Integration noch einmal hinzu, jede mit ihrem eigenen Code. Geräte und Uhrzeit änderst du später über **Neu konfigurieren**.

Hast du vorher das YAML-Paket `kleiderschrank.yaml` benutzt, entferne es und starte neu. Sonst kommt alles doppelt.

## Entfernen

Lösche den Eintrag unter **Geräte & Dienste** und widerrufe die Verbindung in der App unter **Mehr → Home Assistant**. Erst danach gilt sie nicht mehr.

## Datenschutz

- An die App gehen Wetter, Termine der gewählten Kalender (Beginn, Ende, Titel), „Waschmaschine fertig“ und die Antworten aus den Mitteilungen. Sie gehen nur an die Adresse aus dem Kopplungscode. An die Entwickler geht nichts.
- Hast du einen Leser am Wäschekorb, gehen auch die Nummern der Tags darin an die App jeder verbundenen Person. Wem ein Tag gehört, weiß nur die App. Sie sagt es keiner anderen Person und auch nicht Home Assistant. In dessen Aufzeichnung stehen die Nummern nicht.
- Das Token für die App steht in den Daten von Home Assistant und in dessen Backups. Es erscheint nicht in Protokollen, Zuständen oder der Diagnose.
- Titel von Terminen stehen weder in Mitteilungen noch in den Protokollen dieser Integration.
- Der Text einer Mitteilung und der Link zum Bild laufen über die Mitteilungsdienste von Home Assistant und Apple oder Google. Das Bild lädt das Handy selbst von der App. Beides steht auf dem Sperrbildschirm.
- Die Knöpfe gehen auch am gesperrten Handy. Was sie buchen, nimmst du in der App zurück.
- Wer dieses Home Assistant verwaltet, kann die Kalender und Mitteilungen aller Personen sehen. Automationen, die nur Verwalter anlegen können, können für jede verbundene Person antworten.
- Wer sich an deinem Home Assistant anmelden kann, kann auch die beiden Knöpfe drücken. Der Vorschlag geht trotzdem nur an das eingestellte Handy.

## Wenn etwas nicht klappt

| Was du siehst | Was tun |
|---|---|
| Verbindung prüfen: Status 401, oder Home Assistant bittet, die Verbindung zu erneuern | In der App einen neuen Kopplungscode erzeugen und dort eingeben. |
| Status 403, auch beim Einrichten | Der Schutz der App hat Home Assistant abgewiesen. Läuft sie bei Vercel, fehlt dort die Firewall-Regel für `/api/ha/`. |
| Status 404, 400 oder 422 | App oder Integration ist veraltet. Beide aktualisieren. |
| Status 429 | Zu viele Aufrufe. Es geht nach spätestens einer Stunde von selbst wieder. |
| Status 0, 500 und höher | Die App ist gerade nicht erreichbar oder hat einen Fehler. Später noch einmal versuchen. |
| Termine: nicht lesbar | Ist einer der Kalender gestört, werden gar keine Termine gesendet, damit die App keinen halben Kalender für den ganzen hält. |
| Unter **Reparaturen** fehlt ein Handy oder das Wetter | Über **Neu konfigurieren** neu wählen. |
| Knöpfe einer alten Mitteilung tun nichts | Die Person wurde seitdem entfernt und neu hinzugefügt. Hole mit **Vorschlag senden** eine neue. |
| Keine Mitteilung | Mitteilungen für die App „Home Assistant“ am Handy erlauben und diese einmal öffnen. |
| „Keine Bestätigung erhalten“ | Einfach noch einmal drücken. Es wird nicht doppelt gezählt. |
| Keine Frage am Abend | Sie braucht Version 1.1.0. In der App muss sie unter **Mehr → Home Assistant** eingeschaltet, heute ein Outfit eingetragen und noch nicht bewertet sein. Trägst du es erst danach ein, kommt sie nach spätestens 30 Minuten. |
| Keine Frage nach der Wäsche | In der App muss etwas im Wäschekorb liegen, und der Zustand „fertig“ muss genau stimmen. |
| Die App weiß nichts vom Leser am Wäschekorb | Er braucht Version 1.2.0. Mehr dazu in der [Anleitung für den Leser](esphome/README.md). |

Für eine Fehlermeldung kannst du beim Eintrag die **Diagnosedaten herunterladen**. Darin stehen keine Token, Adressen oder Termine.

## Entwickeln

```sh
uv venv -p 3.14
uv pip install -r requirements-test.txt
.venv/bin/python -m pytest
```

Die Tests starten ein echtes Home Assistant und einen Ersatz für die App. Lizenz: [MIT](LICENSE).
