import sqlite3
import requests
import typer
import json
import os
import zipfile
import re
from typing import List, Optional, Any, Dict
from datetime import datetime
from pathlib import Path

app = typer.Typer()

DB_PATH = "mods.db"
API_URL = "https://mods.vintagestory.at/api/mods"
CONFIG_PATH = "config.json"

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def load_config():
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r") as f:
            return json.load(f)
    return {}

def save_config(config):
    with open(CONFIG_PATH, "w") as f:
        json.dump(config, f, indent=2)

def clean_json_text(text: str) -> str:
    """Removes trailing commas from JSON strings."""
    # This regex looks for a comma followed by any amount of whitespace and then a closing brace or bracket
    return re.sub(r',\s*([\]}])', r'\1', text)

class CaseInsensitiveDict(dict):
    """A dictionary that allows case-insensitive key access."""
    def __init__(self, data: Dict[str, Any]):
        super().__init__(data)
        self._lower_map = {k.lower(): k for k in data.keys()}

    def get(self, key: str, default: Any = None) -> Any:
        original_key = self._lower_map.get(key.lower())
        if original_key:
            return super().get(original_key)
        return default

def parse_mod_info(text: str) -> Optional[CaseInsensitiveDict]:
    """Parses mod info text, handling BOM, trailing commas, and case-insensitivity."""
    try:
        cleaned = clean_json_text(text)
        data = json.loads(cleaned)
        return CaseInsensitiveDict(data)
    except Exception as e:
        raise ValueError(f"JSON parse error: {e}")

def init_db(conn: sqlite3.Connection):
    cursor = conn.cursor()
    
    # Enable foreign keys
    cursor.execute("PRAGMA foreign_keys = ON;")
    
    # Main mods table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS mods (
        modid INTEGER PRIMARY KEY,
        assetid INTEGER,
        downloads INTEGER,
        follows INTEGER,
        trendingpoints INTEGER,
        comments INTEGER,
        name TEXT,
        summary TEXT,
        author TEXT,
        urlalias TEXT,
        side TEXT,
        type TEXT,
        logo TEXT,
        lastreleased DATETIME
    );
    """)
    
    # modidstrs table (1-to-many)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS mod_idstrs (
        modid INTEGER,
        modidstr TEXT,
        PRIMARY KEY (modid, modidstr),
        FOREIGN KEY (modid) REFERENCES mods (modid) ON DELETE CASCADE
    );
    """)
    
    # tags table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS tags (
        tagid INTEGER PRIMARY KEY AUTOINCREMENT,
        tag TEXT UNIQUE
    );
    """)
    
    # mod_tags table (many-to-many)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS mod_tags (
        modid INTEGER,
        tagid INTEGER,
        PRIMARY KEY (modid, tagid),
        FOREIGN KEY (modid) REFERENCES mods (modid) ON DELETE CASCADE,
        FOREIGN KEY (tagid) REFERENCES tags (tagid) ON DELETE CASCADE
    );
    """)
    
    # FTS5 table for searching
    cursor.execute("""
    CREATE VIRTUAL TABLE IF NOT EXISTS mods_fts USING fts5(
        modid UNINDEXED,
        name,
        summary,
        content='mods',
        content_rowid='modid'
    );
    """)

    # active_mods table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS active_mods (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        modid TEXT,
        version TEXT,
        name TEXT,
        description TEXT,
        type TEXT,
        authors TEXT,
        file_path TEXT
    );
    """)

    # active_mod_dependencies table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS active_mod_dependencies (
        active_mod_id INTEGER,
        dependency_modid TEXT,
        dependency_version TEXT,
        FOREIGN KEY (active_mod_id) REFERENCES active_mods (id) ON DELETE CASCADE
    );
    """)
    
    # Triggers to keep FTS in sync
    cursor.execute("""
    CREATE TRIGGER IF NOT EXISTS mods_ai AFTER INSERT ON mods BEGIN
      INSERT INTO mods_fts(rowid, name, summary) VALUES (new.modid, new.name, new.summary);
    END;
    """)
    cursor.execute("""
    CREATE TRIGGER IF NOT EXISTS mods_ad AFTER DELETE ON mods BEGIN
      INSERT INTO mods_fts(mods_fts, rowid, name, summary) VALUES('delete', old.modid, old.name, old.summary);
    END;
    """)
    cursor.execute("""
    CREATE TRIGGER IF NOT EXISTS mods_au AFTER UPDATE ON mods BEGIN
      INSERT INTO mods_fts(mods_fts, rowid, name, summary) VALUES('delete', old.modid, old.name, old.summary);
      INSERT INTO mods_fts(rowid, name, summary) VALUES (new.modid, new.name, new.summary);
    END;
    """)

    # Indexes
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_mods_author ON mods(author);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_mods_name ON mods(name);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_mods_lastreleased ON mods(lastreleased);")
    
    conn.commit()

