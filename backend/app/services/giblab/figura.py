# ruff: noqa
# mypy: ignore-errors
"""Figurali detal `.project` faylining O'ZIDAN (GibLab yoki MX eksporti): kesib tashlanadigan qism va yangi qirralar kromkasi.

MX paketida (`parts[].figure`) tayyor keladi; oddiy `.project` yuklanganda esa ilgari figura umuman yo'q edi — chek va terminal
to'rtburchak chizardi (2026-11-30). Geometriya MX `services/figure.py` + `services/xnc.py` dan AYNAN olingan (ikkalasi bir xil
natija bersin — `scripts/oracles/figura_project_oracle.py`); o'zgartirilsa — ikkala joyda.

Yangi qirra kromkasi manbasi: `<part mxFigure>` (Bazis skripti 2.00 MX, MX eksporti) → XNC izohi `[mx2|…]` (GibLab'dan o'tgan
fayl) → avtomatik qoida (tomon kromkalaridan).
"""

import json
import math
from typing import Any, Optional

from .models import ParsedPart, XncOp

def _seg_at(p0, s, f: float) -> tuple[float, float]:
    """Segmentning `f` (0…1) ulushidagi nuqtasi: {"type": "line" | "arc", x, y, [cx, cy, cw, sweep]}."""
    if s["type"] == "arc":
        a0 = math.atan2(p0[1] - s["cy"], p0[0] - s["cx"])
        a = a0 + (1 if s["cw"] else -1) * f * s["sweep"]
        return s["cx"] + s["r"] * math.cos(a), s["cy"] + s["r"] * math.sin(a)
    return p0[0] + (s["x"] - p0[0]) * f, p0[1] + (s["y"] - p0[1]) * f


def _inside_rect(p, W: float, H: float) -> bool:
    return 0.01 < p[0] < W - 0.01 and 0.01 < p[1] < H - 0.01


def _sample(start, segs: list[dict]) -> list[tuple[float, float]]:
    """Kontur → siniq chiziq (yoylar ≈ 3° qadam bilan)."""
    pts = [tuple(start)]
    for s in segs:
        if s["type"] == "arc":
            n = max(2, int(abs(s["sweep"]) / math.radians(3)) + 1)
            p0 = pts[-1]
            pts.extend(_seg_at(p0, s, k / n) for k in range(1, n + 1))
        else:
            pts.append((s["x"], s["y"]))
    return pts


def _poly_area(poly) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1]))) / 2


def _in_poly(p, poly) -> bool:
    x, y, inside = p[0], p[1], False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _cutoff_polygon(start, segs: list[dict], W: float, H: float, corr: int) -> list[tuple[float, float]] | None:
    """Skvoz frezalash detaldan ajratadigan bo'lak (chizmada och rangda, onlayn chizmadagidek).
    Yopiq kontur — uning ichi; detalni kesib o'tadigan yo'l — korreksiya tomonidagi bo'lak (C=1 — yo'nalishning o'ng tomoni,
    C=2 — chap; C=0 — kichik bo'lak)."""
    pts = _sample(start, segs)
    if len(pts) == 2:
        # bitta to'g'ri kesma (qiya kesilgan burchak): o'rtasidan nuqta — detal ichidagi qismi aniqlanadi
        pts = [pts[0], ((pts[0][0] + pts[1][0]) / 2, (pts[0][1] + pts[1][1]) / 2), pts[1]]
    if len(pts) < 3:
        return None
    ins = [_inside_rect(p, W, H) for p in pts]
    if math.dist(pts[0], pts[-1]) < 0.05 and all(ins):
        return pts[:-1]
    if ins[0] or ins[-1] or not any(ins):
        return None
    i = ins.index(True)
    j = len(ins) - 1 - ins[::-1].index(True)

    def cross(a, b):                                   # a ichkarida, b tashqarida: qirradagi nuqta
        lo, hi = 0.0, 1.0
        for _k in range(40):
            m = (lo + hi) / 2
            q = (a[0] + (b[0] - a[0]) * m, a[1] + (b[1] - a[1]) * m)
            lo, hi = (m, hi) if _inside_rect(q, W, H) else (lo, m)
        q = (a[0] + (b[0] - a[0]) * lo, a[1] + (b[1] - a[1]) * lo)
        d = {0: abs(q[1]), 1: abs(W - q[0]), 2: abs(H - q[1]), 3: abs(q[0])}
        e = min(d, key=d.get)
        return (q[0], 0.0) if e == 0 else (W, q[1]) if e == 1 else (q[0], H) if e == 2 else (0.0, q[1])

    a, b = cross(pts[i], pts[i - 1]), cross(pts[j], pts[j + 1])
    mid = [a, *pts[i:j + 1], b]
    P = 2 * (W + H)

    def s_of(p):
        if abs(p[1]) < 1e-6:
            return p[0]
        if abs(p[0] - W) < 1e-6:
            return W + p[1]
        if abs(p[1] - H) < 1e-6:
            return W + H + (W - p[0])
        return 2 * W + H + (H - p[1])
    corners = [(W, (W, 0.0)), (W + H, (W, H)), (2 * W + H, (0.0, H)), (P, (0.0, 0.0))]
    sb, sa = s_of(b), s_of(a)

    def walk(forward: bool):
        span = (sa - sb) % P if forward else (sb - sa) % P
        out = []
        for s, c in corners:
            ds = (s - sb) % P if forward else (sb - s) % P
            if 1e-9 < ds < span - 1e-9:
                out.append((ds, c))
        return [c for _d, c in sorted(out)]
    p1 = mid + walk(True)
    p2 = mid + walk(False)
    if corr in (1, 2) and len(pts) > i + 1:
        # korreksiya tomonidagi nuqta — yo'lning detal ICHIDAGI birinchi bo'lagi bo'yicha (chet bo'ylab yoki chetga urinma
        # bo'laklarda nuqta detaldan tashqariga tushib, butun detal «ajratilgan» ko'rinardi — 2026-10-23, shablonlar)
        e = min(W, H) * 1e-3 + 0.5
        for k in range(i, min(j, len(pts) - 1)):
            p, q = pts[k], pts[k + 1]
            dx, dy = q[0] - p[0], q[1] - p[1]
            ln = math.hypot(dx, dy)
            if ln < 1e-9:
                continue
            nx, ny = -dy / ln, dx / ln                 # ekranda (Y pastga) yo'nalishning o'ng tomoni
            if corr == 2:
                nx, ny = -nx, -ny
            t = ((p[0] + q[0]) / 2 + nx * e, (p[1] + q[1]) / 2 + ny * e)
            if e * 0.5 < t[0] < W - e * 0.5 and e * 0.5 < t[1] < H - e * 0.5:
                return p1 if _in_poly(t, p1) else p2
        return p1 if _poly_area(p1) <= _poly_area(p2) else p2
    return p1 if _poly_area(p1) <= _poly_area(p2) else p2


