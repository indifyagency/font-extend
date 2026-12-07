"""Assemble OpenType SVG records for new glyphs."""

import re
from bisect import bisect_right
from collections import Counter, defaultdict
from xml.parsers import expat

from fontTools.ttLib.tables.S_V_G_ import SVGDocument


SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = b"http://www.w3.org/1999/xlink"
TAG = re.compile(rb"<[^\s/>]+")
ATTRIBUTE = re.compile(rb"""\s+([^\s=/>]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")


class SVGArtwork:
    def __init__(self, data):
        self.data = data.encode("utf-8")
        self.ids = Counter()
        parser = expat.ParserCreate(encoding="UTF-8")
        depth = 0

        def start(name, attrs):
            nonlocal depth
            if depth == 0:
                if name != "svg" or attrs.get("xmlns") != SVG_NS:
                    raise ValueError("An OpenType SVG document needs an SVG root with a default namespace.")
                self.root = attrs
                self.tag_end = TAG.match(self.data, parser.CurrentByteIndex).end()
            if "id" in attrs:
                self.ids[attrs["id"]] += 1
            depth += 1

        def end(_):
            nonlocal depth
            depth -= 1
            if depth == 0:
                self.close = parser.CurrentByteIndex

        parser.StartElementHandler = start
        parser.EndElementHandler = end
        try:
            parser.Parse(self.data, True)
        except expat.ExpatError as error:
            raise ValueError(f"Invalid OpenType SVG document: {error}.") from error

    def renamed_root(self, source, target):
        position = self.tag_end
        while match := ATTRIBUTE.match(self.data, position):
            if match[1] == b"id":
                first, last = match.span(2 if match[2] is not None else 3)
                data = self.data[:first] + target.encode("ascii") + self.data[last:]
                fragment = rb"#" + re.escape(source.encode("utf-8")) + rb"(?![\w\x80-\xff-])"
                return re.sub(fragment, b"#" + target.encode("ascii"), data)
            position = match.end()
        raise ValueError(f"Cannot locate the OpenType SVG root identifier {source}.")

    def shared_copy(self, aliases):
        tags = [f'<use id="{target}" xlink:href="#{source}"/>' for source, target in aliases]
        data = self.data[:self.close] + "".join(tags).encode("ascii") + self.data[self.close:]
        if "xmlns:xlink" not in self.root:
            declaration = b' xmlns:xlink="' + XLINK_NS + b'"'
            data = data[:self.tag_end] + declaration + data[self.tag_end:]
        return data

    def authored(self, glyph):
        target = f"glyph{glyph}"
        old = self.root.get("id")
        if self.ids[target] > (1 if old == target else 0):
            raise ValueError(f"OpenType SVG identifier {target} already belongs to part of the drawing.")
        if old is None:
            data = self.data[:self.tag_end] + f' id="{target}"'.encode("ascii") + self.data[self.tag_end:]
        elif old == target:
            data = self.data
        elif old:
            data = self.renamed_root(old, target)
        else:
            raise ValueError("An OpenType SVG root identifier cannot be empty.")
        return SVGDocument(data.decode("utf-8"), glyph, glyph, True)

    def copies(self, requests):
        shared = []
        result = []
        for target, source in requests:
            old, new = f"glyph{source}", f"glyph{target}"
            if self.ids[old] != 1 or self.ids[new]:
                raise ValueError(f"Cannot copy OpenType SVG {old} to {new}: missing or conflicting identifier.")
            if self.root.get("id") == old:
                result.append(SVGDocument(self.renamed_root(old, new).decode("utf-8"), target, target, True))
            else:
                shared.append((old, new, target))
        if shared:
            # Keep the existing document untouched. New glyphs share the same derived drawing.
            data = self.shared_copy([(old, new) for old, new, _ in shared]).decode("utf-8")
            result.extend(SVGDocument(data, target, target, True) for _, _, target in shared)
        return result


class SVGGlyphs:
    def __init__(self, documents):
        self.documents = documents
        self.starts = [doc.startGlyphID for doc in documents]

    def document(self, glyph):
        index = bisect_right(self.starts, glyph) - 1
        if index >= 0 and glyph <= self.documents[index].endGlyphID:
            return self.documents[index]
        return None

    def copies(self, requested):
        origins = {}
        drawings = defaultdict(list)
        for target, source in sorted(requested.items()):
            if source in origins:
                data, donor = origins[source]
            else:
                doc = self.document(source)
                if doc is None:
                    continue
                data, donor = doc.data, source
            origins[target] = (data, donor)
            drawings[data].append((target, donor))
        copies = [doc for data, requests in drawings.items() for doc in SVGArtwork(data).copies(requests)]
        records = []
        for doc in sorted(copies, key=lambda doc: doc.startGlyphID):
            if records and records[-1].endGlyphID + 1 == doc.startGlyphID and records[-1].data is doc.data:
                records[-1].endGlyphID = doc.endGlyphID
            else:
                records.append(doc)
        return records


def new_svg_documents(original, requested, authored):
    drawings = [artwork.authored(gid) for gid, artwork in sorted(authored.items())]
    source = SVGGlyphs([*original, *drawings])
    copies = source.copies(requested)
    return sorted([*drawings, *copies], key=lambda doc: doc.startGlyphID)


def check_svg_glyphs(original, candidate, requested, authored):
    if "SVG " not in candidate:
        if "SVG " in original:
            return ["Original OpenType SVG table was removed."]
        if authored:
            return ["OpenType SVG table is missing for the requested drawings."]
        return []
    before = original["SVG "].docList if "SVG " in original else []
    after = candidate["SVG "].docList
    first_new = len(original.getGlyphOrder())
    old_docs = [tuple(doc) for doc in after if doc.startGlyphID < first_new]
    if old_docs != [tuple(doc) for doc in before]:
        return ["Original OpenType SVG drawings changed."]
    if requested is not None:
        try:
            copies = {candidate.getGlyphID(target): candidate.getGlyphID(source)
                      for target, source in requested.items()}
        except KeyError as error:
            return [f"OpenType SVG copy references a missing glyph: {error}."]
        expected = new_svg_documents(before, copies, authored)
        actual = [tuple(doc) for doc in after if doc.startGlyphID >= first_new]
        if actual != [tuple(doc) for doc in expected]:
            kind = "drawings and glyph copies" if authored else "glyph copies"
            return [f"OpenType SVG drawings do not match the requested {kind}."]
    return []
