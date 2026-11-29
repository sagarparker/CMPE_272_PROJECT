from pathlib import Path
from xml.sax.saxutils import escape
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak, KeepTogether
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import letter
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'output/pdf/MediaMesh_Presentation_Script.pdf'
GREEN = HexColor('#213E32')
GRAY = HexColor('#55645C')

# Each entry follows the saved presentation, after removal of the results slide.
from revised_script_content import slides, demo

styles = {
 'title': ParagraphStyle('Title', fontName='Helvetica-Bold', fontSize=23, leading=28, textColor=GREEN, spaceAfter=7),
 'intro': ParagraphStyle('Intro', fontName='Helvetica', fontSize=10, leading=14, textColor=GRAY, spaceAfter=18),
 'slide': ParagraphStyle('Slide', fontName='Helvetica-Bold', fontSize=15, leading=19, textColor=GREEN, spaceBefore=7, spaceAfter=10),
 'body': ParagraphStyle('Body', fontName='Helvetica', fontSize=11, leading=16, textColor=HexColor('#202824'), spaceAfter=9),
 'cue': ParagraphStyle('Cue', fontName='Helvetica-Oblique', fontSize=9, leading=13, textColor=GRAY, spaceBefore=3, spaceAfter=17),
 'sub': ParagraphStyle('Sub', fontName='Helvetica-Bold', fontSize=10, leading=14, textColor=GREEN, spaceBefore=7, spaceAfter=5),
}

def p(text, style='body'):
    return Paragraph(escape(text), styles[style])

def section(index):
    title, paragraphs, cue = slides[index-1]
    items = [p(f'Slide {index:02d}  {title}', 'slide')]
    items.extend(p(x) for x in paragraphs)
    items.append(p('Presenter cue: '+cue, 'cue'))
    return items

def footer(canvas, doc):
    canvas.setStrokeColor(HexColor('#D8E0D9'))
    canvas.line(48, 43, 564, 43)
    canvas.setFont('Helvetica', 8)
    canvas.setFillColor(GRAY)
    canvas.drawString(48, 29, 'MediaMesh | The Founders | Speaker script')
    canvas.drawRightString(564, 29, str(doc.page))

story = [p('MediaMesh presentation script', 'title'),
         p('A continuous talk for the final 11-slide deck. Each section includes the spoken transition to the next slide. Italic text gives stage directions.', 'intro')]

# Two slide sections per page, followed by reliability and a dedicated demo page.
for group_idx, group in enumerate([(1,2),(3,4),(5,6),(7,8),(9,)]):
    if group_idx: story.append(PageBreak())
    for idx in group: story.extend(section(idx))

story.append(PageBreak())
story.extend(section(10))
story.append(p('Demo sequence', 'sub'))
for title, text in demo:
    story.append(p(title, 'sub'))
    story.append(p(text))
story.append(p('Prepare approved role access and indexed image/video examples before presenting. Adapt the narration to what the application actually returns.', 'cue'))
story.append(PageBreak())
story.extend(section(11))

doc = SimpleDocTemplate(str(OUT), pagesize=letter, rightMargin=48, leftMargin=48, topMargin=43, bottomMargin=58,
                        title='MediaMesh Presentation Script', author='The Founders', subject='Speaker script for the final 11-slide MediaMesh presentation')
doc.build(story, onFirstPage=footer, onLaterPages=footer)
reader = PdfReader(str(OUT))
all_text = '\n'.join(page.extract_text() for page in reader.pages)
for idx in range(1,12):
    assert f'Slide {idx:02d}' in all_text, idx
for removed in ('102.73', '250.63', '5.38', '15 of 15', 'CMPE', 'Enterprise Software Platforms'):
    assert removed not in all_text
print(f'PDF: {OUT}\nPages: {len(reader.pages)}\nWords: {len(all_text.split())}')
