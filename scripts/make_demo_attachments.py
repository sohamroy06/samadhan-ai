"""Regenerates the three synthetic demo attachments in data/demo_attachments/ (no real NIC data).
Needs: pip install reportlab pillow.   Run:  python scripts/make_demo_attachments.py"""
import csv
import io
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

OUT = Path(__file__).resolve().parent.parent / "data" / "demo_attachments"
OUT.mkdir(parents=True, exist_ok=True)

REPORTS = {
    "action_report_text.pdf": ("Completed", [
        "OFFICE OF THE EXECUTIVE ENGINEER, PUBLIC HEALTH DIVISION",
        "Subject: Complaint regarding overflowing sewer line near the market.",
        "Reference: Letter dated 08.10.2026 received from the Grievance Cell.",
        "The site was inspected by the Junior Engineer on 10.10.2026. The sewer line was found choked with silt.",
        "The line was desilted on 12.10.2026 using the super-sucker machine and the flow was tested.",
        "The sewer line is now clear and flowing normally. The work has been completed and the complaint may be closed.",
    ]),
    "action_report_scanned.pdf": ("In Progress", [
        "OFFICE OF THE SUB DIVISIONAL ENGINEER (ROADS)",
        "Subject: Complaint regarding damaged road near the school.",
        "The site was inspected by the Junior Engineer on 14.10.2026 and the damaged portion was measured.",
        "The estimate for the repair has been prepared and sent to the competent authority for sanction.",
        "Work will be started after the sanction is received. The work is in progress.",
    ]),
    "referral_letter.png": ("Referred", [
        "ENFORCEMENT WING",
        "Subject: Complaint regarding encroachment on the footpath.",
        "This matter does not fall within the jurisdiction of this office.",
        "The complaint has been forwarded to the Estate Office for necessary action.",
        "The complainant may please contact the Estate Office for further information.",
    ]),
}


def page_image(lines, width=1700, height=2200):
    img = Image.new("L", (width, height), 255)
    d = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=34)
    y = 120
    for line in lines:
        for part in textwrap.wrap(line, 62) or [""]:
            d.text((100, y), part, fill=20, font=font)
            y += 52
        y += 24
    return img.rotate(0.6, fillcolor=255).filter(ImageFilter.GaussianBlur(0.6))   # slight skew/blur like a scan


def text_pdf(path, lines):
    c = canvas.Canvas(str(path), pagesize=A4)
    y = 800
    for line in lines:
        for part in textwrap.wrap(line, 90) or [""]:
            c.drawString(50, y, part)
            y -= 18
        y -= 10
    c.save()


for name, (_, lines) in REPORTS.items():
    path = OUT / name
    if name == "action_report_text.pdf":
        text_pdf(path, lines)
    elif name == "action_report_scanned.pdf":
        page_image(lines).convert("RGB").save(path, "PDF", resolution=200)     # image-only PDF = a scan
    else:
        page_image(lines).save(path)

with open(OUT / "labels.csv", "w", newline="") as f:      # what each document says (used by scripts/eval_attachments.py)
    w = csv.writer(f); w.writerow(["filename", "status"])
    w.writerows((n, s) for n, (s, _) in REPORTS.items())
print("wrote", sorted(p.name for p in OUT.iterdir()))
