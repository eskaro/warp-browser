"""Закладки (с папками и значками) и история — SQLite."""
import sqlite3
import time


def _like(text):
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


class Library:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")      # запись истории не блокирует и не тормозит
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS bookmarks (url TEXT PRIMARY KEY, title TEXT, added REAL);
            CREATE TABLE IF NOT EXISTS history (url TEXT PRIMARY KEY, title TEXT, visits INTEGER, last REAL);
            CREATE INDEX IF NOT EXISTS history_last ON history(last DESC);
            CREATE TABLE IF NOT EXISTS folders (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, added REAL);
        """)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(bookmarks)")}
        if "folder_id" not in cols:  # миграция со старой схемы
            self.db.execute("ALTER TABLE bookmarks ADD COLUMN folder_id INTEGER")
        if "icon" not in cols:
            self.db.execute("ALTER TABLE bookmarks ADD COLUMN icon BLOB")
        self.db.commit()
        self.prune_history()

    def prune_history(self, keep=20000):
        """Оставляем последние `keep` записей истории, чтобы база и подсказки не разрастались."""
        n = self.db.execute("SELECT COUNT(*) FROM history").fetchone()[0]
        if n > keep:
            self.db.execute("DELETE FROM history WHERE url NOT IN (SELECT url FROM history ORDER BY last DESC LIMIT ?)",
                            (keep,))
            self.db.commit()

    # ---------------------------------------------------------------- папки
    def folders(self):
        return self.db.execute("SELECT id, name FROM folders ORDER BY name COLLATE NOCASE").fetchall()

    def add_folder(self, name):
        """-> id папки (если такая уже есть, возвращается её id)."""
        name = name.strip()[:80]
        self.db.execute("INSERT OR IGNORE INTO folders (name, added) VALUES (?, ?)", (name, time.time()))
        self.db.commit()
        return self.db.execute("SELECT id FROM folders WHERE name=?", (name,)).fetchone()[0]

    def rename_folder(self, folder_id, name):
        self.db.execute("UPDATE OR IGNORE folders SET name=? WHERE id=?", (name.strip()[:80], folder_id))
        self.db.commit()

    def delete_folder(self, folder_id):
        """Закладки из удалённой папки остаются — просто без папки."""
        self.db.execute("UPDATE bookmarks SET folder_id=NULL WHERE folder_id=?", (folder_id,))
        self.db.execute("DELETE FROM folders WHERE id=?", (folder_id,))
        self.db.commit()

    # ---------------------------------------------------------------- закладки
    def is_bookmarked(self, url):
        return self.db.execute("SELECT 1 FROM bookmarks WHERE url=?", (url,)).fetchone() is not None

    def get_bookmark(self, url):
        row = self.db.execute("SELECT title, folder_id FROM bookmarks WHERE url=?", (url,)).fetchone()
        return {"title": row[0], "folder_id": row[1]} if row else None

    def add_bookmark(self, url, title, icon=None, folder_id=None):
        self.db.execute("INSERT OR REPLACE INTO bookmarks (url, title, added, folder_id, icon) VALUES (?,?,?,?,?)",
                        (url, title or url, time.time(), folder_id, icon))
        self.db.commit()

    def update_bookmark(self, url, title, folder_id):
        self.db.execute("UPDATE bookmarks SET title=?, folder_id=? WHERE url=?", (title or url, folder_id, url))
        self.db.commit()

    def remove_bookmark(self, url):
        self.db.execute("DELETE FROM bookmarks WHERE url=?", (url,))
        self.db.commit()

    def set_icon(self, url, blob):
        self.db.execute("UPDATE bookmarks SET icon=? WHERE url=?", (blob, url))
        self.db.commit()

    def icon(self, url):
        row = self.db.execute("SELECT icon FROM bookmarks WHERE url=?", (url,)).fetchone()
        return bytes(row[0]) if row and row[0] else None

    def toggle_bookmark(self, url, title, icon=None):
        """-> True, если закладка добавлена; False, если удалена."""
        if self.is_bookmarked(url):
            self.remove_bookmark(url)
            return False
        self.add_bookmark(url, title, icon)
        return True

    def bookmarks(self, limit=500):
        """-> [(url, title, folder_id)], сначала новые."""
        return self.db.execute("SELECT url, title, folder_id FROM bookmarks ORDER BY added DESC LIMIT ?",
                               (limit,)).fetchall()

    def top_links(self, n=6):
        rows = self.db.execute("SELECT title, url FROM bookmarks ORDER BY added ASC LIMIT ?", (n,)).fetchall()
        return [[t, u] for t, u in rows]

    def add_bookmarks(self, items):
        """Массовый импорт. -> сколько закладок реально добавлено (существующие пропускаются)."""
        n, base = 0, time.time()
        for i, (url, title) in enumerate(items):
            cur = self.db.execute("INSERT OR IGNORE INTO bookmarks (url, title, added) VALUES (?,?,?)",
                                  (url, title or url, base + i * 1e-4))
            n += cur.rowcount
        self.db.commit()
        return n

    def export_rows(self):
        """-> [(url, title, имя_папки или None)] для экспорта."""
        return self.db.execute(
            "SELECT b.url, b.title, f.name FROM bookmarks b LEFT JOIN folders f ON b.folder_id = f.id "
            "ORDER BY f.name COLLATE NOCASE, b.added").fetchall()

    # ---------------------------------------------------------------- история
    def add_visit(self, url, title):
        row = self.db.execute("SELECT visits FROM history WHERE url=?", (url,)).fetchone()
        now = time.time()
        if row:
            self.db.execute("UPDATE history SET title=?, visits=visits+1, last=? WHERE url=?",
                            (title or url, now, url))
        else:
            self.db.execute("INSERT INTO history VALUES (?,?,?,?)", (url, title or url, 1, now))
        self.db.commit()

    def history(self, limit=300):
        return self.db.execute("SELECT url, title FROM history ORDER BY last DESC LIMIT ?", (limit,)).fetchall()

    def remove_history(self, url):
        self.db.execute("DELETE FROM history WHERE url=?", (url,))
        self.db.commit()

    def clear_history(self):
        self.db.execute("DELETE FROM history")
        self.db.commit()

    # ---------------------------------------------------------------- подсказки адресной строки
    def search(self, text, limit=6):
        pat = _like(text.strip())
        out, seen = [], set()
        rows = self.db.execute(
            "SELECT url, title FROM bookmarks WHERE url LIKE ? ESCAPE '\\' OR title LIKE ? ESCAPE '\\' LIMIT 4",
            (pat, pat)).fetchall()
        rows += self.db.execute(
            "SELECT url, title FROM history WHERE url LIKE ? ESCAPE '\\' OR title LIKE ? ESCAPE '\\' "
            "ORDER BY visits DESC, last DESC LIMIT 12", (pat, pat)).fetchall()
        for url, title in rows:
            if url not in seen:
                seen.add(url)
                out.append((url, title))
        return out[:limit]
