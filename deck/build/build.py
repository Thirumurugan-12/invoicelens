import copy
from pptx import Presentation
from pptx.util import Inches, Pt, Emu
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.oxml.ns import qn

ROOT = "/Users/thiru/Documents/college/innodata hackathon /"
TPL = ROOT + "deck/template/h2s_template.pptx"
OUT = ROOT + "deck/InvoiceLens_CyberForge.pptx"
IMG = ROOT + "deck/build/assets/"
HDR_BG = ROOT + "deck/build/assets/header_bg.png"

BLUE = RGBColor(0x17, 0x6E, 0xB8)
ORANGE = RGBColor(0xDC, 0x83, 0x35)
DARK = RGBColor(0x0F, 0x10, 0x16)
GREY = RGBColor(0x4A, 0x51, 0x60)
MUTED = RGBColor(0x6B, 0x72, 0x80)
CARD = RGBColor(0xEE, 0xF3, 0xF9)
CARD2 = RGBColor(0xFB, 0xF0, 0xE4)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
FONT = "Arial"

prs = Presentation(TPL)
slides = list(prs.slides)
title_slide, thanks_slide = slides[0], slides[10]
content_layout = slides[1].slide_layout
# footer gradient bar from a template content slide (branding)
footer_bar = None
for shp in slides[1].shapes:
    if shp.name == "Google Shape;66;p15":
        footer_bar = copy.deepcopy(shp._element)

# ---- drop instructional slides 2..10
sldIdLst = prs.slides._sldIdLst
for sldId in list(sldIdLst)[1:10]:
    prs.part.drop_rel(sldId.get(qn("r:id")))
    sldIdLst.remove(sldId)


from pptx.opc.packuri import PackURI
thanks_slide.part.partname = PackURI("/ppt/slides/slide100.xml")
for rel in thanks_slide.part.rels.values():
    if "notesSlide" in rel.reltype:
        rel.target_part.partname = PackURI("/ppt/notesSlides/notesSlide100.xml")


def swap_bg(slide, jpg):
    """Replace the full-bleed PNG background with a compressed JPEG at the same place."""
    for shp in list(slide.shapes):
        if shp.shape_type == 13 and shp.width > Inches(9):
            x, y, w, h = shp.left, shp.top, shp.width, shp.height
            el = shp._element
            parent = el.getparent()
            idx = list(parent).index(el)
            rid = el.xpath(".//a:blip/@r:embed")[0]
            parent.remove(el)
            slide.part.drop_rel(rid)
            pic = slide.shapes.add_picture(jpg, x, y, w, h)
            parent.remove(pic._element)
            parent.insert(idx, pic._element)
            return


def tb(slide, x, y, w, h, paras, anchor=MSO_ANCHOR.TOP, margin=0.0, name=None):
    """paras: list of dicts or list of run-lists. Each para: {'runs':[(text, {opts})], 'align','space_after','bullet'}"""
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    if name:
        box.name = name
    tf = box.text_frame
    tf.word_wrap = True
    tf.auto_size = None
    m = Inches(margin)
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = m
    tf.vertical_anchor = anchor
    if any(isinstance(p, dict) and p.get("bullet") for p in paras):
        tf.margin_left = Inches(0.1)
    first = True
    for p in paras:
        if isinstance(p, str):
            p = {"runs": [(p, {})]}
        para = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        para.alignment = p.get("align", PP_ALIGN.LEFT)
        if "space_after" in p:
            para.space_after = Pt(p["space_after"])
        if "space_before" in p:
            para.space_before = Pt(p["space_before"])
        if "line" in p:
            para.line_spacing = p["line"]
        if p.get("bullet"):
            pPr = para._p.get_or_add_pPr()
            pPr.set("marL", str(Inches(0.16)))
            pPr.set("indent", str(-Inches(0.16)))
            bc = pPr.makeelement(qn("a:buClr"), {})
            clr = bc.makeelement(qn("a:srgbClr"), {"val": p.get("bucolor", "176EB8")})
            bc.append(clr)
            pPr.append(bc)
            bu = pPr.makeelement(qn("a:buChar"), {"char": "•"})
            pPr.append(bu)
        for text, o in p["runs"]:
            r = para.add_run()
            r.text = text
            f = r.font
            f.name = o.get("font", FONT)
            f.size = Pt(o.get("size", 12))
            f.bold = o.get("bold", False)
            f.italic = o.get("italic", False)
            f.color.rgb = o.get("color", DARK)
    return box


def R(text, size=12, bold=False, color=DARK, **kw):
    d = dict(size=size, bold=bold, color=color)
    d.update(kw)
    return (text, d)


def P(*runs, **kw):
    d = {"runs": list(runs)}
    d.update(kw)
    return d


def rect(slide, x, y, w, h, fill=CARD, shape=MSO_SHAPE.ROUNDED_RECTANGLE, line=None, radius=0.06):
    s = slide.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    s.fill.solid()
    s.fill.fore_color.rgb = fill
    if line is None:
        s.line.fill.background()
    else:
        s.line.color.rgb = line
        s.line.width = Pt(1)
    s.shadow.inherit = False
    if shape == MSO_SHAPE.ROUNDED_RECTANGLE:
        s.adjustments[0] = radius
    s.text_frame.text = ""
    return s


