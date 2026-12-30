# SVG-Werkzeuge und Manim-Tests

Geprüft am 25. Dezember 2026 unter Linux Mint 22.1 (Xia), amd64.

## Programme und Startbefehle

| Programm | Version | Herkunft und Speicherort | Start |
|---|---|---|---|
| Inkscape | 1.2.2, Ubuntu-Paket `1.2.2-2ubuntu12` | Installiert aus Ubuntu Noble Universe | `/usr/bin/inkscape` |
| LibreOffice Draw | 24.2.7.2, Ubuntu-Paket `4:24.2.7-0ubuntu0.24.04.6` | Vorhandene Ubuntu-Installation | `/usr/bin/libreoffice --draw` oder `/usr/bin/lodraw` |
| GeoGebra Classic | 5.4.940.0 mit gebündeltem Java 25.0.5.0.3 | Offizielles Linux-Archiv, systemweit unter `/opt/geogebra-classic` | `/usr/local/bin/geogebra-classic` |
| System-Python mit svgwrite | Python 3.12.3, svgwrite 1.4.3 (Ubuntu-Paket `1.4.3-1`) | Ubuntu-Paket `python3-svgwrite` unter `/usr/lib/python3/dist-packages/svgwrite` | `/usr/bin/python3` |
| Manim-Projektumgebungen | Je Python 3.13.13, Manim 0.20.1 und svgwrite 1.4.3 | Beide vorhandenen `.venv`-Ordner, svgwrite aus PyPI | `.venv/bin/python` im jeweiligen Projekt |

Die vier ausführbaren Starter liegen in `/home/herodacles/Schreibtisch`. **Python mit svgwrite** öffnet ein Terminal mit Auswahl zwischen `manim-fourier-drawing` und `manim-fourier-labor`. Die gewählte Sitzung lädt `svgwrite` direkt.

Systempakete wurden mit `apt-get install --no-upgrade inkscape python3-svgwrite` installiert. Die Python-Umgebungen erhielten das Paket `svgwrite==1.4.3` ohne zusätzliche Abhängigkeiten. Die SHA-256-Prüfsumme des PyPI-Wheels ist `bb6b2b5450f1edbfa597d924f9ac2dd099e625562e492021d7dd614f65f8a22d`.

GeoGebra stammt aus dem [offiziellen Linux-Download](https://download.geogebra.org/package/linux-port). Die SHA-256-Prüfsumme des geladenen Archivs `GeoGebra-Linux-Portable-5-4-940-0.tar.bz2` ist `351a6ee3976e96289d9b6832de4b59277fc16816c3c874ab54feb89149fc9f46`. Das Startskript verwendet die gebündelte Java-Laufzeit. [GeoGebra-Kommandozeile](https://geogebra.github.io/docs/reference/en/Command_Line_Arguments/)

## Funktionstests der Programme

| Programm | Ausgeführt und geprüft |
|---|---|
| Inkscape | Je ein PNG und JPEG über **Pfad → Bitmap nachzeichnen** vektorisiert. In beiden SVG-Ergebnissen ist je ein echter Vektorpfad vorhanden. Eingebettete Rasterbilder wurden vor dem SVG-Export entfernt. |
| LibreOffice Draw | Montageplatte mit vier Bohrungen, Maßlinie und Beschriftung erstellt. Die ODG-Datei und der SVG-Export wurden geprüft. |
| GeoGebra Classic | Die Funktion `f(x)=x²/4` und einen Kreis mit Mittelpunkt `(2,1)` und Radius `2` im Programm eingegeben, als GGB gespeichert und mit `--export` als SVG exportiert. |
| Python mit svgwrite | Alle sechs Beispiele in jeder Projektumgebung erzeugt. Die SVG-Dokumente wurden als XML geprüft und erfolgreich in beiden Projekten geladen. |

## SVG-Beispiele

| Datei | Geometrie |
|---|---|
| [kreis.svg](kreis.svg) | Kreis als SVG-Grundform |
| [spirale.svg](spirale.svg) | Offene archimedische Spirale mit stetig wachsendem Radius |
| [mathematische-blume.svg](mathematische-blume.svg) | Geschlossene Polarkurve mit fünf Blütenblättern, `r = 105 + 38 cos(5θ)` |
| [stern.svg](stern.svg) | Fünfzackiger Stern aus zehn Eckpunkten |
| [bezierkurve.svg](bezierkurve.svg) | Zwei zusammenhängende kubische Béziersegmente |
| [getrennte-konturen.svg](getrennte-konturen.svg) | Kreis, Dreieck und eine offene Kurve als drei SVG-Elemente |

Mit dem Beispielgenerator lassen sich dieselben Formen in einen neuen Ordner schreiben. Bereits vorhandene Beispieldateien werden geschützt.

```bash
.venv/bin/python svg_tests/erzeuge-svg.py --output-dir svg_tests/neue-beispiele
```

## Manim-Test in manim-fourier-drawing

Alle sechs SVGs wurden über `SvgSource` und Manims `SVGMobject` geladen. Pro Beispiel wurden aus 512 Abtastpunkten 40 Fourier-Terme berechnet. Die fünf einfachen SVGs lieferten je einen Manim-Pfad. Die Datei mit getrennten Konturen lieferte drei Pfade. Das Projekt fügt die Pfadpunkte zur Fourier-Berechnung in einer gemeinsamen Linie zusammen und kann dadurch beim Zeichnen zwischen getrennten Konturen eine Verbindung erzeugen.

Die Animation [fourier-blume.mp4](fourier-blume.mp4) nutzt die mathematische Blume. FFmpeg hat alle 75 Bilder decodiert. Das Video hat 854 × 480 Pixel, 15 Bilder pro Sekunde und 5 Sekunden Laufzeit. Die drei vorhandenen Projekttests waren erfolgreich.

```bash
cd /home/herodacles/ki/manim-fourier-drawing
PYTHONPATH="$PWD" .venv/bin/python -m manim -ql svg_tests/fourier-svg-demo.py FourierSvgDemo
```

Die gemeinsamen Programmtests liegen in [programmtests](programmtests/). Enthalten sind beide Rastervorlagen, beide Inkscape-Vektorisierungen, die Zeichnung aus Draw und die GeoGebra-Konstruktion mit ihren SVG-Exporten.
