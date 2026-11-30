"""*.project XML parser.

Hard rules from the 205-file corpus analysis:
- A REAL XML parser only — regex is FORBIDDEN (old files contain `elb ="` with a space, 1014×).
- Encoding comes from the XML declaration (windows-1251 or UTF-8); ElementTree handles it
  when given raw bytes.
- good@id / operation@id / part@id are THREE separate id spaces — lookups stay inside
  their own element kind.
- Kerf/trim (tool.cutting@swSawthick, cTrimL/cTrimW) are not read: the cut map is drawn from the
  data blob, which already includes them.
- part@id is NOT stable across files; the durable key is productCode_partCode (+ project.uuid).
"""

import re
import xml.etree.ElementTree as ET

from .models import (
    CutOperation,
    ParsedMaterial,
    ParsedPart,
    ParsedProduct,
    ParsedProject,
    ParseError,
    xml_bool,
)
from .xnc import apply_mirror, merge_xnc_ops, parse_xnc_program

_EDGE_SIDES = ("l", "r", "t", "b")

# `Product.code` ustuni — String(50) (models/order.py).
_PRODUCT_CODE_MAX = 50

# GibLab'da 9 xil operatsiya turi bor ("+Операция" ro'yxati). Biz uchtasini o'qiymiz
# (CS, EL, XNC), uchtasi ataylab jim o'tkaziladi:
#   LB — GibLab yorliq shablonlari; tizim o'z yorlig'ini chiqaradi.
#   O  — furnitura komplektatsiyasi; sanoqlar `typeId="simple"` goodlarining o'zida bor,
#        ya'ni material registriga baribir tushadi.
# CL — погонажный раскрой (profil kesish) alohida holat: uning detallari arrachiga
# BERILMAYDI (tsexda profil kesish posti yo'q, profillar tayyor keladi), lekin faylda
# borligi texnologga ma'lum bo'lishi kerak — u profillarni ta'minlashni bilishi shart.
# Shuning uchun ogohlantirish emas, MA'LUMOT yoziladi: nechta operatsiya, nechta detal
# va zagotovka uzunligi. Profil kesish posti paydo bo'lsa: CL detallarini marshrutga
# qo'shish + yangi PostCode kerak.
# Qolgan uchtasi (CN, SP, GR) HAQIQIY bosqich va import qilinmaydi — ular faylda
# uchrasa texnolog buni bilishi shart, aks holda bosqich jimgina yo'qoladi.
_HANDLED_OPS = {"CS", "EL", "XNC"}
_IGNORED_OPS = {"LB", "O", "CL"}
_OP_NAMES = {
    "CN": "CNC nesting kesish",
    "SP": "yuza ishlovi",
    "GR": "paz ochish",
}


def _f(el: ET.Element, attr: str) -> float | None:
    raw = el.get(attr)
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _i(el: ET.Element, attr: str, default: int = 0) -> int:
    raw = el.get(attr)
    try:
        return int(float(raw)) if raw not in (None, "") else default
    except ValueError:
        return default


def _base_material(op_el: ET.Element) -> ET.Element | None:
    """Operatsiyaning ASOSIY materiali. Spetsifikatsiya `<material used="base">` bilan kesishdagi
    asosiy listni belgilaydi; korpusda kesish operatsiyasida material doim bitta (`used` ham
    yozilmagan), lekin bittadan ko'p bo'lsa birinchisini olish list nomini butun xarita bo'yicha
    xato ko'rsatardi."""
    mats = op_el.findall("material")
    return next((m for m in mats if m.get("used") == "base"), mats[0] if mats else None)


def _scannable(code: str) -> bool:
    """Kod detal ID'siga (chekdagi QR, SCX nomi) kiradi, ID'ni esa skaner klaviatura sifatida «yozadi» —
    ishonchlisi faqat ko'rinadigan ASCII. Kirill harfini skaner buzadi yoki tashlab yuboradi: 2026-10-07 prodda
    B-2026-150 ning «Изделие1» si Kromka terminaliga `§ª§Ù§Õ§Ö§Ý§Ú§Ö1` (GB2312 baytlari), stanok agentiga
    harflarsiz `B-2026-150_1_003` bo'lib keldi va detal «hech bir aktiv buyurtmada topilmadi». Bo'shliq
    ASCII: prodda «4358 Sarvar» kodli buyurtma skanlanadi."""
    return code.isascii() and code.isprintable()