def _cut_runs(pts, W: float, H: float) -> list[tuple[list[tuple[float, float]], list[int]]]:
    """Yo'lning detal ICHIDAN o'tgan bo'laklari: (nuqtalar, kesma raqamlari). Har kesma to'rtburchakka qirqiladi (Liang–Barsky);
    chet ustidagi (nol chuqurlikdagi) qismlar hisobga olinmaydi; yo'l chetga tegsa — yangi bo'lak boshlanadi."""
    out: list[tuple[list, list[int]]] = []
    run: list = []
    idx: list[int] = []

    def flush():
        nonlocal run, idx
        if len(run) >= 2 and sum(math.dist(a, b) for a, b in zip(run, run[1:])) > 0.05:
            out.append((run, idx))
        run, idx = [], []
    for k, (a, b) in enumerate(zip(pts, pts[1:])):
        dx, dy = b[0] - a[0], b[1] - a[1]
        t0, t1 = 0.0, 1.0
        for p, q in ((-dx, a[0]), (dx, W - a[0]), (-dy, a[1]), (dy, H - a[1])):
            if abs(p) < 1e-12:
                if q < 0:
                    t0, t1 = 1.0, 0.0
            elif p < 0:
                t0 = max(t0, q / p)
            else:
                t1 = min(t1, q / p)
        if t1 - t0 <= 1e-9:
            flush()
            continue
        m = (t0 + t1) / 2
        if not _inside_rect((a[0] + dx * m, a[1] + dy * m), W, H):
            flush()
            continue
        pa, pb = (a[0] + dx * t0, a[1] + dy * t0), (a[0] + dx * t1, a[1] + dy * t1)
        if run and (t0 > 1e-9 or not _inside_rect(a, W, H)):
            flush()
        if not run:
            run = [pa]
        run.append(pb)
        idx.append(k)
        if t1 < 1 - 1e-9:
            flush()
    flush()
    return out


TOUCH_GAP = 20.0


TOUCH_TURN = 30.0


def _smooth_join(runs):
    """Chetga silliq urinib davom etgan qo'shni bo'laklar — bitta bo'lak (uzluksiz egri qirra parchalanmasin)."""
    out: list = []
    for run, idx in runs:
        if out:
            p, pi = out[-1]
            t = math.atan2(p[-1][1] - p[-2][1], p[-1][0] - p[-2][0])
            u = math.atan2(run[1][1] - run[0][1], run[1][0] - run[0][0])
            turn = abs((u - t + math.pi) % (2 * math.pi) - math.pi)
            gap = math.dist(p[-1], run[0])
            if gap <= TOUCH_GAP and math.degrees(turn) <= TOUCH_TURN:
                out[-1] = (p + (run[1:] if gap < 1e-6 else run), pi + (idx if gap < 1e-6 else [idx[0], *idx]))
                continue
        out.append((run, idx))
    return out


