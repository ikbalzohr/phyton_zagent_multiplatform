# -*- coding: utf-8 -*-
"""Run only against a disposable vendor27 copy with ArcGIS Desktop Python.

Generates wrappers in the disposable vendor tree; never opens or edits an MXD,
creates an ArcObjects application, or registers COM classes.
"""
from __future__ import print_function
import os
import site
import struct
import sys


def main(vendor):
    if sys.version_info[:2] != (2, 7) or struct.calcsize("P") != 4:
        raise RuntimeError("ArcGIS Desktop Python 2.7 x86 required")
    root = os.path.normcase(os.path.abspath(vendor)) + os.sep
    if os.path.isdir(os.path.join(vendor, "comtypes", "gen")):
        raise RuntimeError("Use a fresh disposable vendor27 copy")
    site.addsitedir(vendor)
    import arcpy
    import win32com.client
    import comtypes.client
    import pythoncom
    import pywintypes
    from comtypes import GUID
    from comtypes.tools import codegenerator
    for mod in (win32com.client, comtypes.client, pythoncom, pywintypes):
        if not os.path.normcase(os.path.abspath(mod.__file__)).startswith(root):
            raise RuntimeError("Foreign COM package: " + mod.__name__)
    info = arcpy.GetInstallInfo()
    assert info["Version"] == "10.6.1"
    assert comtypes.__version__ == "1.2.1"
    assert not GUID()
    assert GUID("{5E1F7BC3-67C5-4AEE-8EC6-C4B73AAC42ED}")
    doc = codegenerator.CodeGenerator()._to_docstring(u"test \u2019")
    assert isinstance(doc, str) and "\\u2019" in doc
    print("ARCMAP_10_6_1_PY27_X86_IMPORT_PASS")
    for name, interfaces in (
        ("esriFramework.olb", ("IApplication",)),
        ("esriArcMapUI.olb", ("IMxDocument",)),
        ("esriCarto.olb", ("IPageLayout", "IPage", "IMapSurroundFrame")),
    ):
        library = os.path.join(info["InstallDir"], "com", name)
        module = comtypes.client.GetModule(library)
        for interface in interfaces:
            assert getattr(module, interface, None) is not None, interface
        print("TYPELIB_PASS " + name + " " + ",".join(interfaces))
    print("ARCOBJECTS_TYPED_MODULES_PASS")


if __name__ == "__main__":
    main(sys.argv[1])
