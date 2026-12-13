"""Command line: `glidersearch harvest` and `glidersearch serve`."""

from __future__ import annotations

import argparse
import asyncio
import logging
import time
from pathlib import Path

from .config import get_settings
from .db import Store
from .harvest import harvest
from .nvs import FileVocab, NVSClient
from .source import FileSource, HttpSource


async def _harvest(fixture_dir: str | None) -> None:
    s = get_settings()
    source = FileSource(fixture_dir) if fixture_dir else HttpSource(s.meta_api_base)
    nvs_file = Path(fixture_dir, "nvs_broader.json") if fixture_dir else None
    terms_file = Path(fixture_dir, "nvs_terms.json") if fixture_dir else None
    instr_file = Path(fixture_dir, "nvs_instruments.json") if fixture_dir else None
    vocab = (FileVocab(nvs_file, terms_file if terms_file and terms_file.exists() else None,
                       instr_file if instr_file and instr_file.exists() else None)
             if nvs_file and nvs_file.exists() else NVSClient(s.nvs_sparql_url))
    store = Store(s.database_url)
    await store.open()
    try:
        t0 = time.perf_counter()
        result = await harvest(source, vocab)
        deployments = result.deployments
        version = await store.replace_all(result)
        with_region = sum(1 for d in deployments if d.region_key)
        with_params = sum(1 for d in deployments if d.parameters)
        print(f"indexed {len(deployments)} deployments in {time.perf_counter() - t0:.1f}s "
              f"(region found: {with_region}, parameters listed: {with_params}); "
              f"{len(result.group_labels)} parameter groups from {result.vocab_source}, "
              f"{len(result.terms)} search terms; version {version}")
    finally:
        await source.aclose()
        await vocab.aclose()
        await store.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    p = argparse.ArgumentParser(prog="glidersearch")
    sub = p.add_subparsers(dest="cmd", required=True)
    h = sub.add_parser("harvest", help="refresh the metadata index")
    h.add_argument("--fixtures", help="read a saved snapshot directory instead of the live API")
    sv = sub.add_parser("serve", help="run the API")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)
    args = p.parse_args()

    if args.cmd == "harvest":
        asyncio.run(_harvest(args.fixtures or get_settings().fixture_dir))
    else:
        import uvicorn

        uvicorn.run("glidersearch.api:create_app", factory=True, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