def _require_scannable(goods: list[ET.Element], products: list[ParsedProduct]) -> None:
    """Skaner o'qiy olmaydigan kod bo'lsa fayl rad etiladi — texnolog hammasini bitta xabarda ko'rsin.
    Kodsiz mahsulotga GibLab o'zi «Изделие1» deb nom qo'yadi va ID shu nomdan olinadi: bunda kodni emas,
    nomni (yoki kodni) tuzatish kerakligi alohida aytiladi."""
    bad: list[str] = []
    for g, product in zip(goods, products, strict=True):
        if not _scannable(product.code):
            bad.append(
                f"«{product.code}» (mahsulot kodi)"
                if g.get("code")
                else f"«{product.code}» (mahsulot nomi — kodi yo'q, ID nomdan olinadi)"
            )
        bad += [
            f"«{p.code}» («{product.code}» mahsulotidagi detal kodi)" for p in product.parts if not _scannable(p.code)
        ]
    if bad:
        raise ParseError(
            "Detal ID'sida skaner o'qiy olmaydigan belgi bor (kirill harfi yoki boshqa lotin bo'lmagan belgi): "
            + "; ".join(bad)
            + ". Chekdagi QR shu belgilar bilan chiqadi, skaner ularni buzib o'qiydi va detal tsexda topilmay "
            "qoladi. GibLab'da mahsulot nomi va kodlarni lotin harflari va raqamlar bilan yozing (masalan 4384) "
            "va faylni qayta yuklang."
        )


def _dedupe_part_code(code: str, seen: set[str], product_code: str, warnings: list[str]) -> str:
    """Real exports repeat codes (e.g. the same product good twice) — rename deterministically
    so the durable key productCode_partCode stays unique (QR, SCX)."""
    if code not in seen:
        return code
    n = 2
    while f"{code}-{n}" in seen:
        n += 1
    renamed = f"{code}-{n}"
    warnings.append(f"Detal kodi takrorlangan: {product_code} ichida {code} — {renamed} deb saqlandi.")
    return renamed


