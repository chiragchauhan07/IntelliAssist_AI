from collections.abc import Iterator
from io import BytesIO
from pathlib import PureWindowsPath
from stat import S_ISLNK
from zipfile import ZipFile, is_zipfile

MAX_FILE_SIZE = 10 * 1024 * 1024
MAX_UNPACKED = 25 * 1024 * 1024


def expand(filename: str, data: bytes) -> Iterator[tuple[str, bytes | str]]:
    if len(data) > MAX_FILE_SIZE:
        yield filename, "File must be 10 MB or smaller."
        return
    if not filename.lower().endswith(".zip"):
        yield filename, data
        return
    try:
        with ZipFile(BytesIO(data)) as archive:
            entries = [entry for entry in archive.infolist() if not entry.is_dir()]
            if not entries:
                yield filename, "The ZIP contains no files."
                return
            if len(entries) > 5 or sum(e.file_size for e in entries) > MAX_UNPACKED:
                yield (
                    filename,
                    "ZIP limit is 5 files and 25 MB unpacked. Split the archive.",
                )
                return
            for entry in entries:
                path = PureWindowsPath(entry.filename)
                if (
                    path.anchor
                    or ".." in path.parts
                    or S_ISLNK(entry.external_attr >> 16)
                ):
                    yield (
                        entry.filename,
                        "Unsafe ZIP entry. Remove links and unsafe paths.",
                    )
                    continue
                if entry.file_size > MAX_FILE_SIZE:
                    yield path.name, "File must be 10 MB or smaller."
                    continue
                try:
                    content = archive.read(entry)
                except Exception:
                    yield (
                        path.name,
                        "Cannot read ZIP entry. Check for encryption or corruption.",
                    )
                    continue
                ext = path.suffix.lower()
                if ext == ".zip" or (
                    ext not in {".docx", ".pptx", ".xlsx"}
                    and is_zipfile(BytesIO(content))
                ):
                    yield path.name, "Nested archives are not supported."
                else:
                    yield path.name, content
    except Exception:
        yield filename, "Cannot read ZIP. Upload a valid archive."
