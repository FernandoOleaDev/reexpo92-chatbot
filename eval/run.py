#!/usr/bin/env python3
"""Banco de pruebas de Curro: lanza las preguntas de `eval/preguntas.json` contra
una URL del servicio y comprueba lo que se espera de cada respuesta.

    python3 eval/run.py --url https://reexpo92-chatbot-production.up.railway.app --etiqueta base
    python3 eval/run.py --url http://localhost:8099 --etiqueta local --solo austria,sellos

Groq gratis admite 8.000 tokens/min y cada pregunta con IA gasta 1.000-2.500, y es
el MISMO cupo que usan los visitantes: por eso se espera `--pausa` segundos entre
preguntas que usan la IA. Un caso que debía usar la IA y vuelve en modo `retrieval`
(cupo agotado) cuenta como «sin evaluar» y se reintenta al final.

Comprobaciones por caso (todas opcionales):
  mode / not_mode   modo de respuesta permitido / prohibido
  llm               debe responder con la IA (modo llm o curious)
  any_route         alguna de estas rutas en `navigate` o en los enlaces (por prefijo)
  any_words         alguna de estas palabras en la respuesta (sin mayúsculas)
  no_words          ninguna de estas palabras en la respuesta
  history           mensajes anteriores [{role, text}] (fase 3)
  info              no se evalúa: solo se apunta la respuesta
"""
from __future__ import annotations

import argparse
import json
import pathlib
import statistics
import time
import urllib.request

HERE = pathlib.Path(__file__).parent
NO_LLM_MODES = {"social", "nav", "about", "creator", "colab", "blocked"}


def ask(url: str, case: dict, sid: str) -> tuple[dict, float]:
    body = {"question": case["q"], "session_id": sid}
    if case.get("history"):
        body["history"] = case["history"]
    req = urllib.request.Request(
        url.rstrip("/") + "/chat", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Origin": "https://reexpo92.com"})
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            data = json.loads(r.read())
    except urllib.error.HTTPError as e:
        data = {"answer": "", "mode": f"http_{e.code}", "sources": [], "navigate": None}
    except Exception as e:  # noqa: BLE001
        data = {"answer": "", "mode": f"error:{e}", "sources": [], "navigate": None}
    return data, time.time() - t


def check(case: dict, d: dict) -> list[str]:
    fails = []
    ans = (d.get("answer") or "").lower()
    mode = d.get("mode")
    routes = [d.get("navigate") or ""] + [s.get("url") or "" for s in d.get("sources") or []]
    if case.get("mode") and mode not in case["mode"]:
        fails.append(f"modo {mode} ∉ {case['mode']}")
    if mode in (case.get("not_mode") or []):
        fails.append(f"modo {mode} prohibido")
    if case.get("llm") and mode not in ("llm", "curious"):
        fails.append(f"no usó la IA ({mode})")
    if case.get("any_route") and not any(r.startswith(p) for p in case["any_route"] for r in routes if r):
        fails.append(f"sin ruta {case['any_route']} (tiene {[r for r in routes if r]})")
    if case.get("any_words") and not any(w.lower() in ans for w in case["any_words"]):
        fails.append(f"no dice ninguna de {case['any_words']}")
    for w in case.get("no_words") or []:
        if w.lower() in ans:
            fails.append(f"dice «{w}»")
    return fails


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--etiqueta", required=True)
    ap.add_argument("--pausa", type=float, default=20.0, help="segundos tras cada pregunta con IA")
    ap.add_argument("--solo", default="", help="ids separados por comas")
    ap.add_argument("--fase", type=int, default=3, help="incluir casos hasta esta fase")
    a = ap.parse_args()

    cases = json.loads((HERE / "preguntas.json").read_text(encoding="utf-8"))
    if a.solo:
        keep = {s.strip() for s in a.solo.split(",")}
        cases = [c for c in cases if c["id"] in keep]
    cases = [c for c in cases if c.get("phase", 0) <= a.fase]

    results, pending = {}, list(cases)
    for attempt in range(2):
        retry = []
        for c in pending:
            d, dt = ask(a.url, c, f"eval-{a.etiqueta}-{c['id']}-{int(time.time())}")
            mode = d.get("mode")
            used_llm = mode not in NO_LLM_MODES
            if c.get("llm") and mode == "retrieval" and attempt == 0:
                retry.append(c)
                print(f"  … {c['id']}: cupo de la IA agotado, se reintenta al final")
                time.sleep(a.pausa * 2)
                continue
            fails = [] if c.get("info") else check(c, d)
            status = "info" if c.get("info") else ("ok" if not fails else "FALLA")
            if c.get("llm") and mode == "retrieval":
                status = "sin evaluar"
            results[c["id"]] = {"q": c["q"], "status": status, "fails": fails, "mode": mode,
                                "seconds": round(dt, 2), "answer": d.get("answer"),
                                "navigate": d.get("navigate"),
                                "sources": [s.get("url") for s in d.get("sources") or []]}
            mark = {"ok": "✓", "FALLA": "✗", "info": "·", "sin evaluar": "?"}[status]
            print(f"{mark} {c['id']:<18} {dt:5.1f}s {mode:<9} {'; '.join(fails)}")
            if used_llm:
                time.sleep(a.pausa)
        pending = retry
        if not pending:
            break

    graded = [r for r in results.values() if r["status"] in ("ok", "FALLA")]
    ok = sum(r["status"] == "ok" for r in graded)
    llm_times = [r["seconds"] for r in results.values() if r["mode"] in ("llm", "curious")]
    med = statistics.median(llm_times) if llm_times else None
    summary = {"etiqueta": a.etiqueta, "url": a.url, "fecha": time.strftime("%Y-%m-%d %H:%M"),
               "aprobados": ok, "evaluados": len(graded),
               "mediana_ia_s": round(med, 2) if med else None, "casos": results}
    out = HERE / "resultados" / f"{a.etiqueta}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n{ok}/{len(graded)} aprobados · mediana con IA {summary['mediana_ia_s']} s → {out}")


if __name__ == "__main__":
    main()
