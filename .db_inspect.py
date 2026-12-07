from pathlib import Path
from urllib.parse import quote

from sqlalchemy import create_engine, text


values = {}
for line in Path(".env").read_text().splitlines():
    if line.strip() and not line.lstrip().startswith("#") and "=" in line:
        key, value = line.split("=", 1)
        values[key] = value

url = (
    f"postgresql+psycopg://{quote(values['POSTGRES_USER'])}:"
    f"{quote(values['POSTGRES_PASSWORD'])}@127.0.0.1:5432/{values['POSTGRES_DB']}"
)
engine = create_engine(url)
with engine.connect() as connection:
    print(connection.execute(text("select current_database(), current_user")).one())
    for row in connection.execute(
        text(
            "select schemaname || '.' || tablename, n_live_tup "
            "from pg_stat_user_tables order by 1"
        )
    ):
        print(f"{row[0]}\t{row[1]}")
