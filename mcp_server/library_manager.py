"""KiCad 10 library discovery, verification, download/install, and `${KIPRJMOD}` registration."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

try:
    from pcb_inspector import inspect_footprint_files
except ImportError:
    from .pcb_inspector import inspect_footprint_files

_LIB_ENTRY_RE = re.compile(
    r'\(lib\s+\(name\s+"([^"]+)"\)\s*\(type\s+"[^"]*"\)\s*\(uri\s+"([^"]+)"\)',
    re.DOTALL,
)
_SYMBOL_DEF_RE = re.compile(r'^\s*\(symbol\s+"([^":]+)"', re.MULTILINE)
_PIN_DEF_RE = re.compile(r'\(pin\s+[a-z_]+\s+[a-z_]+', re.IGNORECASE)


def _check_sexpr_balance(text: str) -> tuple[bool, str | None]:
    """Verify balanced parentheses in an S-expression string."""
    depth = 0
    in_quotes = False
    escaped = False
    for ch in text:
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_quotes:
            escaped = True
            continue
        if ch == '"':
            in_quotes = not in_quotes
            continue
        if in_quotes:
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return False, "Unexpected closing parenthesis in S-expression."
    if in_quotes:
        return False, "Unterminated string literal in S-expression."
    if depth != 0:
        return False, f"Unbalanced parentheses in S-expression (depth={depth})."
    return True, None


def _default_kicad_share_dirs() -> list[Path]:
    """Return candidate KiCad installation `share/kicad` directories across OSes."""
    candidates: list[Path] = []
    for env_var in ("KICAD_SHARE_DIR", "KICAD10_SHARE_DIR"):
        val = os.environ.get(env_var, "").strip()
        if val:
            candidates.append(Path(val))

    if os.name == "nt":
        for prog_env in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
            base = os.environ.get(prog_env, "").strip()
            if not base:
                continue
            kicad_root = Path(base) / "KiCad"
            if kicad_root.is_dir():
                for ver_dir in sorted(kicad_root.iterdir(), reverse=True):
                    share = ver_dir / "share" / "kicad"
                    if share.is_dir():
                        candidates.append(share)
    else:
        for p in (
            Path("/usr/share/kicad"),
            Path("/usr/local/share/kicad"),
            Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport"),
        ):
            if p.is_dir():
                candidates.append(p)

    seen: set[str] = set()
    unique: list[Path] = []
    for p in candidates:
        key = str(p.resolve()) if p.exists() else str(p)
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique


def _global_kicad_config_dirs() -> list[Path]:
    """Return candidate KiCad user config directories containing `fp-lib-table` / `sym-lib-table`."""
    dirs: list[Path] = []
    if os.name == "nt":
        appdata = os.environ.get("APPDATA", "").strip()
        if appdata:
            kicad_cfg = Path(appdata) / "kicad"
            if kicad_cfg.is_dir():
                dirs.extend(sorted(kicad_cfg.iterdir(), reverse=True))
    else:
        home = Path.home()
        for base in (home / ".config" / "kicad", home / "Library" / "Preferences" / "kicad"):
            if base.is_dir():
                dirs.extend(sorted(base.iterdir(), reverse=True))
    return [d for d in dirs if d.is_dir()]


def _resolve_lib_uri(uri: str, project_dir: Path | None = None) -> Path | None:
    """Resolve KiCad `${VAR}` variables in a `fp-lib-table` / `sym-lib-table` URI."""
    resolved = uri.strip()
    if project_dir is not None:
        resolved = resolved.replace("${KIPRJMOD}", str(project_dir))
    for env_key, env_val in os.environ.items():
        token = f"${{{env_key}}}"
        if token in resolved:
            resolved = resolved.replace(token, env_val)

    share_dirs = _default_kicad_share_dirs()
    if share_dirs:
        share = share_dirs[0]
        for fp_var in ("${KICAD10_FOOTPRINT_DIR}", "${KICAD9_FOOTPRINT_DIR}", "${KICAD8_FOOTPRINT_DIR}", "${KICAD_FOOTPRINT_DIR}"):
            if fp_var in resolved:
                resolved = resolved.replace(fp_var, str(share / "footprints"))
        for sym_var in ("${KICAD10_SYMBOL_DIR}", "${KICAD9_SYMBOL_DIR}", "${KICAD8_SYMBOL_DIR}", "${KICAD_SYMBOL_DIR}"):
            if sym_var in resolved:
                resolved = resolved.replace(sym_var, str(share / "symbols"))

    if "${" in resolved or "://" in resolved:
        return None
    p = Path(resolved)
    return p if p.exists() else None


def _parse_lib_table(table_path: Path, project_dir: Path | None = None) -> list[tuple[str, Path]]:
    """Parse `(lib (name ...) (uri ...))` entries from a KiCad lib-table file."""
    if not table_path.is_file():
        return []
    text = table_path.read_text(encoding="utf-8", errors="replace")
    entries: list[tuple[str, Path]] = []
    for name, uri in _LIB_ENTRY_RE.findall(text):
        resolved = _resolve_lib_uri(uri, project_dir=project_dir)
        if resolved is not None:
            entries.append((name, resolved))
    return entries


def _collect_library_locations(
    kind: str,
    project_dir: str = "",
    extra_dirs: list[str] | None = None,
) -> list[tuple[str, Path, str]]:
    """Collect `(lib_name, path, source)` tuples for footprints or symbols."""
    locations: list[tuple[str, Path, str]] = []
    proj_path = Path(project_dir).expanduser().resolve() if project_dir else None

    if proj_path and proj_path.is_dir():
        table_name = "fp-lib-table" if kind == "footprint" else "sym-lib-table"
        for lib_name, lib_path in _parse_lib_table(proj_path / table_name, project_dir=proj_path):
            locations.append((lib_name, lib_path, "project"))
        if kind == "footprint":
            for pretty in sorted(proj_path.glob("*.pretty")):
                if pretty.is_dir():
                    locations.append((pretty.stem, pretty, "project"))
        else:
            for sym_file in sorted(proj_path.glob("*.kicad_sym")):
                if sym_file.is_file():
                    locations.append((sym_file.stem, sym_file, "project"))

    for d_str in extra_dirs or []:
        d = Path(d_str).expanduser().resolve()
        if not d.exists():
            continue
        if kind == "footprint":
            if d.suffix == ".pretty" and d.is_dir():
                locations.append((d.stem, d, "extra"))
            elif d.is_dir():
                for pretty in sorted(d.glob("*.pretty")):
                    if pretty.is_dir():
                        locations.append((pretty.stem, pretty, "extra"))
        else:
            if d.is_file() and d.suffix == ".kicad_sym":
                locations.append((d.stem, d, "extra"))
            elif d.is_dir():
                for sym_file in sorted(d.glob("*.kicad_sym")):
                    locations.append((sym_file.stem, sym_file, "extra"))

    table_name = "fp-lib-table" if kind == "footprint" else "sym-lib-table"
    for cfg_dir in _global_kicad_config_dirs():
        for lib_name, lib_path in _parse_lib_table(cfg_dir / table_name):
            locations.append((lib_name, lib_path, "kicad_table"))

    env_dir_key = "KICAD10_FOOTPRINT_DIR" if kind == "footprint" else "KICAD10_SYMBOL_DIR"
    env_dir = os.environ.get(env_dir_key, "").strip()
    search_roots = [Path(env_dir)] if env_dir else []
    sub = "footprints" if kind == "footprint" else "symbols"
    for share in _default_kicad_share_dirs():
        cand = share / sub
        if cand.is_dir():
            search_roots.append(cand)

    for root in search_roots:
        if not root.is_dir():
            continue
        if kind == "footprint":
            for pretty in sorted(root.glob("*.pretty")):
                if pretty.is_dir():
                    locations.append((pretty.stem, pretty, "kicad"))
        else:
            for sym_file in sorted(root.glob("*.kicad_sym")):
                if sym_file.is_file():
                    locations.append((sym_file.stem, sym_file, "kicad"))

    deduped: list[tuple[str, Path, str]] = []
    seen: set[str] = set()
    for lib_name, path, source in locations:
        key = f"{lib_name}:{path.resolve()}"
        if key not in seen:
            seen.add(key)
            deduped.append((lib_name, path, source))
    return deduped


def search_libraries(
    query: str,
    kind: str = "both",
    project_dir: str = "",
    extra_dirs: list[str] | None = None,
    limit: int = 25,
) -> dict[str, Any]:
    """Search installed KiCad, project-local, and extra directories for `.kicad_mod` / `.kicad_sym` items."""
    q = query.strip().lower()
    if not q:
        return {"status": "error", "error": "query is required for library search."}

    norm_kind = kind.strip().lower()
    if norm_kind not in ("footprint", "symbol", "both"):
        return {"status": "error", "error": f"Unsupported kind '{kind}'. Use: footprint, symbol, both."}

    cap = max(1, min(int(limit or 25), 200))
    matches: list[dict[str, Any]] = []

    if norm_kind in ("footprint", "both"):
        for lib_name, pretty_dir, source in _collect_library_locations("footprint", project_dir, extra_dirs):
            if not pretty_dir.is_dir():
                continue
            for mod_file in sorted(pretty_dir.glob("*.kicad_mod")):
                full_id = f"{lib_name}:{mod_file.stem}"
                if q in mod_file.stem.lower() or q in full_id.lower():
                    matches.append({
                        "kind": "footprint",
                        "lib_name": lib_name,
                        "name": mod_file.stem,
                        "full_id": full_id,
                        "path": str(mod_file),
                        "source": source,
                    })
                    if len(matches) >= cap:
                        return {"status": "ok", "query": query, "count": len(matches), "truncated": True, "matches": matches}

    if norm_kind in ("symbol", "both"):
        for lib_name, sym_file, source in _collect_library_locations("symbol", project_dir, extra_dirs):
            if not sym_file.is_file():
                continue
            text = sym_file.read_text(encoding="utf-8", errors="replace")
            for sym_name in _SYMBOL_DEF_RE.findall(text):
                full_id = f"{lib_name}:{sym_name}"
                if q in sym_name.lower() or q in full_id.lower():
                    matches.append({
                        "kind": "symbol",
                        "lib_name": lib_name,
                        "name": sym_name,
                        "full_id": full_id,
                        "path": str(sym_file),
                        "source": source,
                    })
                    if len(matches) >= cap:
                        return {"status": "ok", "query": query, "count": len(matches), "truncated": True, "matches": matches}

    return {
        "status": "ok",
        "query": query,
        "count": len(matches),
        "truncated": False,
        "matches": matches,
    }


def verify_library_asset(
    path: str,
    kind: str = "auto",
    cli: Any | None = None,
) -> dict[str, Any]:
    """Verify a `.kicad_mod` or `.kicad_sym` file structurally and optionally via `kicad-cli`."""
    target = Path(path).expanduser().resolve()
    if not target.exists():
        return {"status": "error", "valid": False, "error": f"File not found: {target}"}

    norm_kind = kind.strip().lower()
    if norm_kind == "auto":
        if target.suffix == ".kicad_mod":
            norm_kind = "footprint"
        elif target.suffix == ".kicad_sym":
            norm_kind = "symbol"
        else:
            return {"status": "error", "valid": False, "error": f"Cannot infer asset kind from extension '{target.suffix}'."}

    text = target.read_text(encoding="utf-8", errors="replace")
    balanced, balance_err = _check_sexpr_balance(text)
    if not balanced:
        return {"status": "error", "valid": False, "kind": norm_kind, "path": str(target), "error": balance_err}

    details: dict[str, Any] = {}
    if norm_kind == "footprint":
        if not text.lstrip().startswith("(footprint "):
            return {"status": "error", "valid": False, "kind": "footprint", "path": str(target), "error": "Missing '(footprint ...)' root node."}
        info = inspect_footprint_files([str(target)])
        fps = info.get("footprints") or []
        if not fps:
            return {"status": "error", "valid": False, "kind": "footprint", "path": str(target), "error": "Failed to inspect footprint pads/bounds."}
        details = fps[0]
    elif norm_kind == "symbol":
        if not text.lstrip().startswith("(kicad_symbol_lib"):
            return {"status": "error", "valid": False, "kind": "symbol", "path": str(target), "error": "Missing '(kicad_symbol_lib ...)' root node."}
        symbols = _SYMBOL_DEF_RE.findall(text)
        if not symbols:
            return {"status": "error", "valid": False, "kind": "symbol", "path": str(target), "error": "No symbol definitions found in '.kicad_sym'."}
        details = {"symbols": symbols, "symbol_count": len(symbols), "pin_count": len(_PIN_DEF_RE.findall(text))}
    else:
        return {"status": "error", "valid": False, "error": f"Unsupported kind '{kind}'."}

    cli_checked = False
    cli_valid = True
    cli_error: str | None = None
    if cli is not None:
        try:
            res = cli.validate_footprint(str(target)) if norm_kind == "footprint" else cli.validate_symbol(str(target))
            cli_checked = True
            cli_valid = bool(res.get("valid", False))
            if not cli_valid:
                cli_error = str(res.get("error") or res.get("stderr") or "kicad-cli validation failed")
        except Exception as exc:
            cli_checked = False
            cli_error = str(exc)

    valid = bool(balanced and (cli_valid if cli_checked else True))
    return {
        "status": "ok" if valid else "error",
        "valid": valid,
        "kind": norm_kind,
        "path": str(target),
        "cli_checked": cli_checked,
        "cli_error": cli_error,
        "details": details,
    }


def register_project_library(
    project_dir: str,
    lib_name: str,
    kind: str,
    rel_uri: str,
    descr: str = "Project local library",
) -> dict[str, Any]:
    """Register a `${KIPRJMOD}` library entry in `fp-lib-table` or `sym-lib-table`."""
    proj = Path(project_dir).expanduser().resolve()
    proj.mkdir(parents=True, exist_ok=True)
    norm_kind = kind.strip().lower()
    if norm_kind not in ("footprint", "symbol"):
        return {"status": "error", "error": f"Unsupported library kind '{kind}'."}

    table_name = "fp-lib-table" if norm_kind == "footprint" else "sym-lib-table"
    root_tag = "fp_lib_table" if norm_kind == "footprint" else "sym_lib_table"
    table_path = proj / table_name
    full_uri = f"${{KIPRJMOD}}/{rel_uri.lstrip('/')}"
    entry = f'  (lib (name "{lib_name}")(type "KiCad")(uri "{full_uri}")(options "")(descr "{descr}"))'

    if table_path.is_file():
        content = table_path.read_text(encoding="utf-8", errors="replace")
        if f'(name "{lib_name}")' in content:
            return {"status": "ok", "table_path": str(table_path), "lib_name": lib_name, "uri": full_uri, "added": False}
        idx = content.rfind(")")
        if idx != -1:
            updated = content[:idx].rstrip() + "\n" + entry + "\n)\n"
        else:
            updated = f"({root_tag}\n  (version 7)\n{entry}\n)\n"
    else:
        updated = f"({root_tag}\n  (version 7)\n{entry}\n)\n"

    table_path.write_text(updated, encoding="utf-8")
    return {"status": "ok", "table_path": str(table_path), "lib_name": lib_name, "uri": full_uri, "added": True}


def _download_to_temp(url: str, tmp_dir: Path) -> Path:
    """Download an HTTP(S) `.kicad_mod` or `.kicad_sym` asset safely into `tmp_dir`."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme '{parsed.scheme}'; only http/https allowed.")
    filename = Path(parsed.path).name or "downloaded_asset"
    dest = tmp_dir / filename
    req = urllib.request.Request(url, headers={"User-Agent": "kicad-orchestrator/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = resp.read(5 * 1024 * 1024)
    dest.write_bytes(data)
    return dest


def install_library_asset(
    source: str,
    project_dir: str,
    lib_name: str = "Project_Local",
    kind: str = "auto",
    cli: Any | None = None,
) -> dict[str, Any]:
    """Fetch (file or URL), verify, install into `<project_dir>`, and register in `fp-lib-table`/`sym-lib-table`."""
    proj = Path(project_dir).expanduser().resolve()
    proj.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="kicad_lib_import_") as tmp:
        tmp_dir = Path(tmp)
        is_url = source.strip().lower().startswith(("http://", "https://"))
        try:
            src_path = _download_to_temp(source.strip(), tmp_dir) if is_url else Path(source).expanduser().resolve()
        except Exception as exc:
            return {"status": "error", "error": f"Failed to load source '{source}': {exc}"}

        if not src_path.is_file():
            return {"status": "error", "error": f"Source file does not exist: {src_path}"}

        ver = verify_library_asset(str(src_path), kind=kind, cli=cli)
        if not ver.get("valid"):
            return {
                "status": "error",
                "error": f"Verification failed before install: {ver.get('error') or ver.get('cli_error')}",
                "verification": ver,
            }

        asset_kind = ver["kind"]
        if asset_kind == "footprint":
            pretty_dir = proj / f"{lib_name}.pretty"
            pretty_dir.mkdir(parents=True, exist_ok=True)
            dest = pretty_dir / src_path.name
            shutil.copy2(src_path, dest)
            reg = register_project_library(str(proj), lib_name, "footprint", f"{lib_name}.pretty")
            full_id = f"{lib_name}:{dest.stem}"
        else:
            dest = proj / f"{lib_name}.kicad_sym"
            incoming_text = src_path.read_text(encoding="utf-8", errors="replace")
            if dest.is_file():
                try:
                    from core.sexpr import merge_kicad_symbol_lib
                except ImportError:
                    from .core.sexpr import merge_kicad_symbol_lib
                merged_text, merged_syms = merge_kicad_symbol_lib(
                    dest.read_text(encoding="utf-8", errors="replace"),
                    incoming_text,
                )
                dest.write_text(merged_text, encoding="utf-8")
                syms = merged_syms or ((ver.get("details") or {}).get("symbols") or [dest.stem])
            else:
                shutil.copy2(src_path, dest)
                syms = (ver.get("details") or {}).get("symbols") or [dest.stem]
            reg = register_project_library(str(proj), lib_name, "symbol", f"{lib_name}.kicad_sym")
            full_id = f"{lib_name}:{syms[0]}"

    return {
        "status": "ok",
        "kind": asset_kind,
        "lib_name": lib_name,
        "full_id": full_id,
        "installed_path": str(dest),
        "lib_table": reg,
        "verification": ver,
    }
