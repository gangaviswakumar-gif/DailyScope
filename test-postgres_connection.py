
import os
import re
from pathlib import Path
from dotenv import load_dotenv

env_path = Path(__file__).with_name(".env")

load_dotenv(env_path, override=True)

url = os.getenv("DATABASE_URL")

print("========== CONNECTION CHECK ==========")
print("Environment file exists:", env_path.exists())
print("DATABASE_URL found:", bool(url))

if not url:
    exit()

pattern = (
    r"^postgresql://([^:]+):(.*)@"
    r"([^/:]+):(\d+)/([^?]+)"
)

match = re.match(pattern, url)

if not match:
    print("Connection URL format appears incorrect.")
    exit()

username, password, host, port, database = match.groups()

print("Username:", username)
print("Host:", host)
print("Port:", port)
print("Database:", database)
print("Password present:", bool(password))
print("Password length:", len(password))
print("Contains unencoded special characters:",
      bool(re.search(r"[@#/\[\] ]", password)))
print("Contains placeholder:",
      "YOUR-PASSWORD" in password.upper())