def _split_cutoffs(pts, W: float, H: float, corr: int) -> list[tuple[list, list[int], list]] | None:
    """Detalni bir necha joyda kesadigan ochiq yo'l (yoki burilish nuqtasi faqat chetda bo'lgan yo'l — 1240 «bok», 2026-11-30:
    (−23, 98) → (100, 0) → (308, 147), bitta yo'lda ikki burchak): [(bo'lak nuqtalari, kesma raqamlari, olib tashlanadigan
    ko'pburchak)]. None — oddiy yo'l (bitta bo'lak, `_cutoff_polygon` yetarli)."""
    if len(pts) < 2 or math.dist(pts[0], pts[-1]) < 0.05 or _inside_rect(pts[0], W, H) or _inside_rect(pts[-1], W, H):
        return None
    runs = _smooth_join(_cut_runs(pts, W, H))
    if not runs or (len(runs) == 1 and any(_inside_rect(p, W, H) for p in pts)):
        return None

    def ext(p, q):                                     # uchini detaldan 2 mm tashqariga cho'zish
        dx, dy = p[0] - q[0], p[1] - q[1]
        ln = math.hypot(dx, dy) or 1.0
        return p[0] + dx / ln * 2, p[1] + dy / ln * 2
    res = []
    for run, idx in runs:
        path = [ext(run[0], run[1]), *run, ext(run[-1], run[-2])]
        poly = _cutoff_polygon(path[0], [dict(type="line", x=x, y=y) for x, y in path[1:]], W, H, 0)
        if len(run) == 2 and not poly:                 # to'g'ri kesma: ichki nuqta — o'rtasi
            poly = _cutoff_polygon(path[0], [dict(type="line", x=path[-1][0], y=path[-1][1])], W, H, 0)
        if poly and corr in (1, 2) and len(run) > 2:
            side = _cutoff_polygon(path[0], [dict(type="line", x=x, y=y) for x, y in path[1:]], W, H, corr)
            if side and _poly_area(side) <= 0.5 * W * H:
                poly = side
        if poly:
            res.append((run, idx, poly))
    # bir-birining ichida yotgan bo'laklar (shtrix `evenodd` — ustma-ust tushsa teskari bo'lib qoladi): faqat tashqisi
    keep = []
    for n, (run, idx, poly) in enumerate(res):
        m = ((run[0][0] + run[1][0]) / 2, (run[0][1] + run[1][1]) / 2)
        if not any(k != n and _in_poly(m, o[2]) and _poly_area(o[2]) > _poly_area(poly) for k, o in enumerate(res)):
            keep.append((run, idx, poly))
    return keep or None


FULL_SIDE = 0.95


ON_SIDE_TOL = 0.6


MIN_CUT_LEN = 1.0


OUTLINE_COVER = 0.90


OUTLINE_AREA = 0.5


KEEP_MIN = 0.5


THROUGH_TOL = 0.5


SMCHT = "!СмЧт"


_SIDES = ("top", "right", "bottom", "left")


def _area(ring) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1]))) / 2


def _is_outline(ring, W: float, H: float) -> bool:
    """Yopiq kontur detalning TASHQI konturimi (kesilgandan keyin qoladigan qism — ichi saqlanadi) yoki ichki o'yiqmi
    (rakovina, oyna — ichi olib tashlanadi). Tashqi: gabarit ikkala o'q bo'yicha ≥ 90 %; yoki kontur zagotovka tomonlariga
    tegadi (ichki o'yiq tomonga tegmaydi) va zagotovka maydonining yarmidan ko'pini egallaydi (egri planka, figurali yon)."""
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    if (max(xs) - min(xs)) >= OUTLINE_COVER * W and (max(ys) - min(ys)) >= OUTLINE_COVER * H:
        return True
    cov = _side_cover(ring, W, H)
    touches = sum(1 for v in cov.values() if v > ON_SIDE_TOL * 2)
    return touches >= 1 and _area(ring) >= OUTLINE_AREA * W * H


def _plen(pts) -> float:
    return sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))


def _side_of(p, W: float, H: float, tol: float = ON_SIDE_TOL) -> Optional[str]:
    d = {"top": abs(p[1]), "bottom": abs(H - p[1]), "left": abs(p[0]), "right": abs(W - p[0])}
    s = min(d, key=d.get)
    return s if d[s] <= tol else None


def _side_cover(poly, W: float, H: float) -> dict[str, float]:
    """Bo'lak chegarasining har tomonga tushgan uzunligi (mm)."""
    cov = {s: 0.0 for s in _SIDES}
    for a, b in zip(poly, poly[1:] + poly[:1]):
        sa, sb = _side_of(a, W, H), _side_of(b, W, H)
        if sa and sa == sb:
            cov[sa] += math.dist(a, b)
        elif sa and sb and sa != sb:
            # burchak orqali o'tgan kesma (ikki tomon uchi) — ikkalasiga bo'linadi
            for s in (sa, sb):
                cov[s] += math.dist(a, b) / 2
    return cov


def _r(v: float) -> float:
    return round(float(v), 1)


def _ring(pts) -> list[list[float]]:
    return [[_r(a), _r(b)] for a, b in pts]