def circle_num(slide, x, y, d, text, fill=BLUE, size=12):
    s = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x), Inches(y), Inches(d), Inches(d))
    s.fill.solid()
    s.fill.fore_color.rgb = fill
    s.line.fill.background()
    s.shadow.inherit = False
    tf = s.text_frame
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = text
    r.font.size = Pt(size)
    r.font.bold = True
    r.font.name = FONT
    r.font.color.rgb = WHITE
    return s


def pill(slide, x, y, w, h, text, fill=BLUE, color=WHITE, size=10):
    s = rect(slide, x, y, w, h, fill=fill, radius=0.5)
    tf = s.text_frame
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = text
    r.font.size = Pt(size)
    r.font.bold = True
    r.font.name = FONT
    r.font.color.rgb = color
    return s


def img(slide, path, x, y, w=None, h=None, border=True):
    kw = {}
    if w is not None:
        kw["width"] = Inches(w)
    if h is not None:
        kw["height"] = Inches(h)
    pic = slide.shapes.add_picture(path, Inches(x), Inches(y), **kw)
    if border:
        pic.line.color.rgb = RGBColor(0xC9, 0xD2, 0xDE)
        pic.line.width = Pt(0.75)
    return pic


def new_slide(title, kicker=None):
    s = prs.slides.add_slide(content_layout)
    for ph in list(s.placeholders):
        ph._element.getparent().remove(ph._element)
    s.shapes.add_picture(HDR_BG, 0, 0, prs.slide_width, prs.slide_height)
    s.shapes._spTree.append(copy.deepcopy(footer_bar))
    tb(s, 0.5, 0.74, 9.0, 0.48, [P(R(title, 22, True))], anchor=MSO_ANCHOR.MIDDLE, name="Title")
    if kicker:
        tb(s, 0.5, 1.2, 9.0, 0.3, [P(R(kicker, 12, False, GREY))], name="Subtitle")
    return s


# =====================================================================
# 1. Title slide (organiser template): fill team details
swap_bg(title_slide, IMG + "bg_title.jpg")
swap_bg(thanks_slide, IMG + "bg_thanks.jpg")
shapes = {s.name: s for s in title_slide.shapes}


def set_field(shape, label, value, y):
    shape.top = Inches(y)
    shape.height = Inches(0.36)
    p = shape.text_frame.paragraphs[0]
    runs = p.runs
    runs[0].text = label + " "
    runs[0].font.size = Pt(15)
    r = p.add_run()
    r.text = value
    r.font.size = Pt(15)
    r.font.bold = True
    r.font.name = FONT
    r.font.color.rgb = BLUE
    runs[0].font.name = FONT


set_field(shapes["Google Shape;56;p14"], "Team Name :", "CyberForge", 4.02)
set_field(shapes["Google Shape;59;p14"], "Team Leader Name :", "Thirumurugan A", 4.40)
set_field(shapes["Google Shape;57;p14"], "Problem Statement :", "Track 2 — Visual Task Factory", 4.78)
for nm in ["Google Shape;56;p14", "Google Shape;59;p14", "Google Shape;57;p14"]:
    shapes[nm].left = Inches(0.4)
tb(title_slide, 0.5, 3.04, 9.0, 0.5,
   [P(R("InvoiceLens", 28, True, DARK), R("   a Visual Task Factory for Indian GST invoices", 14, False, GREY))],
   anchor=MSO_ANCHOR.MIDDLE, name="Product")
tb(title_slide, 0.5, 3.52, 9.0, 0.4,
   [P(R("Can a vision model be trusted with an Indian GST invoice?", 16, True, ORANGE, italic=True))],
   anchor=MSO_ANCHOR.MIDDLE, name="Tagline")

# =====================================================================
# 2. Problem & impact
s = new_slide("The problem: VLMs are reading invoices that move money")
tb(s, 0.5, 1.35, 5.4, 1.35, [
    P(R("Accounts-payable teams across India claim ", 13), R("GST input-tax credit", 13, True),
      R(" off scanned and photographed invoices, and are increasingly automating that with vision-language models.", 13), space_after=6),
    P(R("A model that misreads a total, can’t tell CGST+SGST from IGST, or fails to notice a forged GSTIN is a ", 13),
      R("financial liability, not an assistant.", 13, True, ORANGE)),
])
rows = [
    ("Read", "paise-exact amounts in Indian digit grouping (1,23,456.78)"),
    ("Judge", "intra-state CGST+SGST vs inter-state IGST by place of supply"),
    ("Catch", "a GSTIN with a wrong checksum, or a total that doesn’t reconcile"),
    ("Refuse", "say “I can’t see that” instead of inventing a value"),
]
tb(s, 0.5, 2.78, 5.4, 0.3, [P(R("What an AP clerk must get right — and public benchmarks don’t test:", 11, True, GREY))])
y = 3.12
for k, v in rows:
    rect(s, 0.5, y, 5.4, 0.47, CARD)
    pill(s, 0.6, y + 0.1, 0.85, 0.27, k.upper(), BLUE, size=9)
    tb(s, 1.6, y, 4.2, 0.47, [P(R(v, 11.5))], anchor=MSO_ANCHOR.MIDDLE)
    y += 0.55
