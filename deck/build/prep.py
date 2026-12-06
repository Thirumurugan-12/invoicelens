from PIL import Image
D="/Users/thiru/Documents/college/innodata hackathon /samples/datasets/ds_2026_8b3bce/images/"
O="img/"
def j(src,dst,maxw,crop=None,q=82):
    im=Image.open(src).convert("RGB")
    if crop: im=im.crop(crop)
    if im.width>maxw: im=im.resize((maxw,int(im.height*maxw/im.width)),Image.LANCZOS)
    im.save(O+dst,quality=q,optimize=True); print(dst,im.size)
for n,w in [("INV2026003-classic-en-indian-clean",1000),("INV2026000-modern-bi-indian-heavy",1000),("INV2026002-thermal-bi-western-clean",520),
            ("CHT2026002-grouped-default-indian-natural-grid-clean",900),("CHT2026007-line-default-western-natural-grid-clean",900),
            ("INV2026002-classic-en-indian-medium",700),("INV2026002-modern-bi-western-medium",700),("INV2026002-thermal-bi-western-clean",360)]:
    j(D+n+".png",n+".jpg",w)
j(D+"INV2026000-classic-en-western-clean-occ.png","occ_crop.jpg",1100,crop=(0,40,1240,600))
j("/Users/thiru/Documents/college/innodata hackathon /docs/overview.jpg","overview.jpg",1512)
j("/Users/thiru/Documents/college/innodata hackathon /docs/overview.jpg","tampered.jpg",800,crop=(848,110,1392,750))
j("t/u/ppt/media/image2.png","bg_title.jpg",2048,q=85)
j("t/u/ppt/media/image3.png","bg_thanks.jpg",2048,q=85)
