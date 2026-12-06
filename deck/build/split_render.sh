#!/bin/bash
# usage: split_render.sh deck.pptx out.pdf
S=/private/tmp/claude-501/s/614272857521/scratchpad
rm -rf $S/split && mkdir $S/split
TS=$(date +%s)
$S/venv/bin/python - "$1" $S/split $TS <<'PY'
import sys
from pptx import Presentation
from pptx.oxml.ns import qn
src,out,ts=sys.argv[1:]
n=len(Presentation(src).slides)
for k in range(n):
    p=Presentation(src); lst=p.slides._sldIdLst
    for i,sid in enumerate(list(lst)):
        if i!=k:
            p.part.drop_rel(sid.get(qn('r:id'))); lst.remove(sid)
    p.save(f"{out}/s{k+1:02d}_{ts}.pptx")
print(n)
PY
for f in $S/split/*.pptx; do "$(dirname "$0")/qlpdf.sh" "$f" "${f%.pptx}.pdf" >/dev/null; done
$S/venv/bin/python - "$2" $S/split <<'PY'
import sys,glob,pymupdf
out=pymupdf.open()
for f in sorted(glob.glob(sys.argv[2]+'/*.pdf')):
    d=pymupdf.open(f); out.insert_pdf(d,from_page=0,to_page=0)
out.save(sys.argv[1],deflate=True,garbage=4); print(out.page_count)
PY
