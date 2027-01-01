# Leser für den Wäschekorb

Ein kleiner Funkleser hängt außen am Wäschekorb und erkennt Kleidung mit einem Wäsche-Tag (UHF-RFID). Home Assistant gibt das an die App „Kleiderschrank“ weiter. Kommt ein getragenes Teil in den Korb, liegt es dort in der Wäsche.

**Noch nie mit echten Geräten ausprobiert.** Die Software ist fertig und geprüft, aber nur ohne Hardware. Vergleiche vor dem Einstecken jede Leitung mit dem Aufdruck. Falsch gesteckte 5 Volt können den Leser und den Atom zerstören.

## Was du brauchst

- Lesemodul Fonkan FM-507 in der Ausführung für Europa (865 bis 868 MHz), mit seinem Kabel
- M5Stack AtomS3 Lite
- ein fünfpoliges Kabel, das auf einer Seite in den Stecker des Lesemoduls passt (vermutlich Raster 1,25 mm) und auf der anderen fünf einzelne Stifte hat, Raster 2,54 mm. Gelötet wird nichts.
- Powerbank mit etwa 10.000 mAh und ein USB-C-Kabel, das auch Daten überträgt
- einen Korb aus Kunststoff, kein Metall, und Wäsche-Tags für UHF
- Home Assistant mit dem Add-on **ESPHome Device Builder** und der Integration **Kleiderschrank** ab Version 1.2.0

## 1. Software auf den Atom bringen

Noch ohne das Lesemodul. Die Namen der Knöpfe können in deiner Version etwas anders lauten.

1. Im **ESPHome Device Builder** ein neues Gerät anlegen, Name `waeschekorb`, Typ **ESP32-S3**. WLAN, Schlüssel und Passwort trägt der Builder selbst ein.
2. Das Gerät **bearbeiten** und ganz unten diese zwei Zeilen einfügen, ohne Leerzeichen vor `packages`:

   ```yaml
   packages:
     waeschekorb: github://Hubi7386/kleiderschrank-homeassistant/esphome/waeschekorb.yaml@main
   ```

3. Falls vorhanden, den Block `ap:` mit den zwei Zeilen darunter und die Zeile `captive_portal:` löschen. Sonst macht der Atom ein eigenes WLAN mit einer Webseite auf, wenn er deines nicht findet.
4. Speichern, **Installieren** wählen und den Atom mit dem USB-Kabel anschließen. Beim ersten Mal geht es nur über das Kabel, danach über WLAN. Das erste Übersetzen dauert mehrere Minuten.
   Findet der Computer den Atom nicht, halte die kleine Reset-Taste an der Seite etwa zwei Sekunden, bis innen ein grünes Licht angeht, und versuche es noch einmal.
5. In Home Assistant unter **Einstellungen → Geräte & Dienste** das gefundene Gerät **hinzufügen**.

Beim Gerät steht jetzt **Leser: Problem**. Das ist richtig, denn das Lesemodul fehlt noch.

Schritt 5 genügt für alles Weitere. In der Integration Kleiderschrank ist nichts einzustellen: Sie hört von selbst auf den Leser, und zwar für jede verbundene Person.

## 2. Lesemodul anstecken

Zuerst das USB-Kabel abziehen.

Am Stecker des Lesemoduls ist jede Leitung beschriftet. Bei der Platine „RFID READER MODULE VERSION_3.0“ ist die Reihenfolge GND, EN, RX, TX, 5V. Auf der Unterseite des Atom steht die Nummer neben jeder Buchse.

| Anschluss am Lesemodul | kommt an den Atom | wo am Atom, USB-Buchse und Grove-Anschluss unten |
|---|---|---|
| GND | G (GND) | rechte Leiste, ganz unten |
| 5V | 5V | rechte Leiste, darüber |
| RX | G5 | linke Leiste, zweite von oben |
| TX | G6 | linke Leiste, dritte von oben |
| EN | G7 | linke Leiste, vierte von oben |

