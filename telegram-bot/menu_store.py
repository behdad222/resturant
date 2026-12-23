"""Read and surgically update Hugo menu markdown files."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

_FRONTMATTER_RE = re.compile(r"\A---[ \t]*(\r?\n)(.*?)\r?\n---[ \t]*(?=\r?\n|\Z)", re.DOTALL)
_KV_RE = re.compile(r"^[ \t]*([A-Za-z0-9_-]+)[ \t]*:[ \t]*(.*)$")
_OVER_LINE_RE = re.compile(r"^([ \t]*)(over)[ \t]*:[ \t]*([^\r\n#]*?)([ \t]*(?:#[^\r\n]*)?)$", re.IGNORECASE)


@dataclass(frozen=True)
class Category:
    category_id: str
    title: str
    weight: float
    filename: str


@dataclass(frozen=True)
class MenuItem:
    item_id: str
    filename: str
    rel_path: str
    category_id: str
    name_fa: str
    name_en: str
    weight: float
    over: bool


def compute_item_id(filename: str) -> str:
    """Return a short deterministic ID safe for Telegram's 64-byte callback_data."""
    return hashlib.sha1(filename.encode("utf-8")).hexdigest()[:10]


def _unquote(value: str) -> str:
    val = value.strip()
    if not val:
        return ""
    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        return val[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
        return val[1:-1].replace("''", "'")
    # Strip trailing inline comment for unquoted scalars
    comment_idx = val.find(" #")
    if comment_idx != -1:
        val = val[:comment_idx].strip()
    return val


def _parse_bool(value: Optional[str], default: bool = False) -> bool:
    if value is None:
        return default
    cleaned = _unquote(value).strip().lower()
    if cleaned in ("true", "yes", "on", "1"):
        return True
    if cleaned in ("false", "no", "off", "0", ""):
        return False
    return default


def _parse_weight(value: Optional[str], default: float = 9999.0) -> float:
    if value is None:
        return default
    try:
        return float(_unquote(value))
    except ValueError:
        return default


def parse_frontmatter(text: str) -> Dict[str, str]:
    """Parse top-level scalar key-value pairs from YAML front matter."""
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return {}
    fm_body = match.group(2)
    result: Dict[str, str] = {}
    for line in fm_body.splitlines():
        stripped = line.lstrip()
        if not stripped or stripped.startswith("#"):
            continue
        # Only parse top-level keys (no leading indentation)
        if line[0] in (" ", "\t"):
            continue
        kv = _KV_RE.match(line)
        if not kv:
            continue
        key = kv.group(1).lower()
        val = kv.group(2)
        result[key] = val
    return result


class MenuStore:
    """Reads categories and items from a Hugo repository checkout."""

    def __init__(self, repo_dir: Path, menu_rel_dir: str = "content/fa/menu") -> None:
        self.repo_dir = Path(repo_dir)
        self.menu_rel_dir = menu_rel_dir.strip("/")

    @property
    def category_dir(self) -> Path:
        return self.repo_dir / self.menu_rel_dir / "category"

    @property
    def items_dir(self) -> Path:
        return self.repo_dir / self.menu_rel_dir / "items"

    def load_categories(self) -> List[Category]:
        categories: List[Category] = []
        if not self.category_dir.is_dir():
            return categories

        for path in sorted(self.category_dir.glob("*.md")):
            text = path.read_text(encoding="utf-8")
            fm = parse_frontmatter(text)
            if _parse_bool(fm.get("draft"), default=False):
                continue
            if _unquote(fm.get("type", "")).lower() != "category":
                continue
            category_id = _unquote(fm.get("category_id", "")).strip()
            if not category_id:
                continue
            title = _unquote(fm.get("title", "")) or category_id
            weight = _parse_weight(fm.get("weight"))
            categories.append(
                Category(
                    category_id=category_id,
                    title=title,
                    weight=weight,
                    filename=path.name,
                )
            )

        categories.sort(key=lambda c: (c.weight, c.title, c.filename))
        return categories

    def load_items(self) -> List[MenuItem]:
        items: List[MenuItem] = []
        if not self.items_dir.is_dir():
            return items

        seen_ids: Dict[str, str] = {}
        for path in sorted(self.items_dir.glob("*.md")):
            text = path.read_text(encoding="utf-8")
            fm = parse_frontmatter(text)
            if _parse_bool(fm.get("draft"), default=False):
                continue
            item_type = _unquote(fm.get("type", "")).lower()
            if item_type and item_type != "item":
                continue
            category_id = _unquote(fm.get("category_id", "")).strip()
            name_fa = _unquote(fm.get("name_fa", "")) or _unquote(fm.get("title", "")) or path.stem
            if not category_id:
                continue
            name_en = _unquote(fm.get("name_en", ""))
            weight = _parse_weight(fm.get("weight"))
            over = _parse_bool(fm.get("over"), default=False)
            item_id = compute_item_id(path.name)
            if item_id in seen_ids and seen_ids[item_id] != path.name:
                raise RuntimeError(f"Item ID hash collision between {seen_ids[item_id]} and {path.name}")
            seen_ids[item_id] = path.name
            rel_path = f"{self.menu_rel_dir}/items/{path.name}"
            items.append(
                MenuItem(
                    item_id=item_id,
                    filename=path.name,
                    rel_path=rel_path,
                    category_id=category_id,
                    name_fa=name_fa,
                    name_en=name_en,
                    weight=weight,
                    over=over,
                )
            )

        items.sort(key=lambda i: (i.weight, i.name_fa, i.filename))
        return items

    def load_snapshot(self) -> Tuple[List[Category], List[MenuItem]]:
        return self.load_categories(), self.load_items()

    def find_item_by_id(self, item_id: str) -> Optional[MenuItem]:
        for item in self.load_items():
            if item.item_id == item_id:
                return item
        return None

    def set_item_over(self, filename: str, over: bool) -> bool:
        """Surgically update or insert `over: true|false` in the item's front matter.

        Returns True if the file was modified, False if already in the desired state.
        """
        path = self.items_dir / filename
        if not path.is_file():
            raise FileNotFoundError(f"Menu item file not found: {path}")

        original = path.read_text(encoding="utf-8")
        updated, changed = update_frontmatter_over(original, over)
        if not changed:
            return False

        # Atomic write in the same directory
        fd, tmp_name = tempfile.mkstemp(prefix=".item_", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
                handle.write(updated)
            os.replace(tmp_name, path)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
        return True


def update_frontmatter_over(text: str, over: bool) -> Tuple[str, bool]:
    """Return (new_text, changed) after setting front matter `over` to `over`."""
    match = _FRONTMATTER_RE.match(text)
    if not match:
        raise ValueError("Markdown file does not start with valid YAML front matter (---)")

    newline = match.group(1)
    fm_body = match.group(2)
    fm_start = match.start(2)
    fm_end = match.end(2)
    target_val = "true" if over else "false"

    lines = fm_body.split(newline)
    replaced = False
    for idx, line in enumerate(lines):
        m = _OVER_LINE_RE.match(line)
        if m:
            current_bool = _parse_bool(m.group(3), default=False)
            if current_bool == over:
                return text, False
            indent = m.group(1)
            trailing_comment = m.group(4) or ""
            lines[idx] = f"{indent}over: {target_val}{trailing_comment}"
            replaced = True
            break

    if not replaced:
        if not over:
            # Missing `over` already means available (`false`) in Hugo
            return text, False
        lines.append(f"over: {target_val}")

    new_fm_body = newline.join(lines)
    new_text = text[:fm_start] + new_fm_body + text[fm_end:]
    return new_text, True
