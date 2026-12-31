"""Prepare a new research directory of public data. Does not touch the live DB."""
import argparse
import asyncio
import hashlib
import io
import zipfile
from datetime import date, timedelta
from pathlib import Path

import httpx

from . import config, history


async def download_day(client, folder, day):
    name = f"BTCUSDT-1m-{day}"
    url = "https://data.binance.vision/data/spot/daily/klines/BTCUSDT/1m/" + name + ".zip"
    archive, checksum = await asyncio.gather(client.get(url), client.get(url+".CHECKSUM"))
    archive.raise_for_status()
    checksum.raise_for_status()
    if hashlib.sha256(archive.content).hexdigest() != checksum.text.split()[0]:
        raise ValueError(f"Checksum mismatch on {day}")
    with zipfile.ZipFile(io.BytesIO(archive.content)) as z:
        if z.getinfo(name+".csv").file_size > 2_000_000:
            raise ValueError("Unexpected daily file size")
        raw = z.read(name+".csv")
    with (folder / f"{day}.csv").open("xb") as f:
        f.write(raw)


async def prepare(folder, end):
    if config.COIN != "btc" or config.SERIES != "KXBTC15M":
        raise ValueError("Use the BTC environment")
    folder.mkdir(parents=True, exist_ok=False)
    async with httpx.AsyncClient(timeout=30) as client:
        for i in range(49, 0, -1):
            await download_day(client, folder, end - timedelta(days=i))
    until = (end-date(1970, 1, 1)).days * 86400
    await history.run(49.01, db_path=folder / "research.db", now=until+1)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--folder", type=Path, required=True)
    ap.add_argument("--end", type=date.fromisoformat, required=True)
    args = ap.parse_args()
    asyncio.run(prepare(args.folder, args.end))
