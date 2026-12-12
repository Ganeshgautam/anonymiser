import io
import math
import os
import uuid
from functools import lru_cache

import fitz
import numpy as np
import pytesseract
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageSequence

from .detection import detect

Image.MAX_IMAGE_PIXELS = 25_000_000
DPI = 144
MAX_PIXELS = 20_000_000
PADDLE_MAX_SIDE = 1600


def render_page(doc, index):
    page = doc[index]
    scale = min(DPI / 72, math.sqrt(MAX_PIXELS / max(1, page.rect.width * page.rect.height)))
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False)
    return Image.frombytes('RGB', [pix.width, pix.height], pix.samples)


def open_document(data, password=''):
    if data.startswith(b'%PDF-'):
        doc = fitz.open(stream=data, filetype='pdf')
        if doc.needs_pass and not doc.authenticate(password):
            doc.close()
            raise ValueError('PDF password is required or incorrect')
        if not 1 <= len(doc) <= 100:
            doc.close()
            raise ValueError('Documents must contain 1–100 pages')
        if any(p.rect.width <= 0 or p.rect.height <= 0 or p.rect.width > 14400 or p.rect.height > 14400 for p in doc):
            doc.close()
            raise ValueError('Unsupported PDF page dimensions')
        return doc, True
    doc = fitz.open()
    try:
        with Image.open(io.BytesIO(data)) as source:
            if source.format not in {'JPEG', 'PNG', 'TIFF', 'WEBP'}:
                raise ValueError('Supported formats: PDF, JPEG, PNG, TIFF, WebP')
            if getattr(source, 'n_frames', 1) > 100:
                raise ValueError('Documents must contain 1–100 pages')
            for frame in ImageSequence.Iterator(source):
                if frame.width * frame.height > MAX_PIXELS:
                    raise ValueError('Image exceeds 20 megapixels per frame')
                image = ImageOps.exif_transpose(frame).convert('RGB')
                buf = io.BytesIO()
                image.save(buf, format='PNG')
                page = doc.new_page(width=image.width * 72 / DPI, height=image.height * 72 / DPI)
                page.insert_image(page.rect, stream=buf.getvalue())
        return doc, False
    except Exception:
        doc.close()
        raise


def native_words(page):
    # PyMuPDF text coordinates are unrotated; map into displayed page space.
    words = []
    for word in page.get_text('words', sort=True):
        rect = fitz.Rect(word[:4]) * page.rotation_matrix
        words.append((word[4], [rect.x0/page.rect.width, rect.y0/page.rect.height,
                                rect.x1/page.rect.width, rect.y1/page.rect.height], 1.0))
    return words


@lru_cache(maxsize=1)
def paddle_engine():
    from paddleocr import PaddleOCR
    path = os.environ.get('ANON_PADDLE_MODELS', '')
    if not path or not all(os.path.isdir(os.path.join(path, p)) for p in ('det', 'rec')):
        raise RuntimeError('PaddleOCR requires preinstalled local det/rec model directories')
    return PaddleOCR(text_detection_model_dir=path+'/det', text_recognition_model_dir=path+'/rec',
                     text_detection_model_name='PP-OCRv5_mobile_det',
                     text_recognition_model_name='PP-OCRv5_mobile_rec',
                     use_doc_orientation_classify=False, use_doc_unwarping=False,
                     use_textline_orientation=False, device='cpu', cpu_threads=2, enable_mkldnn=False)


def ocr_words(image, engine):
    data = pytesseract.image_to_data(image, config='--psm 3', output_type=pytesseract.Output.DICT, timeout=90)
    words = []
    for i, text in enumerate(data['text']):
        if text.strip() and float(data['conf'][i]) >= 0:
            x, y, w, h = (data[key][i] for key in ('left', 'top', 'width', 'height'))
            words.append((text, [x/image.width, y/image.height, (x+w)/image.width, (y+h)/image.height], float(data['conf'][i])/100))
    confidence = sum(w[2] for w in words)/max(1,len(words))
    if engine == 'hybrid' and (not words or confidence < .75):
        # Keep both engines' suggestions. Paddle line boxes are intentionally
        # conservative: the entire line is removed if any sensitive span matches.
        # Bound neural inference separately from full-resolution Tesseract and
        # export. Normalize against the inference image so boxes still map to
        # the original page. Also forbid the detector from upscaling it again.
        paddle_image = image
        if max(image.size) > PADDLE_MAX_SIDE:
            scale = PADDLE_MAX_SIDE / max(image.size)
            paddle_image = image.resize((max(1, round(image.width*scale)),
                                         max(1, round(image.height*scale))), Image.Resampling.LANCZOS)
        try:
            for result in paddle_engine().predict(np.array(paddle_image),
                                                  text_det_limit_side_len=PADDLE_MAX_SIDE,
                                                  text_det_limit_type='max'):
                for points, text, score in zip(result['rec_polys'], result['rec_texts'], result['rec_scores']):
                    xs, ys = zip(*points)
                    words.append((text, [min(xs)/paddle_image.width, min(ys)/paddle_image.height,
                                         max(xs)/paddle_image.width, max(ys)/paddle_image.height], float(score)))
        finally:
            if paddle_image is not image:
                paddle_image.close()
    return words