def _build_part(
    p: ET.Element,
    product: ParsedProduct,
    seen: set[str],
    warnings: list[str],
    auto_coded: set[str],
) -> ParsedPart:
    """Bitta <part> elementidan ParsedPart. Kod va o'lcham shu yerda normallashtiriladi."""
    code = p.get("code") or p.get("part.code") or ""
    if not code:
        # GibLab detal kodini TALAB QILMAYDI: eski eksport (21052101) uni umuman yozmaydi,
        # yangi eksportda ham dizayner bermasligi mumkin (1160.project, 23051701 buildi —
        # kod yo'q, nomi "01"). Tartib raqamidan beramiz: GibLab'ning o'z sxemasi ham shu
        # (kod berilganda u "{blok}_{part.position}" ko'rinishida bo'ladi).
        code = f"{len(product.parts) + 1:03d}"
        # Ogohlantirish mahsulot bo'yicha bir marta. Faylning QISMAN kodsiz bo'lishi odatiy
        # (kupe: 38/70 detal kodsiz) — birinchi detal tekshirilsa avto-kod jim berilardi.
        if product.code not in auto_coded:
            auto_coded.add(product.code)
            warnings.append(
                f"{product.code}: ba'zi detallarda kod yo'q — tartib raqami bo'yicha berildi "
                f"(001, 002, ...). QR va SCX nomlari shu raqamga bog'lanadi."
            )
    # Kod fayl nomi va yo'l qismiga aylanadi (QR = SCX nomi) — yo'l belgilariga
    # ruxsat yo'q, aks holda uploads tashqarisiga yozish mumkin bo'lardi
    if re.search(r"[\\/]|\.\.", code):
        raise ParseError(f"Detal kodida taqiqlangan belgi: {code!r} ({product.code})")
    code = _dedupe_part_code(code, seen, product.code, warnings)
    seen.add(code)

    edges: dict[str, dict[str, object]] = {}
    for side in _EDGE_SIDES:
        if p.get(f"el{side}") is not None:
            edges[side] = {"mat": p.get(f"el{side}Mat"), "symbol": None}

    # Spetsifikatsiya (help/format_ru.html) to'rt juft o'lcham beradi va qaysi biri MAJBURIY
    # ekanini CS operatsiyasining `cSizeMode` i belgilaydi:
    #   cSizeMode=0 -> l/w   (zagotovka)
    #   cSizeMode=1 -> dl/dw (tayyor detal; korpusdagi 8 faylda hammasi shu)
    #   cSizeMode=2 -> jl/jw (prifugovkadan keyingi zagotovka)
    #   cl/cw       -> pilla o'lchami, majburiy emas
    # Zanjir bilan olamiz, aks holda 2-rejimdagi fayl o'lchamsiz detal berishi mumkin.
    # Korpusda cl/cw doim dl/dw ga teng (560 detal), ya'ni ko'rsatilgan o'lcham = pilla o'lchami.
    length = _f(p, "l") or _f(p, "dl") or _f(p, "cl") or _f(p, "jl")
    width = _f(p, "w") or _f(p, "dw") or _f(p, "cw") or _f(p, "jw")
    # Manfiy o'lcham fizik ma'noga ega emas — GibLab uni ba'zi X-profillarga bayroq
    # sifatida qo'yadi. Modul olamiz, aks holda hisobotlarda maydon manfiy chiqadi.
    # Yozilmagan o'lcham (None) shundayligicha qoladi — 0 ga aylantirilmaydi.
    if (length or 0) < 0 or (width or 0) < 0:
        warnings.append(f"{product.code}/{code}: faylda manfiy o'lcham ({length}x{width}) — moduli olindi.")
        length = abs(length) if length is not None else None
        width = abs(width) if width is not None else None

    name = (p.get("name") or "").strip() or code

    return ParsedPart(
        file_part_id=_i(p, "id"),
        product_code=product.code,
        code=code,
        name=name,
        # `<part count>` — BITTA mahsulotdagi soni; buyurtmadagi jami = u × mahsulot soni.
        # GibLab xaritasi ham jami nusxani joylashtiradi (205-korpus: `count="3"` li mahsulotda
        # 3 detal -> xaritada 9 katak). Ilgari ko'paytirilmasdi — mahsulot soni >1 faylda
        # xarita mos kelmay RAD ETILARDI, o'tgan taqdirda ham kam ishlab chiqarilardi.
        count=_i(p, "count", 1) * max(product.count, 1),
        length=length,
        width=width,
        thickness=None,  # CS materialidan quyida to'ldiriladi
        txt=xml_bool(p.get("txt")),
        material_name=None,
        edges=edges,
        # Atribut yozilmasa (None) detal joylashtirilgan deb olinadi — korpusda uni faqat
        # GibLab optimizatsiyadan keyin yozadi.
        placed=_f(p, "usedCount") != 0,
    )


def _lentalar(operations: list[ET.Element], bands: dict[int, ET.Element]) -> dict[str, dict[str, object]]:
    """Kromka lentalari: nom (kichik harf) va `@operation#N` → {ref, symbol, name} — figurali qirra kromkasi uchun."""
    out: dict[str, dict[str, object]] = {}
    for op_el in operations:
        if op_el.get("typeId") != "EL":
            continue
        mat = _base_material(op_el)
        band = bands.get(_i(mat, "id")) if mat is not None else None
        nom = ((band.get("name") if band is not None else None) or op_el.get("typeName") or "").strip()
        ref = f"@operation#{_i(op_el, 'id')}"
        e: dict[str, object] = {"ref": ref, "symbol": op_el.get("elSymbol") or "", "name": nom}
        out[ref] = e
        for n in (nom, op_el.get("typeName") or ""):
            if n.strip():
                out.setdefault(n.strip().lower(), e)
    return out


def _figura(
    part: ParsedPart, raw: str | None, lentalar: dict[str, dict[str, object]]
) -> dict[str, object] | None:
    """Figura hisobi yuklashni to'xtatmasin: xato bo'lsa detal oddiy to'rtburchak bo'lib qoladi."""
    from . import figura

    try:
        return figura.compute(part, raw, lentalar)
    except Exception:  # noqa: BLE001
        return None


