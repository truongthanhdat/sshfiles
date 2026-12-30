import json
import posixpath
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import TextLexer, get_lexer_by_name, get_lexer_for_filename
from pygments.util import ClassNotFound


TEXT_LIMIT = 1024 * 1024
MEDIA_TYPES = {
    ".avif": "image/avif",
    ".bmp": "image/bmp",
    ".gif": "image/gif",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
}

SOURCE_FORMAT = HtmlFormatter(linenos="table", cssclass="syntax", style="friendly")
FENCE_FORMAT = HtmlFormatter(nowrap=True, style="friendly")


def file_suffix(path):
    return PurePosixPath(path).suffix.lower()


def highlight_fence(text, language, _attrs):
    try:
        lexer = get_lexer_by_name(language)
    except ClassNotFound:
        return ""
    return highlight(text, lexer, FENCE_FORMAT)


MARKDOWN = MarkdownIt("js-default", {"highlight": highlight_fence})


def text_preview(path, file, size, mode, file_url):
    if size > TEXT_LIMIT:
        return "", "This file exceeds the 1 MiB text preview limit."
    data = file.read(TEXT_LIMIT + 1)
    if len(data) > TEXT_LIMIT:
        return "", "This file exceeds the 1 MiB text preview limit."
    try:
        source = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return "", "A preview is unavailable for this file format."
    if "\x00" in source:
        return "", "A preview is unavailable for this file format."
    if not source:
        return "", "This file is empty."

    suffix = file_suffix(path)
    if suffix in {".md", ".markdown"} and mode != "source":
        return render_markdown(source, path, file_url), ""

    message = ""
    if suffix == ".json" and mode != "source":
        try:
            formatted = json.dumps(json.loads(source, parse_constant=reject_constant),
                                   indent=2, ensure_ascii=False, allow_nan=False)
            source = formatted.encode("utf-8", "backslashreplace").decode("utf-8")
        except json.JSONDecodeError as exc:
            message = f"JSON parse error on line {exc.lineno}, column {exc.colno}. Showing source."
        except (ValueError, RecursionError):
            message = "This JSON could not be formatted. Showing source."
    try:
        lexer = get_lexer_for_filename(PurePosixPath(path).name)
    except ClassNotFound:
        lexer = TextLexer()
    return highlight(source, lexer, SOURCE_FORMAT), message


def reject_constant(value):
    raise ValueError(f"Invalid JSON constant: {value}")


def render_markdown(source, path, file_url):
    environment = {}
    tokens = MARKDOWN.parse(source, environment)
    for token in tokens:
        for child in token.children or ():
            if child.type == "link_open":
                attribute = "href"
            elif child.type == "image":
                attribute = "src"
            else:
                continue

            try:
                target = urlsplit(child.attrGet(attribute) or "")
            except ValueError:
                continue
            if target.scheme or target.netloc or not target.path:
                continue
            relative = unquote(target.path)
            if relative.startswith("/"):
                resolved = posixpath.normpath(relative.lstrip("/"))
            else:
                resolved = posixpath.normpath(posixpath.join(posixpath.dirname(path), relative))
            if resolved == ".." or resolved.startswith("../"):
                child.attrSet(attribute, "")
                continue

            if attribute == "src":
                if not MEDIA_TYPES.get(file_suffix(resolved), "").startswith("image/"):
                    continue
                link = file_url("media", resolved)
            elif relative.endswith("/") or resolved == ".":
                link = file_url("browse", "" if resolved == "." else resolved)
            else:
                link = file_url("view", resolved)
            child.attrSet(attribute, link + (f"#{target.fragment}" if target.fragment else ""))

    return MARKDOWN.renderer.render(tokens, MARKDOWN.options, environment)
