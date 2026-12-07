"""Extract a single drawing and its local resources from an OpenType SVG document."""

import re
from xml.dom import Node, minidom
from xml.parsers.expat import ExpatError


SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
URL_START = re.compile(r"url\s*\(", re.I)
URL_ARGUMENT = re.compile(r"""\s*(?:"([^"]*)"|'([^']*)'|([^'"()\s]+))\s*\)""")
FUNCTION = re.compile(r"([-\w]+)\s*\(")
CPAL_COLOR = re.compile(r"\b(?i:var)\s*\(\s*--color(0|[1-9][0-9]{0,4})\s*(?=[,)])")
COLOR_ATTRIBUTES = {"fill", "stroke", "color", "stop-color", "flood-color", "lighting-color", "style"}
RASTER = re.compile(r"data:image/(?:png|jpeg);base64,[A-Za-z0-9+/=\s]+", re.I)
GRAPHICS = {
    "svg", "g", "defs", "symbol", "use", "path", "rect", "circle", "ellipse", "line",
    "polyline", "polygon", "linearGradient", "radialGradient", "stop", "clipPath",
    "mask", "pattern", "filter", "image", "marker", "title", "desc",
}
URL_PROPERTIES = {"fill", "stroke", "clip-path", "mask", "filter", "marker", "marker-start", "marker-mid", "marker-end"}
DRAWING_STYLES = URL_PROPERTIES | {
    "opacity", "display", "visibility", "overflow", "color", "fill-rule", "fill-opacity", "stroke-opacity",
    "stroke-width", "stroke-linecap", "stroke-linejoin", "stroke-miterlimit", "stroke-dasharray",
    "stroke-dashoffset", "stop-color", "stop-opacity", "clip-rule", "paint-order", "transform",
    "shape-rendering", "color-interpolation", "color-interpolation-filters",
}
INHERITED_STYLES = DRAWING_STYLES - {"clip-path", "mask", "filter", "opacity", "display", "overflow",
                                     "transform", "stop-color", "stop-opacity"}
GRAPHIC_ATTRIBUTES = DRAWING_STYLES | set("""
    id class version viewbox preserveaspectratio style href d x y x1 y1 x2 y2 width height
    cx cy r rx ry fx fy fr points pathlength vector-effect gradientunits gradienttransform
    spreadmethod offset clippathunits maskunits maskcontentunits patternunits patterncontentunits
    patterntransform filterunits primitiveunits in in2 result mode type values operator
    k1 k2 k3 k4 stddeviation dx dy radius xchannelselector ychannelselector scale edgemode
    kernelmatrix divisor bias targetx targety order kernelunitlength preservealpha
    basefrequency numoctaves seed stitchtiles flood-color flood-opacity color-interpolation
    color-interpolation-filters lighting-color surfacescale specularconstant specularexponent
    diffuseconstant azimuth elevation limitingconeangle z pointsatx pointsaty pointsatz
    tablevalues slope intercept amplitude exponent markerunits markerwidth markerheight
    refx refy orient
""".split())
DRAWING_FUNCTIONS = set("""
    url var rgb rgba hsl hsla hwb lab lch oklab oklch color color-mix calc min max clamp
    matrix matrix3d translate translatex translatey translate3d scale scalex scaley scale3d
    rotate rotatex rotatey rotatez skew skewx skewy blur brightness contrast drop-shadow
    grayscale hue-rotate invert opacity saturate sepia
""".split())


def url_references(value):
    for start in URL_START.finditer(value):
        match = URL_ARGUMENT.match(value, start.end())
        group = next((i for i in range(1, 4) if match[i] is not None), None) if match else None
        target = match[group].strip() if group is not None else ""
        if not target.startswith("#") or len(target) < 2:
            raise ValueError("SVG export requires local url(#id) references.")
        first, end = match.span(group)
        yield first, end, target[1:]


