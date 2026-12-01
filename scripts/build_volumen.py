#!/usr/bin/env python3
"""Estima cuántos tuits con lado publica cada medio por semana (eje vertical del mapa).

La serie histórica no permite contar el volumen real: cada día muestreado se pidió una
sola página de 20 tuits ``Latest`` y en el 85-90 % de los casos el medio había publicado
más. Este script lo estima así, para cada medio y mes:

1. Ritmo de cada llamada.
   - Si la página no se llenó (menos de 20 tuits), el recuento es completo: tuits entre
     los días que cubre la ventana (``since`` a ``until``, ambos incluidos, porque la API
     desplaza ``until`` un día).
   - Si se llenó, ritmo observado: 19 huecos entre el primer y el último de sus 20 tuits.
     Ese tramo suele caer de tarde o de noche, así que por sí solo se desvía mucho (entre
     la mitad y siete veces el real, y más en programas que tuitean en ráfagas).
2. Calibración por medio. Cada respuesta trae el contador ``statusesCount`` de la cuenta
   en el momento de la descarga. Las descargas de actualización de septiembre a noviembre
   de 2026 dan dos lecturas separadas varias semanas: su diferencia entre los días es el
   ritmo real de esas semanas. El factor del medio es ese ritmo real entre la mediana de
   sus ritmos observados en las mismas semanas, y multiplica todos sus ritmos observados.
   El contador incluye retuits y respuestas, así que puede sobrestimar a quien retuitea
   mucho. Sin lecturas suficientes el factor es 1.
3. Ritmo diario del mes: mediana de sus llamadas. Las cuentas descargadas completas
   (``DBS_COMPLETAS``) usan el recuento exacto.
4. Tuits con lado por semana del mes: 7 × ritmo diario × parte de los tuits muestreados
   ese mes que tienen lado (o que benefician o perjudican a un partido, o que además
   tienen 100 retuits o más).
5. Valor de cada periodo: mediana de los meses con al menos ``MIN_MES`` tuits muestreados.

Uso (en la máquina del taller, con los ``state.sqlite3`` de las descargas):

    python3 -B scripts/build_volumen.py

Lee ``site/data`` y escribe ``site/data/volumen.json``.
"""
import json
import os
import re
import sqlite3
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TALLER = Path(os.environ.get("TALLER", "~/typesafe-lab/politica/medios/polarizacion")).expanduser()
DBS = [
    "historico_io_100_may2018_aug2023/state.sqlite3",
    "legislatura_xv_io_100/state.sqlite3",
    "nuevas_cuentas_202610/historico/state.sqlite3",
    "nuevas_cuentas_202610/legislatura_xv/state.sqlite3",
]
# cuentas descargadas completas, sin muestreo (tabla ``pages``): su ritmo es un recuento exacto
DBS_COMPLETAS = [
    "nuevas_cuentas_202611/legislatura_xv/state.sqlite3",
]
SITE = Path(os.environ.get("SITE_DIR", Path(__file__).resolve().parent.parent / "site")).expanduser()
DATA = SITE / "data"
MAD = ZoneInfo("Europe/Madrid")
PAGINA = 20
TRAMO_MIN = 600   # segundos: un tramo más corto se trata como de diez minutos
CAL_DESDE = "2026-09"  # meses con lecturas del contador para calibrar
CAL_MIN_DIAS = 14
MIN_MES = 20      # tuits muestreados mínimos para que un mes cuente
PARTIDOS = ("PSOE", "PP", "Vox", "Sumar")
LEFT, RIGHT = {"PSOE", "Sumar"}, {"PP", "Vox"}
CON_LADO = {"beneficia", "perjudica"}


def lado(row):
    p, d = row.get("p") or "", row.get("d") or ""
    if p not in LEFT | RIGHT or d not in CON_LADO:
        return None
    izq = p in LEFT
    return "izq" if (izq if d == "beneficia" else not izq) else "der"


def fecha_tuit(t):
    return datetime.strptime(t["createdAt"], "%a %b %d %H:%M:%S %z %Y").astimezone(MAD)