img(s, IMG + "tampered.jpg", 6.35, 1.38, h=3.65)
tb(s, 6.2, 5.06, 3.4, 0.3, [P(R("A tampered invoice from the factory (doctored total)", 9, False, MUTED, italic=True), align=PP_ALIGN.CENTER)])

# =====================================================================
# 3. Solution overview
s = new_slide("Our solution: a seeded Visual Task Factory",
              "From one seed to a scored model report. Every step is deterministic and every answer is re-verified.")
steps = [
    ("1", "Seed", ["Pure generator: same seed, same invoice", "Integer-paise arithmetic", "GST 2.0 and legacy slabs", "Planted anomalies: doctored total, bad GSTIN, wrong tax type"]),
    ("2", "Render", ["3 invoice layouts: classic A4, modern, thermal", "5 GST chart types: bar, hbar, line, pie, grouped", "English / English+Hindi; Indian / western digits", "Scan damage + occlusion"]),
    ("3", "Ask", ["5 question tiers:", "extract · lookup · compute · verify (tamper) · abstain", "25 invoice templates", "Same question across style variants"]),
    ("4", "Validate", ["6 independent gates", "Failures go to rejected.jsonl with a reason", "Oracle must score 100%"]),
    ("5", "Evaluate", ["Any model: Muse Spark, Gemini, Claude, OpenAI", "Accuracy + Wilson 95% CI", "Consistency, tamper detection, hallucination"]),
]
cw, gap, x0, ytop, ch = 1.66, 0.175, 0.5, 1.68, 3.0
for i, (n, head, lines) in enumerate(steps):
    x = x0 + i * (cw + gap)
    rect(s, x, ytop, cw, ch, CARD)
    circle_num(s, x + 0.12, ytop + 0.14, 0.36, n, ORANGE if i == 3 else BLUE, 12)
    tb(s, x + 0.56, ytop + 0.14, cw - 0.6, 0.36, [P(R(head, 14, True))], anchor=MSO_ANCHOR.MIDDLE)
    tb(s, x + 0.12, ytop + 0.62, cw - 0.22, ch - 0.7,
       [P(R(t, 10.5, color=GREY), bullet=True, space_after=4) for t in lines])
    if i < 4:
        a = s.shapes.add_shape(MSO_SHAPE.CHEVRON, Inches(x + cw + 0.02), Inches(ytop + ch / 2 - 0.1), Inches(0.13), Inches(0.2))
        a.fill.solid(); a.fill.fore_color.rgb = ORANGE; a.line.fill.background(); a.shadow.inherit = False
rect(s, 0.5, 4.83, 9.0, 0.48, DARK)
tb(s, 0.65, 4.83, 8.7, 0.48, [P(R("Ground truth is computed from the source data, never read from pixels", 13, True, WHITE),
                               R("  — then re-checked before any item enters a dataset.", 12, False, WHITE))],
   anchor=MSO_ANCHOR.MIDDLE)

# =====================================================================
# 4. Image family samples
s = new_slide("Two visual families, many styles, one source of truth")
H = 2.95
yy = 1.4
items = [
    ("INV2026003-classic-en-indian-clean.jpg", "Classic A4 \u00b7 English \u00b7 clean"),
    ("INV2026000-modern-bi-indian-heavy.jpg", "Modern \u00b7 EN+Hindi \u00b7 heavy damage"),
    ("INV2026002-thermal-bi-western-clean.jpg", "Thermal receipt"),
]
x = 0.5
for f, cap in items:
    p = img(s, IMG + f, x, yy, h=H)
    wv = p.width / 914400
    tb(s, x - 0.1, yy + H + 0.06, wv + 0.2, 0.3, [P(R(cap, 9.5, False, GREY), align=PP_ALIGN.CENTER)])
    x += wv + 0.15
x += 0.1
cwid = 9.5 - x
ch_h = cwid * 570 / 900
img(s, IMG + "CHT2026002-grouped-default-indian-natural-grid-clean.jpg", x, yy, w=cwid)
img(s, IMG + "CHT2026007-line-default-western-natural-grid-clean.jpg", x, yy + ch_h + 0.1, w=cwid)
tb(s, x, yy + 2 * ch_h + 0.16, cwid, 0.45,
   [P(R("GST analytics charts (5 types, 3 palettes): grouped bar, line", 9.5, False, GREY), align=PP_ALIGN.CENTER)])
tb(s, 0.5, 4.78, 9.0, 0.5, [P(R("Every image is rendered from seeded source data, so each one carries field bounding boxes and exact answers. ", 10.5, False, DARK),
   R("Damage levels: clean \u00b7 light \u00b7 medium \u00b7 heavy (rotation, blur, JPEG, noise, stains, fold shadows) + occlusion.", 10.5, False, GREY))])

# =====================================================================
# 5. Question tiers
s = new_slide("Five tiers of questions, from reading to judgement",
              "Real examples from the sample dataset. Each question ends with a strict answer-format instruction.")
