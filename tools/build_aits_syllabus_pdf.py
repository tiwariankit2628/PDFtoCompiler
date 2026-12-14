"""Build the Parikshara AITS syllabus PDF.

The design uses the app's own typefaces (Space Grotesk / Manrope, static
instances cut from the variable fonts in static/fonts) and the brand mark, so the
handout looks like the product rather than a spreadsheet export.

    python tools/build_aits_syllabus_pdf.py docs/parikshara-aits-syllabus.pdf
"""
from __future__ import annotations

import os
import sys
import tempfile

from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, Table, TableStyle

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONT_DIR = os.path.join(BASE_DIR, "static", "fonts")
LOGO = os.path.join(BASE_DIR, "static", "brand", "parikshara-logo.png")

WIDTH, HEIGHT = 841.89, 595.28  # A4 landscape
MARGIN = 30

# --- palette (brand navy/orange from the mark, coral and warm ivory from the site)
NAVY = HexColor("#151b2e")
NAVY_SOFT = HexColor("#2b3350")
CREAM = HexColor("#fdf6ec")
CREAM_LINE = HexColor("#eee3d3")
INK = HexColor("#20242e")
MUTED = HexColor("#6f7684")
ORANGE = HexColor("#f0902f")
ORANGE_DARK = HexColor("#c26f13")
CORAL = HexColor("#b83d27")

PHYSICS = HexColor("#2f6fb3")
CHEMISTRY = HexColor("#b4346a")
BOTANY = HexColor("#2f7d4f")
ZOOLOGY = HexColor("#c2701a")

ZEBRA = HexColor("#fafaf6")
WHITE = HexColor("#ffffff")

TELEGRAM = "t.me/parikshara"
SITE = "parikshara.in"
SUPPORT = "pariksharasupport@gmail.com"


def register_fonts():
    """Cut static weights out of the variable fonts, then register them."""
    from fontTools.ttLib import TTFont as FTFont
    from fontTools.varLib.instancer import instantiateVariableFont

    out = tempfile.mkdtemp(prefix="aits-fonts-")
    wanted = {
        "SpaceGrotesk-Variable.ttf": {"Grotesk": [400, 500, 700]},
        "Manrope-Variable.ttf": {"Manrope": [400, 600, 800]},
    }
    for filename, families in wanted.items():
        source = os.path.join(FONT_DIR, filename)
        for family, weights in families.items():
            for weight in weights:
                font = FTFont(source)
                instance = instantiateVariableFont(font, {"wght": weight}, inplace=True,
                                                   updateFontNames=False)
                path = os.path.join(out, f"{family}-{weight}.ttf")
                instance.save(path)
                pdfmetrics.registerFont(TTFont(f"{family}-{weight}", path))


def style(name, font, size, leading, color=INK, align=TA_LEFT, space=0):
    return ParagraphStyle(name, fontName=font, fontSize=size, leading=leading,
                          textColor=color, alignment=align, spaceAfter=space)


