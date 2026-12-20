"""Draws a course completion certificate as a one-page A4 landscape PDF.

The design follows the Thanthrajnana sites: Baloo 2 headings, Inter text, the
blue/violet/yellow palette, and the logo. The QR code points at the public
verify page, so a printed or forwarded copy can be checked.
"""

import math
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode import qr
from reportlab.graphics.shapes import Drawing
from reportlab.lib.colors import Color, HexColor
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import FILL_EVEN_ODD, Canvas
from PIL import Image

from app.certificates.service import format_code, verify_url

ASSETS = Path(__file__).parent / "assets"
PAGE_WIDTH, PAGE_HEIGHT = landscape(A4)

NAVY = HexColor("#1a2a48")
MUTED = HexColor("#4d5f7a")
MUTED_LIGHT = HexColor("#5f7089")
BLUE = HexColor("#1259ca")
BLUE_EDGE = HexColor("#0c3f94")
SKY = HexColor("#05a3ee")
VIOLET = HexColor("#6d3fd6")
VIOLET_DEEP = HexColor("#43249b")
PINK = HexColor("#b0257f")
TEAL = HexColor("#0a7f8f")
YELLOW = HexColor("#ffe45c")
YELLOW_EDGE = HexColor("#d9b400")
LINE = HexColor("#cfe0fa")

DISPLAY = "Baloo2-ExtraBold"
DISPLAY_BOLD = "Baloo2-Bold"
TEXT = "Inter-Regular"
TEXT_BOLD = "Inter-SemiBold"

# Thanthrajnana teaches in India, which has no daylight saving time.
INDIA = timezone(timedelta(hours=5, minutes=30))


@lru_cache(maxsize=1)
def _faint_logo() -> ImageReader:
    """The logo at 6% strength, for behind the text.

    The fade is baked into the picture instead of using PDF transparency, which
    some viewers and printers ignore, leaving a full-strength logo over the text.
    """
    picture = Image.open(ASSETS / "logo-mark.png").convert("RGBA")
    red, green, blue, alpha = picture.split()
    picture.putalpha(alpha.point(lambda value: int(value * 0.06)))
    return ImageReader(picture)


@lru_cache(maxsize=1)
def _register_fonts() -> None:
    for name in (DISPLAY, DISPLAY_BOLD, TEXT, TEXT_BOLD):
        pdfmetrics.registerFont(TTFont(name, str(ASSETS / "fonts" / f"{name}.ttf")))


def _issue_date(issued_at: datetime) -> str:
    # SQLite hands back naive datetimes, which were stored as UTC.
    if issued_at.tzinfo is None:
        issued_at = issued_at.replace(tzinfo=timezone.utc)
    local = issued_at.astimezone(INDIA)
    return f"{local.day} {local:%B %Y}"


def _centered(c: Canvas, y: float, text: str, font: str, size: float, color: Color, spacing: float = 0) -> None:
    width = pdfmetrics.stringWidth(text, font, size) + spacing * max(len(text) - 1, 0)
    _spaced(c, (PAGE_WIDTH - width) / 2, y, text, font, size, color, spacing)


def _spaced(c: Canvas, x: float, y: float, text: str, font: str, size: float, color: Color, spacing: float = 0) -> None:
    line = c.beginText(x, y)
    line.setFont(font, size)
    line.setFillColor(color)
    line.setCharSpace(spacing)
    line.textOut(text)
    c.drawText(line)


def _right_aligned(c: Canvas, right: float, y: float, text: str, font: str, size: float, color: Color, spacing: float = 0) -> None:
    width = pdfmetrics.stringWidth(text, font, size) + spacing * max(len(text) - 1, 0)
    _spaced(c, right - width, y, text, font, size, color, spacing)


def _fit(text: str, font: str, start: float, smallest: float, max_width: float) -> float:
    size = start
    while size > smallest and pdfmetrics.stringWidth(text, font, size) > max_width:
        size -= 1
    return size


def _star(c: Canvas, cx: float, cy: float, outer: float, inner: float, points: int, color: Color, alpha: float = 1) -> None:
    path = c.beginPath()
    for i in range(points * 2):
        radius = outer if i % 2 == 0 else inner
        angle = math.pi / 2 + i * math.pi / points
        x, y = cx + radius * math.cos(angle), cy + radius * math.sin(angle)
        path.moveTo(x, y) if i == 0 else path.lineTo(x, y)
    path.close()
    c.saveState()
    c.setFillColor(color)
    c.setFillAlpha(alpha)
    c.drawPath(path, stroke=0, fill=1)
    c.restoreState()


