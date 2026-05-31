import json
import zipfile
import typer
from pathlib import Path
from typing import Optional
from database import get_db, init_db
from utils import load_config, save_config, parse_mod_info

def scan(path: Optional[str]):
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

def list_active():
    """List all active mods with their details and dependencies."""
    conn = get_db()
    cursor = conn.cursor()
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
