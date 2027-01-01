"""A parts list as a file: an Excel workbook (also opens in Google Sheets and LibreOffice) or CSV."""
import csv
import io
import re
import zipfile
from xml.sax.saxutils import escape

from groma_sdk import UserError

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def table(out):
    """-> (headings, rows, total row), masses in grams as numbers"""
    cols = out["columns"]
    head = [c["label"] + (" (g)" if c["kind"] == "mass" else "") for c in cols]
    body = [[round(r[c["key"]], 3) if c["kind"] == "mass" and r[c["key"]] is not None else r[c["key"]] for c in cols] for r in out["rows"]]
    total = [round(out["total"]["mass"], 3) if c["key"] == "totalMass" else out["total"]["parts"] if c["key"] == "qty"
             else "Total" if c["key"] == "name" else None for c in cols]
    return head, body, total


def write(out, fmt=None):
    """-> (bytes, content type, file name)"""
    fmt = (fmt or "xlsx").lower()
    name = (re.sub(r"[^\w\- ]", "_", out["name"] or "Assembly") or "Assembly") + " parts list." + fmt
    if fmt == "csv":
        return to_csv(out), "text/csv; charset=utf-8", name
    if fmt == "xlsx":
        return to_xlsx(out), XLSX, name
    raise UserError("Unknown parts list format %r (use xlsx or csv)" % fmt)


def to_csv(out):
    head, body, total = table(out)
    buf = io.StringIO()
    w = csv.writer(buf)

    def safe(v):      # a typed text a spreadsheet would run as a formula
        return "" if v is None else "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t") else v
    for r in [head] + body + [total]:
        w.writerow([safe(v) for v in r])
    return b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8")        # the mark makes Excel read it as UTF-8


def _col(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def to_xlsx(out):
    head, body, total = table(out)
    lines = [(head, 1)] + [(r, 0) for r in body] + [(total, 2)]

    def cell(v, r, c, style):
        at = "%s%d" % (_col(c), r)
        if v is None or v == "":
            return '<c r="%s" s="%d"/>' % (at, style)
        if isinstance(v, (int, float)):
            return '<c r="%s" s="%d"><v>%r</v></c>' % (at, style, v)
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(v))
        return '<c r="%s" s="%d" t="inlineStr"><is><t xml:space="preserve">%s</t></is></c>' % (at, style, escape(text))
    data = "".join('<row r="%d">%s</row>' % (n, "".join(cell(v, n, c, st) for c, v in enumerate(r))) for n, (r, st) in enumerate(lines, 1))
    widths = [min(60, max([len(str(r[c])) for r, _ in lines if r[c] is not None] + [6]) + 2) for c in range(len(head))]
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    top = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    files = {
        "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>',
        "_rels/.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="%s/officeDocument" Target="xl/workbook.xml"/></Relationships>' % rel,
        "xl/workbook.xml": '<workbook %s xmlns:r="%s"><sheets><sheet name="Parts list" sheetId="1" r:id="rId1"/></sheets></workbook>' % (ns, rel),
        "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="%s/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="%s/styles" Target="styles.xml"/></Relationships>' % (rel, rel),
        # cell styles: 0 plain, 1 heading, 2 total
        "xl/styles.xml": '<styleSheet %s><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
            '<fill><patternFill patternType="solid"><fgColor rgb="FFE8EDF4"/></patternFill></fill></fills>'
            '<borders count="2"><border><left/><right/><top/><bottom/><diagonal/></border><border><left/><right/><top style="thin"/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="3"><xf/><xf fontId="1" fillId="2" applyFont="1" applyFill="1"/>'
            '<xf fontId="1" borderId="1" applyFont="1" applyBorder="1"/></cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>' % ns,
        "xl/worksheets/sheet1.xml": '<worksheet %s><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" state="frozen"/></sheetView></sheetViews>'
            '<cols>%s</cols><sheetData>%s</sheetData></worksheet>'
            % (ns, "".join('<col min="%d" max="%d" width="%d" customWidth="1"/>' % (c + 1, c + 1, w) for c, w in enumerate(widths)), data)}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, x in files.items():
            z.writestr(n, top + x)
    return buf.getvalue()