def _dot(c: Canvas, cx: float, cy: float, radius: float, color: Color, alpha: float = 1) -> None:
    c.saveState()
    c.setFillColor(color)
    c.setFillAlpha(alpha)
    c.circle(cx, cy, radius, stroke=0, fill=1)
    c.restoreState()


def _frame(c: Canvas) -> None:
    outer, thickness = 14, 10
    ring = c.beginPath()
    ring.rect(outer, outer, PAGE_WIDTH - 2 * outer, PAGE_HEIGHT - 2 * outer)
    ring.rect(outer + thickness, outer + thickness, PAGE_WIDTH - 2 * (outer + thickness), PAGE_HEIGHT - 2 * (outer + thickness))
    c.saveState()
    c.clipPath(ring, stroke=0, fill=0, fillMode=FILL_EVEN_ODD)
    c.linearGradient(0, 0, PAGE_WIDTH, PAGE_HEIGHT, (HexColor("#0f4fb8"), HexColor("#1669dd"), SKY), (0, 0.55, 1))
    c.restoreState()
    c.setStrokeColor(LINE)
    c.setLineWidth(1)
    inset = outer + thickness + 8
    c.roundRect(inset, inset, PAGE_WIDTH - 2 * inset, PAGE_HEIGHT - 2 * inset, 8, stroke=1, fill=0)


def _sparkles(c: Canvas) -> None:
    w, h = PAGE_WIDTH, PAGE_HEIGHT
    _star(c, 70, h - 78, 13, 4.5, 4, YELLOW_EDGE)
    _star(c, 104, h - 112, 7, 2.6, 4, VIOLET, 0.8)
    _dot(c, 54, h - 124, 4, PINK, 0.7)
    _star(c, w - 72, h - 82, 12, 4.2, 4, PINK, 0.85)
    _star(c, w - 108, h - 118, 7, 2.6, 4, TEAL, 0.85)
    _dot(c, w - 56, h - 130, 4, YELLOW_EDGE, 0.8)
    _dot(c, 78, 196, 3.5, TEAL, 0.6)
    _dot(c, w - 80, 200, 3.5, VIOLET, 0.55)


def _seal(c: Canvas, cx: float, cy: float) -> None:
    # Two ribbon tails first, so the disc sits on top of them.
    for side in (-1, 1):
        tail = c.beginPath()
        tail.moveTo(cx + side * 6, cy - 22)
        tail.lineTo(cx + side * 24, cy - 24)
        tail.lineTo(cx + side * 19, cy - 64)
        tail.lineTo(cx + side * 14, cy - 55)
        tail.lineTo(cx + side * 6, cy - 62)
        tail.close()
        c.setFillColor(BLUE if side < 0 else VIOLET)
        c.drawPath(tail, stroke=0, fill=1)
    for i in range(22):
        angle = i * 2 * math.pi / 22
        _dot(c, cx + 35 * math.cos(angle), cy + 35 * math.sin(angle), 6, YELLOW)
    _dot(c, cx, cy, 36, YELLOW)
    c.setStrokeColor(YELLOW_EDGE)
    c.setLineWidth(1.6)
    c.circle(cx, cy, 28, stroke=1, fill=0)
    _star(c, cx, cy - 1, 17, 7.4, 5, YELLOW_EDGE)


def _qr(c: Canvas, url: str, x: float, y: float, size: float) -> None:
    widget = qr.QrCodeWidget(url)
    widget.barLevel = "M"
    widget.barFillColor = NAVY
    left, bottom, right, top = widget.getBounds()
    drawing = Drawing(size, size, transform=[size / (right - left), 0, 0, size / (top - bottom), 0, 0])
    drawing.add(widget)
    renderPDF.draw(drawing, c, x, y)


