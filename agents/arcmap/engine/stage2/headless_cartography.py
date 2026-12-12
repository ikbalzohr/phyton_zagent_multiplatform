# -*- coding: utf-8 -*-
"""Headless cartography edits for disk MXDs (Python 2.7 / ArcGIS 10.6).

Proven 2026-12-12 on the Lab Dinkes GEOLOGI map: opening a disk MXD through
ArcObjects ``esriCarto.MapDocument`` (IMapDocument) and removing classes with
``IUniqueValueRenderer.RemoveValue`` preserves the remaining classes' symbols
(fill RGB, transparency, outline) exactly across save/reopen. ArcPy's
``symbology.classValues`` assignment cannot do this: it regenerates symbols
from a default colour scheme and loses colours/transparency.

Operations:
- ``legend_trim``: remove phantom legend classes (renderer values with no
  feature in the layer data) or trim to an explicit keep list.
- ``frame_qa``: read-only checks learned from real map jobs: frame extent
  outside the basemap footprint (white zones), legend classes with no
  feature at all (phantom), and legend classes with no feature inside the
  frame extent.

Never contacts the CURRENT ArcMap document. The input MXD is only edited
in place when ``in_place`` is explicitly true; otherwise a copy is written.
"""
from __future__ import print_function

import os
import shutil

try:
    unicode
except NameError:  # Python 3 (unit tests); worker runs Python 2.7
    unicode = str

_MAX_SCAN_FEATURES = 200000


# --------------------------------------------------------------------------
# Pure helpers (importable under Python 3 for unit tests; no arcpy here)
# --------------------------------------------------------------------------

def _norm_value(value):
    """Normalize a renderer/data value for comparison."""
    if value is None:
        return u""
    if isinstance(value, float) and value == int(value):
        value = int(value)
    text = unicode(value).strip()
    # Renderer values are strings; data values may be numeric. Treat
    # "2.0" (renderer) and 2 (data) as the same class.
    try:
        number = float(text)
    except (TypeError, ValueError):
        return text
    if number == int(number):
        return unicode(int(number))
    return unicode(number)


def phantom_values(renderer_values, data_values):
    """Renderer values that have no matching feature value in the data."""
    present = set(_norm_value(v) for v in data_values)
    return [v for v in renderer_values if _norm_value(v) not in present]


def overflow_sides(frame, footprint):
    """Metres the frame extent sticks out of the footprint, per side.

    frame/footprint: (xmin, ymin, xmax, ymax). Zero means inside.
    """
    return {
        "west": max(0.0, footprint[0] - frame[0]),
        "south": max(0.0, footprint[1] - frame[1]),
        "east": max(0.0, frame[2] - footprint[2]),
        "north": max(0.0, frame[3] - footprint[3]),
    }


def union_extents(extents):
    extents = [e for e in extents if e]
    if not extents:
        return None
    return (
        min(e[0] for e in extents),
        min(e[1] for e in extents),
        max(e[2] for e in extents),
        max(e[3] for e in extents),
    )


# --------------------------------------------------------------------------
# ArcObjects plumbing
# --------------------------------------------------------------------------

def _typed_modules():
    import arcpy
    # The file-worker lane does not run the live bridge bootstrap, so add
    # the bundled COM runtime (comtypes/pywin32) ourselves when present.
    engine_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    vendor = os.path.join(engine_root, "vendor27")
    if os.path.isdir(vendor):
        import site
        site.addsitedir(vendor)
    import comtypes.client

    info = arcpy.GetInstallInfo() or {}
    install_dir = info.get("InstallDir") or info.get("InstallDir64") or ""
    if not install_dir:
        raise RuntimeError("ArcGIS InstallDir is unavailable.")
    com_dir = os.path.join(install_dir, "com")
    carto = comtypes.client.GetModule(os.path.join(com_dir, "esriCarto.olb"))
    display = comtypes.client.GetModule(
        os.path.join(com_dir, "esriDisplay.olb"))
    return comtypes.client, carto, display


