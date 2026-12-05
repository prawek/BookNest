from __future__ import annotations

from codecs import BOM_UTF16_BE, BOM_UTF16_LE, BOM_UTF32_BE, BOM_UTF32_LE
import io
import re
from pathlib import Path
from urllib.parse import quote, urljoin, urlparse

from bs4 import BeautifulSoup, Comment, Tag
from docx import Document
from ebooklib import epub, ITEM_DOCUMENT
from markdown_it import MarkdownIt
from markdownify import MarkdownConverter
from pypdf import PdfReader

SUPPORTED_EXTENSIONS = {".txt", ".md", ".markdown", ".epub", ".docx", ".pdf"}
MAX_FILE_SIZE = 20 * 1024 * 1024
TELEGRAM_HOSTS = {"t.me", "www.t.me", "telegram.me", "www.telegram.me"}


class ParseError(ValueError):
    pass


_ENCODING_ALIASES = {
    "windows-1251": "cp1251",
    "win-1251": "cp1251",
    "cp-1251": "cp1251",
    "koi8r": "koi8-r",
    "koi8_r": "koi8-r",
    "utf8": "utf-8",
}

# The legacy Russian web contains both Windows-1251 and KOI8-R. Both byte streams
# can be decoded by cp1251 without an exception, so "first successful decoder wins"
# is not enough. These language hints let us choose the actually readable result.
_RU_BIGRAMS = (
    "ст", "но", "ен", "то", "на", "ов", "ни", "ра", "во", "ко", "пр", "по",
    "ро", "ос", "го", "ть", "ли", "ре", "ер", "ал", "не", "ло", "та", "ск",
    "ил", "ла", "ет", "ол", "ом", "ка", "ме", "ва", "ит", "ес", "де", "ор",
)
_RU_WORDS = (
    " и ", " в ", " не ", " на ", " что ", " как ", " по ", " с ", " а ",
    " я ", " из ", " это ", " он ", " она ", " мы ", " для ", " был ", " было ",
    " мне ", " у ", " его ", " но ", " к ", " от ", " за ",
)