def _covered(poly, removed: list) -> float:
    """Yangi bo'lakning allaqachon olib tashlangan ulushi (0…1). Bazisda bir kesik ikki yo'l bilan berilishi mumkin (qiya propil +
    kontur, 1240 «planka», 2026-11-30): shtrix `evenodd` — ustma-ust halqa shtrixni o'chirib yuborardi, kromka ikki marta sanalardi."""
    if not removed:
        return 0.0
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    x0, y0, w, h = min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)
    n = hit = 0
    for i in range(16):
        for j in range(16):
            q = (x0 + w * (i + 0.5) / 16, y0 + h * (j + 0.5) / 16)
            if _in_poly(q, poly):
                n += 1
                hit += sum(_in_poly(q, [tuple(p) for p in r]) for r in removed) % 2
    return hit / n if n else 0.0


DUP_COVER = 0.95


SKIM_MM = 2.2


def _tail_loop(pts: list, kinds: list[str]) -> Optional[tuple[list, list[str]]]:
    """Kirish yoyi va chiqish «dumi» bilan yozilgan yopiq kontur (to'liq oval stol, 2026-11-30): yo'l o'zining boshlang'ich
    nuqtalaridan birini qayta bosib o'tadi — o'sha halqa. Yo'q bo'lsa None."""
    n = len(pts)
    if n < 6 or math.dist(pts[0], pts[-1]) < 0.05:
        return None
    total = _plen(pts)
    done = 0.0
    for i in range(n - 4):
        if i and (done := done + math.dist(pts[i - 1], pts[i])) > 0.3 * total:
            return None                                    # kirish qismi uzun emas
        for k in range(n - 2, max(i + 2, n - 4), -1):      # oxirgi kesmalar: dum boshi
            if _dist_seg(pts[i], pts[k], pts[k + 1]) < 0.3:
                ring = list(pts[i:k + 1])
                if math.dist(ring[-1], pts[i]) >= 0.05:
                    return ring + [pts[i]], list(kinds[i:k]) + [kinds[k]]
                if len(ring) > 4:
                    return ring[:-1] + [pts[i]], list(kinds[i:k])
    return None


def _snap_skims(pts: list, kinds: list[str], edges: dict, W: float, H: float) -> list:
    """Bazis panelida kromka qalinligi o'lchamga qo'shilgan bo'lsa (ClipPanel = yo'q) kontur kromkali tomonlardan 1–2 mm ichkarida
    yuradi: shu to'g'ri qismlar tomonning o'ziga yopishtiriladi — aks holda tomon «kesilgan» sanalib, chekda to'g'ri kromka
    yo'qolar, o'rniga soxta figurali qirra chiqardi."""
    q = [list(p) for p in pts]
    for k, kd in enumerate(kinds):
        a, b = pts[k], pts[k + 1]
        if kd != "L" or math.dist(a, b) < 20:
            continue
        for s, ax, v in (("top", 1, 0.0), ("bottom", 1, H), ("left", 0, 0.0), ("right", 0, W)):
            if s in edges and abs(a[ax] - v) <= SKIM_MM and abs(b[ax] - v) <= SKIM_MM:
                q[k][ax] = q[k + 1][ax] = v
    if math.dist(pts[0], pts[-1]) < 0.05 and q[0] != q[-1]:      # yopiq kontur yopiqligicha qolsin
        ends = [z for z, o in ((q[0], pts[0]), (q[-1], pts[-1])) if tuple(z) != tuple(o)]
        if ends:
            q[0] = q[-1] = ends[0]
    return [tuple(p) for p in q]


def side_segment(src: list[dict], side: str, W: float, H: float) -> Optional[dict]:
    """Bazis konturining shu TO'G'RI tomon ustidagi eng uzun kromkali kesmasi (yo'q — None)."""
    f = {"top": lambda x, y: y, "bottom": lambda x, y: H - y, "left": lambda x, y: x, "right": lambda x, y: W - x}[side]
    best, bl = None, 20.0
    for s in src:
        if not s.get("arc") and abs(f(s["x1"], s["y1"])) <= SKIM_MM and abs(f(s["x2"], s["y2"])) <= SKIM_MM and (s.get("op_id") or s.get("edge")):
            ln = math.dist((s["x1"], s["y1"]), (s["x2"], s["y2"]))
            if ln > bl:
                best, bl = s, ln
    return best


def _auto_edge(cov: dict[str, float], W: float, H: float, edges: dict) -> tuple[Optional[str], str]:
    """(tomon | None, qoida) — yangi qirra qaysi tomon kromkasini oladi."""
    full = {"top": W, "bottom": W, "left": H, "right": H}
    gone = [s for s in _SIDES if full[s] > 0 and cov[s] >= FULL_SIDE * full[s]]
    if gone:
        with_edge = [s for s in gone if s in edges]
        return (with_edge[0], "side") if with_edge else (None, "side")
    touched = [s for s in _SIDES if cov[s] > ON_SIDE_TOL * 2]
    if not touched:
        return None, "inner"
    # Bitta tomon ichidagi o'yiq (U-o'yiq, kabel / quvur kesigi): korxonada kromkalanmaydi (foydalanuvchi, 2026-11-22)
    if len(touched) == 1:
        return None, "notch"
    # Eski Bazis eksporti (≤ 1.99) figurali element kromkasini tutash tomonga «!СмЧт <material>» bilan yozadi —
    # bu aynan shu kesim kromkali ekanining belgisi
    smcht = [s for s in touched if s in edges and str(edges[s].get("name") or "").startswith(SMCHT)]
    if smcht:
        return smcht[0], "smcht"
    refs = {edges[s]["op_id"] if s in edges else None for s in touched}
    if None in refs or len(refs) != 1:
        return None, "corner"
    return touched[0], "corner"


