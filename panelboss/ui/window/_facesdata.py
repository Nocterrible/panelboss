"""Pure copy/state helpers for the Detection-tab faces flyout (v0.4.2).

No Tk or cv2 imports: the strings the flyout shows and the translation
of monitor state into lines live here so they can be tested headless.
"""

from __future__ import annotations

import time

TITLE = "Faces - who is here"
BUTTON = "faces (who is here)"
HEADER = "Who is here"
HEADER_SUB = ("turns on face recognition for the presence signal and "
              "enrols people by name - applied live, no restart needed.")
MAIN_SWITCH = "recognise enrolled faces (who is here)"
UNKNOWN_SWITCH = "save screenshots of unrecognised faces"
PRIVACY_LINE = ("screenshots of unrecognised faces are saved only when this is on; "
                "named people are saved as face vectors. shots are kept in the "
                "PanelBoss app-data folder (unknown), only the 20 newest, oldest "
                "removed first; assigning or enrolling a shot removes its file.")
PENDING_LINE = "taking a picture - face the camera and hold still..."
UNKNOWN_NEED_ON = "turn face recognition on to watch for unknown faces"
UNKNOWN_NEED_SAVE = ("saving screenshots of unrecognised faces is off - turn it "
                     "on above to collect them")
UNKNOWN_EMPTY = "no unknown faces saved yet"
NAMES_EMPTY = "nobody enrolled yet"
PICKS_NONE = "pick a person from the menu first, or type a new name"
CHOOSE_PERSON = "choose person"


def clean_name(raw):
    """Pure copy of identity.clean_name: case preserved, '' if invalid."""
    if not isinstance(raw, str):
        return ""
    name = raw.strip()
    if (not name or len(name) > 40 or any(ord(c) < 32 for c in name)
            or name.startswith("__")):
        return ""
    return name


def status_line(enabled, building, error, ready, camera_on, n_names):
    """One line naming the exact state of recognition and camera detection."""
    if not enabled:
        return ("off - face recognition is disabled, so the presence signal "
                "carries nobody (who []).")
    if building:
        return "starting face recognition (loading models)..."
    if error:
        return "can't run: %s" % error
    if ready and not camera_on:
        return ("identity ready (%d enrolled) - camera detection is off, so "
                "faces are not seen or enrolled until you turn it on above."
                % n_names)
    if ready:
        return "identity ready (%d enrolled)" % n_names
    return "starting face recognition..."


def names_label(name, count):
    """'wife · 2 faces' / 'bob · 1 face'."""
    return "%s \u00b7 %d face" % (name, count) if count == 1 else \
        "%s \u00b7 %d faces" % (name, count)


def shot_caption(ts):
    """'seen HH:MM:SS'."""
    return "seen " + time.strftime("%H:%M:%S", time.localtime(ts))


def result_line(res):
    """Translate a monitor._identity_result dict into a user-visible line."""
    try:
        kind = res.get("kind", "")
        ok = bool(res.get("ok", False))
        reason = res.get("reason", "")
        name = res.get("name", "")
        count = res.get("count", 0)
        detail = res.get("detail", "")
    except (AttributeError, TypeError):
        return ""
    if kind in ("enroll", "shot"):
        if ok:
            if reason == "enrolled":
                if kind == "enroll":
                    return "enrolled '%s' (%d face(s))" % (name, count)
                return "enrolled '%s' from the screenshot (%d face(s))" % (
                    name, count)
            if reason == "added":
                return "added a face to '%s' (%d faces)" % (name, count)
            if reason == "replaced_duplicate":
                return ("refreshed a face for '%s' (%d faces)"
                        % (name, count))
            if reason == "duplicate":
                return "'%s' already has that face (%d faces)" % (name, count)
            if reason == "replaced_worst":
                return ("added a face to '%s' (%d faces; the least clear face "
                        "was replaced)" % (name, count))
        else:
            if reason == "no_face":
                return "no face found - face the camera and try again"
            if reason == "low_quality":
                return ("the face is too small or blurred - move closer, "
                        "hold still and face the camera, then try again")
            if reason == "rejected_low":
                return ("that face is not as clear as the faces already "
                        "stored for '%s' (%d faces) - try a clearer picture"
                        % (name, count or 0))
            if reason == "no_frame":
                return ("camera did not deliver a frame - close other camera "
                        "apps and try again")
            if reason == "camera_off":
                return "camera detection is off - turn it on above first"
            if reason == "off_switch":
                return "turn face recognition on first"
            if reason == "bad_name":
                return "enter a name first (up to 40 characters)"
            if reason == "building":
                return "face recognition is still starting - try again in a moment"
            if reason == "unavailable":
                return "can't run: %s" % (detail or "identity unavailable")
            if reason == "gone":
                return "that screenshot is no longer in the list"
            if reason == "error":
                return "failed: %s" % detail
    elif kind == "remove":
        if ok:
            return "removed '%s'" % name
        if reason == "gone":
            return "'%s' was not enrolled" % name
        if reason in ("off_switch", "unavailable"):
            return "turn face recognition on first"
    elif kind == "toggle":
        if ok and reason == "on":
            return "face recognition on - applied live, no restart needed"
        if ok and reason == "off":
            return ("face recognition off - the presence signal carries "
                    "nobody (who [])")
        if not ok:
            return "can't turn it on: %s" % detail
    elif kind == "shot_delete":
        if ok:
            return "deleted the screenshot"
        if reason == "gone":
            return "that screenshot is already gone"
    return ""