def _indexed(obj, attr, key):
    method = getattr(obj, "get_" + attr, None)
    if callable(method):
        return method(key)
    return getattr(obj, attr)[key]


def _color_state(color, display):
    state = {}
    try:
        rgb = color.QueryInterface(display.IRgbColor)
        state["rgb"] = [int(rgb.Red), int(rgb.Green), int(rgb.Blue)]
    except Exception as exc:
        state["rgb_error"] = repr(exc)
    try:
        state["transparency"] = int(color.Transparency)
    except Exception as exc:
        state["transparency_error"] = repr(exc)
    return state


def _symbol_state(symbol, display):
    state = {}
    try:
        fill = symbol.QueryInterface(display.IFillSymbol)
        state["fill_color"] = _color_state(fill.Color, display)
        try:
            outline = fill.Outline
            state["outline_width"] = float(outline.Width)
            state["outline_color"] = _color_state(outline.Color, display)
        except Exception as exc:
            state["outline_error"] = repr(exc)
    except Exception as exc:
        state["fill_error"] = repr(exc)
        try:
            line = symbol.QueryInterface(display.ILineSymbol)
            state["line_width"] = float(line.Width)
            state["line_color"] = _color_state(line.Color, display)
        except Exception:
            pass
        try:
            marker = symbol.QueryInterface(display.IMarkerSymbol)
            state["marker_size"] = float(marker.Size)
            state["marker_color"] = _color_state(marker.Color, display)
        except Exception:
            pass
    return state


def _renderer_state(renderer, display):
    rows = []
    for i in range(int(renderer.ValueCount)):
        value = _indexed(renderer, "Value", i)
        row = {
            "value": unicode(value),
            "label": unicode(_indexed(renderer, "Label", value)),
        }
        try:
            row["symbol"] = _symbol_state(
                _indexed(renderer, "Symbol", value), display)
        except Exception as exc:
            row["symbol_error"] = repr(exc)
        rows.append(row)
    return rows


def _open_document(client, carto, mxd_path):
    doc = client.CreateObject(
        "esriCarto.MapDocument", interface=carto.IMapDocument)
    doc.Open(mxd_path)
    return doc


def _find_renderer(doc, carto, layer_name, data_frame):
    matches = []
    for mi in range(int(doc.MapCount)):
        map_obj = _indexed(doc, "Map", mi)
        if data_frame and unicode(map_obj.Name) != unicode(data_frame):
            continue
        for i in range(int(map_obj.LayerCount)):
            layer = _indexed(map_obj, "Layer", i)
            if unicode(layer.Name) == unicode(layer_name):
                matches.append((map_obj, layer))
    if not matches:
        raise RuntimeError("LAYER_NOT_FOUND: %s" % layer_name)
    if len(matches) != 1:
        raise RuntimeError(
            "LAYER_AMBIGUOUS: %s (%d matches)" % (layer_name, len(matches)))
    map_obj, layer = matches[0]
    geo = layer.QueryInterface(carto.IGeoFeatureLayer)
    renderer = geo.Renderer.QueryInterface(carto.IUniqueValueRenderer)
    return map_obj, layer, geo, renderer


# --------------------------------------------------------------------------
# ArcPy reads (data values, extents)
# --------------------------------------------------------------------------

