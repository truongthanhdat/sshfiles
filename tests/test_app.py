import io
import os
import re
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlencode

from sshfiles.app import create_app
from sshfiles.filesystem import RootFolder


class FileBrowserTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.parent = Path(temporary.name)
        self.folder = self.parent / "project"
        self.folder.mkdir()
        self.root = RootFolder(self.folder)
        self.addCleanup(self.root.__exit__, None, None, None)
        self.app = create_app(self.root, "test-sign-in-token")
        self.app.testing = True
        self.client = self.app.test_client()

    def sign_in(self):
        response = self.client.post("/login", data={"token": "test-sign-in-token"})
        self.assertEqual(response.status_code, 303)
        self.assertIn("HttpOnly", response.headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", response.headers["Set-Cookie"])
        with self.client.session_transaction() as session:
            return session["csrf"]

    def upload(self, target, csrf, *files, headers=None):
        return self.client.post(
            "/upload?" + urlencode({"path": target}), headers=headers,
            data={"csrf": csrf, "files": [(io.BytesIO(data), name) for name, data in files]},
        )

    def test_sign_in_and_allowed_hosts(self):
        self.assertEqual(self.client.get("/").location, "/login")
        self.assertEqual(self.client.get("/media?path=clip.mp4").status_code, 401)
        self.assertEqual(self.client.get("/download?path=secret.txt").status_code, 401)
        self.assertEqual(self.client.post("/login", data={"token": "invalid"}).status_code, 401)
        self.sign_in()
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/", headers={"Host": "foreign.test"}).status_code, 400)

    def test_file_names_and_navigation(self):
        self.sign_in()
        directory = self.folder / "src & assets"
        directory.mkdir()
        name = "café + 100%.py"
        (directory / name).write_text("print('hello')", encoding="utf-8")
        browse_query = urlencode({"path": directory.name})
        view_query = urlencode({"path": f"{directory.name}/{name}"})
        response = self.client.get("/?" + browse_query)
        self.assertIn(name, response.get_data(as_text=True))
        self.assertEqual(self.client.get("/view?" + view_query).status_code, 200)
        response = self.client.get("/download?" + view_query)
        self.assertEqual(response.data, b"print('hello')")
        self.assertIn("attachment;", response.headers["Content-Disposition"])
        response.close()
        byte_name = b"bytes-\xff.txt"
        with open(os.fsencode(self.folder) + b"/" + byte_name, "wb") as file:
            file.write(b"existing file")
        self.assertIn(b"path=bytes-%FF.txt", self.client.get("/").data)
        response = self.client.get("/download?" + urlencode({"path": byte_name}))
        self.assertEqual(response.data, b"existing file")
        response.close()

    def test_previews(self):
        self.sign_in()
        (self.folder / "code.cpp").write_text("int main() { return 0; }")
        (self.folder / "readme.md").write_text(
            "# Heading\n\n[Code](code.cpp)\n\n![Example](image.webp)\n\n<script>alert(1)</script>"
        )
        (self.folder / "object.json").write_text('{"abc":true}')
        (self.folder / "bad.json").write_text("{oops}")
        (self.folder / "image.webp").write_bytes(b"RIFF-preview")
        (self.folder / "data.dat").write_bytes(b"\x00\xff")
        (self.folder / "large.txt").write_bytes(b"x" * (1024 * 1024 + 1))
        self.assertIn(b'"linenos"', self.client.get("/view?path=code.cpp").data)
        markdown = self.client.get("/view?path=readme.md").data
        self.assertIn(b"<h1>Heading</h1>", markdown)
        self.assertIn(b"&lt;script&gt;", markdown)
        self.assertNotIn(b"<script>alert", markdown)
        self.assertIn(b'href="/view?path=code.cpp"', markdown)
        self.assertIn(b'src="/media?path=image.webp"', markdown)
        self.assertIn(b'"linenos"', self.client.get("/view?path=readme.md&mode=source").data)
        json = self.client.get("/view?path=object.json").data
        self.assertIn(b"Formatted", json)
        self.assertIn('\n  "abc": true\n', unescape(re.sub(r"<[^>]*>", "", json.decode())))
        self.assertIn(b"JSON parse error", self.client.get("/view?path=bad.json").data)
        self.assertIn(b'<img data-preview src="/media?path=image.webp"',
                      self.client.get("/view?path=image.webp").data)
        self.assertIn(b"A preview is unavailable", self.client.get("/view?path=data.dat").data)
        self.assertIn(b"exceeds the 1 MiB", self.client.get("/view?path=large.txt").data)

    def test_video_ranges_and_download_fallback(self):
        self.sign_in()
        payload = bytes(range(256)) * 8192
        for kind in ("mp4", "webm"):
            with self.subTest(kind=kind):
                name = f"movie.{kind}"
                (self.folder / name).write_bytes(payload)
                view = self.client.get(f"/view?path={name}")
                self.assertIn(b"<video", view.data)
                self.assertIn(b"Download", view.data)
                url = f"/media?path={name}"
                full = self.client.get(url)
                self.assertEqual(full.status_code, 200)
                self.assertEqual(full.mimetype, f"video/{kind}")
                self.assertEqual(full.data, payload)
                full.close()
                head = self.client.head(url)
                self.assertEqual(head.headers["Content-Length"], str(len(payload)))
                self.assertEqual(head.headers["Accept-Ranges"], "bytes")
                self.assertEqual(head.data, b"")
                head.close()
                part = self.client.get(url, headers={"Range": "bytes=1400000-1400079"})
                self.assertEqual(part.status_code, 206)
                self.assertEqual(part.headers["Content-Range"], f"bytes 1400000-1400079/{len(payload)}")
                self.assertEqual(part.data, payload[1400000:1400080])
                part.close()
                tail = self.client.get(url, headers={"Range": "bytes=-64"})
                self.assertEqual(tail.data, payload[-64:])
                tail.close()
                missing = self.client.get(url, headers={"Range": "bytes=3000000-"})
                self.assertEqual(missing.status_code, 416)
                self.assertEqual(missing.headers["Content-Range"], f"bytes */{len(payload)}")
        (self.folder / "movie.mkv").write_bytes(b"\x00mkv")
        self.assertEqual(self.client.get("/media?path=movie.mkv").status_code, 404)
        response = self.client.get("/download?path=movie.mkv")
        self.assertEqual(response.data, b"\x00mkv")
        response.close()

    def test_upload_conflicts_and_invalid_names(self):
        csrf = self.sign_in()
        destination = self.folder / "photos"
        destination.mkdir()
        (destination / "existing.txt").write_bytes(b"original")
        response = self.upload("photos", csrf, ("new.txt", b"new"), ("existing.txt", b"change"),
                               ("../escape.txt", b"bad"))
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Skipped", response.data)
        self.assertIn(b"Failed", response.data)
        self.assertEqual((destination / "existing.txt").read_bytes(), b"original")
        self.assertEqual((destination / "new.txt").read_bytes(), b"new")
        self.assertFalse((self.folder / "escape.txt").exists())
        self.assertCountEqual([item.name for item in destination.iterdir()], ["new.txt", "existing.txt"])

    def test_upload_limit_and_csrf(self):
        csrf = self.sign_in()
        self.assertEqual(self.upload("", "wrong", ("bad.txt", b"abc")).status_code, 403)
        response = self.upload("", csrf, ("bad.txt", b"abc"), headers={"Origin": "https://foreign.test"})
        self.assertEqual(response.status_code, 403)
        with patch("sshfiles.app.UPLOAD_LIMIT", 5):
            large = self.upload("", csrf, ("one.txt", b"abc"), ("two.txt", b"def"))
        self.assertEqual(large.status_code, 413)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_traversal_symlinks_and_special_files(self):
        csrf = self.sign_in()
        external = self.parent / "private"
        external.mkdir()
        (external / "secret.mp4").write_bytes(b"outside")
        (self.folder / "linked-folder").symlink_to(external, target_is_directory=True)
        (self.folder / "linked.mp4").symlink_to(external / "secret.mp4")
        os.mkfifo(self.folder / "pipe.mp4")
        self.assertIn(b"symbolic link", self.client.get("/").data)
        for url in (
            "/?path=linked-folder", "/media?path=linked.mp4", "/media?path=pipe.mp4",
            "/view?path=linked-folder%2Fsecret.mp4", "/media?path=%2E%2E%2Fprivate%2Fsecret.mp4",
            "/download?path=%2Fetc%2Fpasswd",
        ):
            with self.subTest(url=url):
                self.assertIn(self.client.get(url).status_code, (400, 404))
        self.assertEqual(self.upload("linked-folder", csrf, ("no.txt", b"new")).status_code, 404)
        self.assertFalse((external / "no.txt").exists())

    def test_simultaneous_uploads_do_not_replace(self):
        barrier = threading.Barrier(2, timeout=5)

        def save(payload):
            with self.root.directory("") as directory:
                barrier.wait()
                try:
                    self.root.save_upload(directory, "same.txt", io.BytesIO(payload))
                except FileExistsError:
                    return False
                return True

        payloads = [b"one", b"two"]
        with ThreadPoolExecutor(2) as executor:
            results = list(executor.map(save, payloads))
        self.assertEqual(results.count(True), 1)
        self.assertEqual((self.folder / "same.txt").read_bytes(), payloads[results.index(True)])
        self.assertCountEqual([item.name for item in self.folder.iterdir()], ["same.txt"])

    def test_failed_copy_cleans_partial_file(self):
        class InterruptedStream:
            def __init__(self):
                self.reads = 0

            def read(self, _length):
                self.reads += 1
                if self.reads == 1:
                    return b"first block"
                raise OSError("interrupted")

        with self.root.directory("") as directory:
            with self.assertRaises(OSError):
                self.root.save_upload(directory, "partial.txt", InterruptedStream())
        self.assertEqual(list(self.folder.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