def _split_runs(ring, W: float, H: float, kinds: list[str]) -> list[tuple[list, list[str]]]:
    """Yopiq tashqi kontur → detal ichidan o'tgan bo'laklari (to'rtburchak tomonlari ustidagi qismlari tashlanadi).
    `kinds[k]` — ring[k] → ring[k+1] kesmasi turi (L — to'g'ri, A — yoy); natija: (nuqtalar, kesma turlari)."""
    n = len(ring)
    on = [_side_of(p, W, H) is not None for p in ring]
    if all(not v for v in on):
        return [(list(ring) + [ring[0]], list(kinds))]
    k0 = next(i for i in range(n) if on[i])
    runs, cur, ck = [], [ring[k0]], []
    for t in range(1, n + 1):
        p = ring[(k0 + t) % n]
        q_on = on[(k0 + t) % n]
        kd = kinds[(k0 + t - 1) % n]
        prev = cur[-1]
        mid = ((prev[0] + p[0]) / 2, (prev[1] + p[1]) / 2)
        if q_on and _side_of(mid, W, H) is not None:
            if len(cur) >= 2:
                runs.append((cur, ck))
            cur, ck = [p], []
        else:
            cur.append(p)
            ck.append(kd)
            if q_on:
                runs.append((cur, ck))
                cur, ck = [p], []
    return [(r, k) for r, k in runs if len(r) >= 2 and _plen(r) >= MIN_CUT_LEN]


def _piece_for_run(run, W: float, H: float):
    """Tashqi konturning ichki bo'lagi (ikki uchi tomonlarda) ajratadigan KICHIK bo'lak."""
    a, b = run[0], run[-1]
    # uchlarni biroz tashqariga cho'zamiz — `_cutoff_polygon` yo'l detaldan kirib-chiqishini kutadi
    def ext(p, q):
        dx, dy = p[0] - q[0], p[1] - q[1]
        ln = math.hypot(dx, dy) or 1.0
        return (p[0] + dx / ln * 2, p[1] + dy / ln * 2)
    pts = [ext(a, run[1])] + list(run) + [ext(b, run[-2])]
    return _cutoff_polygon(pts[0], [dict(type="line", x=x, y=y) for x, y in pts[1:]], W, H, 0)


def _sample_k(start, segs: list[dict]) -> tuple[list[tuple[float, float]], list[str]]:
    """Kontur → siniq chiziq va har kesma turi: L — to'g'ri chiziq, A — yoy bo'lagi (`xnc._sample` bilan bir xil nuqtalar)."""
    pts = [tuple(start)]
    kinds: list[str] = []
    for sg in segs:
        if sg["type"] == "arc":
            n = max(2, int(abs(sg["sweep"]) / math.radians(3)) + 1)
            p0 = pts[-1]
            pts.extend(_seg_at(p0, sg, k / n) for k in range(1, n + 1))
            kinds += ["A"] * n
        else:
            pts.append((sg["x"], sg["y"]))
            kinds.append("L")
    return pts, kinds


STRAIGHT_TURN_DEG = 1.0


def _shape_split(cuts: list[dict]) -> list[dict]:
    """Yangi qirralar shakl bo'yicha: `shape = line` — bitta to'g'ri chiziq (oddiy KROMKA posti), `curve` — yoy / egri
    (OVAL posti; korxona qoidasi 2026-11-22: figurali kromka har doim OVAL, faqat to'g'ri chiziqli qirra — oddiy KROMKA)."""
    out: list[dict] = []
    for c in cuts:
        p = c["path"]
        k = c.pop("segk", None) or (["L"] if len(p) == 2 else ["A"] * (len(p) - 1))
        groups: list[tuple[str, list]] = []
        for idx in range(len(p) - 1):
            kd = k[idx] if idx < len(k) else k[-1]
            a, b = p[idx], p[idx + 1]
            if groups and groups[-1][0] == kd:
                if kd == "L":
                    pa = groups[-1][1][-2]
                    t1 = math.atan2(a[1] - pa[1], a[0] - pa[0])
                    t2 = math.atan2(b[1] - a[1], b[0] - a[0])
                    turn = abs((t2 - t1 + math.pi) % (2 * math.pi) - math.pi)
                    if math.degrees(turn) > STRAIGHT_TURN_DEG:
                        groups.append((kd, [a, b]))
                        continue
                groups[-1][1].append(b)
            else:
                groups.append((kd, [a, b]))
        for kd, pts in groups:
            ln = round(_plen(pts), 1)
            if ln < 0.05:
                continue
            out.append(dict(c, path=[list(q) for q in pts], length=ln, shape="line" if kd == "L" else "curve"))
    return out


