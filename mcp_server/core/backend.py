"""Dual PCB backend architecture: deterministic HeadlessFileBackend + optional live KiCad 10 IPCBackend."""

from __future__ import annotations

import importlib
import os
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

from .models import BackendStatus

BackendMode = Literal["auto", "headless", "ipc"]


@runtime_checkable
class PCBBackend(Protocol):
    """Protocol shared by headless file-based editing and live KiCad 10 IPC editing."""

    mode: str

    def get_status(self, pcb_path: str = "") -> BackendStatus: ...

    def move_footprints(
        self,
        pcb_path: str,
        placements: dict[str, dict[str, Any]],
        output_path: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]: ...

    def add_traces(
        self,
        pcb_path: str,
        segments: list[dict[str, Any]] | None = None,
        vias: list[dict[str, Any]] | None = None,
        output_path: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]: ...

    def refill_zones(
        self,
        pcb_path: str,
        output_path: str | None = None,
        force_when_locked: bool = False,
    ) -> dict[str, Any]: ...


def _same_path(a: str, b: str) -> bool:
    """Compare two filesystem paths safely across Windows/POSIX casing."""
    if not a or not b:
        return False
    try:
        pa = Path(a).expanduser().resolve()
        pb = Path(b).expanduser().resolve()
        return os.path.normcase(str(pa)) == os.path.normcase(str(pb))
    except OSError:
        return os.path.normcase(a) == os.path.normcase(b)


def _import_kipy() -> Any | None:
    """Import `kipy` (`kicad-python`) lazily when installed."""
    try:
        return importlib.import_module("kipy")
    except Exception:
        return None


