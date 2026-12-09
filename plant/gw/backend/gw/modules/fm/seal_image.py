"""직인 이미지·출력물 그리기 도우미 (그룹웨어 02 7.10절, 3.8절). 순수 `pillow`·`pypdfium2`만 쓴다(둘 다 이미 의존성).

- `sample_seal_png()`: seed와 시험이 쓰는 견본 도장. 가상 회사 이름이 없는 이중 원에 "견본" 글자만 있다(실제 회사 이름·인영 금지, 3.8절).
- `check_seal_png(data)`: 이미지 바꾸기 창의 파일 검사(PNG, 투명 배경, 2MB 이하, 5.2절).
- `stamp_pdf(pdf, seal_png, ...)`: 완료 문서의 출력 PDF에 직인과 "직인사용번호 …" 글줄을 얹은 새 PDF를 돌려준다. 글줄은 그림으로 얹는다(글꼴을
  PDF에 넣지 않아도 한글이 보이고, 출력 뒤에 글을 고치는 길이 줄어든다).
"""

from __future__ import annotations

import io
from datetime import datetime

from plant_common.errors import Invalid

MAX_IMAGE_BYTES = 2 * 1024 * 1024
MM_PT = 72 / 25.4
MARGIN_PT = 36.0

_FONTS = ("C:/Windows/Fonts/malgun.ttf", "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
          "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
          "/Library/Fonts/AppleGothic.ttf", "/System/Library/Fonts/AppleSDGothicNeo.ttc")


def _font(size: int):
    from PIL import ImageFont

    for path in _FONTS:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default(size)  # 한글 글꼴이 없으면 한글이 네모로 보인다(서버에 글꼴을 깔 것)


def sample_seal_png(text: str = "견본", size: int = 480) -> bytes:
    """3.8절 견본 도장: 투명 배경, 붉은 이중 원, 가운데 글자. 어떤 회사 이름도 넣지 않는다."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    red = (190, 30, 30, 235)
    d.ellipse((6, 6, size - 6, size - 6), outline=red, width=max(6, size // 40))
    inner = size // 8
    d.ellipse((inner, inner, size - inner, size - inner), outline=red, width=max(3, size // 80))
    font = _font(size // 3)
    box = d.textbbox((0, 0), text, font=font)
    d.text(((size - (box[2] - box[0])) / 2 - box[0], (size - (box[3] - box[1])) / 2 - box[1]), text, font=font, fill=red)
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def check_seal_png(data: bytes, file_name: str | None = None) -> None:
    """5.2절 [이미지 바꾸기]: 파일은 PNG, 투명 배경, 2MB 이하. 어기면 `Invalid`."""
    from PIL import Image, UnidentifiedImageError

    if file_name is not None and not file_name.lower().endswith(".png"):
        raise Invalid("직인 이미지는 PNG 파일이어야 합니다.")
    if not data:
        raise Invalid("파일이 비어 있습니다.")
    if len(data) > MAX_IMAGE_BYTES:
        raise Invalid("직인 이미지는 2MB 이하여야 합니다.")
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.load()
            fmt, mode, size, info = im.format, im.mode, im.size, dict(im.info)
    except (UnidentifiedImageError, OSError):
        raise Invalid("올바른 PNG 이미지가 아닙니다.") from None
    if fmt != "PNG":
        raise Invalid("직인 이미지는 PNG 파일이어야 합니다.")
    if mode not in ("RGBA", "LA") and "transparency" not in info:
        raise Invalid("직인 이미지는 투명 배경이어야 합니다.")
    if max(size) > 4000 or min(size) < 16:
        raise Invalid("직인 이미지의 크기(픽셀)는 16~4000이어야 합니다.")


def _text_image(text: str, height_pt: float):
    """투명 배경에 회색 글줄. 높이 `height_pt`포인트에 해상도 4배로 그린다."""
    from PIL import Image, ImageDraw

    px = max(12, int(height_pt * 4))
    font = _font(int(px * 0.78))
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    w = int(probe.textlength(text, font=font)) + 8
    img = Image.new("RGBA", (w, px), (0, 0, 0, 0))
    ImageDraw.Draw(img).text((4, int(px * 0.08)), text, font=font, fill=(40, 40, 40, 255))
    return img


def stamp_pdf(pdf: bytes, seal_png: bytes, *, width_mm: float, height_mm: float, position: str, caption: str) -> bytes:
    """`position`이 `문서끝`이면 마지막 쪽 오른쪽 아래, `결재란옆`이면 첫 쪽 오른쪽 위(결재란 왼쪽 옆). 직인 아래에 `caption` 글줄을 얹는다.
    PDF를 읽을 수 없으면 `Invalid`."""
    import pypdfium2 as pdfium
    from PIL import Image

    try:
        doc = pdfium.PdfDocument(pdf)
    except Exception:
        raise Invalid("출력 PDF를 읽을 수 없습니다.") from None
    try:
        if len(doc) < 1:
            raise Invalid("출력 PDF에 쪽이 없습니다.")
        last = position != "결재란옆"
        page = doc[len(doc) - 1 if last else 0]
        pw, ph = page.get_size()
        sw, sh = width_mm * MM_PT, height_mm * MM_PT
        cap = _text_image(caption, 9)
        cw, ch = cap.size[0] / 4, cap.size[1] / 4
        cw = min(cw, pw - 2 * MARGIN_PT)
        ch = cw * cap.size[1] / cap.size[0]
        right = pw - MARGIN_PT - (0 if last else 170)  # 결재란옆: 오른쪽 끝의 결재란을 비워 둔다
        x_seal = right - sw
        y_text = MARGIN_PT if last else ph - MARGIN_PT - sh - ch - 2
        y_seal = y_text + ch + 2
        seal = Image.open(io.BytesIO(seal_png)).convert("RGBA")
        for img, x, y, w, h in ((seal, x_seal, y_seal, sw, sh), (cap, right - cw, y_text, cw, ch)):
            obj = pdfium.PdfImage.new(doc)
            obj.set_bitmap(pdfium.PdfBitmap.from_pil(img))
            obj.set_matrix(pdfium.PdfMatrix().scale(w, h).translate(x, y))
            page.insert_obj(obj)
        page.gen_content()
        out = io.BytesIO()
        doc.save(out)
        return out.getvalue()
    finally:
        doc.close()


def caption_text(use_no: str, when: datetime, emp_no: str) -> str:
    """7.10절 `seal_stamp`: "직인사용번호 SEAL-2027-0001 · 출력 {일시} · {사번}"."""
    return f"직인사용번호 {use_no} · 출력 {when:%Y-%m-%d %H:%M} · {emp_no}"