Ganz oben links ist 3V3. Diese Buchse bleibt frei.

Sicher ist:

- Der Atom hat unten Buchsen, darunter G5, G6 und G7.
- RX und TX sind richtig so: Was der eine sendet, empfängt der andere.
- EN muss angeschlossen sein. Damit schaltet der Atom das Modul zwischen zwei Blicken aus. Das spart etwas Strom, und ein hängendes Modul fängt neu an.
- Der seitliche Grove-Anschluss reicht nicht. Er hat nur vier Leitungen, gebraucht werden fünf.

- RX und TX arbeiten laut [Datenblatt des Schwestermodells FM-504](https://cdck-file-uploads-europe1.s3.dualstack.eu-west-1.amazonaws.com/arduino/original/4X/a/d/0/ad09b948d6b9f39499c156b295f0a05e4f8f9cd3.pdf) mit 3,3 Volt, das verträgt der Atom. Für das FM-507 selbst gibt es kein öffentliches Datenblatt.

**Prüfe,** bevor irgendetwas eingesteckt wird:

1. Steht am Stecker deines Lesemoduls dieselbe Reihenfolge? Es zählt der Aufdruck, nicht die Farbe der Kabel.
2. Folge jeder Leitung vom Aufdruck bis zu ihrem Ende. Manche Kabel drehen die Reihenfolge um.
3. Passen die Stecker fest in die Buchsen des Atom?

Danach den Atom wieder an USB anschließen. Nach etwa einer halben Minute steht beim Gerät **Leser: OK**.

## 3. Ausprobieren

1. Einen Tag bereitlegen, die anderen weit weg.
2. In der App ein Teil öffnen und **Tag verbinden** wählen.
3. Danach die Taste am Atom drücken. Er leuchtet weiß und sucht eine Minute lang schneller.
4. Den Tag vor das Modul halten. Der Atom leuchtet grün, die App meldet „Verbunden mit …“.

Von selbst verbindet die App nur einen Tag, den der Leser in den 24 Stunden vor dem Tippen nicht gehört hat. Sonst könnte es einer sein, der schon im Korb liegt. Steht in der App „Diesen Tag kennt der Leser schon“ und ist es der in deiner Hand, wähle ihn darunter aus.

Zum Prüfen des Korbs trag das Teil in der App als getragen ein und lege es frühestens nach einer Stunde hinein. Nach etwa drei Minuten liegt es in der Wäsche. Wurde es erst in der letzten Stunde angezogen oder ist es laut App noch sauber, bucht sie nichts, sondern fragt unter **Wäsche** nach.

| Licht | Bedeutung |
|---|---|
| aus | alles in Ordnung, auch wenn er gerade liest |
| weiß | wartet auf einen neuen Tag |
| grün | verbunden |
| orange | mehrere neue Tags, halte nur einen hin |
| schwach rot | das Lesemodul antwortet nicht oder nimmt eine Einstellung nicht an |

Mache danach denselben Versuch mit allen Tags. Meldet die App bei einem neuen Tag, dass sie keinen neuen erkennt, haben vielleicht zwei Tags dieselbe Nummer ab Werk. Dann passen sie nicht für diesen Zweck.

## 4. An den Korb hängen

- Das Modul außen an den Korb, die flache Seite mit der Antenne nach innen. Halte Metall und die Powerbank davon fern.
- Zuerst mit einem trockenen Teil prüfen, dann mit vollem und feuchtem Korb. Wasser und Metall schwächen den Funk.
- Halte dich nicht dauerhaft direkt vor der Antenne auf. Stelle die Leistung nur so hoch ein, wie es für den Korb nötig ist.

Beim Gerät in Home Assistant lässt sich alles einstellen, ohne eine Datei zu ändern:

| Einstellung | Anfangs | Wann ändern |
|---|---|---|
| Sendeleistung | 18 dBm | höher, wenn Teile im Korb fehlen; niedriger, wenn Kleidung daneben mitgezählt wird |
| Nachsehen alle | 15 s | kürzer, wenn die App den Tag beim Verbinden zu spät findet |
| Lesen nach neuem Tag | 30 s | |
| Zählt nach | 3 min | länger, wenn mitgezählt wird, wer nur neben dem Korb steht |
| Weg nach | 10 min | länger, wenn Teile im vollen Korb zeitweise nicht gesehen werden |
| Dazwischen abschalten | an | aus, wenn der Leser immer wieder ein Problem meldet; die Powerbank ist dann etwas früher leer |
| Lesebefehl | U | `U4` oder `Q` nur, wenn der Leser ein Problem meldet, obwohl alles richtig steckt |

## Powerbank

- Rechne mit etwa zweieinhalb bis dreieinhalb Tagen je Ladung bei 10.000 mAh. **Das ist gerechnet, nicht gemessen.** In der Simulation ist das Modul in einer ruhigen Stunde gut vier Minuten an. Den größten Teil braucht dann der Atom mit seinem WLAN, und dessen Verbrauch ist angenommen.
- Viele Powerbanks schalten ab, wenn wenig Strom fließt. Geht der Atom nach kurzer Zeit aus, brauchst du eine mit Dauerbetrieb für kleine Geräte, oder ein Netzteil.
- Ohne WLAN oder Home Assistant liest er weiter und meldet alles nach: was noch im Korb liegt (bis zu 100 Teile) und was inzwischen wieder weg ist (die letzten 50, höchstens eine Woche). Geht ihm der Strom aus, weiß er davon nichts mehr. Was mehr als zwölf Stunden zurückliegt, bucht die App nicht, sondern fragt nach.
- Hört die App länger nichts vom Leser, steht unter **Mehr → Home Assistant**, seit wann. Nach zwei Stunden kommt tagsüber eine Mitteilung. Das lässt sich dort abschalten.

## Wenn etwas nicht klappt

| Was du siehst | Was tun |
|---|---|
| **Leser: Problem** | Strom weg, dann die Stecker prüfen, zuerst RX, TX und EN. |
| Die App kennt keinen Leser | Integration Kleiderschrank auf 1.2.0 oder neuer bringen, Home Assistant neu starten und die Taste am Atom drücken. |
| Die App sagt „Der Lesebefehl …“ | Bei **Lesebefehl** einen anderen wählen. |
| Er sendet nicht, weil Europa nicht geht | Das Modul ist wohl eine Ausführung für ein anderes Land. Tausche es um. In Europa darf es so nicht senden. |
| Ein Tag wird nicht erkannt | Näher herangehen, dann die Sendeleistung in kleinen Schritten erhöhen. |

## Mehrere Personen

Ein Korb reicht für alle. Jeder Tag gehört zu einem Teil in einem Schrank und zählt nur dort. Die App sagt niemandem, dass ein Tag jemand anderem gehört. Nach einem Tag, der noch niemandem gehört, fragt sie alle.

Home Assistant speichert die Nummern der Tags nicht. Wer es verwaltet, kann sie beim Leser abfragen, sieht aber nicht, zu welchem Teil oder zu wem sie gehören.

## Entwickeln

- `waeschekorb.yaml` ist das Paket, `components/korbleser` die Komponente.
- Alles Ungewisse über das Modul steht in `components/korbleser/settings.h`, jeweils mit dem Vermerk, ob es vom Hersteller stammt, berichtet oder angenommen ist.
- Leser und Ablauf laufen ohne Gerät: `tests/test_firmware.py` übersetzt sie mit `g++` und prüft sie.
- Andere Pins oder eine andere Geschwindigkeit stellst du mit `substitutions` in deiner eigenen Datei ein, siehe oben in `waeschekorb.yaml`.