def local_references(element):
    refs = set()
    if element.namespaceURI != SVG_NS or (element.localName not in GRAPHICS and not element.localName.startswith("fe")):
        raise ValueError(f"Cannot export <{element.tagName}> as standalone OpenType SVG artwork.")
    for attribute in element.attributes.values():
        name, value = attribute.localName.lower(), attribute.value.strip()
        namespace = attribute.namespaceURI
        if namespace == "http://www.w3.org/2000/xmlns/" or (
            namespace == "http://www.w3.org/XML/1998/namespace" and name in {"lang", "space"}
        ):
            continue
        if name not in GRAPHIC_ATTRIBUTES or (namespace and (namespace, name) != (XLINK_NS, "href")):
            raise ValueError(f"Unsupported SVG export attribute {attribute.name}.")
        if name == "href":
            if value.startswith("#") and len(value) > 1:
                refs.add(value[1:])
            elif not (element.localName in {"image", "feImage"} and RASTER.fullmatch(value)):
                raise ValueError("SVG export requires local references or embedded PNG/JPEG images.")
            continue
        if name == "style":
            properties = {declaration.partition(":")[0].strip().lower()
                          for declaration in value.split(";") if declaration.strip()}
            if properties - DRAWING_STYLES or "@" in value:
                raise ValueError("SVG export requires inline drawing styles with literal local references.")
        if "\\" in value or "/*" in value:
            raise ValueError(f"SVG export cannot resolve an escaped or commented {name} value.")
        if any(match[1].lower() not in DRAWING_FUNCTIONS for match in FUNCTION.finditer(value)):
            raise ValueError(f"SVG export cannot resolve a drawing function in {name}.")
        refs.update(target for _, _, target in url_references(value))
    return refs


def rename_source_ids(elements, remaining_ids):
    replacements = {}
    for item in elements:
        old = item.getAttribute("id")
        if re.fullmatch(r"glyph[0-9]+", old):
            name = "source-" + old
            while name in remaining_ids:
                name += "-ref"
            replacements[old] = name
            remaining_ids.add(name)
            item.setAttribute("id", name)
    if not replacements:
        return
    for item in elements:
        for attribute in item.attributes.values():
            value = attribute.value
            if attribute.localName == "href":
                name = value.strip().removeprefix("#")
                if name in replacements:
                    attribute.value = "#" + replacements[name]
                continue
            for first, end, name in reversed(list(url_references(value))):
                if name in replacements:
                    value = value[:first] + "#" + replacements[name] + value[end:]
            attribute.value = value


def inherited_style(element, root):
    ancestors = []
    while element.parentNode is not root:
        element = element.parentNode
        ancestors.append(element)
    inherited = {}
    for ancestor in reversed(ancestors):
        declarations = {name: ancestor.getAttribute(name) for name in INHERITED_STYLES
                        if ancestor.hasAttribute(name)}
        important = set()
        for declaration in ancestor.getAttribute("style").split(";"):
            name, _, value = declaration.partition(":")
            name, value = name.strip().lower(), value.strip()
            priority = re.search(r"\s*!\s*important$", value, re.I)
            if name in INHERITED_STYLES and (name not in important or priority):
                declarations[name] = value[:priority.start()] if priority else value
                if priority:
                    important.add(name)
        inherited.update({name: value for name, value in declarations.items()
                          if value.lower() not in {"inherit", "unset"}})
    return inherited