def _layer_data_values(mxd_path, layer_name, data_frame):
    """Unique values of the renderer's field present in the layer data.

    Respects the layer definition query. Returns (field, [values], scanned).
    """
    import arcpy

    mxd = arcpy.mapping.MapDocument(mxd_path)
    try:
        target = None
        for df in arcpy.mapping.ListDataFrames(mxd):
            if data_frame and df.name != data_frame:
                continue
            for lyr in arcpy.mapping.ListLayers(mxd, "", df):
                if lyr.name == layer_name:
                    if target is not None:
                        raise RuntimeError(
                            "LAYER_AMBIGUOUS: %s" % layer_name)
                    target = lyr
        if target is None:
            raise RuntimeError("LAYER_NOT_FOUND: %s" % layer_name)
        if getattr(target, "symbologyType", "") != "UNIQUE_VALUES":
            raise RuntimeError(
                "NOT_UNIQUE_VALUES: %s is %s"
                % (layer_name, getattr(target, "symbologyType", "?")))
        field = target.symbology.valueField
        values = []
        seen = set()
        scanned = 0
        with arcpy.da.SearchCursor(target, [field]) as cursor:
            for row in cursor:
                scanned += 1
                if scanned > _MAX_SCAN_FEATURES:
                    break
                key = _norm_value(row[0])
                if key not in seen:
                    seen.add(key)
                    values.append(row[0])
        return field, values, scanned
    finally:
        del mxd


# --------------------------------------------------------------------------
# Operations
# --------------------------------------------------------------------------

def legend_trim(mxd_path, layer_name, data_frame="", keep_values=None,
                output_mxd="", in_place=False):
    """Trim unique-value legend classes on a disk MXD, preserving symbols.

    keep_values empty/None: keep only classes present in the layer data
    (phantom classes are removed). Otherwise keep exactly keep_values.
    """
    if not os.path.isfile(mxd_path):
        return {"ok": False, "code": "MXD_NOT_FOUND", "mxd_path": mxd_path}
    if not layer_name:
        return {"ok": False, "code": "LAYER_NAME_REQUIRED"}

    if in_place:
        target_path = mxd_path
    elif output_mxd:
        target_path = output_mxd
    else:
        stem, ext = os.path.splitext(mxd_path)
        target_path = stem + " - legend trimmed" + ext
    if (os.path.normcase(os.path.abspath(target_path))
            == os.path.normcase(os.path.abspath(mxd_path))
            and not in_place):
        return {"ok": False, "code": "OUTPUT_EQUALS_INPUT",
                "message": "Pass in_place=true to edit the MXD itself."}

    field, data_values, scanned = _layer_data_values(
        mxd_path, layer_name, data_frame)

    if not in_place:
        shutil.copyfile(mxd_path, target_path)

    client, carto, display = _typed_modules()
    doc = _open_document(client, carto, target_path)
    map_name = data_frame
    try:
        map_obj, layer, geo, renderer = _find_renderer(
            doc, carto, layer_name, data_frame)
        map_name = unicode(map_obj.Name)
        before = _renderer_state(renderer, display)
        renderer_values = [row["value"] for row in before]
        if keep_values:
            keep = set(_norm_value(v) for v in keep_values)
            remove = [v for v in renderer_values
                      if _norm_value(v) not in keep]
        else:
            remove = phantom_values(renderer_values, data_values)
        kept = [v for v in renderer_values if v not in remove]
        if not kept:
            return {
                "ok": False,
                "code": "WOULD_REMOVE_ALL_CLASSES",
                "layer_name": layer_name,
                "renderer_values": renderer_values,
                "data_values": [unicode(v) for v in data_values],
            }
        for value in remove:
            renderer.RemoveValue(value)
        after = _renderer_state(renderer, display)
        if remove:
            doc.Save()
    finally:
        try:
            doc.Close()
        except Exception:
            pass
        del doc

    # Verify on a fresh open: kept classes and symbols must be unchanged.
    doc = _open_document(client, carto, target_path)
    try:
        _, _, _, renderer = _find_renderer(
            doc, carto, layer_name, data_frame)
        verified = _renderer_state(renderer, display)
    finally:
        try:
            doc.Close()
        except Exception:
            pass
        del doc

    before_by_value = dict((row["value"], row) for row in before)
    symbols_preserved = all(
        before_by_value.get(row["value"], {}).get("symbol")
        == row.get("symbol")
        for row in verified)
    return {
        "ok": True,
        "operation": "legend_trim",
        "mxd_path": mxd_path,
        "output_mxd": target_path,
        "in_place": bool(in_place),
        "layer_name": layer_name,
        "data_frame": map_name,
        "value_field": field,
        "features_scanned": scanned,
        "data_values": [unicode(v) for v in data_values],
        "before": before,
        "removed": remove,
        "kept": kept,
        "after": verified,
        "symbols_preserved": symbols_preserved,
        "execution_lane": "arcgis_file_worker",
    }


