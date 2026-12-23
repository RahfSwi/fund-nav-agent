"""Build three fictional SAR invoice layouts for the optional upload demo (PyMuPDF)."""
from pathlib import Path
import pymupdf as pdf

HERE = Path(__file__).parent
CASES = [
    ("audit", "Namar Assurance Partners", "مكتب نمار للمراجعة", "NAP-2607-041", "05 Jul 2026",
     "01 Jan 2026 to 30 Jun 2026", "#193951", "Riyadh", [
        ("Financial statement audit fee", 1, 18000)]),
    ("cleaning", "Safa Courtyard Services", "صفا لخدمات النظافة", "SCS-2026-186", "02 Aug 2026",
     "01 Jul 2026 to 31 Jul 2026", "#006b62", "Jeddah", [
        ("Common area cleaning, weekly visit", 4, 525), ("Washroom supplies", 2, 125),
        ("Window cleaning, ground floor", 1, 400)]),
    ("cooling", "Badr Horizon Cooling", "بدر الأفق للتكييف", "BHC-26-308", "12 Mar 2026",
     "10 Mar 2026 to 12 Mar 2026", "#374674", "Dammam", [
        ("مكيف سبليت ١٨ ألف وحدة", 2, 2250), ("مكيف سبليت ٢٤ ألف وحدة", 1, 3100),
        ("قواعد تثبيت", 3, 50), ("تركيب وتشغيل المكيفات", 3, 300)])]


def draw(case):
    kind, vendor, arabic, ref, issue, period, color, city, items = case
    doc = pdf.open()
    page = doc.new_page(width=595, height=842)

    def box(x,y,w,h,fill):
        rgb = tuple(int(fill[i:i+2],16)/255 for i in (1,3,5))
        page.draw_rect(pdf.Rect(x,y,x+w,y+h),color=None,fill=rgb)

    def line(x,y,w,value,size=11,ink="#182f42",bold=False,right=False):
        css = f"* {{font-family:sans-serif;font-size:{size}pt;color:{ink};text-align:{'right' if right else 'left'};font-weight:{'bold' if bold else 'normal'}}}"
        page.insert_htmlbox(pdf.Rect(x,y,x+w,y+36),str(value),css=css)

    box(0,0,595,9,color)
    if kind=="audit":
        box(37,40,6,64,color)
        line(55,39,330,vendor,20,color,True)
        line(55,72,290,arabic,14,color)
        line(381,42,175,"TAX INVOICE",18,color,True,True)
        line(382,71,174,"فاتورة ضريبية",14,color,False,True)
    elif kind=="cleaning":
        box(0,8,595,101,color)
        line(37,32,338,vendor,21,"#ffffff",True)
        line(37,66,300,arabic,14,"#ffffff")
        line(382,42,174,"INVOICE",22,"#ffffff",True,True)
    else:
        line(37,35,240,"فاتورة ضريبية",21,color,True)
        line(37,68,198,"TAX INVOICE",11,color,True)
        line(278,30,280,arabic,22,color,True,True)
        line(278,69,280,vendor,14,color,True,True)
    line(37,117,508,f"{city}, Saudi Arabia   /   Seller reference: DEMO-{ref.split('-')[0]}   /   Currency: SAR",10,color)
    box(37,148,521,1,color)
    line(37,168,235,"BILL TO",9,color,True)
    line(37,189,245,"Rawasi Demo Property Fund",13,color,True)
    line(37,216,226,"Riyadh, Saudi Arabia",10)
    for i,(tag,val) in enumerate([("Invoice no.",ref),("Invoice date",issue),("Terms","Net 30 days")]):
        line(306,167+i*23,101,tag,10)
        line(408,167+i*23,150,val,11,color,True,True)
    line(37,255,520,"Service period: "+period,11,color,True)
    box(37,296,521,33,color)
    for x,w,v in [(45,236,"Description"),(280,44,"Qty"),(326,100,"Unit price"),(430,117,"Net (SAR)")]:
        line(x,304,w,v,10,"#ffffff",True,x>45)
    for i,(name,qty,price) in enumerate(items):
        y=330+39*i
        if i%2==0:box(37,y,521,38,"#eff4f7")
        line(45,y+9,228,name,11,color,False,kind=="cooling")
        for x,w,val in [(280,44,qty),(326,100,f"{price:,.2f}"),(430,117,f"{qty*price:,.2f}")]:
            line(x,y+9,w,val,11,color,False,True)
    net=sum(q*p for _,q,p in items)
    y=352+39*len(items)
    box(37,y,521,1,color)
    for i,(tag,val) in enumerate([("Net amount",net),("VAT 15%",net*.15),("Total due (SAR)",net*1.15)]):
        top=y+18+31*i
        if i==2:box(267,top-6,291,34,color)
        ink="#ffffff" if i==2 else color
        line(277,top,136,tag,12,ink,True)
        line(420,top,126,f"{val:,.2f}",12,ink,True,True)
    line(37,676,512,"Payment reference",10,color,True)
    line(37,697,512,f"Quote {ref} on all correspondence. Amounts are in Saudi riyals.",10)
    box(37,755,521,1,color)
    line(37,773,515,"SYNTHETIC SAMPLE     /     CASE STUDY ONLY     /     NO PAYMENT REQUIRED",9,color,True)
    line(37,793,515,"All names, references and transactions are fictional.",9)
    doc.subset_fonts()
    doc.save(HERE/f"demo_{kind}.pdf",garbage=4,deflate=True)
    doc.close()


if __name__=="__main__":
    for case in CASES:
        draw(case)