class Doc:
    def __init__(self, path):
        self.path = path
        self.canvas = canvas.Canvas(path, pagesize=(WIDTH, HEIGHT))
        self.canvas.setTitle("Parikshara AITS — Syllabus & Schedule")
        self.canvas.setAuthor("Parikshara")
        self.canvas.setSubject("AITS All India Test Series schedule, syllabus and the 30% cumulative rule")

    # ---------------------------------------------------------------- furniture
    def brand_band(self, height=58, subtitle_right=("NEET (UG) 2027", "14 tests · Oct 2026 – Apr 2027")):
        c = self.canvas
        c.setFillColor(NAVY)
        c.rect(0, HEIGHT - height, WIDTH, height, stroke=0, fill=1)
        size = 32
        top = HEIGHT - height / 2 - size / 2 + 1
        c.drawImage(ImageReader(LOGO), MARGIN, top, size, size, mask="auto")
        c.setStrokeColor(HexColor("#3a4262"))
        c.setLineWidth(0.8)
        c.roundRect(MARGIN + 0.4, top + 0.4, size - 0.8, size - 0.8, 8, stroke=1, fill=0)
        c.setFillColor(WHITE)
        c.setFont("Grotesk-700", 15.5)
        c.drawString(MARGIN + size + 12, top + 9, "PARIKSHARA")
        pill_x = MARGIN + size + 12 + c.stringWidth("PARIKSHARA", "Grotesk-700", 15.5) + 10
        c.setFillColor(ORANGE)
        c.roundRect(pill_x, top + 6, 42, 17, 8, stroke=0, fill=1)
        c.setFillColor(NAVY)
        c.setFont("Grotesk-700", 10.5)
        c.drawString(pill_x + 9, top + 10.5, "AITS")
        # right side
        c.setFillColor(CREAM)
        c.setFont("Manrope-600", 9.5)
        right = WIDTH - MARGIN
        c.drawRightString(right, top + 13, subtitle_right[0])
        c.setFillColor(HexColor("#9aa1b5"))
        c.setFont("Manrope-400", 8)
        c.drawRightString(right, top + 2, subtitle_right[1])

    def footer(self, page, pages):
        c = self.canvas
        y = 24
        c.setStrokeColor(CREAM_LINE)
        c.setLineWidth(0.7)
        c.line(MARGIN, y + 12, WIDTH - MARGIN, y + 12)
        c.setFillColor(MUTED)
        c.setFont("Manrope-600", 8)
        c.drawString(MARGIN, y, SITE)
        c.setFont("Manrope-400", 8)
        c.drawCentredString(WIDTH / 2, y, f"AITS · All India Test Series · {TELEGRAM}")
        c.setFont("Manrope-600", 8)
        c.drawRightString(WIDTH - MARGIN, y, f"{page} / {pages}")

    def title_block(self, y):
        c = self.canvas
        c.setFillColor(NAVY)
        c.setFont("Grotesk-700", 23.5)
        c.drawString(MARGIN, y, "AITS — All India Test Series")
        c.setFillColor(ORANGE)
        c.rect(MARGIN, y - 9, 54, 3.2, stroke=0, fill=1)
        c.setFillColor(MUTED)
        c.setFont("Manrope-400", 9.6)
        c.drawString(MARGIN, y - 24,
                     "Fourteen papers across Physics, Chemistry, Botany and Zoology — "
                     "part tests build the syllabus, full tests revise all of it.")
        return y - 40

    def rule_card(self, y, height=50):
        """The cumulative-30% rule, stated once and loudly."""
        c = self.canvas
        width = WIDTH - 2 * MARGIN
        c.setFillColor(CREAM)
        c.setStrokeColor(CREAM_LINE)
        c.roundRect(MARGIN, y - height, width, height, 9, stroke=1, fill=1)
        c.setFillColor(ORANGE)
        c.roundRect(MARGIN, y - height, 4.5, height, 2, stroke=0, fill=1)
        c.setFillColor(NAVY)
        c.setFont("Grotesk-700", 11)
        c.drawString(MARGIN + 16, y - 17, "Each paper carries 30% from every test before it")
        c.setFillColor(INK)
        c.setFont("Manrope-400", 8.5)
        c.drawString(MARGIN + 16, y - 29,
                     "From AITS-2 onwards: about 70% of the questions come from that test's own topics "
                     "(table below), about 30% from the syllabus of all earlier papers.")
        c.setFillColor(ORANGE_DARK)
        c.setFont("Manrope-800", 8.5)
        c.drawString(MARGIN + 16, y - 41,
                     "Example — AITS-6: 70% from its own topics, 30% from AITS-1 to AITS-5 combined. "
                     "Nothing you study in October is left behind by March.")
        return y - height - 14

    # ------------------------------------------------------------------- table
    def build_table(self, rows, font_size=7.35, leading=9.0):
        subjects = ["PHYSICS", "CHEMISTRY", "BOTANY", "ZOOLOGY"]
        header = ["TEST", "DATE"] + subjects
        colors = [NAVY, NAVY, PHYSICS, CHEMISTRY, BOTANY, ZOOLOGY]

        head_style = style("head", "Grotesk-700", 8.1, 9.4, WHITE, TA_CENTER)
        test_style = style("test", "Grotesk-700", 8.3, 9.6, NAVY)
        stage_style = style("stage", "Manrope-800", 5.6, 6.8, MUTED)
        date_style = style("date", "Manrope-600", 7.6, 9.2, INK, TA_CENTER)
        cell_style = style("cell", "Manrope-400", font_size, leading, INK)
        merged_style = style("merged", "Grotesk-700", 8.6, 10.2, ORANGE_DARK, TA_CENTER)

        data = [[Paragraph(h, head_style) for h in header]]
        spans = []
        for index, row in enumerate(rows, start=1):
            test = [Paragraph(row["name"], test_style), Paragraph(row["stage"], stage_style)]
            if row.get("merged"):
                data.append([test, Paragraph(row["date"], date_style),
                             Paragraph(row["merged"], merged_style), "", "", ""])
                spans.append(("SPAN", (2, index), (5, index)))
            else:
                data.append([test, Paragraph(row["date"], date_style)]
                            + [Paragraph(cell, cell_style) for cell in row["cells"]])

        widths = [74, 78, 216, 196, 108, 110]
        from reportlab.platypus import Table as _Table
        table = Table(data, colWidths=widths, repeatRows=1)
        commands = [
            ("BACKGROUND", (0, 0), (-1, 0), NAVY),
            ("TEXTCOLOR", (0, 0), (-1, 0), WHITE),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("VALIGN", (0, 0), (-1, 0), "MIDDLE"),
            ("VALIGN", (0, 1), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 3.0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3.6),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("LINEBELOW", (0, 0), (-1, -2), 0.5, CREAM_LINE),
            ("LINEBELOW", (0, -1), (-1, -1), 0.9, CREAM_LINE),
            ("BOX", (0, 0), (-1, -1), 0.9, CREAM_LINE),
        ] + spans + [("VALIGN", (2, index), (5, index), "MIDDLE")
                    for index, row in enumerate(rows, start=1) if row.get("merged")]
        for column, colour in enumerate(colors):
            commands.append(("BACKGROUND", (column, 0), (column, 0), colour))
        for index, row in enumerate(rows, start=1):
            if row.get("merged"):
                commands.append(("BACKGROUND", (0, index), (-1, index), CREAM))
            elif index % 2 == 0:
                commands.append(("BACKGROUND", (0, index), (-1, index), ZEBRA))
        table.setStyle(TableStyle(commands))
        return table

    def draw_table(self, rows, top_y, font_size=7.35):
        table = self.build_table(rows, font_size=font_size)
        _width, height = table.wrap(WIDTH - 2 * MARGIN, 10000)
        table.drawOn(self.canvas, MARGIN, top_y - height)
        return top_y - height, height




    def notes_strip(self, y, lines, height=34):
        c = self.canvas
        width = WIDTH - 2 * MARGIN
        c.setFillColor(CREAM)
        c.setStrokeColor(CREAM_LINE)
        c.roundRect(MARGIN, y - height, width, height, 8, stroke=1, fill=1)
        c.setFillColor(ORANGE_DARK)
        c.setFont("Grotesk-700", 8.2)
        c.drawString(MARGIN + 14, y - 16, "NOTES")
        c.setFillColor(MUTED)
        c.setFont("Manrope-400", 7.8)
        ty = y - 16
        for line in lines:
            c.drawString(MARGIN + 66, ty, line)
            ty -= 10.4
        return y - height

    def stats_strip(self, y, stats, height=54):
        """Three big numbers that say what the series is, at a glance."""
        c = self.canvas
        gap = 12
        width = (WIDTH - 2 * MARGIN - gap * (len(stats) - 1)) / len(stats)
        for index, (value, label) in enumerate(stats):
            x = MARGIN + index * (width + gap)
            c.setFillColor(WHITE)
            c.setStrokeColor(CREAM_LINE)
            c.roundRect(x, y - height, width, height, 9, stroke=1, fill=1)
            c.setFillColor(ORANGE)
            c.setFont("Grotesk-700", 19)
            c.drawString(x + 14, y - 25, value)
            number_width = c.stringWidth(value, "Grotesk-700", 19)
            c.setFillColor(NAVY)
            c.setFont("Manrope-800", 8.4)
            c.drawString(x + 18 + number_width, y - 24, label[0])
            c.setFillColor(MUTED)
            c.setFont("Manrope-400", 7.6)
            c.drawString(x + 14, y - 40, label[1])
        return y - height

    def cta_band(self, y, height=52):
        """Closing strip: the plan in one line, and where to join."""
        c = self.canvas
        width = WIDTH - 2 * MARGIN
        c.setFillColor(NAVY)
        c.roundRect(MARGIN, y - height, width, height, 10, stroke=0, fill=1)
        c.setFillColor(CREAM)
        c.setFont("Grotesk-700", 12.5)
        c.drawString(MARGIN + 18, y - 22, "14 papers. One revision plan that never forgets.")
        c.setFillColor(HexColor("#9aa1b5"))
        c.setFont("Manrope-400", 8.2)
        c.drawString(MARGIN + 18, y - 36,
                     "Attempt on parikshara.in · questions from every earlier test keep coming back.")
        label = TELEGRAM
        c.setFont("Grotesk-700", 9.6)
        pill_w = c.stringWidth(label, "Grotesk-700", 9.6) + 34
        x = WIDTH - MARGIN - 18 - pill_w
        c.setFillColor(ORANGE)
        c.roundRect(x, y - 32, pill_w, 20, 10, stroke=0, fill=1)
        c.setFillColor(NAVY)
        c.drawString(x + 17, y - 26, label)
        return y - height

    # ------------------------------------------------------------------- cards
    def info_cards(self, y, cards):
        c = self.canvas
        gap = 12
        width = (WIDTH - 2 * MARGIN - gap * (len(cards) - 1)) / len(cards)
        height = 106
        for index, card in enumerate(cards):
            x = MARGIN + index * (width + gap)
            c.setFillColor(WHITE)
            c.setStrokeColor(CREAM_LINE)
            c.roundRect(x, y - height, width, height, 9, stroke=1, fill=1)
            c.setFillColor(card["colour"])
            c.roundRect(x + 12, y - 20, 4, 9, 2, stroke=0, fill=1)
            c.setFillColor(NAVY)
            c.setFont("Grotesk-700", 9.6)
            c.drawString(x + 22, y - 18, card["title"])
            c.setFillColor(INK)
            c.setFont("Manrope-400", 7.7)
            ty = y - 34
            for line in card["lines"]:
                c.drawString(x + 14, ty, line)
                ty -= 11.2
        return y - height


