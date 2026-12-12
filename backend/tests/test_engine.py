import io
import fitz
import pytest
from PIL import Image
from anonymiser.engine import open_document, export_document, analyze_document
from anonymiser.models import ExportOptions, Selection
from anonymiser.detection import detect, valid


@pytest.fixture
def source():
    doc=fitz.open()
    page=doc.new_page(width=400,height=300)
    page.insert_text((40,60),'alice@example.com',fontsize=14)
    page.insert_text((40,140),'Public information',fontsize=14)
    doc.set_metadata({'author':'Sensitive Author','subject':'Private subject'})
    doc.embfile_add('private.txt',b'attachment secret')
    page.add_text_annot((250,100),'annotation secret')
    yield doc
    doc.close()


def options(source,mode='redact',**kwargs):
    box=source[0].search_for('alice@example.com')[0]
    return ExportOptions(mode=mode,selections=[Selection(id='test-0',page=0,box=[box.x0/400-.002,box.y0/300-.002,box.x1/400+.002,box.y1/300+.002],text='alice@example.com',category='EMAIL_ADDRESS')],**kwargs)


@pytest.mark.parametrize('mode',['redact','label','synthetic','mask','remove','custom'])
def test_secure_removes_original_objects(source,mode):
    opts=options(source,mode)
    opts.selections[0].replacement='SAFE'
    data,mime=export_document(source,opts)
    with fitz.open(stream=data,filetype='pdf') as out:
        assert out[0].get_text()==''
        assert out.embfile_count()==0
        assert not list(out[0].annots() or [])
        assert not out.metadata.get('author')
        assert not out.metadata.get('subject')
        assert mime=='application/pdf'
        assert b'alice@example.com' not in data
        assert 'alice@example.com' in source[0].get_text()  # export is nondestructive


def test_redacted_pixels_are_solid(source):
    opts=options(source,output='png')
    data,_=export_document(source,opts)
    image=Image.open(io.BytesIO(data))
    box=opts.selections[0].box
    for x in range(int(box[0]*image.width)+2,int(box[2]*image.width)-2):
        assert image.getpixel((x,int((box[1]+box[3])/2*image.height)))==(0,0,0)
    assert image.getexif()=={}


def test_native_removes_text_and_container_extras(source):
    data,_=export_document(source,options(source,pdf_mode='native'))
    with fitz.open(stream=data,filetype='pdf') as out:
        assert 'alice@example.com' not in out[0].get_text()
        assert 'Public information' in out[0].get_text()
        assert not out.embfile_count()
        assert not list(out[0].annots() or [])
        assert not out.metadata.get('author')


def test_no_selection_preserves_pixels_but_strips_metadata(source):
    data,_=export_document(source,ExportOptions())
    with fitz.open(stream=data,filetype='pdf') as out:
        assert len(out)==1
        assert out[0].get_text()==''
        assert not out.embfile_count()


def test_analysis_maps_email_to_page(source):
    pages,items=analyze_document(source)
    email=[s for s in items if s['category']=='EMAIL_ADDRESS']
    assert email
    assert email[0]['text']=='alice@example.com'
    assert email[0]['box'][0]<.11
    assert len(pages)==1


def test_password_and_page_limit():
    doc=fitz.open();doc.new_page()
    data=doc.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256,owner_pw='owner',user_pw='user')
    with pytest.raises(ValueError,match='password'):
        open_document(data)
    unlocked,_=open_document(data,'user');unlocked.close();doc.close()
    doc=fitz.open()
    for _ in range(101):doc.new_page()
    with pytest.raises(ValueError,match='100'):
        open_document(doc.tobytes())
    doc.close()


def test_image_exif_removed():
    image=Image.new('RGB',(80,80),'white');exif=Image.Exif();exif[270]='private description'
    buf=io.BytesIO();image.save(buf,format='JPEG',exif=exif)
    doc,_=open_document(buf.getvalue())
    try:
        data,_=export_document(doc,ExportOptions(output='jpg'))
        assert not Image.open(io.BytesIO(data)).getexif()
        assert b'private description' not in data
    finally:doc.close()


def test_rotated_pdf_coordinates():
    doc=fitz.open();page=doc.new_page(width=400,height=300)
    page.insert_text((40,60),'alice@example.com',fontsize=14);page.set_rotation(90)
    pages,items=analyze_document(doc)
    selections=[Selection(**i) for i in items if i['category']=='EMAIL_ADDRESS']
    data,_=export_document(doc,ExportOptions(selections=selections,pdf_mode='native'))
    with fitz.open(stream=data,filetype='pdf') as result:
        assert 'alice@example.com' not in result[0].get_text()
    doc.close()