def fetch_mods():
    typer.echo(f"Fetching mods from {API_URL}...")
    response = requests.get(API_URL)
    response.raise_for_status()
    return response.json()

@app.command()
def fetch():
    """Fetch mods from the API and save them to the database."""
    data = fetch_mods()
    mods = data.get("mods", [])
    
    if not mods:
        typer.echo("No mods found in the API response.")
        return

    conn = get_db()
    try:
        init_db(conn)
        cursor = conn.cursor()
        
        typer.echo(f"Processing {len(mods)} mods...")
        
        # We'll use a transaction for efficiency
        for mod in mods:
            # Insert or replace mod data
            cursor.execute("""
            INSERT OR REPLACE INTO mods (
                modid, assetid, downloads, follows, trendingpoints, 
                comments, name, summary, author, urlalias, side, 
                type, logo, lastreleased
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                mod.get("modid"),
                mod.get("assetid"),
                mod.get("downloads"),
                mod.get("follows"),
                mod.get("trendingpoints"),
                mod.get("comments"),
                mod.get("name"),
                mod.get("summary"),
                mod.get("author"),
                mod.get("urlalias"),
                mod.get("side"),
                mod.get("type"),
                mod.get("logo"),
                mod.get("lastreleased")
            ))
            
            # Insert modidstrs
            modid = mod.get("modid")
            modidstrs = mod.get("modidstrs", [])
            if isinstance(modidstrs, list):
                # Clean up existing ones for this mod to avoid duplicates/stale data if updated
                cursor.execute("DELETE FROM mod_idstrs WHERE modid = ?", (modid,))
                for s in modidstrs:
                    cursor.execute("INSERT INTO mod_idstrs (modid, modidstr) VALUES (?, ?)", (modid, s))
            
            # Handle tags
            tags = mod.get("tags", [])
            if isinstance(tags, list):
                # Clean up existing tag mappings for this mod
                cursor.execute("DELETE FROM mod_tags WHERE modid = ?", (modid,))
                for tag_name in tags:
                    if not tag_name: continue
                    # Insert tag if not exists
                    cursor.execute("INSERT OR IGNORE INTO tags (tag) VALUES (?)", (tag_name,))
                    # Get tagid
                    cursor.execute("SELECT tagid FROM tags WHERE tag = ?", (tag_name,))
                    row = cursor.fetchone()
                    if row:
                        tagid = row[0]
                        # Map mod to tag
                        cursor.execute("INSERT INTO mod_tags (modid, tagid) VALUES (?, ?)", (modid, tagid))
                    
        conn.commit()
        typer.echo("Successfully updated the database.")
        
    finally:
        conn.close()

@app.command()
def scan(path: Optional[str] = typer.Argument(None, help="Path to the server mods folder")):
    """Scan a folder for installed mods and update the active_mods table."""
    config = load_config()
    if path:
        config["mods_path"] = path
        save_config(config)
    else:
        path = config.get("mods_path")
        if not path:
            typer.echo("Error: No path provided and no path saved in config.json")
            raise typer.Exit(code=1)

    mods_dir = Path(path)
    if not mods_dir.is_dir():
        typer.echo(f"Error: {path} is not a directory.")
        raise typer.Exit(code=1)

    conn = get_db()
    init_db(conn)
    cursor = conn.cursor()
    
    # Clear active_mods for a fresh scan
    cursor.execute("DELETE FROM active_mod_dependencies")
    cursor.execute("DELETE FROM active_mods")
    
    typer.echo(f"Scanning {path}...")
    
    found_count = 0
    for item in mods_dir.iterdir():
        mod_info = None
        if item.is_dir():
            for filename in ["modinfo.json", "mod.json"]:
                info_file = item / filename
                if info_file.exists():
                    try:
                        with open(info_file, "r", encoding="utf-8-sig") as f:
                            content = f.read()
                            mod_info = parse_mod_info(content)
                        break
                    except Exception as e:
                        typer.echo(f"Error reading {info_file}: {e}")
            if not mod_info:
                typer.echo(f"Warning: No modinfo.json found in folder {item.name}")
        
        elif item.is_file() and item.suffix == ".zip":
            try:
                with zipfile.ZipFile(item, 'r') as z:
                    for filename in ["modinfo.json", "mod.json"]:
                        if filename in z.namelist():
                            with z.open(filename) as f:
                                content = f.read().decode("utf-8-sig")
                                mod_info = parse_mod_info(content)
                            break
                if not mod_info:
                    typer.echo(f"Warning: No modinfo.json found in zip {item.name}")
            except Exception as e:
                typer.echo(f"Error reading zip {item.name}: {e}")

        if mod_info:
            modid = mod_info.get("modid")
            version = mod_info.get("version")
            name = mod_info.get("name")
            description = mod_info.get("description")
            mtype = mod_info.get("type")
            authors = mod_info.get("authors", [])
            if isinstance(authors, list):
                authors = ", ".join(authors)
            
            cursor.execute("""
                INSERT INTO active_mods (modid, version, name, description, type, authors, file_path)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (modid, version, name, description, mtype, authors, str(item)))
            
            active_mod_id = cursor.lastrowid
            
            dependencies = mod_info.get("dependencies", {})
            if isinstance(dependencies, dict):
                for dep_id, dep_ver in dependencies.items():
                    # Replace empty version with '*'
                    if not dep_ver or str(dep_ver).strip() == "":
                        dep_ver = "*"
                    cursor.execute("""
                        INSERT INTO active_mod_dependencies (active_mod_id, dependency_modid, dependency_version)
                        VALUES (?, ?, ?)
                    """, (active_mod_id, dep_id, dep_ver))
            
            found_count += 1

    conn.commit()
    conn.close()
    typer.echo(f"Finished scan. Found {found_count} mods.")

