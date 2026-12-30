# Drawing starten und Webschrift einbinden

## Drawing unter Linux mit Bash starten

Vorausgesetzt sind Python 3, FFmpeg und die Systempakete für Manim und Tkinter.
Öffne Bash im Ordner des geklonten Projekts. Beim ersten Start richtest du die Umgebung ein.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python fourier_text.py
```

Danach genügt im Projektordner `.venv/bin/python fourier_text.py`.

## Webschrift in eine leere HTML-Seite einbinden

Öffne [Beispiel-Webseite.html](Beispiel-Webseite.html) aus dem Projektordner im Browser.
Der eingebettete Schriftzug wird über `text=Hallo%20Welt` eingestellt.
Die Überschrift und der Absatz stehen im HTML der Beispielseite.

Wenn du mit dem ZIP arbeitest, entpacke es vollständig und lege den Ordner
`Noto-Sans-Webfont` neben deine HTML-Datei. Verwende dann im `iframe` diesen Pfad:

```html
src="Noto-Sans-Webfont/Animierter-Font-Beispiel.html?text=Hallo%20Welt"
```

Der Browser öffnet die HTML-Seite direkt. Die Python-Umgebung wird für Drawing verwendet.