def _allowance_warning(products_goods: list[ET.Element], operations: list[ET.Element]) -> str | None:
    """Ishlov qo'shimchasi (припуск) bo'lsa ogohlantirish matni, aks holda None.

    GibLab uni PILLA o'lchamiga qo'shadi va kesish xaritasida PUNKTIR chiziq bilan
    ko'rsatadi (help/question/stock.html). Bizning xarita punktir chizmaydi — ya'ni qo'shimcha
    bo'lsa arrachi detal chizig'iga qarab kesib qo'shimchani yo'qotadi. Korpusdagi 8 faylda
    hammasi nol, shuning uchun chizish qo'shilmadi; nolga teng bo'lmasa xabar beramiz.
    """
    per_part = sum(
        1
        for g in products_goods
        for pe in g.findall("part")
        if any((_f(pe, f"allowance{side}") or 0) > 0 for side in ("T", "B", "L", "R"))
    )
    overall = max((_f(op, "cAllowanceWorkpiece") or 0) for op in operations) if operations else 0.0
    if not per_part and overall <= 0:
        return None
    detail = f"{per_part} detalda" if per_part else f"umumiy {overall} mm"
    return (
        f"Faylda ishlov qo'shimchasi bor ({detail}). Kesish xaritasida u punktir chiziq bilan "
        f"ko'rsatilmaydi — arrachi o'lchamni GibLab kartasi bilan solishtirishi kerak."
    )


def _advisories(
    products_goods: list[ET.Element],
    operations: list[ET.Element],
    xnc_ops_by_part: dict[int, list],
) -> list[str]:
    """Faylning o'zi haqidagi xabarlar: import qilinmagan yoki chizilmagan narsalar.

    Bu tekshiruvlar parse natijasiga ta'sir qilmaydi — ular texnologga faylda nima borligini
    aytadi, aks holda bosqich yoki o'lcham jimgina yo'qoladi.
    """
    out: list[str] = []

    if (msg := _allowance_warning(products_goods, operations)) is not None:
        out.append(msg)

    # CL: arrachiga ketmaydi, lekin texnolog profillarni ta'minlashi uchun bilishi shart.
    cl_ops = [op for op in operations if op.get("typeId") == "CL"]
    if cl_ops:
        cl_parts = sum(len(op.findall("part")) for op in cl_ops)
        stock = sorted({raw for op in cl_ops if (raw := op.get("l"))})
        lengths = f", zagotovka {'/'.join(stock)} mm" if stock else ""
        out.append(
            f"Profil kesish (CL): {len(cl_ops)} operatsiya, {cl_parts} detal{lengths}. "
            f"Tsexda kesilmaydi — profillar tayyor holda ta'minlanadi, arrachi ro'yxatiga tushmaydi."
        )

    unhandled = sorted(
        {
            t
            for op_el in operations
            if (t := op_el.get("typeId") or "") and t not in _HANDLED_OPS and t not in _IGNORED_OPS
        }
    )
    if unhandled:
        names = ", ".join(f"{t} — {_OP_NAMES.get(t) or 'nomaʼlum tur'}" for t in unhandled)
        out.append(
            f"Faylda import qilinmaydigan operatsiya bor: {names}. O'sha bosqich detallari vazifa ro'yxatiga tushmaydi."
        )

    # Korpusda detalda ko'pi bilan 2 ta XNC bor; ko'pi kutilmagan dastur bo'lishi mumkin —
    # texnolog tekshirsin. Skan soniga ta'sir qilmaydi: `prisadka_passes()` 0 yoki 1.
    many_xnc = sum(1 for ops in xnc_ops_by_part.values() if len(ops) > 2)
    if many_xnc:
        out.append(
            f"{many_xnc} detalda 2 tadan ko'p XNC operatsiya bor. Hammasi saqlandi, PRISADKA qadami "
            f"baribir bitta skan — ishlov dasturlarini texnolog tekshirishi kerak."
        )

    # `description` faqat izoh emas: u ishlov dasturi kodini ham saqlashi mumkin —
    # `#nom` (yuz tomon) yoki `##nom` (orqa tomon), XNC shablon kutubxonasidan
    # (Настройки -> Папка XNC шаблонов). Bunday holatda faylda XNC operatsiyasi
    # BO'LMAYDI va biz butun ishlovni yo'qotamiz: teshik ham, PRISADKA/PAZ/ROVER
    # bosqichi ham chiqmaydi. Korpusda ishlatilmagan.
    tpl_xnc = sum(
        1 for g in products_goods for pe in g.findall("part") if (pe.get("description") or "").lstrip().startswith("#")
    )
    if tpl_xnc:
        out.append(
            f"{tpl_xnc} detalda ishlov shablon nomi bilan berilgan (description dagi #kod). "
            f"Shablon kutubxonasi o'qilmaydi — teshik va ishlov bosqichlari chiqmaydi."
        )

    # minusCount — allaqachon tayyor turgan nusxalar (GibLab "Минус количество", 12.05.21).
    # GibLab ularni kesishga qo'ymaydi, biz esa `count` bo'yicha hammasini ishlab chiqaramiz.
    minus = sum(1 for g in products_goods for pe in g.findall("part") if (_f(pe, "minusCount") or 0) > 0)
    if minus:
        out.append(
            f"{minus} detalda 'minus miqdor' bor (allaqachon tayyor nusxalar). Tizim baribir "
            f"to'liq miqdorni ishlab chiqaradi — texnolog miqdorni tekshirishi kerak."
        )

    # `mirHor`/`mirVert` endi parse bosqichida geometriyaga QO'LLANADI (apply_mirror).
    # `turn` (0/1/2/3 = 0/90/180/270°) esa hali qo'llanmaydi — korpusda uchramagan,
    # uchrasa ogohlantiramiz: bunday dasturda teshiklar boshqa joyga tushadi.
    transformed = sorted(
        {
            op_el.get("code") or f"#{op_el.get('id')}"
            for op_el in operations
            if op_el.get("typeId") == "XNC" and (op_el.get("turn") or "0") not in ("0", "")
        }
    )
    if transformed:
        out.append(
            f"XNC dasturi aylantirilgan (turn≠0): {', '.join(transformed[:5])}. "
            f"Aylantirish qo'llanmaydi — SCX faylni CNC'da tekshirish shart."
        )

    unknown_xnc = sorted({t for ops in xnc_ops_by_part.values() for op in ops for t in op.unknown_tags})
    if unknown_xnc:
        out.append(
            f"XNC dasturida o'qilmagan teg: {', '.join(unknown_xnc)}. "
            f"O'sha ishlov yorliq va teshik xaritasida ko'rinmaydi — texnolog tekshirishi kerak."
        )

    return out


