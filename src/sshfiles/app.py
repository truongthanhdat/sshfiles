import errno
import os
import secrets
import sys
from urllib.parse import parse_qs, urlencode

from flask import (
    Flask, Request, abort, redirect, render_template, request, send_file, session, url_for,
)
from werkzeug.exceptions import HTTPException

from .filesystem import display_name, path_parts
from .previews import MEDIA_TYPES, SOURCE_FORMAT, file_suffix, text_preview


MIB = 1024 * 1024
UPLOAD_LIMIT = 100 * MIB
REQUEST_LIMIT = 101 * MIB
TRUSTED_HOSTS = ["127.0.0.1", "localhost"]
PAGE_POLICY = (
    "default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self'; "
    "media-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
)


class FileRequest(Request):
    max_form_parts = 101
    trusted_hosts = TRUSTED_HOSTS


def file_url(endpoint, path, **params):
    return url_for(endpoint) + "?" + urlencode({"path": os.fsencode(path), **params})


def requested_path():
    try:
        args = parse_qs(
            request.query_string.decode("ascii", "surrogateescape"),
            keep_blank_values=True, encoding=sys.getfilesystemencoding(),
            errors="surrogateescape", max_num_fields=16,
        )
    except ValueError:
        abort(400, "Invalid file path.")
    return args.get("path", [""])[0]


def readable_size(size):
    if size < 1024:
        return f"{size} B"
    quantity = size / 1024
    for unit in ("KiB", "MiB", "GiB"):
        if quantity < 1024:
            return f"{quantity:.1f} {unit}"
        quantity /= 1024
    return f"{quantity:.1f} TiB"


def matches(received, expected):
    return bool(expected) and secrets.compare_digest(received.encode(), expected.encode())


def check_origin():
    origin = request.headers.get("Origin")
    if origin is not None and origin != request.host_url.rstrip("/"):
        abort(403, "Open this form from the file browser and try again.")