def analyze_document(doc, custom_words=(), nlp=False, ocr='tesseract', patterns=()):
    pages, selections = [], []
    for index, page in enumerate(doc):
        words = native_words(page)
        image = render_page(doc, index)
        # OCR also inspects raster areas on mixed native/scanned pages. Skipping
        # it just because a text header exists would miss sensitive image text.
        needs_ocr = not words or bool(page.get_images())
        if needs_ocr:
            words += ocr_words(image, ocr)
        text, offsets = '', []
        for word, box, confidence in words:
            offsets.append((len(text), len(text)+len(word), box, confidence))
            text += word + ' '
        for start, end, category, score in detect(text, custom_words, patterns, nlp):
            boxes = [(box, conf) for a,b,box,conf in offsets if a < end and b > start]
            group = uuid.uuid4().hex
            # Separate word boxes preserve line breaks, rather than erasing the
            # whole page between a wrapped address's first and last words.
            for part, (box, conf) in enumerate(boxes):
                x0,y0,x1,y1 = box
                box = [max(0,x0-.002), max(0,y0-.002), min(1,x1+.002), min(1,y1+.002)]
                if box[0] < box[2] and box[1] < box[3]:
                    selections.append(dict(id=f'{group}-{part}', page=index, box=box, category=category,
                                           text=text[start:end], confidence=min(score,conf), selected=True, mode=None,
                                           replacement=None, retain=0))
        pages.append(dict(width=image.width, height=image.height, source='native + OCR' if needs_ocr and native_words(page) else ('OCR' if needs_ocr else 'native')))
    return pages, selections


def replacements(selections, options):
    values, counts, result = {}, {}, {}
    for item in selections:
        if not item.selected:
            continue
        mode = item.mode or options.mode
        key = (item.category, item.text.casefold()) if item.text else (item.category, item.id)
        if key not in values:
            counts[item.category] = counts.get(item.category, 0) + 1
            values[key] = counts[item.category]
        number = values[key]
        label = f'{item.category}_{number}'
        synthetic = {'PERSON': f'Example Person {number}', 'EMAIL_ADDRESS': f'person{number}@example.invalid',
                     'PHONE_NUMBER': f'PHONE_SAMPLE_{number}', 'ADDRESS': f'{number} Example Street',
                     'LOCATION': f'Example Location {number}', 'ORGANIZATION': f'Example Company {number}'}
        retain = min(item.retain, max(0, len(item.text)-1))
        result[item.id] = (item.replacement or '') if mode == 'custom' else (
            label if mode == 'label' else synthetic.get(item.category, f'SAMPLE_{label}') if mode == 'synthetic' else
            ('*' * max(1, len(item.text) - retain) + (item.text[-retain:] if retain else '')) if mode == 'mask' else '')
    return result


def draw_redactions(image, selections, options, values):
    draw = ImageDraw.Draw(image)
    drawn = set()
    for item in selections:
        if not item.selected:
            continue
        x0,y0,x1,y1 = item.box
        box = (math.floor(x0*image.width), math.floor(y0*image.height),
               math.ceil(x1*image.width)-1, math.ceil(y1*image.height)-1)
        mode = item.mode or options.mode
        fill = options.colour if mode == 'redact' else 'white'
        draw.rectangle(box, fill=fill)
    # Draw replacements only after every original region has been removed.
    for item in selections:
        if not item.selected or not values.get(item.id):
            continue
        # A wrapped finding has multiple boxes; place the full replacement once.
        group = item.id.rsplit('-', 1)[0]
        if group in drawn:
            continue
        drawn.add(group)
        x0,y0,x1,y1 = item.box
        width, height = max(1,int((x1-x0)*image.width)), max(1,int((y1-y0)*image.height))
        patch = Image.new('RGB', (width,height), 'white')
        pd = ImageDraw.Draw(patch)
        font = ImageFont.load_default(size=max(6,min(18,height-2)))
        text = values[item.id]
        # Fit rather than silently clip replacement labels.
        length = pd.textbbox((0,0), text, font=font)[2]
        if length > width:
            font = ImageFont.load_default(size=max(1,int(font.size*width/max(1,length))))
        pd.text((0,0), text, fill='black', font=font)
        image.paste(patch, (int(x0*image.width), int(y0*image.height)))
    return image