def parse_project(content: bytes, *, check_ids: bool = True) -> ParsedProject:
    """`check_ids` — yangi fayl yuklanayotganda ID qoidasi (`_require_scannable`). Saqlangan faylni qayta
    o'qish (`ingest.rebuild_order_scx`) uni o'chiradi: u ID yaratmaydi, ular bazada allaqachon bor."""
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        raise ParseError(f"XML faylni o'qib bo'lmadi: {exc}") from exc
    if root.tag != "project":
        raise ParseError("Bu .project fayl emas — <project> ildiz elementi topilmadi.")

    goods = root.findall("good")
    operations = root.findall("operation")

    products_goods = [g for g in goods if g.get("typeId") == "product"]
    if not products_goods:
        raise ParseError("Faylda birorta mahsulot (product) topilmadi.")

    sheets = {_i(g, "id"): g for g in goods if g.get("typeId") == "sheet"}
    bands = {_i(g, "id"): g for g in goods if g.get("typeId") == "band"}
    # typeId="simple" — furnitura (petlya, yevrovint, dasta, napravlyayushiye...).
    # Faqat furnitura qo'yilgan eksportlarda uchraydi va listga joylashtirilmaydi:
    # bu yerda u faqat material registriga va sarf hisobiga tushadi.
    hardware = [g for g in goods if g.get("typeId") == "simple"]

    project = ParsedProject(
        uuid=root.get("project.uuid"),
        name=root.get("name"),
        generation="template",  # upgraded below if CS data is present
    )

    # --- materials (auto-registry) ---
    for gid, g in sheets.items():
        project.materials.append(
            ParsedMaterial(
                kind="sheet",
                name=g.get("name", f"Sheet {gid}"),
                code=g.get("code"),
                thickness=_f(g, "t"),
                count=_f(g, "count"),
            )
        )
    for gid, g in bands.items():
        project.materials.append(
            ParsedMaterial(
                kind="band",
                name=g.get("name", f"Band {gid}"),
                code=g.get("code"),
                thickness=_f(g, "t"),
                count=_f(g, "count"),
            )
        )
    for g in hardware:
        project.materials.append(
            ParsedMaterial(
                kind="hardware",
                name=g.get("name", "Furnitura"),
                code=g.get("code"),
                count=_f(g, "count"),
            )
        )

    # --- products & parts ---
    part_by_file_id: dict[int, ParsedPart] = {}
    part_code_seen: dict[str, set[str]] = {}
    auto_coded: set[str] = set()  # avto-kod ogohlantirishi berilgan mahsulotlar
    for g in products_goods:
        product_code = g.get("code") or g.get("name") or "PRODUCT"
        if re.search(r"[\\/]|\.\.", product_code):
            raise ParseError(f"Mahsulot kodida taqiqlangan belgi: {product_code!r}")
        # Kodsiz eksportda yuqoridagi zaxira mahsulot NOMINI oladi, nom esa uzun bo'ladi.
        # Product.code — VARCHAR(50): tekshirmasak ingest DB darajasida 500 bilan yiqilardi.
        if len(product_code) > _PRODUCT_CODE_MAX:
            raise ParseError(f"Mahsulot kodi juda uzun ({_PRODUCT_CODE_MAX} belgidan oshdi): {product_code!r}")
        product = ParsedProduct(
            code=product_code,
            name=g.get("name", ""),
            count=_i(g, "count", 1),
        )
        seen = part_code_seen.setdefault(product.code, set())
        for p in g.findall("part"):
            part = _build_part(p, product, seen, project.warnings, auto_coded)
            product.parts.append(part)
            part_by_file_id[part.file_part_id] = part
        project.products.append(product)
    if check_ids:
        _require_scannable(products_goods, project.products)

    # --- operations ---
    label_counter = 0  # file-global: matches GibSaw print order
    xnc_ops_by_part: dict[int, list] = {}
    mx_figure = {
        _i(p, "id"): p.get("mxFigure") or p.get("part.mxFigure")
        for g in products_goods
        for p in g.findall("part")
        if p.get("mxFigure") or p.get("part.mxFigure")
    }
    lentalar = _lentalar(operations, bands)

    for op_el in operations:
        type_id = op_el.get("typeId")

        if type_id == "CS":
            label_counter = _parse_cs_operation(op_el, sheets, part_by_file_id, project, label_counter)

        elif type_id == "EL":
            _apply_el_symbols(op_el, products_goods, part_by_file_id, bands)

        elif type_id == "XNC":
            # Tashlab yuborilgan XNC = yo'qolgan ishlov (teshik, paz, freza) + PRISADKA qadami
            # + SCX geometriyasi. Jimgina yo'qolmasin — texnolog buni ko'rishi shart.
            op_ref = op_el.get("code") or f"id={_i(op_el, 'id')}"
            stub_el = op_el.find("part")
            if stub_el is None:
                project.warnings.append(f"XNC operatsiya detalga bog'lanmagan, ishlov o'tkazib yuborildi: {op_ref}")
                continue
            # Usually an HTML-escaped attribute; some exports keep <program> as a child.
            program = op_el.get("program")
            if program is None:
                prog_el = op_el.find("program")
                if prog_el is not None:
                    program = ET.tostring(prog_el, encoding="unicode")
            if not program:
                project.warnings.append(f"XNC operatsiyada dastur (program) yo'q, ishlov o'tkazib yuborildi: {op_ref}")
                continue
            pid = _i(stub_el, "id")
            code = op_el.get("code") or ""
            op = parse_xnc_program(code, program, op_el.get("side"))
            # mirHor/mirVert geometriyaga darhol qo'llanadi — SCX,
            # yorliq va xarita bir xil to'g'ri koordinatani ko'radi
            apply_mirror(op, xml_bool(op_el.get("mirHor")), xml_bool(op_el.get("mirVert")))
            xnc_ops_by_part.setdefault(pid, []).append(op)

    project.warnings.extend(_advisories(products_goods, operations, xnc_ops_by_part))

    for pid, ops in xnc_ops_by_part.items():
        target = part_by_file_id.get(pid)
        if target is None:
            project.warnings.append(f"XNC operatsiya noma'lum detalga ishora qiladi: part id={pid}")
            continue
        target.xnc_ops = merge_xnc_ops(ops)
        target.figure = _figura(target, mx_figure.get(pid), lentalar)

    # --- generation detection ---
    has_blob = any(c.data_blob for c in project.cut_ops)
    if has_blob and project.uuid:
        project.generation = "processed"
        # Optimallashtirilgan faylda ham blobsiz kesish operatsiyasi bo'lishi mumkin: texnolog
        # bir materialni optimallashtirmagan. `build_cutmap` uni jimgina o'tkazib yuboradi
        # (nusxa tekshiruvi ham 0 ni sanamaydi). Detallari fayldan ARRA qadamini oladi, lekin
        # xaritada katagi yo'q: arrachi ularni ko'rmaydi va `/start` buyurtmani material
        # optimallashtirilib fayl qayta yuklanguncha rad etadi (`cutmap.unplaced_arra_parts`).
        # Faqat shu materialni aytamiz, fayl rad etilmaydi.
        unmapped = [c.material_name or f"operatsiya #{c.op_id}" for c in project.cut_ops if not c.data_blob]
        if unmapped:
            project.warnings.append(
                "Kesish xaritasi yo'q material: " + ", ".join(unmapped) + " — GibLab'da optimallashtirilmagan."
            )

    return project


