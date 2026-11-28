"""Start the ML Adaptive SuperTrend bot. Settings come from environment variables (see .env.example)."""
import argparse
import logging
import os

from ml_ast.live import Bot, Config


def load_dotenv(path):
    if not os.path.exists(path):
        return
    for line in open(path):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            v = v.split(" #", 1)[0].split("\t#", 1)[0]  # drop inline comments
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", default=".env")
    ap.add_argument("--once", action="store_true", help="process the latest closed candle and exit")
    a = ap.parse_args()
    load_dotenv(a.env)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    bot = Bot(Config.from_env())
    bot.step() if a.once else bot.run_forever()
