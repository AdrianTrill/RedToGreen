import io
import tarfile
from collections.abc import Mapping

from redtogreen.sandbox import Sources


def sources_of(files: Mapping[str, str]) -> Sources:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, text in files.items():
            content = text.encode()
            entry = tarfile.TarInfo(name)
            entry.size = len(content)
            archive.addfile(entry, io.BytesIO(content))
    return Sources(files=buffer.getvalue())