BAZIS_MATCH_MM = 2.0


def _edge_key(e: Optional[dict]):
    return None if not e else (e.get("ref"), e.get("symbol"), e.get("name"))


def _arc_pts(p1, p2, c, mid=None, ccw: Optional[bool] = None, sag: float = 0.1) -> list[tuple[float, float]]:
    """Yoy nuqtalari: markaz `c`, uchlar p1→p2; yo'nalish o'rta nuqtadan (`mid`) yoki `ccw` (burchak o'sadi) dan.
    Qadam — vatar egilishi ≤ `sag` mm."""
    r = math.dist(p1, c)
    if r <= 1e-9:
        return [tuple(p1), tuple(p2)]
    a0 = math.atan2(p1[1] - c[1], p1[0] - c[0])
    a1 = math.atan2(p2[1] - c[1], p2[0] - c[0])
    up = (a1 - a0) % (2 * math.pi) or 2 * math.pi          # burchak o'sib boradigan yo'l
    dn = -((a0 - a1) % (2 * math.pi) or 2 * math.pi)
    if mid is not None:
        am = math.atan2(mid[1] - c[1], mid[0] - c[0])
        sw = up if (am - a0) % (2 * math.pi) < up else dn
    else:
        sw = up if (ccw is None or ccw) else dn
    step = 2 * math.acos(max(-1.0, min(1.0, 1 - sag / r))) if r > sag else math.pi / 2
    n = max(2, int(abs(sw) / max(step, 1e-3)) + 1)
    return [(c[0] + r * math.cos(a0 + sw * i / n), c[1] + r * math.sin(a0 + sw * i / n)) for i in range(n + 1)]


NOTE_MARK = "[mx2|"


def note_to_attr(comment: str) -> Optional[str]:
    """XNC dasturi izohidagi ixcham kontur (`… [mx2|L|W|nom^belgi;…|x1,y1,x2,y2,m[,cx,cy,mx,my | ,cx,cy,d0/d1]~…]`) → `mxFigure` JSON.
    Bazis skripti (2026-11-30) shu izohni ham yozadi: boshqa kroy dasturlari noma'lum `mxFigure` atributini tashlab yuborishi mumkin,
    XNC dasturi izohlarini esa saqlaydi. m — kromka raqami (1 dan), 0 — kromkasiz."""
    i = (comment or "").find(NOTE_MARK)
    j = comment.rfind("]") if i >= 0 else -1
    if i < 0 or j < i:
        return None
    try:
        L, W, mats, body = comment[i + len(NOTE_MARK):j].split("|", 3)
        names = [m.split("^") for m in mats.split(";")] if mats else []
        segs = []
        for t in body.split("~"):
            f = t.split(",")
            s: dict = {k: float(v) for k, v in zip(("x1", "y1", "x2", "y2"), f[:4], strict=True)}
            m = int(f[4])
            s["el"] = ""
            if m > 0:
                s["mat"], s["sign"] = names[m - 1][0], (names[m - 1][1] if len(names[m - 1]) > 1 else "")
            if len(f) >= 8:
                s["cx"], s["cy"] = float(f[5]), float(f[6])
                if f[7].startswith("d"):
                    s["dir"] = f[7] == "d1"
                else:
                    s["mx"], s["my"] = float(f[7]), float(f[8])
            segs.append(s)
        return json.dumps(dict(v=2, frame="xnc", l=float(L), w=float(W), segs=segs), ensure_ascii=False)
    except (ValueError, IndexError):
        return None


def _dist_seg(p, a, b) -> float:
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 <= 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))

def _cut(run, side: Optional[str], rule: str, edges: dict, kinds: Optional[list[str]] = None) -> dict:
    e = edges.get(side) if side else None
    return dict(path=_ring(run), length=round(_plen(run), 1), rule=rule, source="auto", segk=list(kinds or []),
                edge=(dict(ref=e["op_id"], symbol=e["symbol"], name=e["name"]) if e else None))


def _apply_bazis(src: list[dict], cuts: list[dict], edges: dict) -> list[dict]:
    """Bazis yozgan kontur kromkalari (`Part.figure_edges`: [{x1, y1, x2, y2, op_id|None, name, symbol}]) — yangi qirralarga
    geometrik moslash. Har yangi qirra kesmalarga bo'linadi: har kesma o'rtasiga eng yaqin (≤ BAZIS_MATCH_MM) Bazis kesmasi
    uning kromkasini beradi; bir xil kromkali ketma-ket bo'laklar bitta qirraga birlashadi (bitta kesimda kromkali va
    kromkasiz qism bo'lishi mumkin — masalan U-o'yiqning tubi). Mos kelmagan bo'lak — avtomatik qoida natijasi qoladi."""
    if not src:
        return cuts
    out: list[dict] = []
    for c in cuts:
        p = c["path"]
        ck = c.get("segk") or []
        pieces: list[tuple[list, Optional[dict], bool, list]] = []    # (nuqtalar, kromka, bazis-mos, kesma turlari)
        for si, (a, b) in enumerate(zip(p, p[1:])):
            kd = ck[si] if si < len(ck) else "L"
            mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            best, bd = None, BAZIS_MATCH_MM
            for s in src:
                d = _dist_seg(mid, (s["x1"], s["y1"]), (s["x2"], s["y2"]))
                if d <= bd:
                    best, bd = s, d
            if best is None:
                e, hit = c.get("edge"), False
            else:
                e, hit = best["edge"], True
            if pieces and pieces[-1][2] == hit and _edge_key(pieces[-1][1]) == _edge_key(e):
                pieces[-1][0].append(b)
                pieces[-1][3].append(kd)
            else:
                pieces.append(([a, b], e, hit, [kd]))
        for pts, e, hit, kk in pieces:
            ln = round(_plen(pts), 1)
            if ln < 0.05:
                continue
            nc = dict(c, path=[list(q) for q in pts], length=ln, edge=e, segk=kk)
            if hit:
                nc["source"], nc["rule"] = "bazis", "bazis"
            out.append(nc)
    return out