def test_recognizers_and_checksums():
    text='ABN: 51 824 753 556 ACN: 000 000 019 TFN: 123 456 782 PAN ABCDE1234F IFSC SBIN0001234 Aadhaar: 2345 6789 0123 BSB: 123-456 alice@example.com'
    categories={r[2] for r in detect(text)}
    assert {'AU_ABN','AU_ACN','AU_TFN','IN_PAN','IN_IFSC','IN_AADHAAR','AU_BSB','EMAIL_ADDRESS'}<=categories
    assert not valid('AU_TFN','123456789')
    assert not valid('CREDIT_CARD','4111111111111112')
    assert valid('CREDIT_CARD','4111111111111111')
    assert detect('My secret phrase',['secret phrase'])[0][2]=='CUSTOM'


def test_validation_and_multipage(source):
    with pytest.raises(ValueError):Selection(id='bad',page=0,box=[0,0,float('nan'),1])
    source.new_page()
    with pytest.raises(ValueError,match='multipage'):
        export_document(source,ExportOptions(output='png'))
    data,_=export_document(source,ExportOptions(output='tiff'))
    assert Image.open(io.BytesIO(data)).n_frames==2


def test_stable_labels_and_partial_mask():
    from anonymiser.engine import replacements
    items=[Selection(id=str(i),page=0,box=[0,0,.5,.5],category='PERSON',text='Alex Sample') for i in range(2)]
    assert len(set(replacements(items,ExportOptions(mode='label')).values()))==1
    items[0].mode='mask';items[0].retain=3
    assert replacements(items,ExportOptions())[items[0].id].endswith('ple')


def test_hybrid_ocr_keeps_tesseract_and_paddle_suggestions(monkeypatch):
    import anonymiser.engine as engine
    monkeypatch.setattr(engine.pytesseract,'image_to_data',lambda *a,**k:{'text':['alice@example.com'],'conf':['40'],'left':[10],'top':[10],'width':[100],'height':[20]})
    class Paddle:
        def predict(self,*a,**k):
            return [{'rec_polys':[[[10,10],[150,10],[150,30],[10,30]]], 'rec_texts':['alice@example.com'], 'rec_scores':[.95]}]
    monkeypatch.setattr(engine,'paddle_engine',lambda:Paddle())
    words=engine.ocr_words(Image.new('RGB',(200,100),'white'),'hybrid')
    assert len(words)==2
    assert all(w[0]=='alice@example.com' for w in words)
    assert words[1][1]==[.05,.1,.75,.3]


def test_mixed_pdf_runs_ocr_even_with_native_header(monkeypatch):
    import anonymiser.engine as engine
    doc=fitz.open();page=doc.new_page(width=200,height=200)
    page.insert_text((10,20),'Public heading')
    image=Image.new('RGB',(50,50),'white');buf=io.BytesIO();image.save(buf,format='PNG')
    page.insert_image(fitz.Rect(20,50,150,180),stream=buf.getvalue())
    calls=[]
    def ocr(*args):
        calls.append(True)
        return [('private@example.com',[.1,.5,.8,.6],.9)]
    monkeypatch.setattr(engine,'ocr_words',ocr)
    pages,items=engine.analyze_document(doc)
    assert calls and pages[0]['source']=='native + OCR'
    assert any(i['category']=='EMAIL_ADDRESS' for i in items)
    doc.close()


def test_partial_mask_never_retains_the_entire_short_value():
    from anonymiser.engine import replacements
    item=Selection(id='short',page=0,box=[0,0,.5,.5],text='123',retain=8,mode='mask')
    assert replacements([item],ExportOptions())['short']=='*23'


@pytest.mark.parametrize('size',[(2946,4866),(8000,500),(500,8000)])
def test_large_paddle_input_is_bounded_and_boxes_map_to_original(monkeypatch,size):
    import anonymiser.engine as engine
    monkeypatch.setattr(engine.pytesseract,'image_to_data',lambda *a,**k:{'text':[]})
    seen=[]
    class Paddle:
        def predict(self,image,**kwargs):
            h,w=image.shape[:2]
            seen.append((w,h,kwargs))
            return [{'rec_polys':[[[w*.25,h*.2],[w*.75,h*.2],[w*.75,h*.6],[w*.25,h*.6]]],
                     'rec_texts':['alice@example.com'],'rec_scores':[.95]}]
    monkeypatch.setattr(engine,'paddle_engine',lambda:Paddle())
    image=Image.new('RGB',size,'white')
    words=engine.ocr_words(image,'hybrid')
    assert max(seen[0][:2])==1600
    assert seen[0][2]=={'text_det_limit_side_len':1600,'text_det_limit_type':'max'}
    assert words[0][1]==pytest.approx([.25,.2,.75,.6])
    assert image.size==size
    assert image.getpixel((0,0))==(255,255,255)
    image.close()