def _parse_cs_operation(
    op_el: ET.Element,
    sheets: dict[int, ET.Element],
    part_by_file_id: dict[int, ParsedPart],
    project: ParsedProject,
    label_counter: int,
) -> int:
    """One CS = one sheet material. Returns the advanced file-global label counter."""
    material_el = _base_material(op_el)
    mat_gid = _i(material_el, "id") if material_el is not None else 0
    sheet = sheets.get(mat_gid)
    stats = {
        key: _f(op_el, key) or 0.0
        for key in (
            "cPartCount",
            "cMaterialCount",
            "cWasteAmount",
            "cPartAmount",
            "cCountPackets",
            "cTrimLength",
            "cTrimCount",
        )
    }
    cut = CutOperation(
        op_id=_i(op_el, "id"),
        material_name=sheet.get("name", "") if sheet is not None else "",
        thickness=_f(sheet, "t") if sheet is not None else None,
        stats=stats,
        data_blob=op_el.get("data") or None,
    )
    # Stub order = GibSaw label number (1-based, file-global).
    for stub in op_el.findall("part"):
        pid = _i(stub, "id")
        label_counter += 1
        ref_part = part_by_file_id.get(pid)
        if ref_part is not None:
            ref_part.label_num = label_counter
            ref_part.material_name = cut.material_name
            ref_part.thickness = cut.thickness
    # Registered waste part defs live INSIDE the sheet good.
    if sheet is not None:
        for sp in sheet.findall("part"):
            if xml_bool(sp.get("waste")):
                cut.waste_parts[_i(sp, "id")] = {
                    "l": _f(sp, "l") or _f(sp, "dl") or 0.0,
                    "w": _f(sp, "w") or _f(sp, "dw") or 0.0,
                    # GibLab optimizatorning O'ZI qo'yadigan "деловой остаток"
                    # bayrog'i: saqlashga arziydigan yirik qoldiq. GibSaw shu
                    # bayroq bilan atxotga chek chiqaradi (mebelix.lbl da
                    # business=true bloki) — biz ham aynan shularga chiqaramiz;
                    # business=false mayda qoldiq o'tinga ketadi, chek shart emas.
                    "business": xml_bool(sp.get("business")),
                }
    project.cut_ops.append(cut)
    return label_counter


