"""按实际送去嵌入的文本缓存向量，成功的一小批写入后即可续跑。"""

import hashlib
import sqlite3
import struct
from contextlib import contextmanager


@contextmanager
def open_cache(path, namespace):
    db = sqlite3.connect(path)
    try:
        db.execute(
            "CREATE TABLE IF NOT EXISTS embeddings (digest BLOB PRIMARY KEY, vector BLOB NOT NULL)"
        )
        yield EmbeddingCache(db, namespace)
    finally:
        db.close()


class EmbeddingCache:
    def __init__(self, db, namespace):
        self.db = db
        self.prefix = hashlib.sha256(namespace.encode("utf-8"))

    def embed(self, texts, fetch):
        keys = []
        unique = {}
        for text in texts:
            digest = self.prefix.copy()
            digest.update(text.encode("utf-8"))
            key = digest.digest()
            keys.append(key)
            unique[key] = text
        placeholders = ",".join("?" for _ in unique)
        cached = {}
        for key, data in self.db.execute(
            f"SELECT digest, vector FROM embeddings WHERE digest IN ({placeholders})", tuple(unique)
        ):
            cached[key] = list(struct.unpack(f"<{len(data) // 8}d", data))
        missing = [key for key in unique if key not in cached]
        if missing:
            vectors = fetch([unique[key] for key in missing])
            if len(vectors) != len(missing):
                raise ValueError("embedding 向量数量与输入数不一致")
            with self.db:
                self.db.executemany("INSERT OR IGNORE INTO embeddings VALUES (?, ?)", [
                    (key, struct.pack(f"<{len(vector)}d", *vector))
                    for key, vector in zip(missing, vectors)
                ])
            cached.update(zip(missing, vectors))
        return [cached[key] for key in keys]
