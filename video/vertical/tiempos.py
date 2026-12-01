#!/usr/bin/env python3
"""Tiempos del vídeo vertical a partir de la locución.

Lee el guion (una frase por línea, con etiquetas de tono entre corchetes) y la duración de
cada clip ``voNN.wav``, coloca las frases una detrás de otra con una pausa entre ellas (más
larga al cambiar de escena) y escribe:

- ``tiempos.js``: ``window.VO = [{i, escena, t0, t1, texto}]`` y ``window.TOTAL``, que lee
  ``index.html`` para sincronizar escenas, animaciones y subtítulos.
- ``voz.wav``: la pista de voz completa, con cada clip en su sitio.

Uso: python3 tiempos.py [carpeta_de_voces] [guion]
"""
import json
import re
import subprocess
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
VOCES = Path(sys.argv[1]) if len(sys.argv) > 1 else AQUI.parent / "voces" / "tomas-aguirre-vertical"
GUION = Path(sys.argv[2]) if len(sys.argv) > 2 else AQUI.parent / "guiones" / "vertical-v3.txt"

# escena de cada frase, en orden (s1 gancho … s9 cierre)
ESCENAS = ["s1"] * 4 + ["s2"] + ["s3"] * 10 + ["s4"] * 3 + ["s5"] * 3 + ["s6"] * 3 + ["s7"] * 5 + ["s8"] * 3 + ["s9"] * 2
INICIO, PAUSA, PAUSA_ESCENA, FINAL = 0.8, 0.55, 1.3, 2.5


def duracion(f):
    out = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(f)])
    return float(out)


def main():
    frases = [l.strip() for l in GUION.read_text().splitlines() if l.strip()]
    assert len(frases) == len(ESCENAS), (len(frases), len(ESCENAS))
    clips = sorted(VOCES.glob("vo*.mp3")) or sorted(VOCES.glob("vo*.wav"))
    assert len(clips) == len(frases), (len(clips), len(frases))
    vo, t = [], INICIO
    for i, (texto, escena, clip) in enumerate(zip(frases, ESCENAS, clips)):
        if i and escena != ESCENAS[i - 1]:
            t += PAUSA_ESCENA - PAUSA
        d = duracion(clip)
        limpio = re.sub(r"\[[^\]]*\]\s*", "", texto).replace("...", "…").strip()
        vo.append({"i": i, "escena": escena, "t0": round(t, 2), "t1": round(t + d, 2), "texto": limpio, "clip": clip.name})
        t += d + PAUSA
    total = round(t - PAUSA + FINAL, 2)
    (AQUI / "tiempos.js").write_text(
        "// generado por tiempos.py: no editar a mano\n"
        f"window.VO = {json.dumps(vo, ensure_ascii=False, indent=0)};\nwindow.TOTAL = {total};\n")
    # pista de voz: cada clip retrasado a su inicio y mezclados sin normalizar el volumen
    entradas, filtros = [], []
    for k, f in enumerate(vo):
        entradas += ["-i", str(VOCES / f["clip"])]
        ms = int(f["t0"] * 1000)
        filtros.append(f"[{k}:a]adelay={ms}|{ms}[a{k}]")
    mezcla = "".join(f"[a{k}]" for k in range(len(vo)))
    filtros.append(f"{mezcla}amix=inputs={len(vo)}:normalize=0,apad=whole_dur={total}[out]")
    subprocess.run(["ffmpeg", "-v", "error", "-y", *entradas, "-filter_complex", ";".join(filtros),
                    "-map", "[out]", "-ar", "44100", "-ac", "1", str(AQUI / "voz.wav")], check=True)
    print(f"{len(vo)} frases, {total:.1f} s; escribí tiempos.js y voz.wav")


if __name__ == "__main__":
    main()
