# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Inspect app_status, main window UI state/buttons, and what PoseManager is currently doing.
import gc, json, os, sys, traceback

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_12.json")
res = {"errors": {}}


def summarize_obj(o, maxattrs=80):
    d = {"__type__": type(o).__module__ + "." + type(o).__name__}
    a = {}
    for n in dir(o):
        if n.startswith("__"):
            continue
        try:
            v = getattr(o, n)
        except Exception:
            continue
        if callable(v):
            continue
        if isinstance(v, (int, float, str, bool, type(None))):
            a[n] = v
        elif isinstance(v, (list, tuple, dict)):
            a[n] = repr(v)[:300]
        else:
            a[n] = "<%s>" % type(v).__name__
        if len(a) >= maxattrs:
            break
    d["attrs"] = a
    return d


try:
    import importlib
    um = importlib.import_module("manager.ui_manager")
    res["app_status"] = summarize_obj(um.app_status)
    res["SOFT_VERSION"] = repr(getattr(um, "SOFT_VERSION", None))
    res["um_globals"] = [n for n in dir(um) if not n.startswith("__") and isinstance(getattr(um, n, None), (int, float, str, bool))]
    res["um_consts"] = {n: repr(getattr(um, n))[:120] for n in ("MAX_BIN_VERSION", "MIN_BIN_VERSION", "MIN_ACC_SAMPLES", "MIN_GYRO_SAMPLES") if hasattr(um, n)}
except Exception:
    res["errors"]["ui_manager"] = traceback.format_exc()

try:
    import manager.poseManager as pm
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    res["pose_check_connection"] = repr(p.check_connection())
    res["pose_replace_config"] = repr(p.replace_config)
    res["pose_cali_panel"] = summarize_obj(getattr(p, "cali_panel", None))
    # poseManager module globals
    res["pm_names"] = [n for n in dir(pm) if not n.startswith("__")]
    res["pm_consts"] = {}
    for n in dir(pm):
        if n.startswith("__"):
            continue
        try:
            v = getattr(pm, n)
        except Exception:
            continue
        if isinstance(v, (int, float, str, bool, type(None))):
            res["pm_consts"][n] = repr(v)[:120]
except Exception:
    res["errors"]["pose"] = traceback.format_exc()

# UI: buttons and stacked widgets
try:
    from PySide6.QtWidgets import QPushButton, QToolButton, QStackedWidget, QLabel, QComboBox, QCheckBox, QWidget
    from PySide6.QtCore import QObject
    import manager.poseManager as pm
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    mw = getattr(p, "mw", None)
    res["mw_type"] = type(mw).__module__ + "." + type(mw).__name__ if mw is not None else None
    if mw is not None:
        res["mw_title"] = mw.windowTitle()
        res["mw_visible"] = bool(mw.isVisible())
        btns = []
        try:
            for b in mw.findChildren(QPushButton):
                try:
                    btns.append({"cls": type(b).__name__, "name": b.objectName(), "text": b.text()[:60], "visible": bool(b.isVisible()), "enabled": bool(b.isEnabled()), "checked": bool(b.isChecked()) if b.isCheckable() else None})
                except Exception:
                    pass
        except Exception:
            res["errors"]["buttons"] = traceback.format_exc()
        res["buttons"] = btns[:80]
        stacks = []
        try:
            for s in mw.findChildren(QStackedWidget):
                try:
                    stacks.append({"name": s.objectName(), "count": s.count(), "index": s.currentIndex(),
                                   "pages": [s.widget(i).objectName() if s.widget(i) is not None else None for i in range(min(s.count(), 30))]})
                except Exception:
                    pass
        except Exception:
            pass
        res["stacks"] = stacks[:20]
        res["mw_children_types"] = {}
        try:
            for c in mw.findChildren(QObject):
                k = type(c).__name__
                res["mw_children_types"][k] = res["mw_children_types"].get(k, 0) + 1
        except Exception:
            pass
except Exception:
    res["errors"]["ui"] = traceback.format_exc()

# All top-level QWidgets (visible windows/titles)
try:
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    wins = []
    if app is not None:
        for w in app.topLevelWidgets():
            try:
                wins.append({"cls": type(w).__name__, "name": w.objectName(), "title": w.windowTitle()[:80], "visible": bool(w.isVisible())})
            except Exception:
                pass
    res["top_widgets"] = wins
except Exception:
    res["errors"]["top"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
