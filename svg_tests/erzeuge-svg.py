"""Erzeugt sechs geometrische SVG-Beispiele mit svgwrite."""

import argparse
from math import cos, pi, sin, tau
from pathlib import Path

import svgwrite


SIZE = 360
CENTER = (180, 180)
STYLE = {"fill": "none", "stroke": "#176B87", "stroke_width": 4,
         "stroke_linecap": "round", "stroke_linejoin": "round"}


def polar(radius, angle):
    return round(CENTER[0] + radius * cos(angle), 3), round(CENTER[1] - radius * sin(angle), 3)


def examples():
    circle = svgwrite.shapes.Circle(center=CENTER, r=120, **STYLE)

    spiral = []
    for index in range(401):
        fraction = index / 400
        spiral.append(polar(5 + 133 * fraction, 5 * pi * fraction))

    flower = []
    for index in range(400):
        angle = tau * index / 400
        flower.append(polar(105 + 38 * cos(5 * angle), angle))

    star = [polar(140 if index % 2 == 0 else 62, pi / 2 + tau * index / 10)
            for index in range(10)]
    bezier = svgwrite.path.Path(
        d="M 28,235 C 102,35 139,72 179,168 C 219,264 267,305 332,110", **STYLE,
    )

    contours = [
        svgwrite.shapes.Circle(center=(85, 100), r=45, **STYLE),
        svgwrite.shapes.Polygon(points=[(258, 46), (313, 140), (207, 140)], **STYLE),
        svgwrite.path.Path(d="M 40,264 Q 98,204 159,262 T 320,255", **STYLE),
    ]

    return {
        "kreis.svg": [circle],
        "spirale.svg": [svgwrite.shapes.Polyline(points=spiral, **STYLE)],
        "mathematische-blume.svg": [svgwrite.shapes.Polygon(points=flower, **STYLE)],
        "stern.svg": [svgwrite.shapes.Polygon(points=star, **STYLE)],
        "bezierkurve.svg": [bezier],
        "getrennte-konturen.svg": contours,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    shapes = examples()
    existing = [name for name in shapes if (args.output_dir / name).exists()]
    if existing:
        parser.error("Diese Beispieldateien sind bereits vorhanden: " + ", ".join(existing))
    for name, elements in shapes.items():
        drawing = svgwrite.Drawing(size=(SIZE, SIZE))
        drawing.viewbox(0, 0, SIZE, SIZE)
        for element in elements:
            drawing.add(element)
        destination = args.output_dir / name
        with destination.open("x", encoding="utf-8") as file:
            drawing.write(file, pretty=True)
        print(destination)


if __name__ == "__main__":
    main()