def leer_llamadas():
    """Agrupa las páginas por consulta: {(handle, mes, consulta): {...}}."""
    grupos, contador = {}, defaultdict(dict)
    for rel in DBS:
        ruta = TALLER / rel
        if not ruta.exists():
            continue
        con = sqlite3.connect(ruta)
        for handle, mes, consulta, devueltos, cuerpo, creada in con.execute(
                "select lower(handle), month, query, returned, response_json, created_at from calls"):
            g = grupos.setdefault((handle, mes, consulta), {"tuits": {}, "completa": False})
            datos = json.loads(cuerpo)
            for t in datos.get("tweets") or []:
                g["tuits"][t["id"]] = fecha_tuit(t)
                total = (t.get("author") or {}).get("statusesCount")
                if total:
                    contador[handle][creada[:10]] = total
            if devueltos < PAGINA or datos.get("has_next_page") is False:
                g["completa"] = True
        con.close()
    return grupos, contador


def ritmos_exactos():
    """Tuits por día de cada mes, contados sobre las ventanas descargadas completas."""
    out = {}
    for rel in DBS_COMPLETAS:
        ruta = TALLER / rel
        if not ruta.exists():
            continue
        con = sqlite3.connect(ruta)
        tuits, dias = {}, set()
        handle = None
        for ws, we, cuerpo in con.execute("select window_start, window_end, response_json from pages"):
            inicio, fin = date.fromisoformat(ws), date.fromisoformat(we)
            dias.update(date.fromordinal(o) for o in range(inicio.toordinal(), fin.toordinal()))
            for t in json.loads(cuerpo).get("tweets") or []:
                handle = handle or t["author"]["userName"].lower()
                tuits[t["id"]] = fecha_tuit(t).date()
        con.close()
        por_mes = Counter(f.strftime("%Y-%m") for f in tuits.values() if f in dias)
        dias_mes = Counter(d.strftime("%Y-%m") for d in dias)
        for mes, n in dias_mes.items():
            out[(handle, mes)] = por_mes[mes] / n
    return out


def ancho_ventana(consulta):
    s, u = re.search(r"since:(\S+) until:(\S+)", consulta).groups()
    return (date.fromisoformat(u) - date.fromisoformat(s)).days + 1


def ritmos(grupos, contador):
    """Ritmo diario por (medio, mes) y factor de calibración de cada medio."""
    por_llamada = []
    for (handle, mes, consulta), g in grupos.items():
        n = len(g["tuits"])
        if g["completa"]:
            por_llamada.append((handle, mes, n / ancho_ventana(consulta), False))
        elif n >= 2:
            fechas = sorted(g["tuits"].values())
            tramo = max(TRAMO_MIN, (fechas[-1] - fechas[0]).total_seconds())
            por_llamada.append((handle, mes, (n - 1) * 86400 / tramo, True))
    factor = {}
    for handle, lecturas in contador.items():
        dias = sorted(d for d in lecturas if d[:7] >= CAL_DESDE)
        if len(dias) < 2:
            continue
        d0, d1 = dias[0], dias[-1]
        lapso = (date.fromisoformat(d1) - date.fromisoformat(d0)).days
        observados = [r for h, mes, r, llena in por_llamada if h == handle and llena and d0[:7] <= mes <= d1[:7]]
        if lapso < CAL_MIN_DIAS or len(observados) < 5:
            continue
        real = (lecturas[d1] - lecturas[d0]) / lapso
        if real > 0:
            factor[handle] = real / statistics.median(observados)
    por_mes = defaultdict(list)
    for handle, mes, r, llena in por_llamada:
        por_mes[(handle, mes)].append(r * factor.get(handle, 1) if llena else r)
    return {k: statistics.median(v) for k, v in por_mes.items()}, factor


