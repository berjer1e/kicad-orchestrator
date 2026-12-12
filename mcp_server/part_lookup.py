"""Component & datasheet lookup combining JLCPCB/LCSC catalog metadata with local KiCad libraries."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

try:
    import library_manager
except ImportError:
    from . import library_manager

JLCPCB_SEARCH_URL = "https://cart.jlcpcb.com/shoppingCart/smtGood/selectSmtComponentList"
_VOLTAGE_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:V|VDC|VAC)\b")
_CURRENT_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:mA|A)\b")
_PITCH_RE = re.compile(r"\b(0\.4|0\.5|0\.65|0\.8|1\.0|1\.27|2\.0|2\.54)\s*mm\b")


def query_jlcpcb_catalog(query: str, limit: int = 5, timeout_s: int = 8) -> dict[str, Any]:
    """Query the public JLCPCB/LCSC SMT catalog for MPN, LCSC code, package, stock, and datasheet URL."""
    payload = json.dumps({
        "keyword": query.strip(),
        "currentPage": 1,
        "pageSize": max(1, min(int(limit or 5), 20)),
    }).encode("utf-8")
    req = urllib.request.Request(
        JLCPCB_SEARCH_URL,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (compatible; kicad-orchestrator/1.0)",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = json.loads(resp.read(1024 * 1024).decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        return {"status": "offline", "error": str(exc), "parts": []}

    page_info = (raw.get("data") or {}).get("componentPageInfo") or {}
    rows = page_info.get("list") or []
    parts: list[dict[str, Any]] = []
    for row in rows[: max(1, int(limit or 5))]:
        prices = row.get("componentPrices") or []
        unit_price = prices[0].get("productPrice") if prices and isinstance(prices[0], dict) else None
        parts.append({
            "lcsc": str(row.get("componentCode") or ""),
            "mpn": str(row.get("componentModelEn") or ""),
            "manufacturer": str(row.get("componentBrandEn") or ""),
            "package": str(row.get("componentSpecificationEn") or ""),
            "category": str(row.get("componentTypeEn") or ""),
            "description": str(row.get("describe") or ""),
            "stock": int(row.get("stockCount") or 0),
            "basic_part": str(row.get("componentLibraryType") or "").lower() == "base",
            "unit_price_usd": unit_price,
            "datasheet_url": str(row.get("dataManualUrl") or ""),
        })
    return {"status": "ok", "count": len(parts), "parts": parts}


def extract_datasheet_hints(pdf_or_text_path: str) -> dict[str, Any]:
    """Extract voltage, current, and package pitch hints from a local datasheet PDF or text file."""
    target = Path(pdf_or_text_path).expanduser().resolve()
    if not target.is_file():
        return {"status": "error", "error": f"Datasheet file not found: {target}"}

    text = ""
    if target.suffix.lower() == ".pdf":
        try:
            import pypdf  # type: ignore

            reader = pypdf.PdfReader(str(target))
            text = "\n".join((page.extract_text() or "") for page in reader.pages[:8])
        except Exception:
            raw_bytes = target.read_bytes()[:2_000_000]
            text = raw_bytes.decode("latin-1", errors="ignore")
    else:
        text = target.read_text(encoding="utf-8", errors="replace")[:500_000]

    voltages = sorted(set(_VOLTAGE_RE.findall(text)))[:10]
    currents = sorted(set(_CURRENT_RE.findall(text)))[:10]
    pitches = sorted(set(_PITCH_RE.findall(text)))[:8]
    return {
        "status": "ok",
        "path": str(target),
        "voltages_v": voltages,
        "currents": currents,
        "pitches_mm": pitches,
        "text_length": len(text),
    }


def lookup_part(
    query: str,
    project_dir: str = "",
    extra_dirs: list[str] | None = None,
    online: bool = True,
    limit: int = 5,
    datasheet_path: str = "",
) -> dict[str, Any]:
    """Look up a component across local KiCad libraries and (optionally) JLCPCB/LCSC catalog + datasheet hints."""
    q = query.strip()
    if not q and not datasheet_path:
        return {"status": "error", "error": "lookup_part requires 'query' or 'datasheet_path'."}

    local_matches: dict[str, Any] = {"status": "skipped", "matches": []}
    if q:
        local_matches = library_manager.search_libraries(
            query=q,
            kind="both",
            project_dir=project_dir,
            extra_dirs=extra_dirs,
            limit=max(5, int(limit or 5) * 2),
        )

    catalog: dict[str, Any] = {"status": "skipped", "parts": []}
    if online and q:
        catalog = query_jlcpcb_catalog(q, limit=limit)

    ds_hints: dict[str, Any] | None = None
    if datasheet_path:
        ds_hints = extract_datasheet_hints(datasheet_path)

    return {
        "status": "ok",
        "query": q,
        "kicad_library_matches": local_matches.get("matches", []),
        "catalog_status": catalog.get("status"),
        "catalog_parts": catalog.get("parts", []),
        "datasheet_hints": ds_hints,
        "recommended_next_step": (
            "Use matching KiCad library symbol/footprint directly."
            if local_matches.get("matches")
            else "Install verified external .kicad_mod/.kicad_sym via module(action='install') or generate parametrically via module(action='generate_custom')."
        ),
    }
