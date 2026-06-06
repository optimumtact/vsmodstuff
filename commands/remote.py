import requests
import typer
from typing import Optional
from database import get_db, init_db

API_URL = "https://mods.vintagestory.at/api/mods"
DETAIL_API_URL = "https://mods.vintagestory.at/api/mod"

def fetch_mods_api():
    typer.echo(f"Fetching mods from {API_URL}...")
    response = requests.get(API_URL)
    response.raise_for_status()
    return response.json()


def fetch_mod_detail_api(modid: int):
    """Fetch detailed metadata for one mod from /api/mod/{modid}."""
    response = requests.get(f"{DETAIL_API_URL}/{modid}", timeout=20)
    response.raise_for_status()
    data = response.json()
    return data.get("mod", {})


def upsert_mod_detail_cache(conn, modid: int, mod_detail: dict, status: str = "ok", error: Optional[str] = None):
    """Persist detailed release/tag metadata and cache status for a mod."""
    cursor = conn.cursor()

    # Replace per-mod release/tag data to avoid stale entries.
    cursor.execute(
        "DELETE FROM release_game_versions WHERE releaseid IN (SELECT releaseid FROM mod_releases WHERE modid = ?)",
        (modid,),
    )
    cursor.execute("DELETE FROM mod_releases WHERE modid = ?", (modid,))

    if status == "ok":
        releases = mod_detail.get("releases", [])
        if isinstance(releases, list):
            for release in releases:
                if not isinstance(release, dict):
                    continue

                release_id = release.get("releaseid")
                if release_id is None:
                    continue

                cursor.execute(
                    """
                    INSERT OR REPLACE INTO mod_releases (
                        releaseid, modid, modversion, created, downloads, filename, changelog
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        release_id,
                        modid,
                        release.get("modversion"),
                        release.get("created"),
                        release.get("downloads"),
                        release.get("filename"),
                        release.get("changelog"),
                    ),
                )

                tags = release.get("tags", [])
                if isinstance(tags, list):
                    for tag in tags:
                        if not tag:
                            continue
                        cursor.execute(
                            "INSERT OR IGNORE INTO release_game_versions (releaseid, game_version_tag) VALUES (?, ?)",
                            (release_id, str(tag)),
                        )

    cursor.execute(
        """
        INSERT OR REPLACE INTO mod_details_cache (modid, fetched_at, status, error)
        VALUES (?, CURRENT_TIMESTAMP, ?, ?)
        """,
        (modid, status, error),
    )


def ensure_mod_detail_cached(conn, modid: int, refresh_cache: bool = False):
    """
    Ensure detailed metadata for modid is cached.
    Returns (status, error_message, fetched_now).
    """
    cursor = conn.cursor()
    cursor.execute("SELECT status FROM mod_details_cache WHERE modid = ?", (modid,))
    cache_row = cursor.fetchone()

    should_fetch = refresh_cache or cache_row is None or cache_row["status"] != "ok"
    if not should_fetch:
        return "ok", None, False

    try:
        mod_detail = fetch_mod_detail_api(modid)
        upsert_mod_detail_cache(conn, modid, mod_detail, status="ok", error=None)
        conn.commit()
        return "ok", None, True
    except Exception as exc:
        upsert_mod_detail_cache(conn, modid, {}, status="error", error=str(exc))
        conn.commit()
        return "error", str(exc), True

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
        invalidated_count = 0
        
        for mod in mods:
            modid = mod.get("modid")
            new_lastreleased = mod.get("lastreleased")

            cursor.execute("SELECT lastreleased FROM mods WHERE modid = ?", (modid,))
            existing = cursor.fetchone()
            old_lastreleased = existing["lastreleased"] if existing else None
            lastreleased_changed = existing is not None and old_lastreleased != new_lastreleased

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
                new_lastreleased
            ))
            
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

            if lastreleased_changed:
                # Invalidate detailed release cache if API indicates a new release timeline.
                cursor.execute(
                    "DELETE FROM release_game_versions WHERE releaseid IN (SELECT releaseid FROM mod_releases WHERE modid = ?)",
                    (modid,),
                )
                cursor.execute("DELETE FROM mod_releases WHERE modid = ?", (modid,))
                cursor.execute("DELETE FROM mod_details_cache WHERE modid = ?", (modid,))
                invalidated_count += 1
                    
        conn.commit()
        if invalidated_count:
            typer.echo(f"Invalidated detailed cache for {invalidated_count} mod(s) with changed lastreleased.")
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
