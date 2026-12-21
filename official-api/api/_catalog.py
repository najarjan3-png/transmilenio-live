"""Read a versioned, generated official catalog from the public data branch."""
import gzip
from functools import lru_cache
import json
import os
from pathlib import Path
import re
from threading import Lock
import time
from urllib.request import urlopen

BASE = "https://raw.githubusercontent.com/najarjan3-png/transmilenio-live/official-gtfs-data/"
_manifest = None
_checked = 0.0
_lock = Lock()


class CatalogUnavailable(Exception):
    pass


def read(relative, maximum):
    local = os.environ.get("TRANSIT_CATALOG_DIRECTORY")
    try:
        if local:
            file = (Path(local) / relative).open("rb")
        else:
            file = urlopen(BASE + relative, timeout=6)
        with file:
            body = file.read(maximum + 1)
        if len(body) > maximum:
            raise ValueError("Catalog file exceeds size limit")
        if relative.endswith(".gz"):
            from io import BytesIO
            with gzip.GzipFile(fileobj=BytesIO(body)) as archive:
                body = archive.read(64 * 1024 * 1024 + 1)
            if len(body) > 64 * 1024 * 1024:
                raise ValueError("Catalog expands beyond limit")
        return json.loads(body)
    except (OSError, ValueError, EOFError) as exc:
        raise CatalogUnavailable("Official catalog could not be read") from exc


def manifest():
    global _manifest, _checked
    with _lock:
        if _manifest is not None and time.monotonic() - _checked < 240:
            return _manifest
        data = read("manifest.json", 2 * 1024 * 1024)
        if not re.fullmatch(r"v1-(?:[0-9]+|local)", data.get("version", "")) or not data.get("routes"):
            raise CatalogUnavailable("Invalid catalog manifest")
        _manifest = data
        _checked = time.monotonic()
        return data


@lru_cache(maxsize=24)
def route_shard(version, file):
    if not re.fullmatch(r"[0-9a-f]{24}\.json\.gz", file):
        raise CatalogUnavailable("Invalid route shard")
    return read(f"{version}/{file}", 12 * 1024 * 1024)


def static_route(route_id):
    data = manifest()
    return route_shard(data["version"], data["files"][route_id])


@lru_cache(maxsize=2)
def static_network(version):
    return read(f"{version}/network.json.gz", 16 * 1024 * 1024)

