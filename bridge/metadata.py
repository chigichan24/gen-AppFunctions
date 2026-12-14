"""AppFunctions metadata: from an APK's app_functions_v2.xml to the JSON form
gen reads.

The androidx AppFunctions compiler writes the metadata into the APK as an
asset, named by the `android.app.appfunctions.v2` property of the app's
AppFunctionService (`app_functions_v2.xml` by default). gen works on the
same content as JSON with the same element names: a repeated element is an
array and every text value is a string. The conversion is the one in gen's
tools/conformance.py and must stay the same.
"""

import xml.etree.ElementTree as ET
import zipfile

# Elements that may repeat, and so are always arrays.
LIST_TAGS = {"appfunction", "parameters", "properties", "dataTypes", "required", "enumValues", "allOf"}

ASSET = "assets/app_functions_v2.xml"


def xml_to_json(element):
    if len(element) == 0:
        return element.text or ""
    out = {}
    for child in element:
        value = xml_to_json(child)
        if child.tag in LIST_TAGS:
            out.setdefault(child.tag, []).append(value)
        elif child.tag in out:
            raise ValueError(f"<{child.tag}> repeats but is not a known list")
        else:
            out[child.tag] = value
    return out


def from_xml(text):
    root = ET.fromstring(text)
    if root.tag != "appfunctions":
        raise ValueError(f"root element is <{root.tag}>, not <appfunctions>")
    doc = xml_to_json(root)
    return doc if isinstance(doc, dict) else {}


def from_apk(path):
    """The metadata document of an APK, or None if it declares none."""
    with zipfile.ZipFile(path) as apk:
        if ASSET not in apk.namelist():
            return None
        return from_xml(apk.read(ASSET))