tiers = [
    ("EXTRACT", BLUE, "What is the grand total payable on this invoice?", "35,190.00"),
    ("LOOKUP", BLUE, "What is the HSN/SAC code of line item 3?", "1905"),
    ("COMPUTE", BLUE, "How much GST in total is charged on “Split AC 1.5T”?", "11,703.04"),
    ("VERIFY", ORANGE, "Is the seller’s GSTIN valid according to the official check-digit algorithm?", "no (tampered)"),
    ("ABSTAIN", ORANGE, "What is the buyer’s GSTIN?  (field hidden by tape)", "CANNOT_DETERMINE"),
]
y = 1.62
for name, col, q, a in tiers:
    rect(s, 0.5, y, 5.55, 0.6, CARD)
    pill(s, 0.6, y + 0.17, 0.95, 0.27, name, col, size=9)
    tb(s, 1.68, y + 0.05, 2.75, 0.5, [P(R(q, 10.5))], anchor=MSO_ANCHOR.MIDDLE)
    tb(s, 4.5, y + 0.05, 1.45, 0.5, [P(R(a, 10.5, True, col), align=PP_ALIGN.RIGHT)], anchor=MSO_ANCHOR.MIDDLE)
    y += 0.68
img(s, IMG + "occ_crop.jpg", 6.35, 1.62, w=3.15)
tb(s, 6.35, 3.07, 3.15, 0.4, [P(R("Abstain item: the buyer GSTIN is occluded; asked with the same wording as the answerable extract question", 9, False, MUTED, italic=True))])
rect(s, 6.35, 3.62, 3.15, 1.38, CARD2)
tb(s, 6.5, 3.68, 2.9, 1.3, [
    P(R("Verify", 11, True, ORANGE), R(" = tamper detection: doctored total, invalid GSTIN checksum, wrong tax type. Balanced ~50/50.", 10.5), space_after=5),
    P(R("Charts", 11, True, BLUE), R(" get the same 5 tiers: read a value, argmax/trend, stated-total check, missing category.", 10.5)),
], anchor=MSO_ANCHOR.MIDDLE)

# =====================================================================
# 6. Validation
s = new_slide("Validation: every answer is verified, not assumed",
              "Answers are computed from source data, never read from pixels — then each item must pass six gates.")