def frame_qa(mxd_path):
    """Read-only frame/legend QA for a disk MXD.

    Per data frame: frame extent vs raster (basemap) footprint overflow
    (white zones), and per visible unique-value layer the legend classes
    that are phantom (no feature at all) or absent from the frame extent.
    """
    import arcpy

    if not os.path.isfile(mxd_path):
        return {"ok": False, "code": "MXD_NOT_FOUND", "mxd_path": mxd_path}

    mxd = arcpy.mapping.MapDocument(mxd_path)
    try:
        frames = []
        for df in arcpy.mapping.ListDataFrames(mxd):
            extent = df.extent
            frame_extent = (extent.XMin, extent.YMin,
                            extent.XMax, extent.YMax)
            raster_footprints = []
            layers = []
            for lyr in arcpy.mapping.ListLayers(mxd, "", df):
                if lyr.isRasterLayer and lyr.visible:
                    try:
                        rext = lyr.getExtent()
                        raster_footprints.append((
                            lyr.name,
                            (rext.XMin, rext.YMin, rext.XMax, rext.YMax)))
                    except Exception:
                        pass
                if (not lyr.isFeatureLayer or not lyr.visible
                        or getattr(lyr, "symbologyType", "")
                        != "UNIQUE_VALUES"):
                    continue
                field = lyr.symbology.valueField
                renderer_values = [
                    unicode(v) for v in lyr.symbology.classValues]
                data_seen = set()
                frame_seen = set()
                scanned = 0
                truncated = False
                with arcpy.da.SearchCursor(
                        lyr, [field, "SHAPE@"]) as cursor:
                    for value, shape in cursor:
                        scanned += 1
                        if scanned > _MAX_SCAN_FEATURES:
                            truncated = True
                            break
                        key = _norm_value(value)
                        data_seen.add(key)
                        if shape is not None:
                            sext = shape.extent
                            if not (sext.XMax < frame_extent[0]
                                    or sext.XMin > frame_extent[2]
                                    or sext.YMax < frame_extent[1]
                                    or sext.YMin > frame_extent[3]):
                                frame_seen.add(key)
                layers.append({
                    "layer_name": lyr.name,
                    "value_field": field,
                    "renderer_values": renderer_values,
                    "phantom_values": [
                        v for v in renderer_values
                        if _norm_value(v) not in data_seen],
                    "not_in_frame_values": [
                        v for v in renderer_values
                        if _norm_value(v) in data_seen
                        and _norm_value(v) not in frame_seen],
                    "features_scanned": scanned,
                    "scan_truncated": truncated,
                })
            footprint = union_extents(
                [fp for _, fp in raster_footprints])
            overflow = (overflow_sides(frame_extent, footprint)
                        if footprint else None)
            frames.append({
                "data_frame": df.name,
                "scale": float(df.scale),
                "frame_extent": list(frame_extent),
                "raster_layers": [name for name, _ in raster_footprints],
                "basemap_footprint": list(footprint) if footprint else None,
                "overflow_metres": overflow,
                "white_zone_risk": bool(
                    overflow and any(v > 0 for v in overflow.values())),
                "legend_layers": layers,
            })
        return {
            "ok": True,
            "operation": "frame_qa",
            "mxd_path": mxd_path,
            "frames": frames,
            "execution_lane": "arcgis_file_worker",
        }
    finally:
        del mxd