# --------------------------------------------------------------------- content
TESTS = [
    {
        "name": "AITS-1", "stage": "PART TEST", "date": "Sun, 4 Oct 2026",
        "cells": [
            "Mathematical Tools, Motion in a Straight Line, Motion in a Plane",
            "Some Basic Concepts of Chemistry, Redox Reactions",
            "Cell — The Unit of Life",
            "Structural Organization in Animals (incl. Frog & Cockroach)",
        ],
    },
    {
        "name": "AITS-2", "stage": "PART TEST", "date": "Sun, 1 Nov 2026",
        "cells": [
            "Units and Measurements, Laws of Motion, Work Energy and Power, "
            "Centre of Mass & System of Particles",
            "Structure of Atom, Thermodynamics & Thermochemistry",
            "Cell Cycle and Cell Division",
            "Breathing and Exchange of Gases, Body Fluids and Circulation",
        ],
    },
    {
        "name": "AITS-3", "stage": "PART TEST", "date": "Sun, 13 Dec 2026",
        "cells": [
            "Rotational Motion, Mechanical Properties of Solids",
            "Equilibrium",
            "The Living World, Biological Classification",
            "Excretory Products and their Elimination, Locomotion and Movement",
        ],
    },
    {
        "name": "AITS-4", "stage": "PART TEST", "date": "Sun, 17 Jan 2027",
        "cells": [
            "Gravitation, Mechanical Properties of Fluids, Thermal Properties of Matter, "
            "Kinetic Theory",
            "Solutions, Electrochemistry",
            "Plant Kingdom, Morphology of Flowering Plants",
            "Neural Control and Coordination, Chemical Coordination and Integration",
        ],
    },
    {
        "name": "AITS-5", "stage": "PART TEST", "date": "Sun, 21 Feb 2027",
        "cells": [
            "Thermodynamics, Oscillations, Waves, Electric Charges and Fields",
            "Organic Chemistry — IUPAC Nomenclature, Isomerism, Chemical Kinetics",
            "Anatomy of Flowering Plants, Sexual Reproduction in Flowering Plants",
            "Animal Kingdom, Human Reproduction",
        ],
    },
    {
        "name": "AITS-6", "stage": "PART TEST", "date": "Sun, 14 Mar 2027",
        "cells": [
            "Electrostatic Potential and Capacitance, Current Electricity",
            "General Organic Chemistry, Hydrocarbon, Haloalkanes and Haloarenes",
            "Molecular Basis of Inheritance",
            "Reproductive Health, Biomolecules",
        ],
    },
    {
        "name": "AITS-7", "stage": "PART TEST", "date": "Sun, 21 Mar 2027",
        "cells": [
            "Moving Charges and Magnetism, Magnetism and Matter, Electromagnetic Induction",
            "Alcohols, Phenols and Ethers, Aldehydes, Ketones and Carboxylic Acids, "
            "Amines, Bio-molecules",
            "Principles of Inheritance and Variation",
            "Human Health and Disease",
        ],
    },
    {
        "name": "AITS-8", "stage": "PART TEST", "date": "Sun, 28 Mar 2027",
        "cells": [
            "Alternating Current, Electromagnetic Waves, Ray Optics and Optical "
            "Instruments, Wave Optics",
            "Purification and Analysis of Organic Compounds, Classification of Elements "
            "and Periodicity, Chemical Bonding and Molecular Structure",
            "Respiration in Plants, Photosynthesis in Higher Plants, Plant Growth and Development",
            "Evolution",
        ],
    },
    {
        "name": "AITS-9", "stage": "FULL TEST", "date": "Sun, 4 Apr 2027",
        "cells": [
            "Dual Nature of Radiation and Matter, Atoms, Nuclei, Semiconductor "
            "Electronics — Materials, Devices and Simple Circuits",
            "Coordination Compounds, The p-Block Elements, The d- and f-Block Elements, Salt Analysis",
            "Organisms and Population, Ecosystem, Biodiversity and Conservation",
            "Biotechnology — Principles and Processes, Biotechnology and its Applications",
        ],
    },
    {
        "name": "AITS-10", "stage": "FULL TEST", "date": "Sun, 11 Apr 2027",
        "merged": "FULL SYLLABUS (As per NTA) — Physics | Chemistry | Botany | Zoology",
    },
    {
        "name": "AITS-11", "stage": "FULL TEST", "date": "Sun, 18 Apr 2027",
        "merged": "FULL SYLLABUS (As per NTA) — Physics | Chemistry | Botany | Zoology",
    },
    {
        "name": "AITS-12", "stage": "FULL TEST", "date": "Wed, 21 Apr 2027",
        "merged": "FULL SYLLABUS (As per NTA) — Physics | Chemistry | Botany | Zoology",
    },
    {
        "name": "AITS-13", "stage": "FULL TEST", "date": "Sun, 25 Apr 2027",
        "merged": "FULL SYLLABUS (As per NTA) — Physics | Chemistry | Botany | Zoology",
    },
    {
        "name": "AITS-14", "stage": "FULL TEST", "date": "Wed, 28 Apr 2027",
        "merged": "FULL SYLLABUS (As per NTA) — Physics | Chemistry | Botany | Zoology",
    },
]