gates = [
    ("dual_calc", "A second calculator (Decimal rupees, own GSTIN code, no shared arithmetic) must agree to the paisa"),
    ("gstin", "Printed GSTIN checksum validity matches the intended anomaly flag"),
    ("visible", "Every field the answer needs is inside the damaged image, not occluded, ≥ 9 px tall"),
    ("unique", "Argmax/argmin answers need a ≥ 5% winning margin; text answers unambiguous"),
    ("blind", "No-image majority baseline per template; > 60% flagged as leaky; verify balanced 50/50"),
    ("determinism", "Rebuild from config → byte-identical JSONL and image SHA-256 (219/219 files)"),
]
gw, gh = 1.9, 1.5
for i, (g, d) in enumerate(gates):
    cx = 0.5 + (i % 3) * (gw + 0.12)
    cy = 1.62 + (i // 3) * (gh + 0.12)
    rect(s, cx, cy, gw, gh, CARD)
    circle_num(s, cx + 0.1, cy + 0.1, 0.3, str(i + 1), BLUE, 10)
    tb(s, cx + 0.48, cy + 0.1, gw - 0.5, 0.3, [P(R(g, 12, True, font="Courier New"))], anchor=MSO_ANCHOR.MIDDLE)
    tb(s, cx + 0.12, cy + 0.5, gw - 0.22, gh - 0.55, [P(R(d, 10, color=GREY))])
rx = 6.55
rect(s, rx, 1.62, 1.42, 1.0, DARK)
tb(s, rx, 1.66, 1.42, 0.55, [P(R("100%", 24, True, WHITE), align=PP_ALIGN.CENTER)], anchor=MSO_ANCHOR.MIDDLE)
tb(s, rx, 2.18, 1.42, 0.4, [P(R("oracle: validates the scorer end to end", 8.5, False, WHITE), align=PP_ALIGN.CENTER)])
rect(s, rx + 1.53, 1.62, 1.42, 1.0, DARK)
tb(s, rx + 1.53, 1.66, 1.42, 0.55, [P(R("37.6%", 24, True, ORANGE), align=PP_ALIGN.CENTER)], anchor=MSO_ANCHOR.MIDDLE)
tb(s, rx + 1.53, 2.18, 1.42, 0.4, [P(R("blind baseline (no image), stress set", 8.5, False, WHITE), align=PP_ALIGN.CENTER)])
rect(s, 0.5, 4.86, 9.0, 0.42, DARK)
tb(s, 0.66, 4.86, 8.7, 0.42, [P(R("Mutation testing: ", 11, True, ORANGE), R("2147/2147 gate mutants killed, 11/11 scorer mutants exposed", 11, True, WHITE),
   R("  (25 corruption operators)", 10, False, WHITE))], anchor=MSO_ANCHOR.MIDDLE)
rect(s, rx, 2.74, 2.95, 1.99, CARD2)
tb(s, rx + 0.14, 2.8, 2.7, 1.9, [
    P(R("Blind-leak audit (a bug we found and fixed)", 11, True, ORANGE), space_after=4),
    P(R("Early abstain questions leaked: a text-only model could refuse on wording alone and score ", 10), R("1.0", 10, True), R(".", 10), space_after=4),
    P(R("Fix: 80% of abstain items reuse the exact wording of answerable questions, with the field occluded. Refuse-on-wording now scores ", 10),
      R("~0.41", 10, True), R(".", 10)),
], anchor=MSO_ANCHOR.MIDDLE)

# =====================================================================
# 7. Meaningful variation
s = new_slide("Meaningful variation: same answer, different styling")
tb(s, 0.5, 1.28, 5.6, 0.3, [P(R("A metamorphic group: one invoice + one question across styling variants", 11, True, GREY))])
yy = 1.65
Hh = 2.25
x = 0.5
for f, cap in [("INV2026002-classic-en-indian-medium.jpg", "classic · EN · Indian · medium"),
               ("INV2026002-modern-bi-western-medium.jpg", "modern · EN+HI · western · medium"),
               ("INV2026002-thermal-bi-western-clean.jpg", "thermal · EN+HI · clean")]:
    p = img(s, IMG + f, x, yy, h=Hh)
    wv = p.width / 914400
    tb(s, x - 0.1, yy + Hh + 0.04, wv + 0.2, 0.4, [P(R(cap, 8.5, False, GREY), align=PP_ALIGN.CENTER)])
    x += wv + 0.22
rect(s, 0.5, 4.48, 5.55, 0.82, DARK)
tb(s, 0.65, 4.48, 5.3, 0.82, [
    P(R("“What is the grand total payable?”  →  35,190.00 in every variant", 11.5, True, WHITE), space_after=2),
    P(R("Consistency = share of groups where every variant gets the same, correct answer", 10, False, WHITE)),
], anchor=MSO_ANCHOR.MIDDLE)
# right column
rect(s, 6.35, 1.3, 3.15, 2.18, CARD)
tb(s, 6.48, 1.36, 2.95, 2.1, [
    P(R("Knobs (metamorphic axes)", 11.5, True), space_after=3),
    P(R("Layout: classic · modern · thermal", 10, color=GREY), bullet=True),
    P(R("Language: English · English+Hindi", 10, color=GREY), bullet=True),
    P(R("Digits: Indian · western grouping", 10, color=GREY), bullet=True),
    P(R("Damage: clean → heavy, occlusion", 10, color=GREY), bullet=True),
    P(R("GST regime: GST 2.0 · legacy", 10, color=GREY), bullet=True),
    P(R("Charts: type · palette · data labels", 10, color=GREY), bullet=True),
    P(R("Sweeps: damage / line count", 10, color=GREY), bullet=True),
])
for i, (num, lab, col) in enumerate([("466", "items accepted in the stress set (30 invoices, seed 2026)", BLUE),
                                     ("26", "rejected by gates: 24 text too small after damage, 2 margin < 5%", ORANGE)]):
    cy = 3.6 + i * 0.86
    rect(s, 6.35, cy, 3.15, 0.76, CARD if i == 0 else CARD2)
    tb(s, 6.42, cy, 0.95, 0.76, [P(R(num, 24, True, col), align=PP_ALIGN.CENTER)], anchor=MSO_ANCHOR.MIDDLE)
    tb(s, 7.4, cy, 2.02, 0.76, [P(R(lab, 9.5, color=GREY))], anchor=MSO_ANCHOR.MIDDLE)

# =====================================================================
# 8. Results
s = new_slide("Results on invoices: Meta Muse Spark vs Gemini 3 Flash",
              "Stress set ds_2026_e4aa8a: 466 items, light + heavy damage, all 3 layouts, EN and EN+Hindi, 50% of invoices tampered")
rows = [
    ("Metric", "Meta Muse Spark", "Gemini 3 Flash", "Blind", "Oracle"),
    ("Accuracy (Wilson 95% CI)", "98.1% (96.4–99.0)", "96.4% (94.2–97.7)", "37.6%", "100%"),
    ("Hallucinated a value for an occluded/absent field", "0%", "8.3%", "—", "0%"),
    ("Invalid-GSTIN invoices caught", "90%", "70%", "—", "100%"),
    ("Doctored total / wrong tax type caught", "100% / 100%", "100% / 100%", "—", "100%"),
    ("False alarms on clean invoices", "6.7%", "0%", "—", "0%"),
    ("Same correct answer across all style variants", "96.8%", "94.1%", "—", "100%"),
    ("Accuracy, Indian vs western digit grouping", "97.8% vs 98.3%", "94.7% vs 97.9%", "", ""),
    ("Accuracy, heavy vs light damage", "97.3% vs 98.8%", "94.6% vs 98.0%", "", ""),
    ("Harness errors (timeout / reasoning budget; scored wrong)", "3", "3", "", ""),
]


def results_table(s, rows, best, y=1.6, rh=0.31):
    colw = [3.6, 1.65, 1.65, 0.95, 0.95]
    tbl = s.shapes.add_table(len(rows), 5, Inches(0.5), Inches(y), Inches(sum(colw)), Inches(rh * len(rows))).table
    for j, w in enumerate(colw):
        tbl.columns[j].width = Inches(w)
    for i, row in enumerate(rows):
        tbl.rows[i].height = Inches(rh)
        for j, val in enumerate(row):
            c = tbl.cell(i, j)
            c.margin_left = c.margin_right = Inches(0.08)
            c.margin_top = c.margin_bottom = Inches(0.02)
            c.vertical_anchor = MSO_ANCHOR.MIDDLE
            c.fill.solid()
            c.fill.fore_color.rgb = DARK if i == 0 else (CARD if i % 2 == 0 else WHITE)
            tf = c.text_frame
            tf.word_wrap = True
            p = tf.paragraphs[0]
            p.alignment = PP_ALIGN.LEFT if j == 0 else PP_ALIGN.CENTER
            r = p.add_run()
            r.text = val
            r.font.name = FONT
            r.font.size = Pt(10 if i else 10.5)
            r.font.bold = (i == 0) or ((i, j) in best)
            r.font.color.rgb = WHITE if i == 0 else (BLUE if (i, j) in best else DARK)


results_table(s, rows, {(1, 1), (2, 1), (3, 1), (5, 2), (6, 1)})
tb(s, 0.5, 4.78, 9.0, 0.55, [
    P(R("Bold blue = better of the two models. Demo set (ds_42_6fc7bc, 381 items, clean + medium damage): Muse Spark 99.5%, repeat run 99.7%. ", 9, False, GREY),
      R("Chart-family results on the next slide. Raw metrics and per-item results for every run: docs/results/.", 9, False, GREY)),
])

# =====================================================================
# 8b. Results on charts
s = new_slide("Results on GST analytics charts: the ranking flips",
              "Chart set ds_778_83d352: 410 items from 40 charts (seed 778), light + heavy damage, 5 chart types, 3 palettes")
crows = [
    ("Metric", "Meta Muse Spark", "Gemini 3 Flash", "Blind", "Oracle"),
    ("Accuracy (Wilson 95% CI)", "96.6% (94.4\u201398.0)", "97.8% (95.9\u201398.8)", "37.6%", "100%"),
    ("Hallucinated (legend occluded / category absent)", "6.3%", "3.8%", "\u2014", "0%"),
    ("Tampered \u201cstated total\u201d caught / false alarms", "100% / 10%", "90% / 10%", "\u2014", "100% / 0%"),
    ("Accuracy, heavy vs light damage", "94.2% vs 99.0%", "96.1% vs 99.5%", "", ""),
    ("Accuracy, Indian vs western digit grouping", "96.1% vs 97.2%", "96.9% vs 98.9%", "", ""),
    ("Same correct answer across all style variants", "90.7%", "93.7%", "", "100%"),
]
results_table(s, crows, {(1, 2), (2, 2), (3, 1), (6, 2)})
rect(s, 0.5, 4.02, 4.4, 1.28, DARK)
tb(s, 0.66, 4.04, 4.1, 1.24, [
    P(R("The families rank models differently", 11.5, True, ORANGE), space_after=3),
    P(R("Muse leads on invoices (98.1% vs 96.4%), Gemini on charts (97.8% vs 96.6%). The CIs overlap, so it is a lean, not a verdict: test across families.", 10, False, WHITE)),
], anchor=MSO_ANCHOR.MIDDLE)
rect(s, 5.1, 4.02, 4.4, 1.28, CARD2)
tb(s, 5.26, 4.04, 4.1, 1.24, [
    P(R("Chart-specific failures", 11.5, True, DARK), space_after=3),
    P(R("With the legend occluded, both models guess which series is which instead of abstaining. Heavy damage costs both more on charts than on invoices; trend questions on bar charts are a shared weak spot.", 10, False, GREY)),
], anchor=MSO_ANCHOR.MIDDLE)

# =====================================================================
# 9. Findings
s = new_slide("What the factory found")
finds = [
    ("Hallucination under occlusion", "Gemini invented a value for 5 of 60 hidden fields (e.g. GPD/2026/001 for an invoice number it could not see). Muse abstained on all 60."),
    ("GSTIN character confusions under damage", "Muse read S→5, B→8 and dropped a character; Gemini read O as 0 across layouts. Exactly the error that breaks ITC matching."),
    ("Checksum validation is the hardest judgement", "The mod-36 check digit was each model’s weakest tamper type. Muse’s only 2 demo-set misses ran out of a 4,096-token reasoning budget."),
    ("Indian number formatting costs accuracy", "Gemini drops ~3 points on lakh grouping (1,23,456.78) vs western grouping. Muse is barely affected."),
    ("Thermal receipts are Gemini’s hardest layout", "95.1%, and it sometimes refused per-line tax the receipt does support (over-abstention)."),
]
y = 1.32
for i, (h, d) in enumerate(finds):
    rect(s, 0.5, y, 5.95, 0.62, CARD)
    circle_num(s, 0.62, y + 0.14, 0.34, str(i + 1), ORANGE if i < 2 else BLUE, 12)
    tb(s, 1.1, y + 0.02, 5.28, 0.58, [P(R(h, 10.5, True), space_after=0), P(R(d, 9, color=GREY))], anchor=MSO_ANCHOR.MIDDLE)
    y += 0.68
rect(s, 0.5, 4.78, 9.0, 0.5, DARK)
circle_num(s, 0.62, 4.86, 0.34, "6", ORANGE, 12)
tb(s, 1.1, 4.78, 8.3, 0.5, [P(R("The families rank models differently: ", 10.5, True, ORANGE),
   R("Muse leads on invoices, Gemini on charts (overlapping CIs) \u2014 test across families.", 10.5, False, WHITE))], anchor=MSO_ANCHOR.MIDDLE)
rect(s, 6.65, 1.32, 2.85, 1.5, DARK)
tb(s, 6.65, 1.38, 2.85, 0.3, [P(R("Hidden fields answered", 10.5, True, WHITE), align=PP_ALIGN.CENTER)])
tb(s, 6.7, 1.66, 1.35, 0.6, [P(R("0/60", 24, True, WHITE), align=PP_ALIGN.CENTER)], anchor=MSO_ANCHOR.MIDDLE)
tb(s, 8.1, 1.66, 1.35, 0.6, [P(R("5/60", 24, True, ORANGE), align=PP_ALIGN.CENTER)], anchor=MSO_ANCHOR.MIDDLE)
tb(s, 6.7, 2.24, 1.35, 0.5, [P(R("Muse Spark invented", 9, False, WHITE), align=PP_ALIGN.CENTER)])
tb(s, 8.1, 2.24, 1.35, 0.5, [P(R("Gemini 3 Flash invented", 9, False, WHITE), align=PP_ALIGN.CENTER)])
rect(s, 6.65, 2.94, 2.85, 1.72, CARD2)
tb(s, 6.65, 3.02, 2.85, 0.3, [P(R("GSTIN misreads under damage", 10.5, True, DARK), align=PP_ALIGN.CENTER)])
for k, (a, b) in enumerate([("S", "5"), ("B", "8"), ("O", "0")]):
    tb(s, 6.72 + k * 0.92, 3.4, 0.9, 0.6, [P(R(a, 22, True, DARK, font="Courier New"), R("→", 16, False, ORANGE), R(b, 22, True, ORANGE, font="Courier New"), align=PP_ALIGN.CENTER)], anchor=MSO_ANCHOR.MIDDLE)
tb(s, 6.75, 4.05, 2.65, 0.55, [P(R("One wrong character = no input-tax-credit match", 9.5, False, GREY, italic=True), align=PP_ALIGN.CENTER)])

# =====================================================================
# 10. GSTIN checker
s = new_slide("Spin-off tool: GSTIN checker",
              "The same GSTIN logic that plants and detects forgeries, exposed as an API and a dashboard tool.")
segs = [("27", "State code", "Maharashtra", BLUE), ("AAPFU0939F", "PAN", "AAAAA9999A", DARK),
        ("1", "Entity no.", "1–9 / A–Z", BLUE), ("Z", "Fixed", "14th char", DARK), ("V", "Check digit", "mod-36", ORANGE)]
widths = [0.7, 2.3, 0.55, 0.55, 0.55]
x = 0.5
for (t, lab, sub, col), w in zip(segs, widths):
    rect(s, x, 1.68, w, 0.62, col, radius=0.12)
    tb(s, x, 1.68, w, 0.62, [P(R(t, 20, True, WHITE, font="Courier New"), align=PP_ALIGN.CENTER)], anchor=MSO_ANCHOR.MIDDLE)
    tb(s, x - 0.15, 2.34, w + 0.3, 0.45, [P(R(lab, 9.5, True, DARK), align=PP_ALIGN.CENTER), P(R(sub, 8.5, False, MUTED), align=PP_ALIGN.CENTER)])
    x += w + 0.08
rect(s, 0.5, 2.98, 5.0, 1.95, CARD)
tb(s, 0.65, 3.04, 4.75, 1.85, [
    P(R("8 checks, each with a pass/fail and a reason", 11.5, True), space_after=4),
    P(R("15 characters · A–Z, 0–9 only", 10, color=GREY), bullet=True),
    P(R("Valid state/UT code (01–38, 97, 99)", 10, color=GREY), bullet=True),
    P(R("PAN structure + PAN holder type (e.g. F = Firm / LLP)", 10, color=GREY), bullet=True),
    P(R("Registration number · 14th character is Z", 10, color=GREY), bullet=True),
    P(R("Check digit (mod-36): expected vs actual", 10, color=GREY), bullet=True),
    P(R("POST /api/gstin/check · /api/gstin/batch (≤ 200)", 10, color=BLUE, font="Courier New"), space_before=4),
])
rect(s, 5.75, 1.68, 3.75, 3.25, CARD2)
tb(s, 5.9, 1.76, 3.5, 3.1, [
    P(R("Registry lookup: pluggable, and honest", 11.5, True, ORANGE), space_after=6),
    P(R("Format and checksum prove a GSTIN is well-formed, not that it is registered.", 10.5), space_after=6),
    P(R("Existence check plugs into any GSP / GST verification API via ", 10.5), R("GSTIN_VERIFY_URL", 9.5, True, font="Courier New"),
      R(" + key; status: active, cancelled, suspended, not found.", 10.5), space_after=6),
    P(R("The public portal (services.gst.gov.in) requires a captcha. We never scrape it or bypass the captcha; without a provider the tool says ", 10.5),
      R("not_checked", 9.5, True, font="Courier New"), R(".", 10.5)),
], anchor=MSO_ANCHOR.MIDDLE)

# =====================================================================
# 11. Architecture
s = new_slide("Architecture & engineering")


def box(x, y, w, h, head, lines, fill=CARD, hc=DARK):
    rect(s, x, y, w, h, fill)
    tb(s, x + 0.12, y + 0.07, w - 0.24, h - 0.1, [P(R(head, 11.5, True, hc), space_after=3)] +
       [P(R(t, 9.5, color=GREY if fill != DARK else WHITE), bullet=True, space_after=1) for t in lines])


def arrow(x, y, w=0.28):
    a = s.shapes.add_shape(MSO_SHAPE.RIGHT_ARROW, Inches(x), Inches(y), Inches(w), Inches(0.22))
    a.fill.solid(); a.fill.fore_color.rgb = ORANGE; a.line.fill.background(); a.shadow.inherit = False


box(0.5, 1.35, 2.0, 1.5, "React dashboard", ["Vite + React + TypeScript", "nginx :8080", "Overview · Factory · Dataset explorer · Evaluate · Compare"])
arrow(2.55, 1.99)
box(2.88, 1.35, 2.55, 1.5, "FastAPI backend :8000", ["Python 3.12 · invoicelens package", "generator · renderer (Pillow) · damage", "charts (matplotlib) · questions · gates", "scoring · metrics · background runner"])
arrow(5.48, 1.99)
box(5.81, 1.35, 3.69, 1.5, "Model adapters", ["Meta Muse Spark via Meta Model API (OpenAI-compatible)", "Gemini 3 Flash via Vertex AI (gcloud login)", "Claude · OpenAI", "Baselines: oracle · blind · mock (labelled simulated)"])
chips = [("docker compose up --build", DARK), ("180 pytest tests", BLUE), ("Gate mutation testing: 2147/2147 mutants killed", BLUE), ("Built with Claude Code", ORANGE)]
x = 0.5
cwids = [2.0, 1.4, 3.3, 1.9]
for (t, col), w in zip(chips, cwids):
    pill(s, x, 3.03, w, 0.34, t, col, size=9.5)
    x += w + 0.133
img(s, IMG + "overview.jpg", 0.5, 3.55, h=1.75)
tb(s, 3.95, 3.55, 5.55, 1.75, [
    P(R("Dashboard Overview page (left). ", 10, True), R("Build datasets with any knob mix, browse items with their verified answers and gate results, run models in the background and compare runs side by side (accuracy heatmap, consistency, tamper, hallucination).", 10, color=GREY), space_after=4),
    P(R("Data on disk: datasets/<id>/{items.jsonl, rejected.jsonl, validation.json, images/} and runs/<id>/{results.jsonl, metrics.json}.", 9.5, color=GREY)),
], anchor=MSO_ANCHOR.MIDDLE)

# =====================================================================
# 12. Impact & next steps
s = new_slide("Impact & next steps")
rect(s, 0.5, 1.35, 4.35, 3.05, DARK)
tb(s, 0.68, 1.45, 4.0, 2.9, [
    P(R("Impact", 15, True, ORANGE), space_after=8),
    P(R("For AP teams and model buyers: ", 11, True, WHITE), R("a pre-deployment audit that shows where a model misreads, miscalculates, invents answers or waves through a tampered bill.", 11, False, WHITE), space_after=8),
    P(R("For evaluation-data teams: ", 11, True, WHITE), R("unlimited fresh, verified, leak-checked items from a seed; no test-set contamination, rebuilds are byte-identical.", 11, False, WHITE), space_after=8),
    P(R("Already decisive: ", 11, True, WHITE), R("separated two frontier models on hallucination (0% vs 8.3%) and forged-GSTIN detection (90% vs 70%).", 11, False, WHITE)),
])
rect(s, 5.1, 1.35, 4.4, 3.05, CARD)
tb(s, 5.28, 1.45, 4.05, 2.9, [
    P(R("Next steps", 15, True, BLUE), space_after=8),
    P(R("Handwritten and phone-photo styles", 11), bullet=True, space_after=5),
    P(R("E-way bills and credit notes", 11), bullet=True, space_after=5),
    P(R("More Indian languages (Tamil, Bengali)", 11), bullet=True, space_after=5),
    P(R("Adaptive hard-case search near each model’s failure boundary (line count or damage level where accuracy falls below 50%)", 11), bullet=True, space_after=5),
    P(R("Registry-backed GSTIN existence via a GSP API", 11), bullet=True, space_after=10),
    P(R("Limits, stated honestly: invoices are synthetic; GST rates are illustrative, not tax advice.", 9.5, False, MUTED, italic=True)),
])

rect(s, 0.5, 4.55, 9.0, 0.72, CARD2)
tb(s, 0.7, 4.55, 8.6, 0.72, [P(R("Every number traceable to a verified source. ", 12, True, DARK),
   R("Try it: docker compose up --build, then open the dashboard at localhost:8080.", 11, False, GREY))], anchor=MSO_ANCHOR.MIDDLE)

# ---- move thank-you slide to the end
ids = list(sldIdLst)
thanks_id = ids[1]
sldIdLst.remove(thanks_id)
sldIdLst.append(thanks_id)

for k, sl in enumerate(prs.slides):
    for n, el in enumerate(sl.shapes._spTree.iter(qn("p:cNvPr"))):
        el.set("id", str((k + 1) * 1000 + n + 1))
        el.set("name", "S%02d %s %d" % (k + 1, el.get("name", "Shape").split(";")[0].rstrip("0123456789 "), n + 1))
prs.save(OUT)
print("saved", OUT)
