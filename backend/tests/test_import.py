import asyncio
import io
import os
import unittest
from unittest.mock import patch

os.environ["DATABASE_URL"] = "sqlite://"

import httpx
from ebooklib import epub
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.app.database import Base, get_db
from backend.app.main import _download_public_book, app
from backend.app.parser import ParseError, parse_book


# The old Lib.ru wrapper has unclosed <option> tags and nested <pre> elements.
# Keep those details: well-formed HTML does not reproduce its extraction bugs.
LIBRU_HTML = """<html><head><title>Альбер Камю. Посторонний</title></head>
<body><pre><div align=left><form action=/INPROZ/KAMU/postoronnij.txt>
<select name=format><OPTION VALUE=".fb2.zip">Fb2.zip
<OPTION VALUE=".epub">Epub<OPTION VALUE="_Contents">Содержание
<OPTION VALUE="_with-big-pictures.html">Fine HTML
<OPTION VALUE="_with-big-pictures.html">Printed version
<OPTION VALUE="_Ascii.txt">txt(Word,КПК)<OPTION VALUE="">Lib.ru html</select>
<input type=submit value=go></form></div><pre>
<ul><a name=0></a><h2><a href=./>Альбер Камю. Посторонний</a></h2></ul>

---------------------------------------------------------------
     Перевод Н.Немчиновой
     <a href=http://example.org>OCR: Test fixture</a>
---------------------------------------------------------------

<ul><a name=1></a><h2> * ЧАСТЬ I * </h2></ul>
<ul><a name=2></a><h2>I</h2></ul>

     За окном светило солнце. Я был доволен и думал, что гости будут
здесь немного позднее. Голова уже не болела.
     Она засмеялась, и я стал ее veknb`r|. От жары кружилась cnknb`.
     Он был dnbnkem, гости asdsr ждать, а qnkmve скоро сядет.
     Melmncn позднее мы заговорили о Python, Windows и HTML.
     Он записал https://example.org/book и hello@example.org, затем abcdef.

<ul><a name=3></a><h2>II</h2></ul>

     Мы продолжили разговор.

<ul><a name=4></a><h2>V</h2></ul>

     На этом наша встреча закончилась.
<pre><hr noshade><small>Популярность: <b>229</b>, Last-modified: test fixture
</small></body></html>"""


def book_text(book):
    return "\n\n".join(chapter["text"] for chapter in book["chapters"])