def _normalize_encoding_name(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip().strip('"\'').lower()
    return _ENCODING_ALIASES.get(value, value)


def _encoding_from_markup(data: bytes) -> str | None:
    # charset declarations are ASCII-compatible even when the document body is not.
    head = data[:8192].decode("latin-1", errors="ignore")
    match = re.search(r"charset\s*=\s*[\"']?\s*([a-zA-Z0-9._-]+)", head, flags=re.I)
    return _normalize_encoding_name(match.group(1)) if match else None


def _text_quality_score(text: str) -> float:
    if not text:
        return -10_000
    score = 0.0
    lowered = f" {text.lower()} "

    score += sum(lowered.count(pair) for pair in _RU_BIGRAMS) * 0.7
    score += sum(lowered.count(word) for word in _RU_WORDS) * 3.0

    cyrillic = [ch for ch in text if "\u0400" <= ch <= "\u04ff"]
    if len(cyrillic) > 30:
        upper_ratio = sum(ch.isupper() for ch in cyrillic) / len(cyrillic)
        # Typical KOI8-R decoded as Windows-1251 produces text such as
        # "бМШВЕТ лБНА. рПУФПТПООЙК" with an implausibly high uppercase ratio.
        if upper_ratio > 0.35:
            score -= (upper_ratio - 0.35) * 80

    score -= text.count("\ufffd") * 25
    score -= sum(ord(ch) < 32 and ch not in "\n\r\t" for ch in text) * 8

    # Box-drawing characters are a strong sign that DOS CP866 was chosen incorrectly.
    score -= sum("\u2500" <= ch <= "\u259f" for ch in text) * 3
    return score


def _decode_text(data: bytes, encoding_hint: str | None = None) -> str:
    # A valid Unicode stream takes precedence over scoring its legacy decodings.
    for bom, encoding in (
        ((BOM_UTF32_BE, BOM_UTF32_LE), "utf-32"), ((BOM_UTF16_BE, BOM_UTF16_LE), "utf-16"),
    ):
        if not data.startswith(bom):
            continue
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            break
    try:
        decoded_utf8 = data.decode("utf-8-sig")
        if "\0" not in decoded_utf8:
            return decoded_utf8
    except UnicodeDecodeError:
        pass

    hint = _normalize_encoding_name(encoding_hint)
    markup_hint = _encoding_from_markup(data)
    candidates = dict.fromkeys([hint, markup_hint, "koi8-r", "cp1251", "cp866", "cp1252", "latin-1"])

    decoded: list[tuple[float, int, str]] = []
    for index, encoding in enumerate(candidates):
        if encoding is None:
            continue
        try:
            value = data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
        score = _text_quality_score(value)
        if encoding == hint:
            score += 8  # HTTP Content-Type is useful, but not trusted blindly.
        if encoding == markup_hint:
            score += 6
        decoded.append((score, -index, value))

    if not decoded:
        raise ParseError("Не удалось определить кодировку файла")
    decoded.sort(reverse=True, key=lambda item: (item[0], item[1]))
    return decoded[0][2]


def _normalize(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{4,}", "\n\n\n", text)
    return text.strip()


def _normalize_markdown(text: str) -> str:
    # Do not trim end-of-line spaces: in Markdown they can represent an explicit <br>.
    return text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")


def _html_to_text(content: Tag, mark_headings: bool = False) -> str:
    for tag in content(["head", "script", "style", "nav", "noscript", "form", "header", "footer"]):
        tag.decompose()
    if mark_headings:
        for heading in content.find_all(re.compile(r"^h[1-6]$")):
            heading.replace_with(f"\n\n# {_tag_text(heading)}\n\n")
    for br in content.find_all("br"):
        br.replace_with("\n")
    for tag in content.find_all(["p", "div", "section", "li", "blockquote", "h1", "h2", "h3", "h4", "pre"]):
        tag.append("\n\n")
    return _normalize(content.get_text())


_LIBRU_DAMAGED_WORD = re.compile(r"(?<![\w@/])[A-Za-z@\[\\\]^_`{|}~\x7f]{3,}(?![\w/])")
_LIBRU_PART_HEADING = re.compile(r"#\s+\*?\s*((?:часть|part)\s+[^*]+?)\s*\*?", re.I)
_LIBRU_ASCII_HEADING = re.compile(r"(?m)^[ \t]*\x14([^\x14\x15\r\n]+)\x15[ \t]*$")
# These four tokens in the TextShare edition already contain missing or mistyped letters.
_LIBRU_TEXTSHARE_STRANGER = {
    "jnkea`kq": "колебался",
    "deb`r|q": "деваться",
    "p`gd`kq": "раздался",
    "qnqr`bkk": "составлял",
}


def _repair_libru_words(text: str, corrections: dict[str, str] | None = None) -> str:
    """Recover Windows-1251 words whose high bits were lost in old Lib.ru files.

    This is deliberately limited to Russian Lib.ru prose with several damaged
    words. For unmarked Latin tokens, require an intact match in the book or a
    recorded correction for the edition.
    """
    if corrections:
        text = _LIBRU_DAMAGED_WORD.sub(lambda match: corrections.get(match.group(), match.group()), text)
    russian_words = set(re.findall(r"[а-яё]+", text.lower()))
    russian_letters = sum(len(word) for word in re.findall(r"[А-Яа-яЁё]+", text))
    latin_letters = sum(ch.isascii() and ch.isalpha() for ch in text)
    if russian_letters < 30 or russian_letters < latin_letters * 2:
        return text

    def restored(token: str) -> str:
        return bytes(ord(ch) | 0x80 for ch in token).decode("cp1251")

    def has_damage_marker(token: str) -> bool:
        return any(not ch.isalpha() for ch in token)

    tokens = {match.group() for match in _LIBRU_DAMAGED_WORD.finditer(text)}
    evidence = [token for token in tokens if has_damage_marker(token) and _text_quality_score(restored(token)) > 0]
    if len(evidence) < 2:
        return text

    def repair(match: re.Match[str]) -> str:
        token = match.group()
        value = restored(token)
        if not re.fullmatch(r"[А-Я]?[а-я]+", value):
            return token
        if value.lower() in russian_words or (has_damage_marker(token) and _text_quality_score(value) > 0):
            return value
        return token

    return _LIBRU_DAMAGED_WORD.sub(repair, text)


def _parse_libru_html(soup: BeautifulSoup) -> tuple[str | None, str | None, list[dict]] | None:
    # Lib.ru serves its .txt URLs as HTML, with nested <pre> elements and a
    # format selector. Do not apply these source-specific rules to other books.
    selector = soup.find("select", attrs={"name": "format"})
    if not selector or "lib.ru html" not in selector.get_text(" ").lower():
        return None
    heading = soup.find(["h1", "h2"])
    if heading is None:
        return None
    title = _tag_text(heading) or None
    content = heading.find_parent("pre")
    if content is None:
        content = soup.body
        if content is None or content.find(["img", "figure"]):
            return None
        rules = content.find_all("hr", recursive=False, limit=2)
        if len(rules) != 2 or rules[0].find_previous(["h1", "h2"]) is not heading:
            return None
        first_rule, second_rule = rules
        bibliography = []
        for node in first_rule.next_siblings:
            if node is second_rule:
                break
            bibliography.append(node.get_text() if isinstance(node, Tag) else str(node))
        if not re.search(r"перевод|\bOCR\b", "".join(bibliography), flags=re.I):
            return None
        # The formatted export puts its navigation before the bibliography.
        for node in list(content.contents):
            if node is first_rule:
                break
            node.extract()
        for rule in rules:
            rule.replace_with("\n--------------------\n")
    else:
        heading.decompose()
        for footer in reversed(content.find_all("pre")):
            if footer.find("small") and "Last-modified:" in footer.get_text():
                footer.decompose()
    return _parse_libru_text(_html_to_text(content, mark_headings=True), title)


def _parse_libru_ascii(text: str) -> tuple[str | None, None, list[dict]] | None:
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip()
    heading = _LIBRU_ASCII_HEADING.match(text)
    if heading is None or not _LIBRU_ASCII_HEADING.search(text, heading.end()):
        return None
    title = heading.group(1).strip()
    body = _LIBRU_ASCII_HEADING.sub(lambda match: f"# {match.group(1).strip()}", text[heading.end():])
    # The text export can put the closing rule on the last bibliography line.
    body = re.sub(r"(?m)(?<=\w)[ \t]*(-{10,})[ \t]*$", r"\n\1", body, count=1)
    return _parse_libru_text(body, title, paragraph_indent=1)


def _parse_libru_text(
    text: str, title: str | None, paragraph_indent: int = 3,
) -> tuple[str | None, None, list[dict]]:
    # Only discard the delimited bibliographic block at the start. An author's
    # preface or an epigraph after it remains part of the book.
    metadata = re.match(r"\A\s*-{10,}\s*\n.*?\n[^\S\n]*-{10,}[^\S\n]*(?:\n|$)", text, flags=re.S)
    corrections = None
    if metadata and re.search(r"перевод|\bOCR\b", metadata.group(), flags=re.I):
        if title == "Альбер Камю. Посторонний" and "OCR: TextShare" in metadata.group():
            corrections = _LIBRU_TEXTSHARE_STRANGER
        text = text[metadata.end():]

    # Hard-wrapped lines inside <pre> belong to one paragraph. Indentation marks
    # the next paragraph (including dialogue), while HTML headings stay separate.
    blocks: list[str] = []
    paragraph: list[str] = []
    for line in text.splitlines():
        value = line.strip()
        if not value or value.startswith("# ") or len(line) - len(line.lstrip()) >= paragraph_indent:
            if paragraph:
                blocks.append(" ".join(paragraph))
                paragraph = []
        if value.startswith("# "):
            blocks.append(value)
        elif value:
            paragraph.append(re.sub(r"[ \t]+", " ", value))
    if paragraph:
        blocks.append(" ".join(paragraph))
    if sum(bool(_LIBRU_PART_HEADING.fullmatch(block)) for block in blocks) > 1:
        part = ""
        for index, block in enumerate(blocks):
            if match := _LIBRU_PART_HEADING.fullmatch(block):
                part = match.group(1)
            elif part and block.startswith("# "):
                blocks[index] = f"# {part} · {block[2:]}"
    text = _repair_libru_words("\n\n".join(blocks), corrections)
    return title, None, _split_text_into_chapters(text, preserve_preface=True, explicit_headings=True)


def _looks_like_heading(line: str) -> bool:
    value = line.strip()
    if not 2 <= len(value) <= 100:
        return False
    return bool(re.fullmatch(
        r"(?:глава|chapter|часть|part|книга|book)\s+(?:\d+|[ivxlcdm]+"
        r"|первая|вторая|третья|четв[её]ртая|пятая|шестая|седьмая|восьмая|девятая|десятая)"
        r"(?:\s*[.:—–-](?:\s+.+)?)?|пролог|эпилог|prologue|epilogue|#{1,4}\s+.+",
        value, flags=re.I,
    ))


def _split_text_into_chapters(
    text: str, target_size: int = 18000, content_format: str = "plain", preserve_preface: bool = False,
    *, explicit_headings: bool = False,
) -> list[dict]:
    text = _normalize(text)
    if not text:
        raise ParseError("В файле не найден читаемый текст")

    lines = text.split("\n")
    if explicit_headings:
        heading_positions = [i for i, line in enumerate(lines) if line.startswith("# ")]
    else:
        heading_positions = [i for i, line in enumerate(lines) if _looks_like_heading(line)]
    chapters: list[dict] = []

    if heading_positions:
        first = heading_positions[0]
        if first > 0:
            preface = _normalize("\n".join(lines[:first]))
            if preface and (preserve_preface or len(preface) > 150):
                chapters.append({"title": "Начало", "text": preface, "format": content_format})
        for pos_index, start in enumerate(heading_positions):
            end = heading_positions[pos_index + 1] if pos_index + 1 < len(heading_positions) else len(lines)
            heading = re.sub(r"^#{1,4}\s+", "", lines[start].strip())
            body = _normalize("\n".join(lines[start + 1:end]))
            if body:
                chapters.append({"title": heading[:120], "text": body, "format": content_format})

    if not chapters:
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        buffer: list[str] = []
        size = 0
        for paragraph in paragraphs:
            if buffer and size + len(paragraph) > target_size:
                chapters.append({"title": f"Раздел {len(chapters) + 1}", "text": "\n\n".join(buffer), "format": content_format})
                buffer, size = [], 0
            buffer.append(paragraph)
            size += len(paragraph)
        if buffer:
            chapters.append({"title": f"Раздел {len(chapters) + 1}", "text": "\n\n".join(buffer), "format": content_format})

    return chapters


def _clean_markdown_heading(value: str) -> str:
    value = re.sub(r"^#{1,6}\s+", "", value.strip())
    value = re.sub(r"\s+#+\s*$", "", value)
    value = re.sub(r"(?<!\\)\[(.*?)\]\([^)]*\)", r"\1", value)
    value = re.sub(r"\\([!-/:-@\[-`{-~])|[*_~`]", r"\1", value)
    return value.strip() or "Раздел"


def _paginate_article(title: str, markdown: str, target_size: int) -> list[dict]:
    if len(markdown) <= target_size:
        return [{"title": title[:120], "text": markdown, "format": "markdown"}]

    # Split between top-level blocks so lists, tables and code fences stay intact.
    lines = markdown.split("\n")
    starts = dict.fromkeys(
        token.map[0] for token in MarkdownIt("commonmark").enable("table").parse(markdown)
        if token.level == 0 and token.map is not None
    )
    boundaries = [0, *(start for start in starts if start > 0), len(lines)]
    parts = []
    buffer = ""
    for start, end in zip(boundaries, boundaries[1:]):
        block = "\n".join(lines[start:end])
        if buffer.strip() and len(buffer) + len(block) > target_size:
            parts.append(_normalize_markdown(buffer))
            buffer = ""
        buffer += block + "\n"
    if buffer.strip():
        parts.append(_normalize_markdown(buffer))

    chapters = []
    for index, part in enumerate(parts):
        suffix = f" · {index + 1}" if index else ""
        chapters.append({"title": title[:120 - len(suffix)] + suffix, "text": part, "format": "markdown"})
    return chapters


def _split_markdown_into_chapters(
    markdown: str, target_size: int = 18000, *, article_title: str | None = None, heading_depth: int = 2,
) -> list[dict]:
    markdown = _normalize_markdown(markdown)
    if not markdown.strip():
        raise ParseError("В файле не найден читаемый текст")

    lines = markdown.split("\n")
    headings: list[tuple[int, int, str]] = []
    heading_pattern = re.compile(r"^ {0,3}(#{1,%d})[ \t]+(.+?)\s*$" % heading_depth)
    fence_marker = ""
    blocks: list[str] = []
    block_start = 0

    for index, line in enumerate(lines):
        fence = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if fence_marker:
            if fence and fence.group(1).startswith(fence_marker) and not fence.group(2).strip():
                fence_marker = ""
            continue
        if fence:
            fence_marker = fence.group(1)
            continue
        if not line.strip():
            if index > block_start:
                blocks.append("\n".join(lines[block_start:index]))
            block_start = index + 1
            continue
        match = heading_pattern.match(line)
        if match:
            headings.append((index, len(match.group(1)), _clean_markdown_heading(match.group(2))))

    chapters: list[dict] = []
    if headings:
        first = headings[0][0]
        preface = _normalize_markdown("\n".join(lines[:first]))
        if preface.strip():
            if article_title is not None:
                chapters.extend(_paginate_article("Начало", preface, target_size))
            else:
                chapters.append({"title": "Начало", "text": preface, "format": "markdown"})

        parent_titles = []
        for position, (start, level, title) in enumerate(headings):
            end = headings[position + 1][0] if position + 1 < len(headings) else len(lines)
            body = _normalize_markdown("\n".join(lines[start + 1:end]))
            if article_title is None:
                if body.strip():
                    chapters.append({"title": title[:120], "text": body, "format": "markdown"})
                continue
            parent_titles = [(depth, name) for depth, name in parent_titles if depth < level]
            if body.strip():
                title = " · ".join([*(name for _, name in parent_titles), title])
                chapters.extend(_paginate_article(title, body, target_size))
                parent_titles.clear()
            elif level != 1 or title != article_title:
                parent_titles.append((level, title))

    if not chapters and article_title is not None:
        if headings:
            raise ParseError("В файле не найден читаемый текст")
        return _paginate_article(article_title, markdown, target_size)

    if not chapters:
        if block_start < len(lines):
            blocks.append("\n".join(lines[block_start:]))
        buffer: list[str] = []
        size = 0
        for block in blocks:
            if buffer and size + len(block) > target_size:
                chapters.append({"title": f"Раздел {len(chapters) + 1}", "text": "\n\n".join(buffer), "format": "markdown"})
                buffer, size = [], 0
            buffer.append(block)
            size += len(block)
        if buffer:
            chapters.append({"title": f"Раздел {len(chapters) + 1}", "text": "\n\n".join(buffer), "format": "markdown"})

    return chapters


class _HtmlMarkdownConverter(MarkdownConverter):
    def escape(self, text: str, parent_tags: set[str]) -> str:
        # The reader enables math syntax for Markdown, including inline dollars.
        return super().escape(text, parent_tags).replace("$", r"\$")

    def process_text(self, el, parent_tags=None):
        text = super().process_text(el, parent_tags)
        following = el.next_sibling
        # A link immediately after an exclamation mark would become an image.
        if (text.endswith("!") and isinstance(following, Tag) and following.name == "a"
                and following.get("href") and "_noformat" not in (parent_tags or ())):
            return text[:-1] + r"\!"
        return text


_HTML_CHROME = (
    "head, script, style, nav, noscript, form, template, button, svg, [hidden], [aria-hidden=true], "
    "[role=navigation], [role=dialog], .breadcrumb, .breadcrumbs, .related-posts, .post-navigation, "
    ".cookie-banner, #comments, .entry-footer"
)


def _main_html_content(root: Tag) -> Tag:
    article_bodies = {id(tag) for tag in root.select(
        '[itemprop~="articleBody"], .entry-content, .post-content, .article-content, .article-body'
    )}
    prose_blocks = {"p", "blockquote", "pre", "div", "section"}
    scores = {}
    best = root
    best_score = 0.0
    # Measure each subtree once. Navigation links and headings carry less
    # weight than the prose underneath them.
    for tag in reversed([root, *root.find_all(True)]):
        length = 20 if tag.name == "img" and tag.has_attr("src") else 0
        blocks = 0
        for child in tag.children:
            if isinstance(child, Tag):
                length += scores[id(child)]
                blocks += child.name in prose_blocks and scores[id(child)] > 0
            elif not isinstance(child, Comment):
                length += len(child.strip())
        if tag.name in {"header", "footer", "h1", "h2", "h3", "h4", "h5", "h6"}:
            length = 0
        elif tag.name == "a":
            length *= 0.25
        scores[id(tag)] = length

        if id(tag) in article_bodies:
            weight = 1.5
        elif tag.name == "article":
            weight = 1.3
        elif tag.name == "main" or tag.get("role") == "main":
            weight = 1.1
        elif tag.name in {"div", "section"} and length >= 120 and blocks >= 2 and not tag.find_parent("table"):
            weight = 1.15
        else:
            continue
        if length * weight > best_score:
            best, best_score = tag, length * weight
    return best


def _flatten_layout_tables(content: Tag) -> None:
    tables = content.find_all("table")
    if content.name == "table":
        tables.insert(0, content)
    for table in reversed(tables):
        groups = table.find_all(["tbody", "thead", "tfoot"], recursive=False)
        rows = table.find_all("tr", recursive=False)
        for group in groups:
            rows.extend(group.find_all("tr", recursive=False))
        cells = [cell for row in rows for cell in row.find_all(["td", "th"], recursive=False)]
        if table.get("role") not in {"presentation", "none"}:
            # A single cell wrapping prose is common in older book sites.
            if (len(rows) != 1 or len(cells) != 1 or cells[0].name != "td"
                    or any(table.has_attr(attr) for attr in ("role", "summary", "aria-label", "aria-labelledby"))
                    or any(cells[0].has_attr(attr) for attr in ("headers", "colspan", "rowspan"))
                    or table.find(["caption", "thead", "tfoot"], recursive=False)
                    or not cells[0].find(["p", "div", "pre", "blockquote", "ul", "ol", "table", "h1", "h2", "h3"])):
                continue
        for group in groups:
            group.unwrap()
        for row in rows:
            row.unwrap()
        for cell in cells:
            cell.name = "div"
        table.name = "div"


def _html_markdown(content: Tag, source_url: str | None) -> str:
    for tag in content.select(_HTML_CHROME + ", header, footer"):
        tag.decompose()
    _flatten_layout_tables(content)
    for tag in content.select("a[href], img[src]"):
        attr = "href" if tag.name == "a" else "src"
        url = str(tag[attr]).strip()
        if url:
            try:
                absolute_url = urljoin(source_url, url) if source_url else url
            except ValueError:
                del tag[attr]
                continue
            # Angle brackets, whitespace and parentheses can break a Markdown link.
            tag[attr] = quote(absolute_url, safe="/:?#[]@!$&'*+,;=%")

    return _HtmlMarkdownConverter(
        heading_style="ATX", escape_misc=True, wrap=True, wrap_width=None,
    ).convert_soup(content)


def _tag_text(tag: Tag | None) -> str:
    return " ".join(tag.get_text().split()) if tag else ""


def _prepare_opentext_book(content: Tag, soup: BeautifulSoup) -> str | None:
    # The archived Word links refer to an obsolete copy of this same page.
    anchors = {link["name"]: link for link in content.select("a[name][href]")}
    for name, link in anchors.items():
        match = re.fullmatch(r"_ftn(ref)?(\d+)", name)
        if match:
            target = f"_ftn{'' if match[1] else 'ref'}{match[2]}"
            if target in anchors and link["href"].endswith(f"#{target}"):
                link["href"] = f"#{target}"
    first_note = content.select_one("div#ftn1")
    if first_note is not None and "_ftn1" in anchors:
        heading = soup.new_tag("h2")
        heading.string = "Примечания"
        first_note.insert_before(heading)
    for field in soup.select(".entry-content li"):
        label, _, value = _tag_text(field).partition(":")
        if label == "Автор" and value.strip():
            return value.strip()
    return None


def _parse_telegram_html(soup: BeautifulSoup, source_url: str | None) -> tuple[str, str | None, list[dict]] | None:
    if source_url is not None and urlparse(source_url).hostname not in TELEGRAM_HOSTS:
        return None
    messages = soup.select(".tgme_widget_message[data-post]")
    channel = soup.select_one(".tgme_channel_info_header_title")
    if not messages and not soup.select_one(".tgme_page_wrap, .tgme_channel_history, .tgme_widget_message_error"):
        return None

    chapters = []
    author = _tag_text(messages[0].select_one(".tgme_widget_message_owner_name")) if messages else ""
    for message in messages:
        body = soup.new_tag("div")
        text = message.select_one(".tgme_widget_message_text")
        if text is not None:
            body.append(text.extract())
        for photo in message.select(".tgme_widget_message_photo_wrap[style]"):
            match = re.search(r"""background-image:\s*url\(['"](https?://[^'"]+)['"]\)""", photo["style"])
            if match:
                paragraph = soup.new_tag("p")
                paragraph.append(soup.new_tag("img", src=match.group(1)))
                body.append(paragraph)
        markdown = _normalize_markdown(_html_markdown(body, source_url))
        if markdown:
            post_id = message["data-post"].rsplit("/", 1)[-1]
            post_title = f"Пост №{post_id}" if post_id.isdecimal() else "Пост"
            chapters.append({"title": post_title, "text": markdown, "format": "markdown"})

    if not chapters:
        raise ParseError("В Telegram нет доступного текста или фото. Проверьте ссылку на публичный пост или канал.")
    title = _tag_text(channel) or (f"{author} · {chapters[0]['title']}" if author else chapters[0]["title"])
    return title, None if channel else author or None, chapters


def _parse_html_book(soup: BeautifulSoup, source_url: str | None) -> tuple[str | None, str | None, list[dict]]:
    telegram = _parse_telegram_html(soup, source_url)
    if telegram is not None:
        return telegram

    source = urlparse(source_url or "")
    host = (source.hostname or "").removeprefix("www.").removeprefix("m.")
    catalog_pages = {
        "ilibrary.ru": (r"^/text/\d+(?:/index\.html)?/?$", '#text a[href*="/p.1/"]'),
        "culture.ru": (r"^/books/\d+(?:/[^/]+)?/?$", 'h1[class*="AboutBook"]'),
        "tolstoy.ru": (r"^/creativity/fiction/\d+/?$", 'a[href$=".epub"]'),
        "rusneb.ru": (r"^/catalog/", 'a[href*="getFiles.php"]'),
        "archive.org": (r"^/details/", '#maincontent a[href*="/download/"]'),
    }
    if host in catalog_pages:
        path, marker = catalog_pages[host]
        if re.match(path, source.path) and soup.select_one(marker):
            raise ParseError("По ссылке открывается карточка издания. Вставьте адрес страницы чтения или файла книги.")
    if host == "samovar.live" and source.path.startswith("/book/") and soup.select_one("#root .nojs"):
        raise ParseError("По ссылке доступен только фрагмент книги. Полный текст открывается в браузере.")
    if host == "feb-web.ru" and soup.select_one("frameset frame, base[target=doctext]"):
        raise ParseError("По ссылке открывается навигация ФЭБ. Вставьте адрес страницы с текстом произведения.")

    if host == "litres.ru" and source.path.rstrip("/").endswith("/chitat-onlayn"):
        reader = soup.select_one('[class$="_online_reading"]')
        heading = soup.select_one("#read-online-title")
        if heading is not None and reader is not None and reader.find("p"):
            title = _tag_text(heading)
            byline = heading.find_next("a", href=re.compile(r"^/author/"))
            text = _html_markdown(reader, source_url)
            return title, _tag_text(byline) or None, _split_markdown_into_chapters(text, article_title=title)

    if host == "bsky.app" and re.fullmatch(r"/profile/[^/]+/post/[^/]+/?", source.path):
        summary = soup.select_one("#bsky_post_summary")
        if summary is not None:
            post = summary.select_one("#bsky_post_text")
            if post is not None:
                author = _tag_text(summary.select_one("#bsky_display_name")) or None
                handle = _tag_text(summary.select_one("#bsky_handle"))
                title = f"Пост {handle}" if handle else "Пост Bluesky"
                text = _html_markdown(post, source_url)
                return title, author, _split_markdown_into_chapters(text, article_title=title)

    source_selectors = {
        "vk.ru": ".article_view",
        "vk.com": ".article_view",
        "telegra.ph": ".tl_article_content",
        "graph.org": ".tl_article_content",
        "telegram.org": "#dev_page_content_wrap",
        "habr.com": "article #post-content-body",
        "ilibrary.ru": "#text",
        "feb-web.ru": "#prose, #poem",
        "opentextnn.ru": ".entry-content td#maintext > div",
    }
    selector = source_selectors.get(host)
    if source_url is None:
        site_name = soup.select_one('meta[property="og:site_name"]')
        brand = str(site_name.get("content", "")).lower() if site_name else ""
        selector = {"vk": ".article_view", "telegraph": ".tl_article_content"}.get(brand)
    article = soup.select_one(selector) if selector else None
    root = soup.body or soup
    if article is None:
        for tag in root.select(_HTML_CHROME):
            tag.decompose()
    content = article if article is not None else _main_html_content(root)
    if selector == ".article_view" and article is not None:
        for tag in article.select(".article__info_line, .article_anchor_button"):
            tag.decompose()

    scope = content.find_parent(["article", "main"])
    heading = content.find("h1") or (scope.find("h1") if scope is not None else None)
    heading = heading or soup.select_one("h1.entry-title, h1.post-title") or content.find("h2") or soup.find("h1")
    title = _tag_text(heading)
    if not title or re.fullmatch(r"(?:(?i:глава|chapter|часть|part)\s+)?(?:[0-9]+|[IVXLCDM]+)\.?", title):
        title_meta = soup.select_one('meta[property="og:title"][content]')
        title = (str(title_meta["content"]).strip() if title_meta else "") or _tag_text(soup.title) or title
    title = title or None
    author_meta = soup.find("meta", attrs={"name": re.compile(r"^author$", re.I)})
    author = (str(author_meta.get("content", "")).strip() or None) if author_meta else None
    if selector == "article #post-content-body" and article is not None:
        author = _tag_text(content.find_parent("article").select_one(".author .tm-user-info__username")) or author
    if selector == ".tl_article_content" and article is not None:
        byline = content.find("address", recursive=False)
        if byline is not None:
            author = _tag_text(byline.find("a") or byline) or author
            byline.decompose()
    if selector == "#text" and article is not None:
        byline = article.select_one(":scope > .author")
        if byline is not None:
            author = _tag_text(byline) or author
            byline.decompose()
        for tag in article.select("#thdr, #tbd, iframe"):
            tag.decompose()
        for paragraph in article.find_all("z"):
            paragraph.name = "p"
    if host == "feb-web.ru" and article is not None and article.get("id") in {"prose", "poem"}:
        title_meta = soup.select_one('meta[name="title" i][content]')
        if title_meta is not None:
            title = str(title_meta["content"]).strip() or title
        for marker in article.select("span.page"):
            marker.decompose()

    heading_depth = 2
    if host == "opentextnn.ru" and article is not None:
        archived_author = _prepare_opentext_book(content, soup)
        author = author or archived_author
        heading_depth = 3
    markdown = _html_markdown(content, source_url)
    chapters = _split_markdown_into_chapters(
        markdown, article_title=title or "Раздел 1", heading_depth=heading_depth,
    )
    return title, author, chapters


def _parse_txt_or_md(
    data: bytes, ext: str, encoding_hint: str | None = None, source_url: str | None = None,
) -> tuple[str | None, str | None, list[dict]]:
    text = _decode_text(data, encoding_hint=encoding_hint)
    is_markdown = ext in {".md", ".markdown"}
    if is_markdown and source_url is None:
        return None, None, _split_markdown_into_chapters(text)
    is_html = re.match(
        r"\s*(?:(?:<\?xml[^>]*\?>|<!--.*?-->|<base\s+[^>]+>|<script\b[^>]*>\s*</script>)\s*)*"
        r"(?:<!doctype\s+html\b|<(?:html|head|body)(?=[\s>]))",
        text, flags=re.I | re.S,
    )
    if is_html:
        soup = BeautifulSoup(text, "html.parser")
        host = urlparse(source_url or "").hostname or ""
        if not source_url or host == "lib.ru" or host.endswith(".lib.ru"):
            libru_book = _parse_libru_html(soup)
            if libru_book is not None:
                return libru_book
        return _parse_html_book(soup, source_url)

    if is_markdown:
        return None, None, _split_markdown_into_chapters(text)
    if text.lstrip().startswith("\x14"):
        libru_book = _parse_libru_ascii(text)
        if libru_book is not None:
            return libru_book
    return None, None, _split_text_into_chapters(text, preserve_preface=True)


def _parse_docx(data: bytes) -> tuple[str | None, str | None, list[dict]]:
    doc = Document(io.BytesIO(data))
    title = doc.core_properties.title or None
    author = doc.core_properties.author or None
    blocks: list[str] = []
    for paragraph in doc.paragraphs:
        value = paragraph.text.strip()
        if not value:
            blocks.append("")
            continue
        style = (paragraph.style.name or "").lower() if paragraph.style else ""
        if "heading" in style or "заголов" in style:
            blocks.append(f"# {value}" if len(value) < 100 else value)
        else:
            blocks.append(value)
    return title, author, _split_text_into_chapters(
        "\n\n".join(blocks), preserve_preface=True, explicit_headings=True,
    )


def _parse_pdf(data: bytes) -> tuple[str | None, str | None, list[dict]]:
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception as exc:
            raise ParseError("PDF защищён паролем") from exc
    texts = [(page.extract_text() or "") for page in reader.pages]
    meta = reader.metadata or {}
    title = getattr(meta, "title", None) or None
    author = getattr(meta, "author", None) or None
    return title, author, _split_text_into_chapters("\n\n".join(texts), content_format="plain")


def _parse_epub(data: bytes) -> tuple[str | None, str | None, list[dict]]:
    book = epub.read_epub(io.BytesIO(data))
    title_meta = book.get_metadata("DC", "title")
    author_meta = book.get_metadata("DC", "creator")
    title = title_meta[0][0] if title_meta else None
    author = author_meta[0][0] if author_meta else None
    chapters: list[dict] = []
    documents = {item.get_id(): item for item in book.get_items_of_type(ITEM_DOCUMENT)}
    spine = dict.fromkeys(item_id for item_id, _ in book.spine if item_id in documents)
    item_ids = dict.fromkeys([*spine, *documents])
    for item_id in item_ids:
        item = documents[item_id]
        soup = BeautifulSoup(item.get_content(), "html.parser")
        title_page = soup.select_one("section[epub\\:type=titlepage], section.titlepage")
        if title_page is not None:
            # Some converters emit a stylesheet as an escaped paragraph on the title page.
            for paragraph in title_page.find_previous_siblings("p"):
                if re.fullmatch(r"<style\b[^>]*>.*?</style>", paragraph.get_text(strip=True), flags=re.S | re.I):
                    paragraph.decompose()
        if (title, author) == ("Посторонний", "Альбер Камю") and "OCR: TextShare" in soup.get_text():
            for heading in soup.find_all(["h1", "h2"]):
                if _tag_text(heading) in {title, author}:
                    heading.decompose()
            _, _, sections = _parse_libru_text(_html_to_text(soup, mark_headings=True), f"{author}. {title}")
            chapters.extend(sections)
            continue
        text = _html_to_text(soup)
        heading = soup.find(["h1", "h2", "h3"])
        heading_text = _tag_text(heading)
        if not text or (title_page is not None and " ".join(text.split()) == heading_text):
            continue
        chapter_title = heading_text or Path(item.get_name()).stem
        chapters.append({"title": chapter_title[:120] or f"Раздел {len(chapters) + 1}", "text": text, "format": "plain"})
    if not chapters:
        raise ParseError("В EPUB не найден читаемый текст")
    return title, author, chapters


def parse_book(filename: str, data: bytes, encoding_hint: str | None = None, *, source_url: str | None = None) -> dict:
    if not data:
        raise ParseError("Файл пуст")
    if len(data) > MAX_FILE_SIZE:
        raise ParseError("Файл слишком большой. Максимум — 20 МБ")

    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ParseError("Поддерживаются TXT, MD, EPUB, DOCX и PDF")

    if ext in {".txt", ".md", ".markdown"}:
        title, author, chapters = _parse_txt_or_md(data, ext, encoding_hint=encoding_hint, source_url=source_url)
    elif ext == ".docx":
        title, author, chapters = _parse_docx(data)
    elif ext == ".pdf":
        title, author, chapters = _parse_pdf(data)
    else:
        title, author, chapters = _parse_epub(data)

    fallback_title = Path(filename).stem.replace("_", " ").replace("-", " ").strip()
    total_chars = sum(len(c["text"]) for c in chapters)
    return {
        "title": (title or fallback_title or "Без названия")[:500],
        "author": author[:300] if author else None,
        "chapters": chapters,
        "total_chars": total_chars,
        "file_format": ext.lstrip("."),
    }


def repair_legacy_russian_mojibake(text: str | None) -> str | None:
    """Repair the common KOI8-R -> CP1251 misdecode produced by BookNest <= 1.1.

    The conversion is applied only when the repaired variant scores substantially
    better as Russian text, so ordinary Cyrillic strings are left untouched.
    """
    if not text or len(text) < 4:
        return text
    try:
        repaired = text.encode("cp1251").decode("koi8-r")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text
    improvement_needed = 4 if len(text) < 80 else 12
    if _text_quality_score(repaired) >= _text_quality_score(text) + improvement_needed:
        return repaired
    return text
