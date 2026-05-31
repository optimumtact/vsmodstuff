import requests
import typer
from typing import Optional
from database import get_db, init_db

API_URL = "https://mods.vintagestory.at/api/mods"

def fetch_mods_api():
    typer.echo(f"Fetching mods from {API_URL}...")
    response = requests.get(API_URL)
    response.raise_for_status()
    return response.json()

def fetch():
    """Fetch mods from the API and save them to the database."""
    data = fetch_mods_api()
    mods = data.get("mods", [])
    
    if not mods:
        typer.echo("No mods found in the API response.")
        return

    conn = get_db()
    try:
        init_db(conn)
        cursor = conn.cursor()
        
        typer.echo(f"Processing {len(mods)} mods...")
        
        for mod in mods:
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
            
            modid = mod.get("modid")
            modidstrs = mod.get("modidstrs", [])
            if isinstance(modidstrs, list):
                cursor.execute("DELETE FROM mod_idstrs WHERE modid = ?", (modid,))
                for s in modidstrs:
                    cursor.execute("INSERT INTO mod_idstrs (modid, modidstr) VALUES (?, ?)", (modid, s))
            
            tags = mod.get("tags", [])
            if isinstance(tags, list):
                cursor.execute("DELETE FROM mod_tags WHERE modid = ?", (modid,))
                for tag_name in tags:
                    if not tag_name: continue
                    cursor.execute("INSERT OR IGNORE INTO tags (tag) VALUES (?)", (tag_name,))
                    cursor.execute("SELECT tagid FROM tags WHERE tag = ?", (tag_name,))
                    row = cursor.fetchone()
                    if row:
                        tagid = row[0]
                        cursor.execute("INSERT INTO mod_tags (modid, tagid) VALUES (?, ?)", (modid, tagid))
                    
        conn.commit()
        typer.echo("Successfully updated the database.")
    finally:
        conn.close()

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

def lookup(id: Optional[int], name: Optional[str]):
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
            cursor.execute("SELECT modid FROM mods WHERE urlalias = ?", (name,))
            row = cursor.fetchone()
            
        if not row:
            typer.echo(f"No modid found for '{name}'.")
        else:
            typer.echo(f"modid for '{name}': {row['modid']}")
    else:
        typer.echo("Please provide either --id or --name.")
    conn.close()
