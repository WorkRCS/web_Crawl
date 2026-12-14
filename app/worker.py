import asyncio
import logging

from app.crawler import CrawlerWorker


async def _run() -> None:
    async with CrawlerWorker() as worker:
        await worker.run_forever()


def main() -> None:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        logging.getLogger("webcrawl.worker").info("Worker stopped")


if __name__ == "__main__":
    main()