def isolate_svg(data, glyph):
    try:
        document = minidom.parseString(data.encode("utf-8"))
    except ExpatError as error:
        raise ValueError(f"Invalid OpenType SVG document: {error}.") from error
    if document.doctype is not None:
        raise ValueError("SVG export requires a drawing without an XML document type.")
    root = document.documentElement
    if root.tagName != "svg" or root.getAttribute("xmlns") != SVG_NS:
        raise ValueError("An OpenType SVG export needs an SVG root with a default namespace.")
    elements = [root, *root.getElementsByTagName("*")]
    if any(item.namespaceURI == SVG_NS and item.localName == "style" for item in elements):
        raise ValueError("SVG export supports inline drawing styles. Embedded stylesheets cannot be isolated safely.")
    by_id = {}
    for item in elements:
        name = item.getAttribute("id")
        if name:
            by_id.setdefault(name, []).append(item)
    target = f"glyph{glyph}"
    if len(by_id.get(target, ())) != 1:
        raise ValueError(f"Cannot find a unique SVG element {target}.")
    selected = by_id[target][0]
    keep = set()
    referenced = set()
    work = [selected]
    while work:
        item = work.pop()
        for child in (item, *item.getElementsByTagName("*")):
            if child in keep:
                continue
            ancestor = child
            while ancestor.nodeType == Node.ELEMENT_NODE and ancestor not in keep:
                keep.add(ancestor)
                for reference in local_references(ancestor):
                    options = by_id.get(reference, ())
                    if len(options) != 1:
                        raise ValueError(f"Cannot resolve SVG resource #{reference} for {target}.")
                    referenced.add(reference)
                    work.append(options[0])
                ancestor = ancestor.parentNode
    for item in elements[1:]:
        if item not in keep and item.parentNode in keep:
            item.parentNode.removeChild(item)
    for item in keep:
        for child in tuple(item.childNodes):
            if child.nodeType == Node.PROCESSING_INSTRUCTION_NODE:
                item.removeChild(child)
    if root.hasAttribute("id"):
        if root.getAttribute("id") in referenced:
            raise ValueError("An exported SVG drawing cannot reference its own root element.")
        root.removeAttribute("id")
    remaining = [item for item in elements if item in keep]
    rename_source_ids(remaining, {item.getAttribute("id") for item in remaining})
    if selected is not root:
        paint = inherited_style(selected, root)
        definitions = document.createElementNS(SVG_NS, "defs")
        for child in tuple(root.childNodes):
            definitions.appendChild(child)
        root.appendChild(definitions)
        root.setAttribute("xmlns:xlink", XLINK_NS)
        use = document.createElementNS(SVG_NS, "use")
        use.setAttributeNS(XLINK_NS, "xlink:href", "#" + selected.getAttribute("id"))
        for name, value in sorted(paint.items()):
            use.setAttribute(name, value)
        root.appendChild(use)
    return root


def export_svg(data, glyph, upm, bounds, palette=None, viewport=None):
    root = isolate_svg(data, glyph)
    if bounds is None:
        return root.toxml() + "\n"
    x_min, y_min, x_max, y_max = bounds
    pad = upm / 8
    viewport = viewport or (x_min - pad, -y_max - pad, x_max - x_min + 2 * pad, y_max - y_min + 2 * pad)
    return svg_canvas(root, upm, viewport, palette)


def resolve_palette(root, palette):
    for element in (root, *root.getElementsByTagName("*")):
        for attribute in element.attributes.values():
            if attribute.localName not in COLOR_ATTRIBUTES:
                continue
            value = attribute.value
            for match in reversed(list(CPAL_COLOR.finditer(value))):
                index = int(match[1])
                if index >= len(palette):
                    continue
                depth = 1
                for position in range(match.end(), len(value)):
                    character = value[position]
                    depth += (character == "(") - (character == ")")
                    if depth == 0:
                        value = value[:match.start()] + str(palette[index]) + value[position + 1:]
                        break
                else:
                    raise ValueError("Unclosed CPAL color variable in SVG artwork.")
            attribute.value = value


def svg_canvas(root, upm, viewport, palette):
    viewbox = " ".join(f"{value:g}" for value in viewport)
    for key in ("x", "y"):
        if root.hasAttribute(key):
            root.removeAttribute(key)
    root.setAttribute("overflow", "visible")
    if palette:
        resolve_palette(root, palette)
    # Percentage dimensions on the source root must resolve against the em square.
    inner = f'<svg width="{upm}" height="{upm}" overflow="visible">{root.toxml()}</svg>'
    return f'<svg xmlns="{SVG_NS}" viewBox="{viewbox}">{inner}</svg>\n'
