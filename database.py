import sqlite3

DB_PATH = "mods.db"

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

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

    # Detailed release metadata per mod (from /api/mod/{modid})
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS mod_releases (
        releaseid INTEGER PRIMARY KEY,
        modid INTEGER NOT NULL,
        modversion TEXT,
        created DATETIME,
        downloads INTEGER,
        filename TEXT,
        changelog TEXT,
        FOREIGN KEY (modid) REFERENCES mods (modid) ON DELETE CASCADE
    );
    """)

    # Game version tags attached to a release (e.g. 1.22.1, 1.22.1-rc.1)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS release_game_versions (
        releaseid INTEGER,
        game_version_tag TEXT,
        PRIMARY KEY (releaseid, game_version_tag),
        FOREIGN KEY (releaseid) REFERENCES mod_releases (releaseid) ON DELETE CASCADE
    );
    """)

    # Cache status for detailed mod endpoint fetches
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS mod_details_cache (
        modid INTEGER PRIMARY KEY,
        fetched_at DATETIME,
        status TEXT,
        error TEXT,
        FOREIGN KEY (modid) REFERENCES mods (modid) ON DELETE CASCADE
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
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_mod_releases_modid ON mod_releases(modid);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_release_game_versions_tag ON release_game_versions(game_version_tag);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_mod_details_cache_fetched_at ON mod_details_cache(fetched_at);")
    
    conn.commit()
