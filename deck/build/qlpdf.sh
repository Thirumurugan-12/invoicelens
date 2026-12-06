#!/bin/bash
# usage: qlpdf.sh deck.pptx out.pdf
S=/private/tmp/claude-501/s/614272857521/scratchpad
rm -rf $S/ql && mkdir $S/ql
qlmanage -p -o $S/ql "$1" >/dev/null 2>&1
Q=$S/ql/$(basename "$1").qlpreview
python3 - "$Q/Preview.html" <<'PY'
import sys
p=sys.argv[1]; s=open(p,encoding='utf-8').read()
css='<style>@page{size:720px 405px;margin:0} html,body{margin:0!important;padding:0;background:#fff!important} div.slide{margin:0!important;box-shadow:none!important;-webkit-box-shadow:none!important;page-break-after:always;break-after:page} div.loading-slide{display:none}</style></head>'
s=s.replace('</head>',css,1)
import glob,os,re,subprocess
d=os.path.dirname(p)
for f in glob.glob(d+'/Attachment*.pdf'):
    subprocess.run(['/private/tmp/claude-501/s/614272857521/scratchpad/venv/bin/python','-c','import pymupdf,sys;doc=pymupdf.open(sys.argv[1]);doc[0].get_pixmap(dpi=300,alpha=True).save(sys.argv[1][:-4]+"_r.png")',f])
s=re.sub(r'(Attachment\d+)\.pdf',r'\1_r.png',s)
open(p.replace('Preview.html','print.html'),'w',encoding='utf-8').write(s)
PY
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --disable-gpu --no-pdf-header-footer --print-to-pdf="$2" "file://$Q/print.html" 2>/dev/null
ls -l "$2"
