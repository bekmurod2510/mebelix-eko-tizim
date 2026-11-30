"""Figura `.project` faylining o'zidan (GibLab / MX eksporti): shakl, kromka, «!СмЧт», EL raqami o'zgargan fayl.

Bazasiz, lokal: cd backend && .venv/Scripts/python.exe ../scripts/oracles/figura_project_oracle.py
"""

import html
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
sys.stdout.reconfigure(encoding="utf-8")

from app.services.giblab.parser import parse_project  # noqa: E402

natija: list[bool] = []


def tek(nom: str, olingan: object, kutilgan: object) -> None:
    ok = olingan == kutilgan
    natija.append(ok)
    print(f"  {'OK ' if ok else 'XATO'} {nom}: olingan={olingan} kutilgan={kutilgan}")


def fayl(part_attr: str, dastur: str, izoh: str = "", l: int = 284, w: int = 350) -> bytes:  # noqa: E741
    prog = (
        f'<program dx="{l}" dy="{w}" dz="16"><tool name="Mill8" d="8"/>'
        f'<var comment="Глубина {html.escape(izoh)}" name="contMillDepth" type="double" expr="dz"/>{dastur}</program>'
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?><project>
<good id="1" typeId="product" code="01" name="shkaf" count="1">
<part id="1" name="bok" code="001" count="1" dl="{l}" dw="{w}" l="{l}" w="{w}" {part_attr}/></good>
<good id="2" typeId="sheet" name="LDSP" t="16"><part id="5" l="2750" w="1830" count="1"/></good>
<good id="3" typeId="band" name="1-19 qora" t="1"/><good id="4" typeId="band" name="06-19 oq" t="0.6"/>
<good id="8" typeId="band" name="!СмЧт 1-19 qora" t="1"/>
<operation id="11" typeId="EL" elSymbol="A"><material id="3" used="base"/></operation>
<operation id="12" typeId="EL" elSymbol="B"><material id="4" used="base"/></operation>
<operation id="13" typeId="EL" elSymbol="C"><material id="8" used="base"/></operation>
<operation id="6" typeId="CS"><material id="2" used="base"/><part id="1"/></operation>
<operation id="7" typeId="XNC" code="x1" side="true" program="{html.escape(prog)}"><part id="1"/></operation>
</project>""".encode()


UCHLI = (
    '<ms x="-23.4261" y="98.7409" dp="contMillDepth" name="Mill8" c="2"/>'
    '<ml x="100" y="0"/><ml x="308.5017" y="147.311"/>'
)
IZOH = "[mx2|284|350|06-19 oq^oq|0,80,100,0,0~100,0,284,130,1]"


def bitta(data: bytes):
    return parse_project(data, check_ids=False).products[0].parts[0]


p = bitta(fayl("", UCHLI))
tek("ikki burchak kesigi (bitta yo'l, chetga tegadi)", p.figure and len(p.figure["removed"]), 2)
tek("kromka ma'lumoti yo'q — kromkasiz", [bool(c["edge"]) for c in p.figure["cuts"]], [False, False])

p = bitta(fayl("", UCHLI, IZOH))
e = [(round(c["length"]), (c["edge"] or {}).get("name")) for c in p.figure["cuts"]]
tek("kromka XNC izohidan, nomi bo'yicha", sorted(e, key=str), [(128, None), (225, "06-19 oq")])
tek("belgisi faylning o'zidan", [c["edge"]["symbol"] for c in p.figure["cuts"] if c["edge"]], ["B"])
tek("to'g'ri qirra — KROMKA, OVAL emas", p.kromka_marshrut(oval_post_bor=True), (1, False))

attr = html.escape(
    '{"v":2,"frame":"xnc","l":284,"w":350,"segs":[{"x1":0,"y1":80,"x2":100,"y2":0,"el":""},'
    '{"x1":100,"y1":0,"x2":284,"y2":130,"el":"@operation#11","mat":"06-19 oq\\u000dKP-06","sign":"oq"}]}'
)
p = bitta(fayl(f'mxFigure="{attr}"', UCHLI))
tek(
    "EL raqami boshqa (11 — qora), nom ustun (oq)",
    [(c["edge"] or {}).get("name") for c in p.figure["cuts"] if c["edge"]],
    ["06-19 oq"],
)

p = bitta(fayl('elr="@operation#13" elrMat="!СмЧт 1-19 qora"', UCHLI, IZOH))
tek("soxta «!СмЧт» tomon olib tashlanadi", p.edges, {})
p = bitta(fayl('elr="@operation#11" elrMat="1-19 qora"', ""))
tek("oddiy detal: figura yo'q, tomon o'zgarmaydi", (p.figure, sorted(p.edges)), (None, ["r"]))

print(f"\n{sum(natija)}/{len(natija)} OK")
sys.exit(0 if all(natija) else 1)