def create_app(root, token):
    app = Flask(__name__)
    app.request_class = FileRequest
    app.config.update(
        SECRET_KEY=secrets.token_bytes(32),
        MAX_CONTENT_LENGTH=REQUEST_LIMIT,
        TRUSTED_HOSTS=TRUSTED_HOSTS,
        SESSION_COOKIE_NAME="sshfiles_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
    )
    app.jinja_env.globals.update(
        root_name=display_name(root.path.name or "/"), file_url=file_url,
        display_name=display_name, readable_size=readable_size,
    )

    @app.before_request
    def authorize():
        # Validate hosts for Flask 3.0 as well, before handling any request data.
        if not request.host:
            abort(400)
        if not request.routing_exception and request.endpoint not in {"login", "static"}:
            if not session.get("csrf"):
                if request.endpoint in {"media", "download", "upload"}:
                    abort(401)
                return redirect(url_for("login"))

    @app.after_request
    def protect(response):
        response.headers.setdefault("Content-Security-Policy", PAGE_POLICY)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(HTTPException)
    def http_error(error):
        response = error.get_response()
        message = error.description
        if error.code == 413:
            message = "Choose up to 100 files totaling 100 MiB or less. No files were saved."
        response.set_data(render_template("error.html", title=error.name, message=message))
        return response

    @app.errorhandler(OSError)
    def file_error(error):
        if error.errno in {errno.EACCES, errno.EPERM}:
            status = 403
            message = "The server account does not have permission to access this path."
        elif error.errno in {errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.ENAMETOOLONG, None}:
            status = 404
            message = "This file or folder is unavailable."
        else:
            app.logger.warning("Filesystem request failed: %s", error.strerror)
            status = 500
            message = "The filesystem could not complete the request."
        return render_template("error.html", title="File unavailable", message=message), status

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "GET":
            if session.get("csrf"):
                return redirect(url_for("browse"))
            return render_template("login.html", title="Sign in")
        check_origin()
        if not matches(request.form.get("token", "").strip(), token):
            return render_template("login.html", title="Sign in",
                                   message="That token doesn’t match this server."), 401
        session.clear()
        session["csrf"] = secrets.token_urlsafe(32)
        return redirect(url_for("browse"), code=303)

    def render_folder(path, entries, results=()):
        return render_template("browse.html", title=display_name(path.rsplit("/", 1)[-1]),
                               path=path, entries=entries, results=results)

    @app.get("/")
    def browse():
        path = requested_path()
        with checked_directory(path) as directory:
            entries = root.entries(directory)
        return render_folder(path, entries)

    @app.get("/view")
    def view():
        path = requested_path()
        mode = request.args.get("mode", "preview")
        file, info = checked_file(path)
        kind = MEDIA_TYPES.get(file_suffix(path), "").partition("/")[0]
        with file:
            if kind:
                content, message = "", ""
            else:
                content, message = text_preview(path, file, info.st_size, mode, file_url)
        suffix = file_suffix(path)
        formatted = suffix in {".md", ".markdown", ".json"}
        return render_template(
            "view.html", title=display_name(path.rsplit("/", 1)[-1]), path=path,
            size=info.st_size, kind=kind, content=content, message=message,
            rendered_markdown=suffix in {".md", ".markdown"} and mode != "source",
            formatted=formatted, mode=mode,
        )

    @app.get("/highlight.css")
    def highlight_css():
        return app.response_class(
            SOURCE_FORMAT.get_style_defs([".syntax", ".markdown pre"]), mimetype="text/css",
        )

    @app.get("/download")
    def download():
        return stream_file(requested_path(), "application/octet-stream", attachment=True)

    @app.get("/media")
    def media():
        path = requested_path()
        content_type = MEDIA_TYPES.get(file_suffix(path))
        if not content_type:
            abort(404, "A media preview is unavailable for this file format.")
        return stream_file(path, content_type, attachment=False)

    def stream_file(path, content_type, attachment):
        file, info = checked_file(path)
        try:
            response = send_file(
                file, mimetype=content_type, as_attachment=attachment,
                download_name=display_name(path.rsplit("/", 1)[-1]), conditional=False,
                last_modified=info.st_mtime,
            )
            response.content_length = info.st_size
            response.accept_ranges = "bytes"
            response.set_etag(f"{info.st_dev:x}-{info.st_ino:x}-{info.st_size:x}-{info.st_mtime_ns:x}")
            response.headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
            return response.make_conditional(
                request, accept_ranges=True, complete_length=info.st_size,
            )
        except BaseException:
            file.close()
            raise

    @app.post("/upload")
    def upload():
        check_origin()
        if request.mimetype != "multipart/form-data":
            abort(400, "Choose files using the upload form.")
        if not matches(request.form.get("csrf", ""), session.get("csrf")):
            abort(403, "Reload the folder before uploading files.")
        files = [file for file in request.files.getlist("files") if file.filename]
        if not files:
            abort(400, "Choose at least one file to upload.")
        if sum(file.stream.seek(0, os.SEEK_END) for file in files) > UPLOAD_LIMIT:
            abort(413)

        path = requested_path()
        results = []
        with checked_directory(path) as directory:
            for file in files:
                file.stream.seek(0)
                status, detail = "saved", "Uploaded"
                try:
                    root.save_upload(directory, file.filename, file.stream)
                except FileExistsError:
                    status, detail = "skipped", "A file or folder with this name already exists."
                except ValueError as exc:
                    status, detail = "failed", str(exc)
                except OSError as exc:
                    status, detail = "failed", exc.strerror or "The file could not be saved."
                results.append((display_name(file.filename), status, detail))
            entries = root.entries(directory)
        return render_folder(path, entries, results)

    def checked_directory(path):
        try:
            path_parts(path)
        except ValueError:
            abort(400, "Invalid folder path.")
        return root.directory(path)

    def checked_file(path):
        try:
            return root.open_file(path)
        except ValueError:
            abort(400, "Invalid file path.")

    return app