INFO_CARDS = [
    {
        "title": "How the 30% works",
        "colour": ORANGE,
        "lines": [
            "70% from that test's own topics.",
            "30% from every earlier paper, mixed",
            "into all four subjects.",
            "AITS-10 onwards is full syllabus, so",
            "the revision is already inside.",
        ],
    },
    {
        "title": "Dates & joining",
        "colour": PHYSICS,
        "lines": [
            "Papers go live on parikshara.in on the",
            "dates above; every paper is on a Sunday",
            "except AITS-12 (21 Apr) and AITS-14",
            f"(28 Apr). Updates: {TELEGRAM}",
        ],
    },
    {
        "title": "Need help?",
        "colour": BOTANY,
        "lines": [
            f"Write to {SUPPORT}",
            "and we will reply within a working day.",
            "",
            f"Site: {SITE}   ·   Telegram: {TELEGRAM}",
        ],
    },
]


def build(path):
    register_fonts()
    doc = Doc(path)
    c = doc.canvas

    # ------------------------------------------------------------------ page 1
    doc.brand_band()
    y = doc.title_block(HEIGHT - 58 - 46)
    y = doc.rule_card(y)
    bottom, table_height = doc.draw_table(TESTS[:8], y, font_size=7.5)

    if bottom < 46:
        raise SystemExit(f"page 1 overflows by {46 - bottom:.0f}pt (table {table_height:.0f}pt)")
    doc.notes_strip(bottom - 12, [
        "AITS-1 to AITS-9 are part tests: each carries the topics listed beside it plus 30% "
        "from the papers before it.",
        "AITS-10 to AITS-14 are full-syllabus papers — 30% revision is already inside them.",
    ])
    doc.footer(1, 2)
    c.showPage()

    # ------------------------------------------------------------------ page 2
    doc.brand_band(46, ("", ""))
    c.setFillColor(NAVY)
    c.setFont("Grotesk-700", 15)
    c.drawString(MARGIN, HEIGHT - 74, "Full tests — AITS-9 to AITS-14")
    c.setFillColor(MUTED)
    c.setFont("Manrope-400", 8.6)
    c.drawString(MARGIN, HEIGHT - 88,
                 "AITS-9 closes the part-test syllabus; AITS-10 to AITS-14 run the complete NTA "
                 "syllabus, so the 30% revision of earlier papers is already inside them.")
    y = HEIGHT - 100
    bottom, _ = doc.draw_table(TESTS[8:], y, font_size=7.7)

    bottom = doc.stats_strip(bottom - 16, [
        ("14", ("papers", "Oct 2026 to Apr 2027")),
        ("4", ("subjects", "Physics · Chemistry · Botany · Zoology")),
        ("30%", ("revision", "questions from every earlier test")),
    ])

    bottom = doc.info_cards(bottom - 16, INFO_CARDS)

    doc.cta_band(96)
    doc.footer(2, 2)
    c.showPage()
    c.save()
    return path


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else os.path.join(BASE_DIR, "docs",
                                                               "parikshara-aits-syllabus.pdf")
    print(build(target))