def render_certificate_pdf(
    *,
    recipient_name: str,
    course_title: str,
    project_count: int,
    certificate_number: str,
    verification_code: str,
    issued_at: datetime,
) -> bytes:
    _register_fonts()
    buffer = BytesIO()
    c = Canvas(buffer, pagesize=(PAGE_WIDTH, PAGE_HEIGHT), pageCompression=1)
    c.setTitle(f"Certificate of Completion: {course_title}")
    c.setAuthor("Thanthrajnana")
    c.setSubject(f"Awarded to {recipient_name}")

    # An explicit white page, so it never shows through as transparent.
    c.setFillColor(HexColor("#ffffff"))
    c.rect(0, 0, PAGE_WIDTH, PAGE_HEIGHT, stroke=0, fill=1)
    _frame(c)

    logo = ImageReader(str(ASSETS / "logo-mark.png"))
    # A faint copy of the logo behind the text, like the dashboard's cards.
    watermark = 330
    c.drawImage(_faint_logo(), (PAGE_WIDTH - watermark * 183 / 192) / 2, 118, watermark * 183 / 192, watermark, mask="auto")
    _sparkles(c)

    # Header
    logo_height = 52
    c.drawImage(logo, (PAGE_WIDTH - logo_height * 183 / 192) / 2, PAGE_HEIGHT - 50 - logo_height, logo_height * 183 / 192, logo_height, mask="auto")
    _centered(c, PAGE_HEIGHT - 50 - logo_height - 16, "THANTHRAJNANA", TEXT_BOLD, 10, BLUE, spacing=3)
    _centered(c, 424, "Certificate of Completion", DISPLAY, 42, BLUE)

    # Who and what
    _centered(c, 392, "This certificate is proudly presented to", TEXT, 13, MUTED)
    name = " ".join(recipient_name.split())
    name_size = _fit(name, DISPLAY, 50, 20, 700)
    name_width = pdfmetrics.stringWidth(name, DISPLAY, name_size)
    name_x = (PAGE_WIDTH - name_width) / 2
    c.saveState()
    c.setFillColor(YELLOW)
    c.roundRect(name_x - 12, 337, name_width + 24, name_size * 0.34, 6, stroke=0, fill=1)
    c.restoreState()
    _spaced(c, name_x, 340, name, DISPLAY, name_size, VIOLET_DEEP)

    _centered(c, 306, "has successfully completed", TEXT, 13, MUTED)
    title_size = 28.0
    lines = simpleSplit(course_title, DISPLAY_BOLD, title_size, 640)
    while len(lines) > 2 and title_size > 18:
        title_size -= 1
        lines = simpleSplit(course_title, DISPLAY_BOLD, title_size, 640)
    baseline = 270.0
    for line in lines[:2]:
        _centered(c, baseline, line, DISPLAY_BOLD, title_size, BLUE)
        baseline -= title_size + 5
    _centered(c, baseline - 4, "Finished all 1 project" if project_count == 1 else f"Finished all {project_count} projects", TEXT_BOLD, 12, MUTED)

    # Footer, left: when and which
    left = 74
    _spaced(c, left, 132, "DATE OF ISSUE", TEXT_BOLD, 8, MUTED_LIGHT, spacing=1.2)
    _spaced(c, left, 114, _issue_date(issued_at), TEXT_BOLD, 14, NAVY)
    _spaced(c, left, 86, "CERTIFICATE ID", TEXT_BOLD, 8, MUTED_LIGHT, spacing=1.2)
    _spaced(c, left, 68, certificate_number, TEXT_BOLD, 12, NAVY)

    # Footer, middle: seal
    _seal(c, PAGE_WIDTH / 2, 112)

    # Footer, right: how to check it
    url = verify_url(verification_code)
    box, pad = 96, 6
    box_x, box_y = PAGE_WIDTH - 66 - box, 54
    c.setFillColor(HexColor("#ffffff"))
    c.setStrokeColor(LINE)
    c.setLineWidth(1.2)
    c.roundRect(box_x, box_y, box, box, 8, stroke=1, fill=1)
    _qr(c, url, box_x + pad, box_y + pad, box - 2 * pad)
    c.linkURL(url, (box_x, box_y, box_x + box, box_y + box), relative=0)
    text_right = box_x - 16
    _right_aligned(c, text_right, 132, "SCAN TO VERIFY", TEXT_BOLD, 8, MUTED_LIGHT, spacing=1.2)
    _right_aligned(c, text_right, 114, format_code(verification_code), TEXT_BOLD, 14, NAVY)
    short = url.split("://", 1)[-1].rsplit("/", 1)[0]
    _right_aligned(c, text_right, 92, "or enter the code at", TEXT, 8.5, MUTED)
    _right_aligned(c, text_right, 80, short, TEXT_BOLD, 8.5, BLUE)

    c.showPage()
    c.save()
    return buffer.getvalue()