def _edge_src(raw: str, lentalar: dict[str, dict[str, Any]]) -> list[dict]:
    """mxFigure v2 JSON → kesmalar [{x1, y1, x2, y2, edge|None}] (yoylar ≤ 0.1 mm vatar bilan)."""
    try:
        d = json.loads(raw, strict=False)
        segs = d.get("segs") or []
    except (ValueError, AttributeError):
        return []
    if d.get("frame") != "xnc":
        return []
    out: list[dict] = []
    for s in segs:
        try:
            p1, p2 = (float(s["x1"]), float(s["y1"])), (float(s["x2"]), float(s["y2"]))
            nom = (str(s.get("mat") or "").splitlines() or [""])[0].strip()
            edge = None
            if nom or s.get("el"):
                # nom ustun: GibLab EL raqamlarini o'zgartiradi (Bazis #1 → #11)
                lt = lentalar.get(nom.lower()) or (lentalar.get(str(s.get("el") or "")) if not nom else None)
                edge = dict(lt) if lt else dict(ref=nom, symbol=str(s.get("sign") or "").strip()[:3], name=nom)
            pts = [p1, p2]
            if "cx" in s and "cy" in s:
                mid = (float(s["mx"]), float(s["my"])) if "mx" in s and "my" in s else None
                pts = _arc_pts(p1, p2, (float(s["cx"]), float(s["cy"])), mid=mid, ccw=bool(s.get("dir", True)))
        except (KeyError, TypeError, ValueError):
            continue
        out += [dict(x1=a[0], y1=a[1], x2=b[0], y2=b[1], edge=edge, arc=len(pts) > 2) for a, b in zip(pts, pts[1:])]
    return out


def _contours(op: XncOp) -> list[dict]:
    """Teshib o'tuvchi freza konturlari fizik koordinatalarda (orqa yuza — chap ↔ o'ng akslantirilgan)."""
    def fx(x: float) -> float:
        return op.dx - x if op.side2 else x
    out = []
    for q in op.mills:
        if len(q) < 2 or q[0].get("op") != "ms" or float(q[0].get("dp") or 0.0) < op.dz - THROUGH_TOL:
            continue
        c = int(float(q[0].get("c") or 0))
        if c not in (0, 1, 2):                         # 3 — cho'ntak: teshib o'tuvchi kontur emas
            continue
        if op.side2 and c:
            c = 3 - c
        cur, segs = (q[0]["x"], q[0]["y"]), []
        for s in q[1:]:
            end = (s["x"], s["y"])
            if s["op"] == "mac":
                a0, a1 = math.atan2(cur[1] - s["cy"], cur[0] - s["cx"]), math.atan2(end[1] - s["cy"], end[0] - s["cx"])
                cw = bool(s["dir"])
                sweep = ((a1 - a0) if cw else (a0 - a1)) % (2 * math.pi) or 2 * math.pi
                segs.append(dict(type="arc", x=fx(end[0]), y=end[1], cx=fx(s["cx"]), cy=s["cy"],
                                 r=math.dist(cur, (s["cx"], s["cy"])), cw=cw != op.side2, sweep=sweep))
            else:
                segs.append(dict(type="line", x=fx(end[0]), y=end[1]))
            cur = end
        out.append(dict(start=(fx(q[0]["x"]), q[0]["y"]), segs=segs, C=c))
    return out


