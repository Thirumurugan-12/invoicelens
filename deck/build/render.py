import fitz,sys,os
d=fitz.open(sys.argv[1]); os.makedirs(sys.argv[2],exist_ok=True)
print(d.page_count, d[0].rect)
for i,p in enumerate(d):
    p.get_pixmap(dpi=int(sys.argv[3]) if len(sys.argv)>3 else 150).save(f"{sys.argv[2]}/s{i+1:02d}.png")
