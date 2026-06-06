import json
import re
import zipfile
import typer
from pathlib import Path
from typing import Optional
from database import get_db, init_db
from utils import load_config, save_config, parse_mod_info
from commands.remote import ensure_mod_detail_cached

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


def upgrade_readiness(
    target_version: str,
    refresh_cache: bool = typer.Option(False, "--refresh-cache", help="Refetch detailed mod info for active mods."),
):
    """Check if active mods have releases compatible with a target Vintage Story version."""
    target_raw = target_version.strip()
    target = target_raw.lower()
    if not target:
        typer.echo("Error: target version cannot be empty.")
        raise typer.Exit(code=1)

    target_parts = [p for p in target.split(".") if p]
    wildcard_series_mode = len(target_parts) < 3

    def is_stable_series_match(tag_normalized: str):
        # If user asks for 1.22, treat it as 1.22.x (stable only in this matcher).
        if wildcard_series_mode:
            if not tag_normalized.startswith(f"{target}."):
                return False
            remainder = tag_normalized[len(target) + 1 :]
            if not remainder or not remainder[0].isdigit():
                return False
            return "-" not in remainder

        return tag_normalized == target

    def is_unstable_match(tag_normalized: str):
        if wildcard_series_mode:
            if not tag_normalized.startswith(f"{target}."):
                return False
            return "-rc." in tag_normalized or "-pre." in tag_normalized

        return tag_normalized.startswith(f"{target}-rc.") or tag_normalized.startswith(f"{target}-pre.")

    def pick_highest_game_version_tag(tags: list[str]):
        """Pick a single highest semantic game version tag for concise reporting."""
        best_tag = None
        best_key = None

        for tag in tags:
            cleaned = tag.strip().lower()
            match = re.match(r"^(\d+)\.(\d+)\.(\d+)(?:-(rc|pre)\.(\d+))?$", cleaned)
            if not match:
                continue

            major = int(match.group(1))
            minor = int(match.group(2))
            patch = int(match.group(3))
            stage = match.group(4)
            stage_num = int(match.group(5)) if match.group(5) else 0

            # Stable > rc > pre for same numeric version.
            stage_rank = 2 if stage is None else (1 if stage == "rc" else 0)
            key = (major, minor, patch, stage_rank, stage_num)

            if best_key is None or key > best_key:
                best_key = key
                best_tag = tag

        if best_tag is not None:
            return best_tag

        # Fallback for unexpected tags that don't follow semantic format.
        return tags[-1] if tags else None

    conn = get_db()
    init_db(conn)
    cursor = conn.cursor()

    cursor.execute(
        """
        SELECT modid, MAX(version) AS installed_version
        FROM active_mods
        WHERE modid IS NOT NULL AND TRIM(modid) <> ''
        GROUP BY modid
        ORDER BY modid
        """
    )
    active_rows = cursor.fetchall()

    if not active_rows:
        typer.echo("No active mods found. Run 'scan' first.")
        conn.close()
        return

    buckets = {
        "compatible": [],
        "compatible-rc": [],
        "unknown-no-tags": [],
        "incompatible": [],
        "unresolved": [],
    }

    fetched_count = 0

    for row in active_rows:
        active_modidstr = row["modid"]
        installed_version = row["installed_version"]

        cursor.execute(
            "SELECT modid FROM mod_idstrs WHERE LOWER(modidstr) = LOWER(?) ORDER BY modid LIMIT 1",
            (active_modidstr,),
        )
        modid_row = cursor.fetchone()

        if not modid_row:
            cursor.execute(
                "SELECT modid FROM mods WHERE LOWER(urlalias) = LOWER(?) ORDER BY modid LIMIT 1",
                (active_modidstr,),
            )
            modid_row = cursor.fetchone()

        if not modid_row:
            buckets["unresolved"].append(
                {
                    "active_modidstr": active_modidstr,
                    "installed_version": installed_version,
                    "reason": "not-found-in-fetched-api-data",
                }
            )
            continue

        modid = modid_row["modid"]

        cursor.execute("SELECT name FROM mods WHERE modid = ?", (modid,))
        mod_name_row = cursor.fetchone()
        mod_name = mod_name_row["name"] if mod_name_row and mod_name_row["name"] else active_modidstr

        status, error, fetched_now = ensure_mod_detail_cached(conn, modid, refresh_cache=refresh_cache)
        if fetched_now:
            fetched_count += 1

        if status != "ok":
            buckets["unresolved"].append(
                {
                    "active_modidstr": active_modidstr,
                    "installed_version": installed_version,
                    "modid": modid,
                    "mod_name": mod_name,
                    "reason": f"api-error: {error}",
                }
            )
            continue

        cursor.execute(
            """
            SELECT
                r.releaseid,
                r.modversion,
                r.created,
                GROUP_CONCAT(rgv.game_version_tag, '|') AS tags
            FROM mod_releases r
            LEFT JOIN release_game_versions rgv ON r.releaseid = rgv.releaseid
            WHERE r.modid = ?
            GROUP BY r.releaseid, r.modversion, r.created
            ORDER BY datetime(r.created) DESC, r.releaseid DESC
            """,
            (modid,),
        )
        releases = cursor.fetchall()

        if not releases:
            buckets["incompatible"].append(
                {
                    "active_modidstr": active_modidstr,
                    "installed_version": installed_version,
                    "modid": modid,
                    "mod_name": mod_name,
                    "reason": "no-releases-found",
                }
            )
            continue

        stable_match = None
        stable_match_tag = None
        rc_match = None
        rc_match_tag = None
        any_tag_present = False
        latest_release_tags = []

        for idx, release in enumerate(releases):
            tags_blob = release["tags"]
            tags = []
            if tags_blob:
                tags = [tag.strip() for tag in str(tags_blob).split("|") if tag.strip()]
            if idx == 0:
                latest_release_tags = tags
            if tags:
                any_tag_present = True

            tag_pairs = [(tag, tag.lower()) for tag in tags]

            if stable_match is None:
                for original_tag, normalized_tag in tag_pairs:
                    if normalized_tag == target:
                        stable_match = release
                        stable_match_tag = original_tag
                        break

            if stable_match is None:
                for original_tag, normalized_tag in tag_pairs:
                    if is_stable_series_match(normalized_tag):
                        stable_match = release
                        stable_match_tag = original_tag
                        break

            if rc_match is None:
                for original_tag, normalized_tag in tag_pairs:
                    if is_unstable_match(normalized_tag):
                        rc_match = release
                        rc_match_tag = original_tag
                        break

            if stable_match is not None and rc_match is not None:
                break

        base_payload = {
            "active_modidstr": active_modidstr,
            "installed_version": installed_version,
            "modid": modid,
            "mod_name": mod_name,
        }

        if stable_match is not None:
            payload = dict(base_payload)
            if wildcard_series_mode:
                payload["reason"] = f"matched-stable-series ({target_version}.x)"
            else:
                payload["reason"] = f"matched-stable-tag ({target_version})"
            payload["release_version"] = stable_match["modversion"]
            payload["claimed_game_version"] = stable_match_tag
            buckets["compatible"].append(payload)
        elif rc_match is not None:
            payload = dict(base_payload)
            if wildcard_series_mode:
                payload["reason"] = f"matched-unstable-series ({target_version}.x-rc/-pre)"
            else:
                payload["reason"] = f"matched-unstable-tag ({target_version}-rc/-pre)"
            payload["release_version"] = rc_match["modversion"]
            payload["claimed_game_version"] = rc_match_tag
            buckets["compatible-rc"].append(payload)
        elif not any_tag_present:
            payload = dict(base_payload)
            payload["reason"] = "no-version-tags-on-releases"
            payload["release_version"] = releases[0]["modversion"]
            buckets["unknown-no-tags"].append(payload)
        else:
            payload = dict(base_payload)
            payload["reason"] = f"no-release-tag-for-target ({target_version})"
            payload["release_version"] = releases[0]["modversion"]
            if latest_release_tags:
                payload["claimed_game_version"] = pick_highest_game_version_tag(latest_release_tags)
            buckets["incompatible"].append(payload)

    total = len(active_rows)
    typer.echo(f"Upgrade readiness for Vintage Story {target_version}")
    typer.echo(f"Checked active mods: {total}")
    typer.echo(f"Detailed API fetches this run: {fetched_count}")
    typer.echo("")

    def print_bucket(bucket_key: str, label: str):
        entries = buckets[bucket_key]
        typer.echo(f"{label}: {len(entries)}")
        for item in entries:
            modid = item.get("modid", "?")
            mod_name = item.get("mod_name", item["active_modidstr"])
            installed = item.get("installed_version") or "?"
            release_version = item.get("release_version")
            claimed_game_version = item.get("claimed_game_version")
            reason = item.get("reason", "")
            if release_version:
                if claimed_game_version:
                    typer.echo(
                        f"  - [{modid}] {mod_name} ({item['active_modidstr']}) installed={installed} bestRelease={release_version} claimedGameVersion={claimed_game_version} :: {reason}"
                    )
                else:
                    typer.echo(
                        f"  - [{modid}] {mod_name} ({item['active_modidstr']}) installed={installed} bestRelease={release_version} :: {reason}"
                    )
            else:
                typer.echo(
                    f"  - [{modid}] {mod_name} ({item['active_modidstr']}) installed={installed} :: {reason}"
                )
        typer.echo("")

    print_bucket("compatible", "Compatible")
    print_bucket("compatible-rc", "Compatible (unstable RC/PRE)")
    print_bucket("unknown-no-tags", "Compatible (uncertain, no tags)")
    print_bucket("incompatible", "Incompatible")
    print_bucket("unresolved", "Unresolved")

    conn.close()