class BookParserTests(unittest.TestCase):
    def test_libru_book_content_and_all_roman_chapters_are_extracted(self):
        book = parse_book("postoronnij.txt", LIBRU_HTML.encode("koi8-r"), "koi8-r")
        self.assertEqual(book["title"], "Альбер Камю. Посторонний")
        self.assertEqual([c["title"] for c in book["chapters"]], ["I", "II", "V"])
        text = book_text(book)
        self.assertTrue(text.startswith("За окном светило солнце."))
        self.assertTrue(text.endswith("На этом наша встреча закончилась."))
        for debris in ["Fb2", "Epub", "Содержание", "Fine HTML", "Printed version", "txt(Word", "Lib.ru", "Альбер Камю", "Перевод", "OCR:", "---", "Популярность", "Last-modified", "ЧАСТЬ"]:
            with self.subTest(debris=debris):
                self.assertNotIn(debris, text)
        self.assertEqual(book["total_chars"], sum(len(c["text"]) for c in book["chapters"]))
        self.assertTrue(all(c["format"] == "plain" for c in book["chapters"]))

    def test_libru_hard_wrapping_becomes_paragraphs_without_merging_dialogue(self):
        html = LIBRU_HTML.replace("     Мы продолжили разговор.", "     Первый абзац длинной строки\nпродолжается здесь.\n     -- Реплика героя.\n     -- Ответ героя.")
        chapter = parse_book("book.txt", html.encode("koi8-r"))["chapters"][1]
        self.assertEqual(chapter["text"].split("\n\n"), [
            "Первый абзац длинной строки продолжается здесь.",
            "-- Реплика героя.",
            "-- Ответ героя.",
        ])

    def test_libru_damaged_words_are_recovered_without_changing_english_or_links(self):
        text = book_text(parse_book("book.txt", LIBRU_HTML.encode("koi8-r")))
        for word in ["целовать", "голова", "доволен", "будут", "солнце", "Немного"]:
            with self.subTest(word=word):
                self.assertIn(word, text)
        for damaged in ["veknb`r|", "cnknb`", "dnbnkem", "asdsr", "qnkmve", "Melmncn"]:
            with self.subTest(damaged=damaged):
                self.assertNotIn(damaged, text)
        for value in ["Python", "Windows", "HTML", "https://example.org/book", "hello@example.org", "abcdef"]:
            with self.subTest(value=value):
                self.assertIn(value, text)

    def test_libru_encodings_and_incorrect_http_hint(self):
        expected = parse_book("book.txt", LIBRU_HTML.encode("utf-8"))
        for encoding in ["koi8-r", "cp1251", "cp866", "utf-8", "utf-16"]:
            with self.subTest(encoding=encoding):
                actual = parse_book("book.txt", LIBRU_HTML.encode(encoding), "windows-1251")
                self.assertEqual(actual, expected)

    def test_short_authors_preface_after_bibliographic_block_is_preserved(self):
        html = LIBRU_HTML.replace('<ul><a name=1>', '     Посвящается моим друзьям.\n\n<ul><a name=1>')
        chapters = parse_book("book.txt", html.encode("koi8-r"))["chapters"]
        self.assertEqual(chapters[0]["title"], "Начало")
        self.assertEqual(chapters[0]["text"], "Посвящается моим друзьям.")

    def test_libru_textshare_edition_keeps_parts_and_recovers_truncated_words(self):
        html = LIBRU_HTML.replace("OCR: Test fixture", "OCR: TextShare").replace(
            '<ul><a name=4></a><h2>V</h2></ul>',
            '<ul><h2>* ЧАСТЬ II *</h2></ul><ul><h2>I</h2></ul>',
        ).replace(
            "На этом наша встреча закончилась.",
            "Я jnkea`kq. Некуда deb`r|q. Вдруг p`gd`kq хохот. Я qnqr`bkk план.\n     СТОП!",
        )
        book = parse_book("postoronnij.txt", html.encode("koi8-r"))
        self.assertEqual([c["title"] for c in book["chapters"]], ["ЧАСТЬ I · I", "ЧАСТЬ I · II", "ЧАСТЬ II · I"])
        self.assertEqual(book["chapters"][-1]["text"], "Я колебался. Некуда деваться. Вдруг раздался хохот. Я составлял план.\n\nСТОП!")

    def test_libru_word_export_removes_control_markers_and_keeps_paragraphs(self):
        text = (
            " \x14Название книги\x15\r\n --------------------\r\n Перевод. OCR: Test--------------------\r\n"
            " \x14I\x15\r\n Первый абзац.\r\n Второй абзац.\r\n \x14II\x15\r\n Последний абзац."
        )
        book = parse_book("book.txt_Ascii.txt", text.encode("cp1251"), "windows-1251")
        self.assertEqual(book["title"], "Название книги")
        self.assertEqual([c["title"] for c in book["chapters"]], ["I", "II"])
        self.assertEqual(book_text(book), "Первый абзац.\n\nВторой абзац.\n\nПоследний абзац.")

    def test_epub_keeps_short_chapters_and_respects_reading_order(self):
        ebook = epub.EpubBook()
        ebook.set_identifier("short")
        ebook.set_title("Короткая книга")
        ebook.set_language("ru")
        section = epub.EpubHtml(title="Глава", file_name="chapter.xhtml", lang="ru")
        section.set_content("<h1>Глава</h1><p>Полу<em>тон</em>, точка.</p><p>Конец.</p>")
        preface = epub.EpubHtml(title="Предисловие", file_name="preface.xhtml", lang="ru")
        preface.set_content("<h1>Предисловие</h1><p>Для читателей.</p>")
        ebook.add_item(section)
        ebook.add_item(preface)
        ebook.add_item(epub.EpubNcx())
        ebook.spine = [preface, section]
        output = io.BytesIO()
        epub.write_epub(output, ebook)
        book = parse_book("short.epub", output.getvalue())
        self.assertEqual([c["title"] for c in book["chapters"]], ["Предисловие", "Глава"])
        paragraphs = [paragraph.strip() for paragraph in book["chapters"][1]["text"].split("\n\n")]
        self.assertEqual(paragraphs, ["Глава", "Полутон, точка.", "Конец."])

    def test_plain_text_keeps_uppercase_prose_and_literal_html(self):
        text = 'Посвящение.\n\nГлава 1\n\nМетка <body> напечатана в книге.\n\nНЕ ВХОДИТЬ\n\nДверь закрылась.\n\nКОНЕЦ'
        book = parse_book("book.txt", text.encode())
        self.assertEqual([c["title"] for c in book["chapters"]], ["Начало", "Глава 1"])
        self.assertEqual(book["chapters"][1]["text"], text.split("\n\nГлава 1\n\n")[1])

    def test_markdown_examples_do_not_trigger_html_or_chapter_parsing(self):
        code = "\n".join(["````markdown", "```html", "<body>Текст</body>", "```", "## Внутри примера", "````"])
        text = f"    indented()\n\nКороткое вступление.\n\n# Документ\n\n{code}\n\n## Дальше\n\nТекст."
        book = parse_book("guide.md", text.encode(), source_url="https://example.org/guide.md")
        self.assertEqual([c["title"] for c in book["chapters"]], ["Начало", "Документ", "Дальше"])
        self.assertEqual(book["chapters"][0]["text"], "    indented()\n\nКороткое вступление.")
        self.assertEqual(book["chapters"][1]["text"], code)

    def test_unrelated_page_keeps_content_around_vk_and_telegram_markup(self):
        html = """<!doctype html><html><body><article><h1>Статья о соцсетях</h1>
        <p>Начало статьи.</p><div class="article_view"><p>Пример VK.</p></div>
        <div class="tgme_widget_message" data-post="example/1">
        <p class="tgme_widget_message_text">Пример Telegram.</p></div><p>Конец статьи.</p>
        </article></body></html>"""
        book = parse_book("article.txt", html.encode(), source_url="https://example.org/catalog/article")
        self.assertEqual(book_text(book), "Начало статьи.\n\nПример VK.\n\nПример Telegram.\n\nКонец статьи.")

    def test_ilibrary_reader_imports_book_paragraphs_and_rejects_catalog_card(self):
        html = """<!doctype html><html><body><div>Каталог</div><div id="text">
          <div id="thdr">Навигация</div><div class="author">Антон Чехов</div><h1>Хамелеон</h1>
          <z>Первый <em>абзац</em>.</z><z>Второй абзац.</z></div><div>Статистика сайта</div></body></html>"""
        url = "https://ilibrary.ru/text/463/p.1/index.html"
        book = parse_book("index.txt", html.encode("cp1251"), "windows-1251", source_url=url)
        self.assertEqual(book["title"], "Хамелеон")
        self.assertEqual(book["author"], "Антон Чехов")
        self.assertEqual(book_text(book), "Первый *абзац*.\n\nВторой абзац.")
        index = '<html><body><div id="text"><h1>Хамелеон</h1><a href="/text/463/p.1/index.html">Читать</a></div></body></html>'
        with self.assertRaisesRegex(ParseError, "карточка издания"):
            parse_book("index.txt", index.encode(), source_url="https://ilibrary.ru/text/463/index.html")

    def test_feb_html_with_script_before_document_preserves_the_text(self):
        html = """<script src="/navigation.js"></script>
        <html><head><meta name="title" content="Хамелеон"><meta name="author" content="Чехов А. П."></head>
        <body><div id="prose"><span class="page">53</span><p>Первый абзац.</p><p>Второй абзац.</p></div></body></html>"""
        book = parse_book("story.txt", html.encode("cp1251"), "windows-1251", source_url="https://feb-web.ru/story.htm?cmd=2")
        self.assertEqual((book["title"], book["author"]), ("Хамелеон", "Чехов А. П."))
        self.assertEqual(book_text(book), "Первый абзац.\n\nВторой абзац.")

    def test_unicode_bytes_are_not_reinterpreted_as_legacy_cyrillic(self):
        text = "\n\n".join(["An update — “new” • Good morning!"] * 80)
        for encoding in ("utf-8", "utf-8-sig", "utf-16", "utf-32"):
            with self.subTest(encoding=encoding):
                self.assertEqual(book_text(parse_book("book.txt", text.encode(encoding), "windows-1251")), text)

    def test_telegraph_article_scope_preserves_byline_and_omits_report_dialog(self):
        html = """<html><body>
        <main class="tl_article"><header><h1>Заголовок</h1></header>
          <article class="tl_article_content"><h1>Заголовок<br></h1>
            <address><a href="/author">Автор</a></address>
            <p>Первые <em>слова</em>.</p><p><a href="/details">Подробности</a></p>
          </article><button>Редактировать</button></main>
        <main class="tl_report_popup"><h2>Report content on this page</h2></main>
        </body></html>"""
        book = parse_book("post.txt", html.encode(), source_url="https://telegra.ph/post")
        self.assertEqual(book["title"], "Заголовок")
        self.assertEqual(book["author"], "Автор")
        self.assertEqual(book_text(book), "Первые *слова*.\n\n[Подробности](https://telegra.ph/details)")

    def test_xhtml_library_page_uses_document_title_for_numbered_chapter(self):
        html = """<?xml version="1.0" encoding="utf-8"?>
        <html xmlns="http://www.w3.org/1999/xhtml"><head><title>Книга — глава I</title></head>
        <body><div>Каталог библиотеки</div><main><article>
          <h2>I</h2><p>Строка с иллюстрацией.</p><p><img src="picture.jpg" alt="Рисунок" /></p>
        </article></main><div>Другие книги</div></body></html>"""
        book = parse_book("chapter-1.txt", html.encode(), source_url="https://example.org/library/chapter-1")
        self.assertEqual(book["title"], "Книга — глава I")
        self.assertEqual(book["chapters"][0]["title"], "I")
        self.assertEqual(book_text(book), "Строка с иллюстрацией.\n\n![Рисунок](https://example.org/library/picture.jpg)")

    def test_telegram_preview_without_public_content_is_rejected(self):
        html = '<html><body><div class="tgme_page_wrap">View in Telegram</div></body></html>'
        with self.assertRaisesRegex(ParseError, "В Telegram нет доступного текста"):
            parse_book("post.txt", html.encode())

    def test_html_without_libru_wrapper_keeps_content_and_omits_page_controls(self):
        html = "<html><head><title>Название страницы</title></head><body><nav>Меню</nav><form><select><option>Выбор</option></select></form><h1>Название книги</h1><h2>I</h2><p>Текст первой главы.</p><h2>V</h2><p>Текст пятой главы.</p><footer>Подвал</footer></body></html>"
        book = parse_book("book.txt", html.encode("utf-8"))
        self.assertEqual(book["title"], "Название книги")
        self.assertEqual([c["title"] for c in book["chapters"]], ["I", "V"])
        self.assertEqual(book_text(book), "Текст первой главы.\n\nТекст пятой главы.")

    def test_selects_article_body_among_multiple_post_containers(self):
        prose = "Здесь начинается основной текст, который опубликован на странице. " * 3
        html = f"""<html><head><title>Архив</title></head><body><main>
        <article><h2>Анонс</h2><p><a href="/news">Прочитать другую публикацию</a></p></article>
        <article><header><h1>Заголовок публикации</h1></header>
          <div class="breadcrumbs">Главная › Новости</div>
          <div class="entry-content"><p>{prose}</p><p>Последняя строка.</p></div>
          <div id="comments"><p>{"Длинное обсуждение. " * 60}</p></div>
        </article></main></body></html>"""
        book = parse_book("post.txt", html.encode(), source_url="https://example.org/post")
        self.assertEqual(book["title"], "Заголовок публикации")
        self.assertEqual(book_text(book), f"{prose.strip()}\n\nПоследняя строка.")

    def test_layout_tables_keep_block_structure_and_data_tables(self):
        html = """<html><body><article><h1>Издание</h1>
        <table border="0"><tbody><tr><td><table role="presentation">
          <tr><td><h2>I</h2><p>Начало <em>первой</em> главы.</p></td></tr>
          <tr><td><p>Здесь данные из источника.</p>
            <table><tr><th>Год</th><th>Страниц</th></tr><tr><td>1932</td><td>124</td></tr></table>
          </td></tr>
        </table></td></tr></tbody></table>
        </article></body></html>"""
        book = parse_book("edition.txt", html.encode(), source_url="https://example.org/edition")
        self.assertEqual([chapter["title"] for chapter in book["chapters"]], ["I"])
        self.assertEqual(
            book_text(book),
            "Начало *первой* главы.\n\nЗдесь данные из источника.\n\n"
            "| Год | Страниц |\n| --- | --- |\n| 1932 | 124 |",
        )

    def test_long_web_page_splits_between_blocks_without_losing_text(self):
        paragraph = "Этот абзац должен остаться целым. " * 310
        code = "<pre><code>line 1\n\n# This is code\nline 3</code></pre>"
        html = f"<html><body><article><h1>Книга</h1><p>{paragraph}</p>{code}<p>{paragraph}</p></article></body></html>"
        book = parse_book("book.txt", html.encode(), source_url="https://example.org/long-read")
        self.assertEqual([c["title"] for c in book["chapters"]], ["Книга", "Книга · 2"])
        self.assertEqual(
            book_text(book),
            f"{paragraph.strip()}\n\n```\nline 1\n\n# This is code\nline 3\n```\n\n{paragraph.strip()}",
        )

    def test_plain_text_and_markdown_are_not_subject_to_libru_repair(self):
        text = "Слова veknb`r| и cnknb` в этой строке нужно сохранить без изменений."
        for filename in ["book.txt", "book.md"]:
            with self.subTest(filename=filename):
                self.assertEqual(book_text(parse_book(filename, text.encode("utf-8"))), text)
        markdown = "# Пример\n\nТекст.\n\n```python\nprint('hello')  \n```\n\n$E=mc^2$"
        book = parse_book("book.md", markdown.encode("utf-8"))
        self.assertEqual(book["chapters"][0]["format"], "markdown")
        self.assertIn("print('hello')  \n", book_text(book))

    def test_libru_without_evidence_keeps_latin_tokens(self):
        html = LIBRU_HTML.replace("veknb`r|", "Python").replace("cnknb`", "Windows")
        text = book_text(parse_book("book.txt", html.encode("koi8-r")))
        for token in ["dnbnkem", "asdsr", "qnkmve", "Melmncn", "Python", "Windows"]:
            with self.subTest(token=token):
                self.assertIn(token, text)

    def test_libru_english_prose_with_code_symbols_is_not_repaired(self):
        html = LIBRU_HTML.replace("<ul><a name=1>", "     This English sentence about Python and Windows is repeated many times. " * 30 + "\n<ul><a name=1>")
        text = book_text(parse_book("book.txt", html.encode("koi8-r")))
        for token in ["veknb`r|", "cnknb`", "dnbnkem", "Python", "Windows"]:
            with self.subTest(token=token):
                self.assertIn(token, text)

    def test_libru_page_without_book_text_is_rejected(self):
        html = '<html><body><form><select name=format><option>Lib.ru html</select></form><pre><h2>Название</h2></pre></body></html>'
        with self.assertRaises(ParseError):
            parse_book("book.txt", html.encode("utf-8"))


class BookImportApiTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)

        def test_db():
            with Session(self.engine) as session:
                yield session

        app.dependency_overrides[get_db] = test_db
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.pop(get_db, None)
        self.client.close()
        self.engine.dispose()

    def test_book_pdf_download_includes_all_chapters_and_unicode_metadata(self):
        body = "# Первая глава\n\n" + "Текст с **выделением** и словами <текст> & фраза.\n\n" * 60
        body += "# Последняя глава\n\nКонец книги."
        uploaded = self.client.post("/api/books/upload", files={"file": ("sample.md", body.encode("utf-8"))})
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        url = f"/api/books/{uploaded.json()['id']}"
        self.client.patch(url, json={"title": "Книга / собрание", "author": "Анна"}).raise_for_status()

        response = self.client.get(f"{url}/pdf")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "application/pdf")
        disposition = response.headers["content-disposition"]
        self.assertTrue(disposition.startswith("attachment;"))
        self.assertIn("filename*=UTF-8''%D0%9A%D0%BD%D0%B8%D0%B3%D0%B0%20_%20", disposition)

        pdf = PdfReader(io.BytesIO(response.content))
        self.assertEqual(pdf.metadata.title, "Книга / собрание")
        self.assertEqual(pdf.metadata.author, "Анна")
        self.assertGreater(len(pdf.pages), 1)
        text = "\n".join(page.extract_text() for page in pdf.pages)
        self.assertLess(text.index("Первая глава"), text.index("Последняя глава"))
        self.assertIn("выделением", text)
        self.assertIn("<текст> & фраза.", text)
        self.assertIn("Конец книги.", text)
        self.assertEqual(self.client.get("/api/books/999/pdf").status_code, 404)

    def assert_clean_book(self, response):
        self.assertEqual(response.status_code, 201, response.text)
        book = response.json()
        self.assertEqual([c["title"] for c in book["chapters"]], ["I", "II", "V"])
        self.assertIn("целовать", book_text(book))
        self.assertNotIn("Lib.ru", book_text(book))
        self.assertEqual(self.client.get(f'/api/books/{book["id"]}').json(), book)

    def test_url_download_charset_parsing_and_saved_book(self):
        url = "https://lib.ru/INPROZ/KAMU/postoronnij.txt"

        def serve(request):
            self.assertEqual(str(request.url), url)
            return httpx.Response(200, content=LIBRU_HTML.encode("koi8-r"), headers={"content-type": "text/html; charset=koi8-r"})

        async_client = httpx.AsyncClient
        transport = httpx.MockTransport(serve)
        with patch("backend.app.main._validate_public_url") as validate, patch(
            "backend.app.main.httpx.AsyncClient", side_effect=lambda **kwargs: async_client(transport=transport, **kwargs),
        ):
            response = self.client.post("/api/books/import-url", json={"url": url})
        validate.assert_called_once_with(url)
        self.assert_clean_book(response)

    def test_saved_libru_html_uploaded_as_txt_uses_same_parser(self):
        response = self.client.post("/api/books/upload", files={
            "file": ("postoronnij.txt", LIBRU_HTML.encode("koi8-r"), "text/plain"),
        })
        self.assert_clean_book(response)

    def test_file_download_can_follow_an_immediate_refresh_for_the_same_resource(self):
        url = "https://example.org/books/book.epub"
        direct_url = f"{url}?source=download"
        contents = b"PK\x03\x04content"

        def serve(request):
            if str(request.url) == url:
                return httpx.Response(200, headers={"content-type": "text/html"}, text=(
                    '<html><head><meta http-equiv="refresh" content="0; url=/books/book.epub?source=download"></head></html>'
                ))
            self.assertEqual(str(request.url), direct_url)
            return httpx.Response(200, headers={"content-type": "application/epub+zip"}, content=contents)

        async_client = httpx.AsyncClient
        with patch("backend.app.main._validate_public_url") as validate, patch(
            "backend.app.main.httpx.AsyncClient",
            side_effect=lambda **kwargs: async_client(transport=httpx.MockTransport(serve), **kwargs),
        ):
            self.assertEqual(asyncio.run(_download_public_book(url)), ("book.epub", contents, None, direct_url))
        self.assertEqual([call.args[0] for call in validate.call_args_list], [url, direct_url])

    def test_telegram_permalinks_fetch_the_public_post_body(self):
        widget_url = "https://t.me/example/42?embed=1"
        html = """<html><body><div class="tgme_widget_message" data-post="example/42">
          <div class="tgme_widget_message_owner_name">Новости</div>
          <div class="tgme_widget_message_text"><b>Привет!</b><br>— Новость 👋</div>
          <a class="tgme_widget_message_photo_wrap" style="background-image:url('https://example.org/photo.jpg')"></a>
          <div>123 views</div>
        </div></body></html>"""

        def serve(request):
            self.assertEqual(str(request.url), widget_url)
            return httpx.Response(200, text=html, headers={"content-type": "text/html; charset=utf-8"})

        async_client = httpx.AsyncClient
        transport = httpx.MockTransport(serve)
        with patch("backend.app.main._validate_public_url"), patch(
            "backend.app.main.httpx.AsyncClient", side_effect=lambda **kwargs: async_client(transport=transport, **kwargs),
        ):
            for url in ("https://t.me/example/42", "https://t.me/s/example/42"):
                with self.subTest(url=url):
                    response = self.client.post("/api/books/import-url", json={"url": url})
                    self.assertEqual(response.status_code, 201, response.text)
                    book = response.json()
                    self.assertEqual(book["title"], "Новости · Пост №42")
                    self.assertEqual(book["author"], "Новости")
                    self.assertEqual(book_text(book), "**Привет!**  \n— Новость 👋\n\n![](https://example.org/photo.jpg)")
                    self.assertEqual(self.client.get(f'/api/books/{book["id"]}').json(), book)

    def test_vk_import_keeps_article_formatting_after_redirect(self):
        url = "https://m.vk.ru/@example-story"
        article_url = "https://vk.ru/stories/@example-story"
        html = """<html><head><title>VK</title></head><body>
        <div>Open the app</div><div class="articleView__content">
        <div class="article article_view article_mobile">
          <h1>A short <em>story</em> [1]<span class="article_anchor_button">Copy link</span></h1>
          <div class="article__info_line">VK community · 26 Jan 2020</div>
          <p>— Look at the <strong>red</strong> door.</p>
          <p>— It costs $5, <em>really</em>.<br>Are you sure?</p>
          <p>A word<wbr>break and a <a href="notes (1)">note</a>.</p>
        </div>
        </div><div>Share or subscribe</div></body></html>"""

        def serve(request):
            if str(request.url) == url:
                return httpx.Response(302, headers={"location": article_url})
            self.assertEqual(str(request.url), article_url)
            return httpx.Response(200, text=html, headers={"content-type": "text/html; charset=utf-8"})

        async_client = httpx.AsyncClient
        transport = httpx.MockTransport(serve)
        with patch("backend.app.main._validate_public_url"), patch(
            "backend.app.main.httpx.AsyncClient", side_effect=lambda **kwargs: async_client(transport=transport, **kwargs),
        ):
            response = self.client.post("/api/books/import-url", json={"url": url})

        self.assertEqual(response.status_code, 201, response.text)
        book = response.json()
        self.assertEqual(book["title"], "A short story [1]")
        self.assertEqual(book["chapters"], [{
            "title": "A short story [1]",
            "format": "markdown",
            "text": "— Look at the **red** door.\n\n"
                    "— It costs \\$5, *really*.  \nAre you sure?\n\n"
                    "A wordbreak and a [note](https://vk.ru/stories/notes%20%281%29).",
        }])
        self.assertEqual(self.client.get(f'/api/books/{book["id"]}').json(), book)

    def test_opentext_archive_import_keeps_diary_entries_and_notes(self):
        url = "https://opentextnn.ru/man/sartr-zhan-pol-toshnota/"
        html = """<html><head><title>Открытый текст</title></head><body>
        <article><div class="bc-content">Главная › Архив</div>
        <header><h1>Сартр Жан-Поль. Тошнота</h1></header>
        <div class="entry-content"><table><tr><td><div id="text"><table><tr><td id="maintext">
        <b>Сартр Жан-Поль. Тошнота (444.59 Kb)</b><div><p align="center"><p>Строка эпиграфа.</p>
        <h2>От издателей</h2><p align="left"><p>Первый абзац.</p><p>Второй абзац.</p>
        <h2>Дневник</h2><h3>Понедельник</h3>
        <p>Запись!<a name="_ftnref1" href="index.html@id=6842#_ftn1"><strong>[1]</strong></a></p>
        <h3>Вторник</h3><p>Последняя запись.</p>
        <div id="ftn1"><p><a name="_ftn1" href="index.html@id=6842#_ftnref1">[1]</a> Примечание.</p></div>
        </div></td></tr></table></div><ul><li>Размещено: 17.10.2017</li><li>Автор: Сартр Ж.-П.</li></ul>
        </td></tr></table></div></article></body></html>"""

        async_client = httpx.AsyncClient
        transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
        with patch("backend.app.main._validate_public_url"), patch(
            "backend.app.main.httpx.AsyncClient", side_effect=lambda **kwargs: async_client(transport=transport, **kwargs),
        ):
            response = self.client.post("/api/books/import-url", json={"url": url})

        self.assertEqual(response.status_code, 201, response.text)
        book = response.json()
        self.assertEqual((book["title"], book["author"]), ("Сартр Жан-Поль. Тошнота", "Сартр Ж.-П."))
        self.assertEqual([chapter["title"] for chapter in book["chapters"]], [
            "Начало", "От издателей", "Дневник · Понедельник", "Вторник", "Примечания",
        ])
        self.assertEqual(book_text(book), (
            "Строка эпиграфа.\n\nПервый абзац.\n\nВторой абзац.\n\n"
            f"Запись\\![**\\[1\\]**]({url}#_ftn1)\n\nПоследняя запись.\n\n"
            f"[\\[1\\]]({url}#_ftnref1) Примечание."
        ))
        self.assertEqual(self.client.get(f'/api/books/{book["id"]}').json(), book)