def recuentos(desde="", hasta="9999"):
    """Por medio y mes: tuits muestreados y tuits con lado, en total y con 100 RT o más,
    contando solo los tuits entre ``desde`` y ``hasta`` (fechas ISO, ambas incluidas)."""
    index = json.loads((DATA / "index.json").read_text())
    out = {}
    for medio in index["medios"]:
        carpeta = DATA / Path(medio["archivo"]).parent
        meses = defaultdict(lambda: {"n": 0, "lados": [0, 0], **{p: [0, 0] for p in PARTIDOS}})
        for parte in json.loads((carpeta / "index.json").read_text())["particiones"]:
            for row in json.loads((carpeta / parte["archivo"]).read_text())["tweets"]:
                if not (desde <= row["f"][:10] <= hasta):
                    continue
                m = meses[row["f"][:7]]
                m["n"] += 1
                viral = (row.get("rt") or 0) >= 100
                if lado(row):
                    m["lados"][0] += 1
                    m["lados"][1] += viral
                if row.get("p") in PARTIDOS and row.get("d") in CON_LADO:
                    m[row["p"]][0] += 1
                    m[row["p"]][1] += viral
        out[medio["handle"]] = meses
    return out


def main():
    grupos, contador = leer_llamadas()
    diario, factor = ritmos(grupos, contador)
    diario.update(ritmos_exactos())
    conteos = recuentos()
    pol = json.loads((DATA / "polarizacion.json").read_text())
    claves = ("lados",) + PARTIDOS
    periodos, sin_ritmo = {}, Counter()
    for clave, bloque in pol["periodos"].items():
        desde, hasta = bloque["desde"][:7], bloque["hasta"][:7]
        # un periodo que empieza o acaba a mitad de mes (la campaña) cuenta solo sus días
        # para la parte con lado; el ritmo de publicación sigue siendo el del mes
        parcial = bloque["desde"][8:10] != "01" or clave == "campana"
        conteos_p = recuentos(bloque["desde"][:10], bloque["hasta"][:10]) if parcial else conteos
        medios = {}
        for handle, meses in conteos_p.items():
            semanas = {k: ([], []) for k in claves}
            dias = []
            for mes, c in meses.items():
                if not (desde <= mes <= hasta) or c["n"] < MIN_MES:
                    continue
                r = diario.get((handle.lstrip("@").lower(), mes))
                if r is None:
                    sin_ritmo[handle] += clave == "todo"
                    continue
                dias.append(r)
                for k in claves:
                    for s in (0, 1):
                        semanas[k][s].append(7 * r * c[k][s] / c["n"])
            if not dias:
                continue
            fila = {k: [round(statistics.median(v), 1) if v else 0 for v in semanas[k]] for k in claves}
            fila["dia"] = round(statistics.median(dias), 1)
            fila["meses"] = len(dias)
            fila["factor"] = round(factor.get(handle.lstrip("@").lower(), 1), 2)
            medios[handle] = fila
        periodos[clave] = medios
    # comprobación: las sumas de meses deben coincidir con los recuentos publicados
    for r in pol["periodos"]["todo"]["medios"]:
        meses = conteos.get(r["handle"], {})
        assert sum(c["lados"][0] for c in meses.values()) == (r["publicado"] or {}).get("con_lado", 0), r["handle"]
        assert sum(c["lados"][1] for c in meses.values()) == (r["viral"] or {}).get("con_lado", 0), r["handle"]
    salida = {
        "generado": pol["generado"],
        "metodo": "Mediana mensual de 7 × ritmo diario estimado × parte de tuits con lado. "
                  "Ritmo: recuento completo si la página de 20 no se llenó; si se llenó, ritmo entre "
                  "sus 20 tuits calibrado por medio con el contador de tuits de la cuenta (sep. a nov. de 2026).",
        "formato": "periodos[clave][handle][lados|PSOE|PP|Vox|Sumar] = [todos, 100 RT o más]; dia = ritmo diario estimado",
        "periodos": periodos,
    }
    (DATA / "volumen.json").write_text(json.dumps(salida, ensure_ascii=False, separators=(",", ":")))
    todo = periodos["todo"]
    print(f"llamadas {len(grupos)}, completas {sum(g['completa'] for g in grupos.values())}, medios {len(todo)}, calibrados {len(factor)}")
    print("meses sin ritmo (todo):", dict(sin_ritmo.most_common(5)))
    for h, f in sorted(todo.items(), key=lambda x: -x[1]["lados"][0])[:8]:
        print(f"  {h:22} {f['dia']:7} tuits/día  {f['lados'][0]:6} con lado/semana  factor {f['factor']}  ({f['meses']} meses)")


if __name__ == "__main__":
    main()