def _apply_el_symbols(
    op_el: ET.Element,
    products_goods: list[ET.Element],
    part_by_file_id: dict[int, ParsedPart],
    bands: dict[int, ET.Element],
) -> None:
    """Attach the EL map symbol to every referencing part edge — part attrs point back
    via el{side}="@operation#N"."""
    symbol = op_el.get("elSymbol")
    # Kromkalash operatsiyasida `used="base"` KLEY emas, LENTA ni bildiradi (spetsifikatsiya).
    # Detalning `el{side}Mat` i yozilmasligi mumkin (korpusda 779 qirradan 112 tasi) — o'shanda
    # yorliqdagi lenta katakchasi bo'sh chiqib, kromkachi qaysi lentani olishini bilmasdi.
    mat_el = _base_material(op_el)
    band = bands.get(_i(mat_el, "id")) if mat_el is not None else None
    band_name = band.get("name") if band is not None else None
    if not symbol and not band_name:
        return
    op_id = _i(op_el, "id")
    for g in products_goods:
        for p in g.findall("part"):
            ref_part = part_by_file_id.get(_i(p, "id"))
            if ref_part is None:
                continue
            for side in _EDGE_SIDES:
                if p.get(f"el{side}") == f"@operation#{op_id}" and side in ref_part.edges:
                    edge = ref_part.edges[side]
                    if symbol:
                        edge["symbol"] = symbol
                    if not edge.get("mat") and band_name:
                        edge["mat"] = band_name
