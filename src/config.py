import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
VOIDAI_API_KEY = os.getenv("VOIDAI_API_KEY")
VOIDAI_MODEL = os.getenv("VOIDAI_MODEL", "gpt-4o-mini")
DATABASE_PATH = os.getenv("DATABASE_PATH", "db.sqlite3")
INACTIVE_TIME_SEC = int(os.getenv("INACTIVE_TIME_SEC", 30))
COUNT_NEW_MSG = int(os.getenv("COUNT_NEW_MSG", 5))

if not BOT_TOKEN or not VOIDAI_API_KEY:
    raise ValueError("BOT_TOKEN and VOIDAI_API_KEY must be set in the .env file")