class HeadlessFileBackend:
    """Deterministic file-based backend (pure Python S-expr + kicad-cli) for RL/GRPO, Colab, and CI."""

    mode = "headless"

    def get_status(self, pcb_path: str = "") -> BackendStatus:
        kipy_mod = _import_kipy()
        return BackendStatus(
            requested_mode=os.environ.get("KICAD_BACKEND", "auto").strip().lower() or "auto",
            active_backend="headless",
            kipy_installed=kipy_mod is not None,
            gui_connected=False,
            session_pinned_ipc=False,
            note="Deterministic headless file + kicad-cli backend active.",
        )

    def move_footprints(
        self,
        pcb_path: str,
        placements: dict[str, dict[str, Any]],
        output_path: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        try:
            import pcb_editor
        except ImportError:
            from .. import pcb_editor
        res = pcb_editor.edit_pcb_layout(
            pcb_path=pcb_path,
            footprint_placements=placements,
            output_path=output_path,
            dry_run=dry_run,
        )
        res.setdefault("backend", "headless")
        return res

    def add_traces(
        self,
        pcb_path: str,
        segments: list[dict[str, Any]] | None = None,
        vias: list[dict[str, Any]] | None = None,
        output_path: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        try:
            import pcb_editor
        except ImportError:
            from .. import pcb_editor
        res = pcb_editor.edit_pcb_traces(
            pcb_path=pcb_path,
            add_segments=segments,
            add_vias=vias,
            output_path=output_path,
            dry_run=dry_run,
        )
        res.setdefault("backend", "headless")
        return res

    def refill_zones(
        self,
        pcb_path: str,
        output_path: str | None = None,
        force_when_locked: bool = False,
    ) -> dict[str, Any]:
        try:
            from cli_wrapper import KiCadCLI
        except ImportError:
            from ..cli_wrapper import KiCadCLI
        res = KiCadCLI().refill_pcb_zones(
            pcb_path=pcb_path,
            output_path=output_path,
            force_when_locked=force_when_locked,
        )
        res.setdefault("backend", "headless")
        return res


class KiCadIPCBackend:
    """Live KiCad 10 GUI backend via `kicad-python` (`kipy`) with session pinning and atomic Undo commits."""

    mode = "ipc"

    def __init__(
        self,
        socket_path: str | None = None,
        client_factory: Any | None = None,
    ) -> None:
        self.socket_path = socket_path or os.environ.get("KICAD_API_SOCKET") or None
        self._client_factory = client_factory

    def _connect(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory()
        kipy_mod = _import_kipy()
        if kipy_mod is None:
            raise RuntimeError("kicad-python (`kipy`) is not installed. Install optional extra `kicad-orchestrator[ipc]`.")
        kwargs: dict[str, Any] = {"client_name": "kicad-orchestrator"}
        if self.socket_path:
            kwargs["socket_path"] = self.socket_path
        return kipy_mod.KiCad(**kwargs)

    def _extract_open_doc_paths(self, client: Any) -> list[str]:
        docs: list[str] = []
        raw_docs: list[Any] = []
        try:
            kipy_types = importlib.import_module("kipy.proto.common.types")
            doc_type = kipy_types.DocumentType.DOCTYPE_PCB
            raw_docs = list(client.get_open_documents(doc_type) or [])
        except TypeError:
            try:
                raw_docs = list(client.get_open_documents() or [])
            except Exception:
                return docs
        except Exception:
            try:
                raw_docs = list(client.get_open_documents() or [])
            except Exception:
                return docs

        for doc in raw_docs:
            if isinstance(doc, dict):
                path_val = doc.get("path") or doc.get("board_filename")
                if path_val:
                    docs.append(str(path_val))
                continue
            fname = getattr(doc, "board_filename", None) or getattr(doc, "filename", None)
            proj = getattr(doc, "project", None)
            proj_path = getattr(proj, "path", None) if proj is not None else None
            if proj_path and fname and not Path(str(fname)).is_absolute():
                docs.append(str(Path(str(proj_path)) / str(fname)))
            elif fname:
                docs.append(str(fname))
            elif getattr(doc, "path", None):
                docs.append(str(getattr(doc, "path")))
        return docs

    def is_board_open_in_gui(self, pcb_path: str) -> tuple[bool, Any | None, list[str]]:
        """Session-pinning check: return `(True, client, open_docs)` only if `pcb_path` is open in KiCad GUI."""
        if not pcb_path:
            return False, None, []
        try:
            client = self._connect()
            open_docs = self._extract_open_doc_paths(client)
            matched = any(_same_path(doc, pcb_path) for doc in open_docs)
            if not matched:
                try:
                    board = client.get_board()
                    bname = getattr(board, "name", "") or ""
                    if bname and Path(pcb_path).name.lower() == Path(str(bname)).name.lower():
                        matched = True
                except Exception:
                    pass
            return matched, client, open_docs
        except Exception:
            return False, None, []

    def get_status(self, pcb_path: str = "") -> BackendStatus:
        kipy_mod = _import_kipy()
        req_mode = os.environ.get("KICAD_BACKEND", "auto").strip().lower() or "auto"
        if kipy_mod is None and self._client_factory is None:
            return BackendStatus(
                requested_mode=req_mode,
                active_backend="headless",
                kipy_installed=False,
                gui_connected=False,
                session_pinned_ipc=False,
                note="kicad-python (`kipy`) not installed; using headless backend.",
            )
        try:
            client = self._connect()
            ver = str(client.get_version()) if hasattr(client, "get_version") else None
            open_docs = self._extract_open_doc_paths(client)
            pinned = bool(pcb_path) and any(_same_path(d, pcb_path) for d in open_docs)
            return BackendStatus(
                requested_mode=req_mode,
                active_backend="ipc" if (pinned or not pcb_path) else "headless",
                kipy_installed=True,
                gui_connected=True,
                session_pinned_ipc=pinned,
                open_documents=open_docs,
                kicad_ipc_version=ver,
                note=(
                    "Live KiCad 10 IPC API connected and pinned to open board."
                    if pinned
                    else "KiCad 10 IPC API reachable (open target .kicad_pcb in KiCad GUI to pin live session)."
                ),
            )
        except Exception as exc:
            return BackendStatus(
                requested_mode=req_mode,
                active_backend="headless",
                kipy_installed=True,
                gui_connected=False,
                session_pinned_ipc=False,
                note=f"KiCad GUI IPC server not reachable ({exc}); using headless backend.",
            )

    def move_footprints(
        self,
        pcb_path: str,
        placements: dict[str, dict[str, Any]],
        output_path: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        matched, client, _docs = self.is_board_open_in_gui(pcb_path)
        if not matched or client is None:
            return {
                "status": "error",
                "backend": "ipc",
                "error": f"Board '{pcb_path}' is not open in live KiCad IPC GUI (session pinning refused).",
            }
        if dry_run:
            return {
                "status": "dry_run",
                "backend": "ipc",
                "realtime": True,
                "planned_moves": sorted(placements.keys()),
            }

        board = client.get_board()
        commit = board.begin_commit()
        moved: list[str] = []
        flipped: list[str] = []
        try:
            from_mm = None
            kipy_geom = None
            bl_b_cu: Any = 34  # BoardLayer.BL_B_Cu in kicad-python protobuf
            try:
                kipy_geom = importlib.import_module("kipy.geometry")
                from_mm = importlib.import_module("kipy.util.units").from_mm
                bt_pb2 = importlib.import_module("kipy.proto.board.board_types_pb2")
                bl_b_cu = getattr(bt_pb2.BoardLayer, "BL_B_Cu", 34)
            except Exception:
                pass

            def _is_fp_on_back(fp_obj: Any) -> bool:
                lyr = getattr(fp_obj, "layer", None)
                if lyr == bl_b_cu:
                    return True
                s = str(lyr).upper()
                return "B_CU" in s or "B.CU" in s

            fps = board.get_footprints()
            to_update: list[Any] = []
            to_flip: list[Any] = []
            for fp in fps:
                ref = getattr(fp, "reference_field", None)
                ref_text = getattr(getattr(ref, "text", None), "value", None) or getattr(fp, "reference", "")
                if ref_text not in placements:
                    continue
                spec = placements[ref_text]
                rot_val = spec.get("rotation", spec.get("rotation_deg"))
                x_val = spec.get("x", spec.get("x_mm"))
                y_val = spec.get("y", spec.get("y_mm"))
                old_rot_deg = 0.0
                if rot_val is not None:
                    cur_ori = getattr(fp, "orientation", None)
                    if hasattr(cur_ori, "degrees"):
                        old_rot_deg = float(cur_ori.degrees)
                    elif isinstance(cur_ori, (int, float)):
                        old_rot_deg = float(cur_ori)
                if x_val is not None and y_val is not None:
                    tx_mm, ty_mm = float(x_val), float(y_val)
                    anchor = str(spec.get("anchor", "origin")).strip().lower()
                    if anchor == "center" and hasattr(board, "get_item_bounding_box"):
                        try:
                            import math as _math

                            bbox = board.get_item_bounding_box(fp, include_text=False)
                            if bbox is not None and hasattr(bbox, "center"):
                                c_pt = bbox.center()
                                cur_pos = getattr(fp, "position", None)
                                d_rad = _math.radians(float(rot_val) - old_rot_deg) if rot_val is not None else 0.0
                                cos_d, sin_d = _math.cos(d_rad), _math.sin(d_rad)
                                if hasattr(cur_pos, "x") and kipy_geom is not None and from_mm is not None:
                                    ox_nm = int(getattr(c_pt, "x", 0)) - int(getattr(cur_pos, "x", 0))
                                    oy_nm = int(getattr(c_pt, "y", 0)) - int(getattr(cur_pos, "y", 0))
                                    rox_nm = int(round(ox_nm * cos_d + oy_nm * sin_d))
                                    roy_nm = int(round(-ox_nm * sin_d + oy_nm * cos_d))
                                    fp.position = kipy_geom.Vector2.from_xy(
                                        from_mm(tx_mm) - rox_nm,
                                        from_mm(ty_mm) - roy_nm,
                                    )
                                elif hasattr(cur_pos, "x"):
                                    ox = float(getattr(c_pt, "x", 0.0)) - float(getattr(cur_pos, "x", 0.0))
                                    oy = float(getattr(c_pt, "y", 0.0)) - float(getattr(cur_pos, "y", 0.0))
                                    rox = ox * cos_d + oy * sin_d
                                    roy = -ox * sin_d + oy * cos_d
                                    fp.position = (tx_mm - rox, ty_mm - roy)
                                elif isinstance(cur_pos, (tuple, list)) and len(cur_pos) >= 2:
                                    cx_v = float(getattr(c_pt, "x", c_pt[0] if isinstance(c_pt, (tuple, list)) else 0.0))
                                    cy_v = float(getattr(c_pt, "y", c_pt[1] if isinstance(c_pt, (tuple, list)) else 0.0))
                                    ox = cx_v - float(cur_pos[0])
                                    oy = cy_v - float(cur_pos[1])
                                    rox = ox * cos_d + oy * sin_d
                                    roy = -ox * sin_d + oy * cos_d
                                    fp.position = (tx_mm - rox, ty_mm - roy)
                                else:
                                    fp.position = (
                                        kipy_geom.Vector2.from_xy(from_mm(tx_mm), from_mm(ty_mm))
                                        if (kipy_geom is not None and from_mm is not None)
                                        else (tx_mm, ty_mm)
                                    )
                            else:
                                fp.position = (
                                    kipy_geom.Vector2.from_xy(from_mm(tx_mm), from_mm(ty_mm))
                                    if (kipy_geom is not None and from_mm is not None)
                                    else (tx_mm, ty_mm)
                                )
                        except Exception:
                            fp.position = (
                                kipy_geom.Vector2.from_xy(from_mm(tx_mm), from_mm(ty_mm))
                                if (kipy_geom is not None and from_mm is not None)
                                else (tx_mm, ty_mm)
                            )
                    elif kipy_geom is not None and from_mm is not None:
                        fp.position = kipy_geom.Vector2.from_xy(from_mm(tx_mm), from_mm(ty_mm))
                    else:
                        fp.position = (tx_mm, ty_mm)
                if rot_val is not None:
                    if kipy_geom is not None and hasattr(kipy_geom, "Angle"):
                        fp.orientation = kipy_geom.Angle.from_degrees(float(rot_val))
                    else:
                        fp.orientation = float(rot_val)
                to_update.append(fp)
                moved.append(ref_text)

                on_back = _is_fp_on_back(fp)
                raw_lyr = str(spec.get("layer", spec.get("side", ""))).strip().lower()
                need_flip = False
                if spec.get("flip"):
                    need_flip = True
                elif raw_lyr in ("b", "back", "bottom", "b.cu") and not on_back:
                    need_flip = True
                elif raw_lyr in ("f", "front", "top", "f.cu") and on_back:
                    need_flip = True
                if need_flip:
                    to_flip.append((ref_text, fp))

            if to_update:
                board.update_items(to_update)
            if to_flip and hasattr(board, "flip_items"):
                board.flip_items([fp for _, fp in to_flip])
                flipped.extend(r for r, _ in to_flip)
            board.push_commit(commit, f"kicad-orchestrator: move {len(moved)} footprint(s)")
            return {
                "status": "ok",
                "backend": "ipc",
                "realtime": True,
                "saved_path": str(Path(pcb_path).expanduser().resolve()),
                "moved_footprints": sorted(moved),
                "flipped_footprints": sorted(flipped),
            }
        except Exception as exc:
            try:
                board.drop_commit(commit)
            except Exception:
                pass
            return {"status": "error", "backend": "ipc", "error": f"Live IPC move failed (rolled back): {exc}"}

    def add_traces(
        self,
        pcb_path: str,
        segments: list[dict[str, Any]] | None = None,
        vias: list[dict[str, Any]] | None = None,
        output_path: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        matched, client, _docs = self.is_board_open_in_gui(pcb_path)
        if not matched or client is None:
            return {
                "status": "error",
                "backend": "ipc",
                "error": f"Board '{pcb_path}' is not open in live KiCad IPC GUI.",
            }
        if dry_run:
            return {
                "status": "dry_run",
                "backend": "ipc",
                "realtime": True,
                "planned_segments": len(segments or []),
                "planned_vias": len(vias or []),
            }
        board = client.get_board()
        commit = board.begin_commit()
        try:
            bt = importlib.import_module("kipy.board_types")
            geom = importlib.import_module("kipy.geometry")
            from_mm = importlib.import_module("kipy.util.units").from_mm

            nets_by_name = {getattr(n, "name", ""): n for n in (board.get_nets() or [])}
            items: list[Any] = []
            for seg in segments or []:
                tr = bt.Track()
                tr.start = geom.Vector2.from_xy(from_mm(float(seg["start"][0])), from_mm(float(seg["start"][1])))
                tr.end = geom.Vector2.from_xy(from_mm(float(seg["end"][0])), from_mm(float(seg["end"][1])))
                tr.width = from_mm(float(seg.get("width", 0.25)))
                if seg.get("net") in nets_by_name:
                    tr.net = nets_by_name[seg["net"]]
                if hasattr(board, "get_layer_by_name") and seg.get("layer"):
                    tr.layer = board.get_layer_by_name(str(seg["layer"]))
                items.append(tr)
            for via in vias or []:
                v = bt.Via()
                v.position = geom.Vector2.from_xy(from_mm(float(via["at"][0])), from_mm(float(via["at"][1])))
                v.diameter = from_mm(float(via.get("size", 0.6)))
                v.drill_diameter = from_mm(float(via.get("drill", 0.3)))
                if via.get("net") in nets_by_name:
                    v.net = nets_by_name[via["net"]]
                items.append(v)

            if items:
                board.create_items(items)
            board.push_commit(commit, f"kicad-orchestrator: add {len(items)} copper item(s)")
            return {
                "status": "ok",
                "backend": "ipc",
                "realtime": True,
                "added_segments": len(segments or []),
                "added_vias": len(vias or []),
            }
        except Exception as exc:
            try:
                board.drop_commit(commit)
            except Exception:
                pass
            return {"status": "error", "backend": "ipc", "error": f"Live IPC trace commit failed (rolled back): {exc}"}

    def refill_zones(
        self,
        pcb_path: str,
        output_path: str | None = None,
        force_when_locked: bool = False,
    ) -> dict[str, Any]:
        matched, client, _docs = self.is_board_open_in_gui(pcb_path)
        if not matched or client is None:
            return {"status": "error", "backend": "ipc", "error": f"Board '{pcb_path}' is not open in live KiCad IPC GUI."}
        board = client.get_board()
        board.refill_zones(block=True)
        return {"status": "ok", "backend": "ipc", "realtime": True, "saved_path": str(Path(pcb_path).expanduser().resolve())}


def get_backend_status(pcb_path: str = "", client_factory: Any | None = None) -> BackendStatus:
    """Inspect active backend mode and optional live KiCad 10 IPC connectivity."""
    req_mode = os.environ.get("KICAD_BACKEND", "auto").strip().lower() or "auto"
    if req_mode == "headless":
        return HeadlessFileBackend().get_status(pcb_path)
    ipc = KiCadIPCBackend(client_factory=client_factory)
    return ipc.get_status(pcb_path)


def resolve_backend(
    pcb_path: str = "",
    mode: str | None = None,
    client_factory: Any | None = None,
) -> PCBBackend:
    """Resolve `HeadlessFileBackend` or session-pinned `KiCadIPCBackend` according to mode and open GUI state."""
    eff_mode = (mode or os.environ.get("KICAD_BACKEND", "auto")).strip().lower()
    if eff_mode == "headless":
        return HeadlessFileBackend()
    ipc = KiCadIPCBackend(client_factory=client_factory)
    if eff_mode == "ipc":
        return ipc
    matched, _client, _docs = ipc.is_board_open_in_gui(pcb_path)
    return ipc if matched else HeadlessFileBackend()
