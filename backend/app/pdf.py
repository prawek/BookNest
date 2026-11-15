import os
import re
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from threading import Lock
from xml.sax.saxutils import escape

from bs4 import BeautifulSoup, NavigableString, Tag
from markdown_it import MarkdownIt
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate

from .schemas import BookDetail


FONT = "BookText"
BOLD = "BookText-Bold"
PDF_LOCK = Lock()
MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])
INLINE_TAGS = {"em": "i", "strong": "b", "s": "strike"}


@lru_cache(maxsize=1)
def _register_fonts() -> None:
    dejavu = ("DejaVuSerif.ttf", "DejaVuSerif-Bold.ttf", "DejaVuSerif-Italic.ttf", "DejaVuSerif-BoldItalic.ttf")
    candidates = [
        (Path("/usr/share/fonts/truetype/dejavu"), dejavu),
        (Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts", ("georgia.ttf", "georgiab.ttf", "georgiai.ttf", "georgiaz.ttf")),
        (Path("/System/Library/Fonts/Supplemental"), ("Georgia.ttf", "Georgia Bold.ttf", "Georgia Italic.ttf", "Georgia Bold Italic.ttf")),
    ]
    for folder, filenames in candidates:
        paths = [folder / filename for filename in filenames]
        if all(path.is_file() for path in paths):
            italic, bold_italic = "BookText-Italic", "BookText-BoldItalic"
            for name, path in zip((FONT, BOLD, italic, bold_italic), paths):
                pdfmetrics.registerFont(TTFont(name, str(path)))
            pdfmetrics.registerFontFamily(FONT, normal=FONT, bold=BOLD, italic=italic, boldItalic=bold_italic)
            return
    raise FileNotFoundError("Не найден шрифт для PDF. Установите DejaVu Serif.")


def _inline(node) -> str:
    if isinstance(node, NavigableString):
        return escape(str(node))
    if node.name == "br":
        return "<br/>"
    if node.name == "img":
        return escape(node.get("alt", ""))
    content = "".join(_inline(child) for child in node.children)
    tag = INLINE_TAGS.get(node.name)
    return f"<{tag}>{content}</{tag}>" if tag else content


def _markdown_blocks(root: Tag):
    for node in root.children:
        if isinstance(node, NavigableString):
            if node.strip():
                yield "body", escape(node.strip())
        elif node.name in ("ul", "ol"):
            start = int(node.get("start", 1))
            for number, item in enumerate(node.find_all("li", recursive=False), start):
                marker = f"{number}." if node.name == "ol" else "•"
                for index, (_, content) in enumerate(_markdown_blocks(item)):
                    yield "list", f"{marker} {content}" if index == 0 else content
        elif node.name == "blockquote":
            yield from _markdown_blocks(node)
        elif node.name == "table":
            for row in node.find_all("tr"):
                yield "body", " | ".join(_inline(cell) for cell in row.find_all(["th", "td"], recursive=False))
        elif node.name == "pre":
            code = node.get_text().rstrip("\n")
            yield "code", "<br/>".join(escape(line.expandtabs(4)).replace(" ", "&#160;") for line in code.split("\n"))
        elif node.name != "hr":
            style = "subheading" if re.fullmatch(r"h[1-6]", node.name) else "body"
            yield style, _inline(node)


def _page_number(canvas, doc) -> None:
    canvas.setFillColor(colors.HexColor("#5a5852"))
    canvas.setFont(FONT, 9)
    canvas.drawCentredString(A4[0] / 2, 30, str(doc.page))


def render_book_pdf(book: BookDetail) -> bytes:
    # ReportLab's registered TrueType fonts track per-document subsets.
    with PDF_LOCK:
        _register_fonts()
        return _render(book)


def _render(book: BookDetail) -> bytes:
    body = ParagraphStyle("Body", fontName=FONT, fontSize=11, leading=16, spaceAfter=8)
    styles = {
        "body": body,
        "title": ParagraphStyle("Title", parent=body, fontName=BOLD, fontSize=26, leading=32, spaceAfter=10, keepWithNext=True),
        "author": ParagraphStyle("Author", parent=body, fontSize=13, leading=18, spaceAfter=16, keepWithNext=True),
        "chapter": ParagraphStyle("Chapter", parent=body, fontName=BOLD, fontSize=17, leading=22, spaceBefore=15, keepWithNext=True),
        "subheading": ParagraphStyle("Subheading", parent=body, fontName=BOLD, spaceBefore=6, keepWithNext=True),
        "list": ParagraphStyle("List", parent=body, leftIndent=16, spaceAfter=4),
        "code": ParagraphStyle("Code", parent=body, fontSize=9, leading=13, leftIndent=12),
    }
    story = [Paragraph(escape(book.title), styles["title"])]
    if book.author:
        story.append(Paragraph(escape(book.author), styles["author"]))
    for chapter in book.chapters:
        story.append(Paragraph(escape(chapter.title), styles["chapter"]))
        if chapter.format == "markdown":
            html = BeautifulSoup(MARKDOWN.render(chapter.text), "html.parser")
            story.extend(Paragraph(content, styles[style]) for style, content in _markdown_blocks(html) if content.strip())
        else:
            for paragraph in re.split(r"\n\s*\n", chapter.text.strip()):
                if paragraph:
                    story.append(Paragraph("<br/>".join(map(escape, paragraph.splitlines())), body))

    output = BytesIO()
    doc = SimpleDocTemplate(
        output, pagesize=A4, topMargin=53, bottomMargin=58, leftMargin=60, rightMargin=60,
        title=book.title, author=book.author or "",
    )
    doc.build(story, onFirstPage=_page_number, onLaterPages=_page_number)
    return output.getvalue()