def export_document(doc, options):
    if any(item.page >= len(doc) for item in options.selections):
        raise ValueError('Selection refers to a nonexistent page')
    if options.output != 'pdf' and len(doc) != 1 and options.output != 'tiff':
        raise ValueError('Use PDF or TIFF for multipage documents')
    if options.pdf_mode == 'native' and options.output != 'pdf':
        raise ValueError('Native quality mode requires PDF output')
    if options.searchable and options.pdf_mode == 'native':
        raise ValueError('Searchable OCR is available in secure mode only')
    values = replacements(options.selections, options)
    output = fitz.open()
    images = []
    try:
        for index, page in enumerate(doc):
            items = [s for s in options.selections if s.page == index and s.selected]
            if options.pdf_mode == 'native':
                # Operate on a copy, so preview/export never mutates the original.
                temp = fitz.open(stream=doc.tobytes(), filetype='pdf')
                try:
                    target = temp[index]
                    for annot in list(target.annots() or []):
                        target.delete_annot(annot)
                    for widget in list(target.widgets() or []):
                        target.delete_widget(widget)
                    for item in items:
                        r = fitz.Rect(item.box[0]*page.rect.width,item.box[1]*page.rect.height,
                                      item.box[2]*page.rect.width,item.box[3]*page.rect.height) * page.derotation_matrix
                        target.add_redact_annot(r, fill=(0,0,0) if (item.mode or options.mode)=='redact' and options.colour=='black' else (1,1,1))
                    target.apply_redactions(images=2, graphics=2, text=0)
                    for item in items:
                        if values[item.id]:
                            r = fitz.Rect(item.box[0]*page.rect.width,item.box[1]*page.rect.height,
                                          item.box[2]*page.rect.width,item.box[3]*page.rect.height) * page.derotation_matrix
                            size = min(11, r.height*.7, r.width/max(1,fitz.get_text_length(values[item.id], fontsize=1)))
                            target.insert_text((r.x0,r.y0+size), values[item.id], fontsize=max(.1,size))
                    cleaned = fitz.open(stream=temp.tobytes(garbage=4, deflate=True), filetype='pdf')
                    try:
                        new = output.new_page(width=page.rect.width, height=page.rect.height)
                        new.show_pdf_page(new.rect, cleaned, index)
                    finally:
                        cleaned.close()
                finally:
                    temp.close()
            else:
                image = draw_redactions(render_page(doc,index), items, options, values)
                if options.output == 'pdf':
                    if options.searchable:
                        searchable = pytesseract.image_to_pdf_or_hocr(image, extension='pdf', timeout=90)
                        clean = fitz.open(stream=searchable, filetype='pdf')
                        try:
                            new = output.new_page(width=page.rect.width,height=page.rect.height)
                            new.show_pdf_page(new.rect,clean,0)
                        finally:
                            clean.close()
                    else:
                        buf=io.BytesIO()
                        image.save(buf,format='PNG')
                        new=output.new_page(width=page.rect.width,height=page.rect.height)
                        new.insert_image(new.rect,stream=buf.getvalue())
                else:
                    images.append(image)
        if options.output == 'pdf':
            output.set_metadata({})
            return output.tobytes(garbage=4, deflate=True), 'application/pdf'
        buf=io.BytesIO()
        fmt={'jpg':'JPEG','png':'PNG','tiff':'TIFF','webp':'WEBP'}[options.output]
        kwargs = dict(save_all=True,append_images=images[1:],compression='tiff_deflate') if fmt=='TIFF' else {}
        images[0].save(buf,format=fmt,**kwargs)
        return buf.getvalue(), {'jpg':'image/jpeg','png':'image/png','tiff':'image/tiff','webp':'image/webp'}[options.output]
    finally:
        output.close()
