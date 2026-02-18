import os, sqlite3

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "mission.db")
SCHEMA_PATH = os.path.join(BASE_DIR, "schema.sql")

def main():
    os.makedirs(BASE_DIR, exist_ok=True)
    with open(SCHEMA_PATH, "r") as f:
        schema = f.read()

    conn = sqlite3.connect(DB_PATH)
    try:
        conn.executescript(schema)
        conn.commit()
        print(f"✅ DB ready: {DB_PATH}")
    finally:
        conn.close()

if __name__ == "__main__":
    main()