def compute(part: ParsedPart, raw: Optional[str] = None, lentalar: Optional[dict[str, dict[str, Any]]] = None) -> Optional[dict]:
    """Detal figurasi (`MES_PAKET_V1` `parts[].figure` shaklida) yoki None — oddiy to'rtburchak."""
    lentalar = lentalar or {}
    tomon = {"t": "top", "r": "right", "b": "bottom", "l": "left"}
    raw = raw or next((a for op in part.xnc_ops for z in op.notes if (a := note_to_attr(z))), None)
    src = _edge_src(raw, lentalar) if raw else []
    if src and part.length and part.width:
        # «!СмЧт …» — figurali kromka belgisi tutash tomonga yozilgan: tomonda faqat haqiqiy to'g'ri kromka qoladi
        for s in list(part.edges):
            if s in tomon and str(part.edges[s].get("mat") or "").startswith(SMCHT):
                q = side_segment(src, tomon[s], part.length, part.width)
                if q:
                    part.edges[s] = {"mat": q["edge"]["name"], "symbol": q["edge"]["symbol"] or None}
                else:
                    del part.edges[s]
    edges = {tomon[s]: dict(op_id=str(e.get("mat") or e.get("symbol") or s), symbol=str(e.get("symbol") or ""),
                            name=str(e.get("mat") or "")) for s, e in part.edges.items() if s in tomon}
    removed: list[list[list[float]]] = []
    cuts: list[dict] = []
    W = H = 0.0
    for op in part.xnc_ops:
        conts = _contours(op)
        if not conts:
            continue
        W, H = op.dx, op.dy
        for c in conts:
            pts, kinds = _sample_k(c["start"], c["segs"])
            if len(pts) < 2:
                continue
            if len(pts) == 2:                     # bitta to'g'ri kesma (qiya burchak) — `_cutoff_polygon` dagi kabi o'rta nuqta
                pts = [pts[0], ((pts[0][0] + pts[1][0]) / 2, (pts[0][1] + pts[1][1]) / 2), pts[1]]
                kinds = ["L", "L"]
            # faqat yo'l boshi / oxiri detal ICHIDA qolsa (ochiq kesim sifatida hisoblab bo'lmaydi)
            loop = _tail_loop(pts, kinds) if _inside_rect(pts[0], W, H) or _inside_rect(pts[-1], W, H) else None
            if loop:
                pts, kinds = loop
            snap = _snap_skims(pts, kinds, edges, W, H)
            segs = c["segs"] if snap == [tuple(p) for p in pts] and not loop else                 [dict(type="line", x=x, y=y) for x, y in snap[1:]]
            start = c["start"] if segs is c["segs"] else snap[0]
            pts = snap
            closed = math.dist(pts[0], pts[-1]) < 0.05
            inside = [_inside_rect(p, W, H) for p in pts]
            if closed and all(inside) or closed and all(_side_of(p, W, H) is not None or ins for p, ins in zip(pts, inside)):
                ring = pts[:-1]
                xs, ys = [p[0] for p in ring], [p[1] for p in ring]
                outline = _is_outline(ring, W, H)
                if outline:
                    removed.append(_ring([(0, 0), (W, 0), (W, H), (0, H)]))
                    removed.append(_ring(ring))
                    for run, rk in _split_runs(ring, W, H, kinds):
                        piece = _piece_for_run(run, W, H)
                        cov = _side_cover(piece, W, H) if piece else {s: 0.0 for s in _SIDES}
                        side, rule = _auto_edge(cov, W, H, edges)
                        cuts.append(_cut(run, side, rule, edges, rk))
                else:
                    removed.append(_ring(ring))
                    cuts.append(_cut(list(ring) + [ring[0]], None, "inner", edges, kinds))
                continue
            split = _split_cutoffs(pts, W, H, c["C"])
            if split:                             # bitta yo'l bir necha bo'lak kesadi (har biri — alohida shtrix va qirra)
                for run, idx, poly in split:
                    if _covered(poly, removed) >= DUP_COVER:
                        continue
                    removed.append(_ring(poly))
                    side, rule = _auto_edge(_side_cover(poly, W, H), W, H, edges)
                    cuts.append(_cut(run, side, rule, edges, [kinds[k] for k in idx]))
                continue
            poly = _cutoff_polygon(start, segs, W, H, c["C"])
            if not poly or not any(inside):
                continue
            if c["C"] in (1, 2) and _poly_area(poly) > KEEP_MIN * W * H:
                # korreksiya tomoni zagotovkaning katta qismini «kesadi» — Bazis yo'nalishni teskari yozgan (egri planka,
                # 1050 Kubo «01_008 planka», 2026-11-24): 114 loyihadagi 597 kesimdan faqat shu; detal — katta bo'lak
                poly = _cutoff_polygon(start, segs, W, H, 0) or poly
            if _covered(poly, removed) >= DUP_COVER:
                continue
            removed.append(_ring(poly))
            i = inside.index(True)
            j = len(inside) - 1 - inside[::-1].index(True)
            run = [poly[0], *pts[i:j + 1], poly[len(pts[i:j + 1]) + 1]]
            rk = [kinds[max(i - 1, 0)]] + kinds[i:j] + [kinds[min(j, len(kinds) - 1)]]
            cov = _side_cover(poly, W, H)
            side, rule = _auto_edge(cov, W, H, edges)
            cuts.append(_cut(run, side, rule, edges, rk))
    cuts = [c for c in cuts if c["length"] >= MIN_CUT_LEN]
    if not removed:
        return None
    cuts = _shape_split(_apply_bazis(src, cuts, edges))
    edge_mm = sum(c["length"] for c in cuts if c.get("edge"))
    return dict(size=[_r(W), _r(H)], removed=removed, cuts=cuts, edge_m=round(edge_mm / 1000, 3))
