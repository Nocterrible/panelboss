"""Detection-tab faces flyout (faces-flyout-042, v0.4.2).

SIZE LAW: single dialog class + small mixin (~330 lines); the pure
copy/state machinery lives in _facesdata.py, so both halves stay under
the 450-line cap. UI talks to the monitor through its events queue only
(no direct camera open); identity_shots thumbnails are decoded just
while this dialog lives.
"""

from __future__ import annotations

import logging
import os
import tkinter as tk

import cv2
import customtkinter as ctk
import numpy as np
from PIL import Image

from .. import theme
from . import _facesdata
from ._scroll import ScrollHost
from ._widgets import SkewCombo

log = logging.getLogger("ui")


class _FacesMixin:
    def _faces_open(self):
        """Raise-if-open (the _wakesnap_open idiom): never stack panes."""
        win = getattr(self, "_faces_win", None)
        if win is not None:
            try:
                if win.winfo_exists():
                    win.deiconify()
                    win.lift()
                    return
            except Exception:
                pass                       # the widget is a ghost
        from ._faces import FacesDialog
        self._faces_win = FacesDialog(self)


class FacesDialog(ctk.CTkToplevel):
    def __init__(self, host):
        super().__init__(host)
        self._host = host
        self._after_id = None
        self._imgs = []                    # strong refs for CTkImage
        self._names_sig = None
        self._shots_sig = None
        self._status_txt = ""
        self._result_txt = ""
        self._switch_synced = None
        self._unk_synced = None
        self._pending_shown = False
        self._last_seq = int((getattr(host.monitor, "_identity_result", None)
                              or {}).get("seq", 0))
        self._name_labels = []
        self._shot_ids = []
        self._shot_combos = {}
        self._shot_entries = {}
        self._shot_assign_btns = {}
        self._shot_enroll_btns = {}
        self._shot_delete_btns = {}
        self.title(_facesdata.TITLE)
        self.configure(fg_color=host.skin.bg)
        self.transient(host)
        self.geometry("480x640")
        self.protocol("WM_DELETE_WINDOW", self._retire)
        self._build(host.skin)
        self._refresh()

    def _build(self, skin):
        pad = theme.S_SECTION
        ctk.CTkLabel(
            self, text=_facesdata.HEADER, font=skin.font(15, "bold"),
            justify="left", anchor="w", wraplength=430,
            **skin.text_style()).pack(anchor="w", fill="x",
                                      padx=pad, pady=(pad, 0))
        ctk.CTkLabel(
            self, text=_facesdata.HEADER_SUB, font=skin.font(11),
            justify="left", anchor="w", wraplength=430,
            **skin.text_style("sub")).pack(anchor="w", fill="x",
                                           padx=pad, pady=(2, 0))
        self.status_lbl = ctk.CTkLabel(
            self, text="", font=skin.font(11), justify="left",
            anchor="w", wraplength=430, **skin.text_style("sub"))
        self.status_lbl.pack(anchor="w", fill="x", padx=pad,
                             pady=(theme.S_ROW, 0))
        self.switch = ctk.CTkSwitch(
            self, text=_facesdata.MAIN_SWITCH, command=self._toggled,
            font=skin.font(12), **skin.switch_style())
        self.switch.pack(anchor="w", padx=pad, pady=(theme.S_ROW, 0))
        ctk.CTkLabel(
            self, text="enrolled", font=skin.font(11),
            justify="left", anchor="w",
            **skin.text_style("sub")).pack(anchor="w", padx=pad,
                                           pady=(theme.S_ROW, 0))
        self.names_box = ctk.CTkFrame(self, fg_color="transparent")
        self.names_box.pack(anchor="w", fill="x", padx=pad)
        line = ctk.CTkFrame(self, fg_color="transparent")
        line.pack(anchor="w", fill="x", padx=pad, pady=(theme.S_FIELD, 0))
        self.name_entry = ctk.CTkEntry(
            line, width=200, font=skin.font(12), placeholder_text="name",
            fg_color=skin.field_bg, border_width=1,
            border_color=skin.border_raised, corner_radius=skin.radius)
        self.name_entry.pack(side="left")
        self.enroll_btn = ctk.CTkButton(
            line, text="enroll from camera", command=self._enroll,
            **skin.secondary())
        self.enroll_btn.pack(side="left", padx=(theme.S_FIELD, 0))
        self.result_lbl = ctk.CTkLabel(
            self, text="", font=skin.font(11), justify="left",
            anchor="w", wraplength=430, **skin.text_style())
        self.result_lbl.pack(anchor="w", fill="x", padx=pad,
                             pady=(theme.S_FIELD, 0))
        ctk.CTkLabel(
            self, text="unknown faces seen", font=skin.font(11),
            justify="left", anchor="w",
            **skin.text_style("sub")).pack(anchor="w", padx=pad,
                                           pady=(theme.S_ROW, 0))
        self.unknown_switch = ctk.CTkSwitch(
            self, text=_facesdata.UNKNOWN_SWITCH,
            command=self._unknown_toggled, font=skin.font(12),
            **skin.switch_style())
        self.unknown_switch.pack(anchor="w", padx=pad)
        ctk.CTkLabel(
            self, text=_facesdata.PRIVACY_LINE, font=skin.font(11),
            justify="left", anchor="w", wraplength=430,
            **skin.text_style("sub")).pack(anchor="w", fill="x", padx=pad,
                                           pady=(2, 0))
        self.shots_host = ScrollHost(self, bg=skin.bg, width=440,
                                     height=260)
        self.shots_host.pack(anchor="w", fill="both", expand=True,
                             padx=pad, pady=(theme.S_ROW, pad))
        self._entry_kw = dict(font=skin.font(12), fg_color=skin.field_bg,
                              border_width=1, border_color=skin.border_raised,
                              corner_radius=skin.radius)
        self._btn_kw = skin.secondary()

    # ----------------------------------------------------------- rendering --
    def _rebuild_names(self, names):
        for w in self.names_box.winfo_children():
            w.destroy()
        self._name_labels = []
        if not names:
            ctk.CTkLabel(
                self.names_box, text=_facesdata.NAMES_EMPTY,
                font=self._host.skin.font(11), justify="left", anchor="w",
                **self._host.skin.text_style("sub")).pack(anchor="w")
            return
        for name, count in names:
            row = ctk.CTkFrame(self.names_box, fg_color="transparent")
            row.pack(anchor="w", fill="x", pady=(theme.S_FIELD, 0))
            lbl = ctk.CTkLabel(
                row, text=_facesdata.names_label(name, count),
                font=self._host.skin.font(12), justify="left", anchor="w")
            lbl.pack(side="left")
            self._name_labels.append(lbl)
            ctk.CTkButton(
                row, text="remove", width=70,
                command=lambda n=name: self._post(("identity_remove", n)),
                **self._host.skin.secondary()).pack(side="right")

    def _rebuild_shots(self, shots, names, enabled, save_on):
        for w in self.shots_host.inner.winfo_children():
            w.destroy()
        self._imgs = []
        self._shot_ids = []
        self._shot_combos = {}
        self._shot_entries = {}
        self._shot_assign_btns = {}
        self._shot_enroll_btns = {}
        self._shot_delete_btns = {}
        if not enabled:
            self._empty_shot(_facesdata.UNKNOWN_NEED_ON)
            return
        if not save_on:
            self._empty_shot(_facesdata.UNKNOWN_NEED_SAVE)
            return
        if not shots:
            self._empty_shot(_facesdata.UNKNOWN_EMPTY)
            return
        skin = self._host.skin
        shots_obj = getattr(self._host.monitor, "identity_shots", None)
        root = getattr(shots_obj, "root", "")
        for shot in shots:
            sid = shot["id"]
            self._shot_ids.append(sid)
            row = ctk.CTkFrame(self.shots_host.inner, fg_color="transparent")
            row.pack(anchor="w", fill="x", pady=(theme.S_FIELD, 0))
            top = ctk.CTkFrame(row, fg_color="transparent")
            top.pack(anchor="w", fill="x")
            bottom = ctk.CTkFrame(row, fg_color="transparent")
            bottom.pack(anchor="w", fill="x")
            art = self._thumb(os.path.join(root, shot.get("file") or ""))
            if art is not None:
                self._imgs.append(art)
                ctk.CTkLabel(top, image=art, text="").pack(side="left")
            ctk.CTkLabel(top, text=_facesdata.shot_caption(shot["ts"]),
                         font=skin.font(10),
                         **skin.text_style("sub")).pack(side="left",
                                                        padx=(theme.S_FIELD, 0))
            self._shot_delete_btns[sid] = ctk.CTkButton(
                top, text="delete", width=58,
                command=lambda i=sid: self._post(
                    ("identity_shot_delete", i)), **self._btn_kw)
            self._shot_delete_btns[sid].pack(side="right")
            values = list(names) if names else [_facesdata.CHOOSE_PERSON]
            combo = SkewCombo(bottom, values=values, width=130,
                              **skin.menu_style())
            combo.set(values[0])
            self._shot_combos[sid] = combo
            combo.pack(side="left")
            self._shot_assign_btns[sid] = ctk.CTkButton(
                bottom, text="assign", width=58,
                command=lambda i=sid, c=combo: self._shot_assign(i, c),
                **self._btn_kw)
            self._shot_assign_btns[sid].pack(
                side="left", padx=(theme.S_FIELD, 0))
            entry = ctk.CTkEntry(
                bottom, width=110, placeholder_text="new name",
                **self._entry_kw)
            self._shot_entries[sid] = entry
            entry.pack(side="left", padx=(theme.S_FIELD, 0))
            self._shot_enroll_btns[sid] = ctk.CTkButton(
                bottom, text="enroll", width=58,
                command=lambda i=sid, e=entry: self._shot_enroll(i, e),
                **self._btn_kw)
            self._shot_enroll_btns[sid].pack(
                side="left", padx=(theme.S_FIELD, 0))

    def _empty_shot(self, text):
        ctk.CTkLabel(self.shots_host.inner, text=text,
                     font=self._host.skin.font(11), justify="left",
                     anchor="w", wraplength=420,
                     **self._host.skin.text_style("sub")).pack(anchor="w")

    @staticmethod
    def _thumb(path):
        try:
            with open(path, "rb") as f:
                data = f.read()
            arr = cv2.imdecode(np.frombuffer(data, np.uint8),
                               cv2.IMREAD_COLOR)
            if arr is None:
                log.debug("faces: a shot refused to decode")
                return None
            rgb = cv2.cvtColor(arr, cv2.COLOR_BGR2RGB)
            img = Image.fromarray(rgb)
            scale = min(72.0 / max(img.width, 1), 72.0 / max(img.height, 1),
                        1.0)
            w = max(1, int(img.width * scale))
            h = max(1, int(img.height * scale))
            img = img.resize((w, h))
            return ctk.CTkImage(light_image=img, dark_image=img, size=(w, h))
        except (OSError, ValueError, tk.TclError):
            log.debug("faces: a shot could not be read")
            return None

    # --------------------------------------------------------------- state --
    def _set_status(self, text):
        if text != self._status_txt:
            self._status_txt = text
            self.status_lbl.configure(text=text)

    def _set_result(self, text):
        if text != self._result_txt:
            self._result_txt = text
            self.result_lbl.configure(text=text)

    def _current_names(self):
        return self._names_sig or []

    def _post(self, event):
        self._host.monitor.events.put(event)

    def _refresh(self):
        try:
            mon = self._host.monitor
            cfg_id = self._host.cfg.get("identity") or {}
            enabled = bool(cfg_id.get("enabled"))
            save_on = bool(cfg_id.get("save_unknown"))
            camera_on = bool((self._host.cfg.get("camera") or {}).get(
                "enabled"))
            identity = getattr(mon, "identity", None)
            building = bool(getattr(mon, "_identity_building", False))
            error = str(getattr(mon, "_identity_error", "") or "")
            pending = getattr(mon, "_identity_pending", None) is not None
            ready = identity is not None
            names = ([(n, int(identity.store.count(n)))
                      for n in identity.store.names()]
                     if identity is not None else [])
            shots_obj = getattr(mon, "identity_shots", None)
            shots = shots_obj.snapshot() if shots_obj is not None else []
            res = getattr(mon, "_identity_result", {}) or {}

            cur = bool(self.switch.get())
            if cur != enabled or self._switch_synced != enabled:
                self._switch_synced = enabled
                if cur != enabled:
                    (self.switch.select() if enabled
                     else self.switch.deselect())
            cur = bool(self.unknown_switch.get())
            if cur != save_on or self._unk_synced != save_on:
                self._unk_synced = save_on
                if cur != save_on:
                    (self.unknown_switch.select() if save_on
                     else self.unknown_switch.deselect())
            self._set_status(_facesdata.status_line(
                enabled, building, error, ready, camera_on, len(names)))
            seq = int(res.get("seq", 0))
            if seq != self._last_seq:
                self._last_seq = seq
                self._set_result(_facesdata.result_line(res))
                self._pending_shown = False
            elif pending:
                self._set_result(_facesdata.PENDING_LINE)
                self._pending_shown = True
            elif self._pending_shown:
                pass                       # keep the last result's text

            sig = tuple(names)
            if sig != self._names_sig:
                self._names_sig = sig
                self._rebuild_names(names)
            sig = (tuple((s["id"], s["ts"], s.get("file")) for s in shots),
                   tuple(n for n, _ in names), enabled, save_on)
            if sig != self._shots_sig:
                self._shots_sig = sig
                self._rebuild_shots(shots, names, enabled, save_on)
            self._after_id = self.after(300, self._refresh)
        except tk.TclError:
            pass

    # ------------------------------------------------------------ commands --
    def _toggled(self):
        self._post(("identity_enabled", bool(self.switch.get())))

    def _unknown_toggled(self):
        self._host.cfg.setdefault("identity", {})["save_unknown"] = \
            bool(self.unknown_switch.get())
        self._host._save()
        self._refresh()

    def _enroll(self):
        name = _facesdata.clean_name(self.name_entry.get())
        if not name:
            self._set_result(_facesdata.result_line(
                {"kind": "enroll", "ok": False, "reason": "bad_name"}))
            return
        ev = self._host.monitor.events
        ev.put(("preview", 2.0))
        ev.put(("identity_enroll", name))

    def _shot_assign(self, shot_id, combo):
        chosen = combo.get()
        names = [n for n, _ in self._current_names()]
        if chosen in names:
            self._post(("identity_shot_assign",
                        {"id": shot_id, "name": chosen}))
        else:
            self._set_result(_facesdata.PICKS_NONE)

    def _shot_enroll(self, shot_id, entry):
        name = _facesdata.clean_name(entry.get())
        if not name:
            self._set_result(_facesdata.result_line(
                {"kind": "shot", "ok": False, "reason": "bad_name"}))
            return
        self._post(("identity_shot_assign",
                    {"id": shot_id, "name": name}))

    # --------------------------------------------------------------- close --
    def _retire(self):
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except (ValueError, tk.TclError):
                pass
            self._after_id = None
        self.withdraw()
        self.after(0, self.destroy)

    def destroy(self):
        if getattr(self, "_after_id", None) is not None:
            try:
                self.after_cancel(self._after_id)
            except (ValueError, tk.TclError):
                pass
            self._after_id = None
        super().destroy()
