import asyncio
import logging
import os
import sys
from pathlib import Path


def main():
    root = Path(__file__).resolve().parent
    os.environ.setdefault('DIFFBOT_ROOT', str(root))
    sys.path.insert(0, str(root / 'qq_official'))
    from standalone_diffbot import main as run_monitor

    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    asyncio.run(run_monitor())


if __name__ == '__main__':
    main()
