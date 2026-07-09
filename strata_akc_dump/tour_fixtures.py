"""Locate and extract the Encarta Acropolis 3DVT tour inner files."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Iterator

from .lit import EitFile

TOUR_7015_DIR = Path("~/Downloads/encarta/CONTENT/WORLD/7015").expanduser()


def _ext(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def iter_tour_files(container_path) -> Iterator[tuple[str, bytes]]:
    eit = EitFile(str(container_path))
    for name in eit.entries:
        # Skip the container's internal control streams (::DataSpace/...).
        if name.startswith("::") or name.startswith("/::"):
            continue
        yield name, eit.get_file(name)


def inventory(dir_path=TOUR_7015_DIR) -> dict:
    dir_path = Path(dir_path)
    out: dict[str, dict] = {}
    for eit_path in sorted(dir_path.glob("*.EIT")):
        eit = EitFile(str(eit_path))
        for name in eit.entries:
            if name.startswith("::") or name.startswith("/::"):
                continue
            if name in out:
                print(f"[tour] duplicate inner name {name!r} in {eit_path.name}", file=sys.stderr)
                continue
            _, _, size = eit.entries[name]
            out[name] = {"container": str(eit_path), "size": size, "ext": _ext(name)}
    return out