@app.command()
def list_active():
    """List all active mods with their details and dependencies."""
    conn = get_db()
    cursor = conn.cursor()
    
    # Query to join active_mods with mods via mod_idstrs
    cursor.execute("""
        SELECT 
            am.id as active_id,
            am.modid as am_modidstr,
            am.version as am_version,
            m.modid as m_modid,
            m.name as m_name,
            m.author as m_author
        FROM active_mods am
        LEFT JOIN mod_idstrs mi ON am.modid = mi.modidstr
        LEFT JOIN mods m ON mi.modid = m.modid
        ORDER BY m.name, am.modid
    """)
    
    active_mods = cursor.fetchall()
    
    if not active_mods:
        typer.echo("No active mods found. Run 'scan' first.")
        conn.close()
        return

    for mod in active_mods:
        mod_id = mod['m_modid'] if mod['m_modid'] else "???"
        name = mod['m_name'] if mod['m_name'] else mod['am_modidstr']
        author = mod['m_author'] if mod['m_author'] else "Unknown"
        version = mod['am_version']
        
        typer.echo(f"[{mod_id}] {name} by {author} (v{version})")
        
        # Fetch dependencies
        cursor.execute("""
            SELECT dependency_modid, dependency_version 
            FROM active_mod_dependencies 
            WHERE active_mod_id = ?
        """, (mod['active_id'],))
        
        deps = cursor.fetchall()
        if deps:
            for dep in deps:
                typer.echo(f"  - Depends on: {dep['dependency_modid']} ({dep['dependency_version']})")
        else:
            typer.echo("  - No dependencies")
        typer.echo("")
        
    conn.close()

