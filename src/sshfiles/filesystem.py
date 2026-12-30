import os
import secrets
import shutil
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path


UPLOAD_PREFIX = ".sshfiles-upload-"
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


@dataclass(frozen=True)
class Entry:
    name: str
    kind: str
    size: int


def display_name(name):
    return "".join(
        char if char.isprintable() else char.encode("unicode_escape").decode("ascii")
        for char in name
    )


def path_parts(path):
    if not path:
        return []
    parts = path.split("/")
    if any(
        part in {"", ".", ".."} or "\x00" in part or part.startswith(UPLOAD_PREFIX)
        for part in parts
    ):
        raise ValueError("Invalid path")
    return parts


class RootFolder:
    def __init__(self, path):
        self.path = Path(path).expanduser().resolve(strict=True)
        self.fd = os.open(self.path, DIRECTORY_FLAGS)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        os.close(self.fd)

    @contextmanager
    def directory(self, path):
        parts = path_parts(path)
        descriptor = os.open(".", DIRECTORY_FLAGS, dir_fd=self.fd)
        try:
            for part in parts:
                child = os.open(part, DIRECTORY_FLAGS, dir_fd=descriptor)
                os.close(descriptor)
                descriptor = child
            yield descriptor
        finally:
            os.close(descriptor)

    def entries(self, directory):
        entries = []
        with os.scandir(directory) as children:
            for child in children:
                if child.name.startswith(UPLOAD_PREFIX):
                    continue
                try:
                    info = child.stat(follow_symlinks=False)
                except FileNotFoundError:
                    continue
                if stat.S_ISDIR(info.st_mode):
                    kind = "folder"
                elif stat.S_ISREG(info.st_mode):
                    kind = "file"
                elif stat.S_ISLNK(info.st_mode):
                    kind = "symlink"
                else:
                    kind = "special"
                entries.append(Entry(child.name, kind, info.st_size))
        return sorted(entries, key=lambda entry: (
            entry.kind != "folder", entry.name.casefold(), entry.name,
        ))

    def open_file(self, path):
        parts = path_parts(path)
        if not parts:
            raise FileNotFoundError(path)
        name = parts[-1]
        with self.directory("/".join(parts[:-1])) as directory:
            info = os.stat(name, dir_fd=directory, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode):
                raise FileNotFoundError(path)
            descriptor = os.open(
                name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory,
            )
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode):
                raise FileNotFoundError(path)
            return os.fdopen(descriptor, "rb"), info
        except BaseException:
            os.close(descriptor)
            raise

    def save_upload(self, directory, filename, source):
        if (
            not filename or "/" in filename or "\\" in filename or filename in {".", ".."}
            or any(ord(char) < 32 or ord(char) == 127 for char in filename)
            or filename.startswith(UPLOAD_PREFIX)
        ):
            raise ValueError("Choose a filename without path components or control characters.")

        temporary = UPLOAD_PREFIX + secrets.token_hex(16)
        descriptor = os.open(
            temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory,
        )
        try:
            with os.fdopen(descriptor, "wb") as target:
                shutil.copyfileobj(source, target, length=64 * 1024)
            os.link(temporary, filename, src_dir_fd=directory, dst_dir_fd=directory,
                    follow_symlinks=False)
        finally:
            os.unlink(temporary, dir_fd=directory)
