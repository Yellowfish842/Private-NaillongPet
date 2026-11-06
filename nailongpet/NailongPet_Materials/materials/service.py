"""MaterialsService: the stable Materials-library API.

Public contract (interfaces.md v1):

    search_docs(q: str) -> list[dict]
        [{"title": str, "path": str, "snippet": str}, ...]

``search_hits`` is an internal, richer variant used by the panel (it also
returns course/kind/score).  The public function deliberately strips it down
to the three agreed keys.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import webbrowser
from datetime import datetime
from pathlib import Path

from .db import init_db, open_db, revision
from .extract import extract_text, kind_for_suffix
from .search import parse_query, score_document

_log = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _mtime(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")
    except OSError:
        return _now()


def _safe_course(course: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", course).strip(" .")
    return (name or "未分类")[:60]


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass


class MaterialsService:
    """Owns the ``material`` table, extracted-text sidecars and search cache."""

    def __init__(
        self,
        db_path: str | Path,
        materials_dir: str | Path | None = None,
        text_dir: str | Path | None = None,
    ) -> None:
        self.db_path = Path(db_path).expanduser()
        data_dir = self.db_path.parent
        self.materials_dir = Path(materials_dir).expanduser() if materials_dir else data_dir / "materials"
        self.text_dir = Path(text_dir).expanduser() if text_dir else data_dir / "materials_text"
        self.materials_dir.mkdir(parents=True, exist_ok=True)
        self.text_dir.mkdir(parents=True, exist_ok=True)
        init_db(self.db_path)

        self._cache_lock = threading.RLock()
        self._cache_revision: tuple[str, int] | None = None
        self._cache_docs: list[dict] = []

    # ------------------------------------------------------------------
    # add / list
    # ------------------------------------------------------------------
    def add(self, file_path: str | Path, course: str, title: str | None = None) -> dict:
        """Copy a file in, extract its text and upsert one material row."""
        if isinstance(file_path, str) and re.match(r"^https?://", file_path, re.I):
            return self.add_link(file_path, course, title)

        source = Path(file_path).expanduser()
        if not source.is_file():
            raise FileNotFoundError(f"文件不存在：{source}")

        course = (course or "未分类").strip() or "未分类"
        material_id = self._material_id(str(source.resolve()))
        suffix = source.suffix.lower()
        kind = kind_for_suffix(suffix)

        dest_dir = self.materials_dir / _safe_course(course)
        dest_dir.mkdir(parents=True, exist_ok=True)
        # Keep the readable original name after the stable id, so opening the
        # materials folder is still understandable to a human.
        dest = dest_dir / f"{material_id}_{source.name}"
        if source.resolve() != dest.resolve():
            shutil.copy2(source, dest)

        text, error = extract_text(dest)
        text_path = self.text_dir / f"{material_id}.txt"
        error_path = self.text_dir / f"{material_id}.error"
        if text:
            text_path.write_text(text, encoding="utf-8")
        else:
            _unlink(text_path)
        if error:
            error_path.write_text(error, encoding="utf-8")
        else:
            _unlink(error_path)

        title = (title or source.stem).strip() or source.stem
        row = {
            "id": material_id,
            "course": course,
            "title": title,
            "path": str(dest.resolve()),
            "kind": kind,
            "mtime": _mtime(dest),
            "indexed_at": _now(),
        }
        with open_db(self.db_path, write=True) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO material
                    (id, course, title, path, kind, mtime, indexed_at)
                VALUES
                    (:id, :course, :title, :path, :kind, :mtime, :indexed_at)
                """,
                row,
            )
        self._invalidate_cache()
        return self._row_dict(row)

    def add_link(self, url: str, course: str, title: str | None = None) -> dict:
        """Index a URL by title only; opening it uses the browser."""
        course = (course or "未分类").strip() or "未分类"
        url = url.strip()
        material_id = self._material_id(url)
        title = (title or url).strip() or url
        row = {
            "id": material_id,
            "course": course,
            "title": title,
            "path": url,
            "kind": "link",
            "mtime": _now(),
            "indexed_at": _now(),
        }
        with open_db(self.db_path, write=True) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO material
                    (id, course, title, path, kind, mtime, indexed_at)
                VALUES
                    (:id, :course, :title, :path, :kind, :mtime, :indexed_at)
                """,
                row,
            )
        self._invalidate_cache()
        return self._row_dict(row)

    def delete(self, material_id: str) -> bool:
        """Delete one material row, its copied file and its text sidecars.

        Returns ``False`` when the id is unknown.  Only files inside
        ``materials_dir`` are removed; the original file passed to ``add()``
        and external paths are never touched.  Link rows only remove the DB
        row.
        """
        if not material_id:
            return False

        try:
            with open_db(self.db_path, write=True) as conn:
                row = conn.execute(
                    "SELECT id, path, kind FROM material WHERE id = ?",
                    (material_id,),
                ).fetchone()
                if row is None:
                    return False
                conn.execute("DELETE FROM material WHERE id = ?", (material_id,))
        except Exception:  # noqa: BLE001
            _log.exception("delete material failed: %s", material_id)
            return False

        self._invalidate_cache()
        _unlink(self.text_dir / f"{material_id}.txt")
        _unlink(self.text_dir / f"{material_id}.error")

        if row["kind"] != "link":
            stored = Path(row["path"] or "")
            try:
                resolved = stored.resolve()
                materials_root = self.materials_dir.resolve()
                try:
                    resolved.relative_to(materials_root)
                except ValueError:
                    return True  # external path: keep the file
                if resolved.is_file():
                    resolved.unlink()
                    parent = resolved.parent
                    if parent != materials_root:
                        try:
                            parent.rmdir()  # only succeeds when empty
                        except OSError:
                            pass
            except (OSError, ValueError):
                _log.warning("delete stored file failed: %s", row["path"])
        return True

    def list(self, course: str | None = None) -> list[dict]:
        """List materials, newest first.  Never raise to the UI."""
        sql = "SELECT * FROM material"
        params: list[str] = []
        if course and course not in {"全部科目", "全部"}:
            sql += " WHERE course = ?"
            params.append(course)
        sql += " ORDER BY indexed_at DESC, title ASC"
        try:
            with open_db(self.db_path) as conn:
                rows = conn.execute(sql, params).fetchall()
            return [self._row_dict(dict(row)) for row in rows]
        except Exception:  # noqa: BLE001
            _log.exception("list materials failed")
            return []

    def courses(self) -> list[str]:
        try:
            with open_db(self.db_path) as conn:
                rows = conn.execute(
                    """
                    SELECT DISTINCT course FROM material
                    WHERE course IS NOT NULL AND TRIM(course) != ''
                    ORDER BY course
                    """
                ).fetchall()
            return [str(row[0]) for row in rows]
        except Exception:  # noqa: BLE001
            _log.exception("list courses failed")
            return []

    def stats(self) -> int:
        try:
            with open_db(self.db_path) as conn:
                return int(conn.execute("SELECT COUNT(*) FROM material").fetchone()[0])
        except Exception:  # noqa: BLE001
            return 0

    def revision(self) -> tuple[str, int]:
        try:
            return revision(self.db_path)
        except Exception:  # noqa: BLE001
            return ("", 0)

    # ------------------------------------------------------------------
    # search
    # ------------------------------------------------------------------
    def search_hits(self, q: str, course: str | None = None, limit: int = 5) -> list[dict]:
        """Internal richer search used by the panel."""
        if not q or not q.strip():
            return []
        query = parse_query(q)
        if not query.full:
            return []

        try:
            docs = self._load_docs()
            hits: list[dict] = []
            for doc in docs:
                if course and course not in {"全部科目", "全部"} and doc["course"] != course:
                    continue
                score, snippet = score_document(
                    query, doc["title"], doc["course"], doc["text"]
                )
                if score < 0.5:
                    continue
                hits.append(
                    {
                        "id": doc["id"],
                        "title": doc["title"],
                        "course": doc["course"],
                        "path": doc["path"],
                        "kind": doc["kind"],
                        "snippet": snippet,
                        "score": round(score, 3),
                    }
                )
            hits.sort(key=lambda item: (-item["score"], item["title"]))
            return hits[: max(1, limit)]
        except Exception as exc:  # noqa: BLE001 - contract: return [] on every error
            _log.warning("search failed: %s", exc)
            return []

    def search_docs(self, q: str) -> list[dict]:
        """Frozen public contract: exactly title/path/snippet."""
        return [
            {"title": hit["title"], "path": hit["path"], "snippet": hit["snippet"]}
            for hit in self.search_hits(q)
        ]

    def build_context(self, hits: list[dict], max_chars: int = 3000) -> str:
        """Optional helper for the chat module; not part of the frozen API."""
        if not hits:
            return ""
        parts = ["【资料库检索结果】"]
        for index, hit in enumerate(hits, 1):
            parts.append(
                f"[资料{index}] {hit.get('title', '')}（{hit.get('course', '')}）\n"
                f"{hit.get('snippet', '')}"
            )
        return "\n\n".join(parts)[:max_chars]

    # ------------------------------------------------------------------
    # open / demo / maintenance
    # ------------------------------------------------------------------
    def open_material(self, material_id: str) -> None:
        with open_db(self.db_path) as conn:
            row = conn.execute(
                "SELECT path, kind FROM material WHERE id = ?", (material_id,)
            ).fetchone()
        if row is None:
            raise KeyError(f"资料不存在：{material_id}")
        self.open_path(row["path"], row["kind"])

    @staticmethod
    def open_path(path: str, kind: str | None = None) -> None:
        if kind == "link" or re.match(r"^https?://", path or "", re.I):
            webbrowser.open(path)
            return
        target = Path(path)
        if not target.exists():
            raise FileNotFoundError(f"文件已移动或删除：{target}")
        if sys.platform.startswith("win"):
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])

    def seed_demo(self) -> int:
        """Create a few real, searchable sample materials on an empty DB."""
        if self.stats() > 0:
            return 0

        demo_dir = self.db_path.parent / "demo_sources"
        demo_dir.mkdir(parents=True, exist_ok=True)
        samples = [
            (
                "高等数学",
                "极限与连续.md",
                "# 极限与连续\n\n"
                "数列极限的定义：对于任意给定的正数 ε，总存在正整数 N，"
                "当 n > N 时，都有 |a_n - A| < ε，则称数列 {a_n} 的极限为 A。\n\n"
                "函数极限与数列极限的关系：函数在某点的极限存在，要求左右极限都存在且相等。\n\n"
                "连续的定义：函数在一点连续，需要该点有定义、极限存在，并且极限值等于函数值。",
            ),
            (
                "高等数学",
                "导数公式.md",
                "# 常用导数公式\n\n"
                "(x^n)' = n x^(n-1)\n"
                "(sin x)' = cos x\n"
                "(cos x)' = -sin x\n"
                "(e^x)' = e^x\n"
                "(ln x)' = 1/x\n\n"
                "导数的几何意义是曲线在该点切线的斜率；"
                "可导一定连续，但连续不一定可导。",
            ),
            (
                "计算机导论",
                "Python列表.md",
                "# Python 列表 list\n\n"
                "列表是有序、可变的序列，用方括号定义，例如 nums = [1, 2, 3]。\n"
                "常用操作：append 追加、insert 插入、pop 删除、sort 排序、切片 nums[0:2]。\n"
                "列表可以存放不同类型的数据，也可以嵌套。遍历列表通常使用 for 循环。",
            ),
            (
                "计算机导论",
                "算法初步.md",
                "# 算法初步\n\n"
                "算法是解决问题的一系列明确步骤。衡量算法常用的指标是时间复杂度和空间复杂度。\n"
                "顺序查找从头到尾逐个比较；二分查找要求数据有序，每次排除一半区间。\n"
                "冒泡排序通过相邻元素交换，把较大的元素逐步移到末尾。",
            ),
        ]
        added = 0
        for course, filename, content in samples:
            source = demo_dir / filename
            source.write_text(content, encoding="utf-8")
            try:
                self.add(source, course, title=source.stem)
                added += 1
            except Exception:  # noqa: BLE001
                _log.exception("seed demo failed: %s", filename)
        return added

    def reindex_all(self) -> int:
        """Re-extract every local file whose sidecar is missing or stale."""
        rows = self.list()
        changed = 0
        for row in rows:
            if row.get("kind") == "link":
                continue
            path = Path(row["path"])
            if not path.exists():
                continue
            text, error = extract_text(path)
            text_path = self.text_dir / f"{row['id']}.txt"
            error_path = self.text_dir / f"{row['id']}.error"
            if text:
                text_path.write_text(text, encoding="utf-8")
            else:
                _unlink(text_path)
            if error:
                error_path.write_text(error, encoding="utf-8")
            else:
                _unlink(error_path)
            with open_db(self.db_path, write=True) as conn:
                conn.execute(
                    "UPDATE material SET mtime = ?, indexed_at = ? WHERE id = ?",
                    (_mtime(path), _now(), row["id"]),
                )
            changed += 1
        if changed:
            self._invalidate_cache()
        return changed

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------
    @staticmethod
    def _material_id(seed: str) -> str:
        digest = hashlib.sha1(seed.encode("utf-8", errors="replace")).hexdigest()
        return "m_" + digest[:16]

    def _row_dict(self, row: dict) -> dict:
        material_id = row["id"]
        text_path = self.text_dir / f"{material_id}.txt"
        error_path = self.text_dir / f"{material_id}.error"
        error = ""
        try:
            if error_path.exists():
                error = error_path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            error = ""
        try:
            text_exists = text_path.exists() and text_path.stat().st_size > 0
        except OSError:
            text_exists = False
        kind = row.get("kind") or "note"
        if kind == "link":
            status = "link"
        elif text_exists:
            status = "ok"
        elif error:
            status = "error"
        else:
            status = "empty"
        result = dict(row)
        stored_path = row.get("path") or ""
        result.update(
            {
                "text_path": str(text_path),
                "status": status,
                "error": error,
                "exists": True if kind == "link" else bool(stored_path and Path(stored_path).exists()),
            }
        )
        return result

    def _load_docs(self) -> list[dict]:
        current = self.revision()
        with self._cache_lock:
            if current == self._cache_revision:
                return list(self._cache_docs)

            with open_db(self.db_path) as conn:
                rows = conn.execute(
                    "SELECT id, course, title, path, kind FROM material"
                ).fetchall()

            docs: list[dict] = []
            for row in rows:
                material_id = row["id"]
                text_path = self.text_dir / f"{material_id}.txt"
                text = ""
                try:
                    if text_path.exists():
                        text = text_path.read_text(encoding="utf-8")
                except (OSError, UnicodeError):
                    text = ""
                docs.append(
                    {
                        "id": material_id,
                        "course": row["course"] or "未分类",
                        "title": row["title"] or "",
                        "path": row["path"] or "",
                        "kind": row["kind"] or "note",
                        "text": text,
                    }
                )
            self._cache_revision = current
            self._cache_docs = docs
            return list(docs)

    def _invalidate_cache(self) -> None:
        with self._cache_lock:
            self._cache_revision = None
            self._cache_docs = []