@app.command()
def search(query: str):
    """Search for mods using full-text search on name and summary."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT mods.modid, mods.name, mods.author 
        FROM mods_fts 
        JOIN mods ON mods.modid = mods_fts.rowid 
        WHERE mods_fts MATCH ? 
        ORDER BY rank 
        LIMIT 20
    """, (query,))
    
    rows = cursor.fetchall()
    if not rows:
        typer.echo(f"No results found for '{query}'.")
    else:
        typer.echo(f"Search results for '{query}':")
        for row in rows:
            typer.echo(f"[{row['modid']}] {row['name']} by {row['author']}")
    conn.close()

@app.command()
def tag(tag_name: str):
    """List mods associated with a specific tag."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT m.modid, m.name, m.author 
        FROM mods m
        JOIN mod_tags mt ON m.modid = mt.modid
        JOIN tags t ON mt.tagid = t.tagid
        WHERE t.tag LIKE ?
        ORDER BY m.name
    """, (tag_name,))
    
    rows = cursor.fetchall()
    if not rows:
        typer.echo(f"No mods found with tag '{tag_name}'.")
    else:
        typer.echo(f"Mods tagged with '{tag_name}':")
        for row in rows:
            typer.echo(f"[{row['modid']}] {row['name']} by {row['author']}")
    conn.close()

@app.command()
def lookup(
    id: Optional[int] = typer.Option(None, "--id", help="Lookup modidstrs for this modid"),
    name: Optional[str] = typer.Option(None, "--name", help="Lookup modid for this modidstr")
):
    """Resolve modid from modidstr or vice-versa."""
    conn = get_db()
    cursor = conn.cursor()
    
    if id is not None:
        cursor.execute("SELECT modidstr FROM mod_idstrs WHERE modid = ?", (id,))
        rows = cursor.fetchall()
        if not rows:
            typer.echo(f"No modidstrs found for modid {id}.")
        else:
            names = [row['modidstr'] for row in rows]
            typer.echo(f"modidstrs for {id}: {', '.join(names)}")
            
    elif name is not None:
        cursor.execute("SELECT modid FROM mod_idstrs WHERE modidstr = ?", (name,))
        row = cursor.fetchone()
        if not row:
            # Try searching the mods table by urlalias if not found in modidstrs
            cursor.execute("SELECT modid FROM mods WHERE urlalias = ?", (name,))
            row = cursor.fetchone()
            
        if not row:
            typer.echo(f"No modid found for '{name}'.")
        else:
            typer.echo(f"modid for '{name}': {row['modid']}")
    else:
        typer.echo("Please provide either --id or --name.")
        
    conn.close()

@app.command()
def stats():
    """Show some statistics about the stored mods."""
    conn = get_db()
    cursor = conn.cursor()
    
    cursor.execute("SELECT COUNT(*) FROM mods")
    mod_count = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(*) FROM tags")
    tag_count = cursor.fetchone()[0]
    
    cursor.execute("SELECT author, COUNT(*) as count FROM mods GROUP BY author ORDER BY count DESC LIMIT 5")
    top_authors = cursor.fetchall()
    
    cursor.execute("SELECT COUNT(*) FROM active_mods")
    active_count = cursor.fetchone()[0]
    
    typer.echo(f"Total Database Mods: {mod_count}")
    typer.echo(f"Total Unique Tags: {tag_count}")
    typer.echo(f"Total Active (Server) Mods: {active_count}")
    typer.echo("\nTop Authors (in DB):")
    for author, count in top_authors:
        typer.echo(f"  {author}: {count} mods")
        
    conn.close()

if __name__ == "__main__":
    app()
