"""Изолированная Python-песочница для точных расчётов универсального агента."""
from __future__ import annotations

import ast
import collections
import contextlib
import decimal
import io
import json
import math
import os
import re
import statistics
import subprocess
import sys
import threading
from typing import Any

ALLOWED_MODULES = {
    "math": math,
    "re": re,
    "json": json,
    "statistics": statistics,
    "collections": collections,
    "decimal": decimal,
}

SAFE_BUILTINS = {
    "abs": abs, "all": all, "any": any, "bool": bool, "dict": dict,
    "enumerate": enumerate, "filter": filter, "float": float, "frozenset": frozenset,
    "int": int, "isinstance": isinstance, "len": len, "list": list, "map": map,
    "max": max, "min": min, "pow": pow, "print": print, "range": range,
    "reversed": reversed, "round": round, "set": set, "sorted": sorted,
    "str": str, "sum": sum, "tuple": tuple, "zip": zip,
    "ValueError": ValueError, "KeyError": KeyError, "TypeError": TypeError,
    "ZeroDivisionError": ZeroDivisionError, "IndexError": IndexError, "Exception": Exception,
}

FORBIDDEN_NODES = (ast.Global, ast.Nonlocal)


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level != 0 or name not in ALLOWED_MODULES:
        raise ImportError(
            f"Модуль '{name}' запрещён в песочнице. "
            f"Разрешены: {', '.join(sorted(ALLOWED_MODULES))}."
        )
    return ALLOWED_MODULES[name]


def check_ast(code: str) -> str | None:
    if not (code or "").strip():
        return "Передан пустой код."
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as e:
        return f"SyntaxError: {e}"
    for node in ast.walk(tree):
        if isinstance(node, FORBIDDEN_NODES):
            return "Запрещены операторы global/nonlocal."
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            return f"Запрещён доступ к служебному атрибуту {node.attr}."
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            return f"Запрещён доступ к служебному имени {node.id}."
    return None


_HELPERS_SRC = r'''
def parse_num(val):
    """Извлекает число из строки (пробелы, запятые, формулы вида 'Объем=500*1,02')."""
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace("\u00a0", " ").replace(",", ".")
    if not s:
        return None
    m_mul = re.search(r"(\d+(?:\.\d+)?)\s*[*×xх]\s*(\d+(?:\.\d+)?)", s)
    if "=" in s and m_mul:
        try:
            return float(m_mul.group(1)) * float(m_mul.group(2))
        except ValueError:
            pass
    cleaned = re.sub(r"(?<=\d)\s+(?=\d)", "", s)
    m = re.search(r"[+-]?\d+(?:\.\d+)?", cleaned)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None

def norm_unit(qty, unit):
    """Приводит количество и единицу измерения к базовой единице (м, шт, кг, м2, м3, компл)."""
    if qty is None:
        return None, ""
    u = re.sub(r"\s+", " ", str(unit or "")).strip().lower().replace("ё", "е")
    if re.search(r"1000\s*м\b|\bкм\b", u):
        return qty * 1000.0, "м"
    if re.search(r"100\s*м\b", u):
        return qty * 100.0, "м"
    if re.search(r"1000\s*шт", u):
        return qty * 1000.0, "шт"
    if re.search(r"100\s*шт", u):
        return qty * 100.0, "шт"
    if re.search(r"100\s*м2|100\s*м²", u):
        return qty * 100.0, "м2"
    if re.search(r"100\s*м3|100\s*м³", u):
        return qty * 100.0, "м3"
    if re.fullmatch(r"т|т\.|тонн\w*", u):
        return qty * 1000.0, "кг"
    if re.search(r"\bм2\b|м²|кв\.?\s*м", u):
        return qty, "м2"
    if re.search(r"\bм3\b|м³|куб\.?\s*м", u):
        return qty, "м3"
    if re.search(r"\bшт", u):
        return qty, "шт"
    if re.search(r"компл|к-т", u):
        return qty, "компл"
    if re.fullmatch(r"м|м\.|п\.?м\.?|пог\.?\s*м\.?", u):
        return qty, "м"
    if re.search(r"\bкг\b", u):
        return qty, "кг"
    return qty, u

def extract_marks(text):
    """Выделяет инженерные марки, артикулы, сечения, габариты и IP из строки."""
    s = str(text or "").lower().replace("ё", "е").replace("×", "x").replace("х", "x")
    marks = set()
    for m in re.findall(r"[a-zа-я0-9]{2,}(?:[-/][a-zа-я0-9.]+)+", s):
        if any(c.isdigit() for c in m):
            marks.add(m)
    for m in re.findall(r"\b\d+[a-zа-я]{2,}\b|\b[a-zа-я]{2,}\d+[a-zа-я0-9]*\b", s):
        if len(m) >= 3:
            marks.add(m)
    for m in re.findall(r"(?<![0-9.,])\d+(?:[.,]\d+)?x\d+(?:[.,]\d+)?(?:x\d+(?:[.,]\d+)?)?(?![0-9.,])", s):
        marks.add(m.replace(",", "."))
    return marks

def _item_text(cand):
    if isinstance(cand, dict):
        if cand.get("text"):
            return str(cand["text"])
        return " ".join(str(cand.get(k) or "") for k in ("name", "mark", "code", "title")).strip()
    return str(cand or "")

def _item_quote(cand):
    if isinstance(cand, dict):
        for k in ("mark", "name", "title", "text"):
            v = str(cand.get(k) or "").strip()
            if v:
                return v[:120]
    return str(cand or "").strip()[:120]

def _norm_words(text):
    s = str(text or "").lower().replace("ё", "е")
    s = s.replace("металлорукав", "рукав").replace("гофротруб", "труб гофр")
    s = re.sub(r"диаметр\w*\s*", "д", s)
    s = s.replace("ø", "д").replace("Ø", "д")
    raw = re.findall(r"[a-zа-я0-9]{2,}", s)
    out = set()
    for w in raw:
        if w.isdigit():
            continue
        if len(w) > 5 and w.isalpha():
            out.add(w[:5])
        else:
            out.add(w)
    return out

def _critical_params(text):
    s = str(text or "").lower().replace("ё", "е").replace("×", "x").replace("х", "x").replace(",", ".")
    params = {}
    amps = set(re.findall(r"(?<![0-9.])(\d+(?:\.\d+)?)\s*[aа](?![a-zа-я0-9])", s))
    if amps:
        params["amp"] = amps
    poles = set(re.findall(r"(?<![0-9])([1-4])\s*[pп](?![a-zа-я0-9])", s))
    if poles:
        params["pole"] = poles
    secs = set(re.findall(r"(?<![0-9.])(\d+x\d+(?:\.\d+)?)(?![0-9.x])", s))
    if secs:
        params["sec"] = secs
    diams = set(re.findall(r"(?:ø|д|dn|ду|диаметр\w*)\s*\.?\s*(\d{2,3})\b", s))
    if diams:
        params["diam"] = diams
    dims = set(re.findall(r"(?<![0-9.])(\d{2,4}x\d{2,4}(?:x\d{2,4})?)(?![0-9.])", s))
    if dims:
        params["dims"] = dims
    ips = set(re.findall(r"\bip\s*(\d{2})\b", s))
    if ips:
        params["ip"] = ips
    return params

def _pair_score(q_str, c_str):
    q_marks = extract_marks(q_str)
    c_marks = extract_marks(c_str)
    q_words = _norm_words(q_str)
    c_words = _norm_words(c_str)
    q_p = _critical_params(q_str)
    c_p = _critical_params(c_str)
    for k in ("amp", "pole", "sec", "diam"):
        if k in q_p and k in c_p and not (q_p[k] & c_p[k]):
            return 0.0
    m_hit = len(q_marks & c_marks)
    w_inter = len(q_words & c_words)
    if w_inter == 0 and m_hit == 0:
        return 0.0
    w_union = len(q_words | c_words) or 1
    w_min = min(len(q_words), len(c_words)) or 1
    jaccard = w_inter / w_union
    contain = w_inter / w_min
    sc = 0.45 * jaccard + 0.55 * contain
    if q_marks and c_marks and m_hit:
        sc += 0.45 * m_hit / max(1, min(len(q_marks), len(c_marks)))
    return round(min(sc, 1.5), 3)

def best_match(query_text, candidates, min_score=0.28):
    """Возвращает кортеж (index, score) лучшего кандидата из candidates (или (-1, 0.0))."""
    q_str = _item_text(query_text)
    best_idx, best_sc = -1, 0.0
    for idx, cand in enumerate(candidates):
        sc = _pair_score(q_str, _item_text(cand))
        if sc > best_sc:
            best_sc, best_idx = sc, idx
    return (best_idx, best_sc) if best_sc >= min_score else (-1, 0.0)

def _group_items(items):
    """Группирует и суммирует идентичные позиции (например с разных страниц/щитов)."""
    groups = []
    by_key = {}
    for it in items:
        txt = _item_text(it)
        q, u = norm_unit(parse_num(it.get("qty") if isinstance(it, dict) else None), it.get("unit", "") if isinstance(it, dict) else "")
        p = _critical_params(txt)
        key = (
            " ".join(sorted(_norm_words(txt)))[:80],
            tuple((k, tuple(sorted(v))) for k, v in sorted(p.items())),
            u,
        )
        loc = it.get("location", "") if isinstance(it, dict) else ""
        quote = _item_quote(it)
        kind = it.get("kind", "") if isinstance(it, dict) else ""
        if key in by_key:
            g = groups[by_key[key]]
            if q is not None and g["qty"] is not None:
                g["qty"] = round(g["qty"] + q, 4)
            elif q is not None:
                g["qty"] = q
            if loc and loc not in g["locations"]:
                g["locations"].append(loc)
                g["quotes"][loc] = quote
        else:
            by_key[key] = len(groups)
            groups.append({
                "text": txt,
                "quote": quote,
                "qty": q,
                "unit": u,
                "locations": [loc] if loc else [],
                "quotes": {loc: quote} if loc else {},
                "kind": kind,
            })
    return groups

def reconcile_items(first_items, second_items, min_score=0.35, first_file_id="", second_file_id=""):
    """Универсальная 1-к-1 сверка двух списков позиций с суммированием дублей и проверкой номиналов."""
    g1 = _group_items(first_items)
    g2 = _group_items(second_items)
    scored = []
    for i, a in enumerate(g1):
        for j, b in enumerate(g2):
            sc = _pair_score(a["text"], b["text"])
            if sc >= min_score:
                scored.append((sc, i, j))
    scored.sort(key=lambda x: x[0], reverse=True)
    used1, used2 = set(), set()
    pairs = []
    for sc, i, j in scored:
        if i in used1 or j in used2:
            continue
        used1.add(i)
        used2.add(j)
        pairs.append((i, j, sc))

    def evidence(item, file_id):
        return [{"file_id": file_id, "location": loc, "quote": quote}
                for loc, quote in item["quotes"].items()] if file_id else []

    matched, qty_diffs, char_diffs = [], [], []
    for i, j, sc in sorted(pairs, key=lambda x: x[0]):
        a, b = g1[i], g2[j]
        q1, u1 = a["qty"], a["unit"]
        q2, u2 = b["qty"], b["unit"]
        p1, p2 = _critical_params(a["text"]), _critical_params(b["text"])
        d1 = (p1.get("dims", set()) | {f"ip{x}" for x in p1.get("ip", set())})
        d2 = (p2.get("dims", set()) | {f"ip{x}" for x in p2.get("ip", set())})
        pair = {
            "first": a["text"][:120],
            "second": b["text"][:120],
            "quote1": a["quote"],
            "quote2": b["quote"],
            "loc1": a["locations"][0] if a["locations"] else "",
            "loc2": b["locations"][0] if b["locations"] else "",
            "qty1": f"{q1} {u1}".strip() if q1 is not None else "",
            "qty2": f"{q2} {u2}".strip() if q2 is not None else "",
            "score": sc,
            "evidence": evidence(a, first_file_id) + evidence(b, second_file_id),
        }
        if q1 is not None and q2 is not None and u1 == u2 and abs(q1 - q2) > max(0.01, abs(q1) * 0.03):
            pair["delta"] = round(q2 - q1, 3)
            qty_diffs.append(pair)
        elif d1 and d2 and d1 != d2:
            pair["dims1"] = sorted(d1)
            pair["dims2"] = sorted(d2)
            char_diffs.append(pair)
        else:
            matched.append(pair)

    only_first = [
        {
            "name": a["text"][:140],
            "quote": a["quote"],
            "unit": a["unit"],
            "qty": a["qty"] if a["qty"] is not None else "",
            "location": a["locations"][0] if a["locations"] else "",
            "evidence": evidence(a, first_file_id),
        }
        for i, a in enumerate(g1) if i not in used1
    ]
    only_second = [
        {
            "name": b["text"][:140],
            "quote": b["quote"],
            "unit": b["unit"],
            "qty": b["qty"] if b["qty"] is not None else "",
            "location": b["locations"][0] if b["locations"] else "",
            "evidence": evidence(b, second_file_id),
        }
        for j, b in enumerate(g2) if j not in used2 and b["kind"] != "resource"
    ]
    findings = []
    if first_file_id and second_file_id:
        for status, rows in (("diff", qty_diffs), ("diff", char_diffs), ("match", matched)):
            for row in rows:
                if "delta" in row:
                    details = (f"{first_file_id}: {row['qty1']}; {second_file_id}: {row['qty2']}. "
                               f"Разница: {row['delta']:+g}.")
                elif "dims1" in row:
                    details = f"Характеристики: {row['dims1']} / {row['dims2']}."
                else:
                    details = f"{first_file_id}: {row['qty1']}; {second_file_id}: {row['qty2']}."
                findings.append({"status": status, "title": row["first"], "details": details,
                                 "evidence": row["evidence"]})
        for file_id, rows in ((first_file_id, only_first), (second_file_id, only_second)):
            for row in rows:
                findings.append({"status": "diff", "title": row["name"],
                                 "details": f"Позиция найдена только в {file_id}.",
                                 "evidence": row["evidence"]})
    return {
        "counts": {
            "first_total": len(g1),
            "second_total": len(g2),
            "matched": len(matched),
            "qty_diffs": len(qty_diffs),
            "char_diffs": len(char_diffs),
            "only_in_first": len(only_first),
            "only_in_second": len(only_second),
        },
        "qty_diffs": qty_diffs,
        "char_diffs": char_diffs,
        "only_in_first": only_first,
        "only_in_second": only_second,
        "matched": matched,
        "matched_sample": matched[:25],
        "findings": findings,
    }
'''

_TRACKER_SRC = r'''
class _TrackedRowList(list):
    def __init__(self, rows, fid, loc, cov_rows):
        super().__init__(rows)
        self._fid = fid
        self._loc = loc
        self._cov = cov_rows

    def _mark(self, item):
        if isinstance(item, dict) and "row" in item:
            self._cov.setdefault(self._fid, {}).setdefault(self._loc, set()).add(item["row"])

    def __iter__(self):
        for item in super().__iter__():
            self._mark(item)
            yield item

    def __getitem__(self, idx):
        res = super().__getitem__(idx)
        if isinstance(idx, slice):
            for item in res:
                self._mark(item)
        else:
            self._mark(res)
        return res


class _TrackedParsedList(list):
    def __init__(self, items, fid, cov_rows, cov_blocks):
        super().__init__(items)
        self._fid = fid
        self._cov_rows = cov_rows
        self._cov_blocks = cov_blocks

    def _mark(self, item):
        if not isinstance(item, dict):
            return
        loc = str(item.get("location") or "")
        m = re.match(r"^(sheet:.+?):row:(\d+)$", loc)
        if m:
            self._cov_rows.setdefault(self._fid, {}).setdefault(m.group(1), set()).add(int(m.group(2)))
        elif loc.startswith(("page:", "para:")):
            self._cov_blocks.setdefault(self._fid, set()).add(loc)

    def __iter__(self):
        for item in super().__iter__():
            self._mark(item)
            yield item

    def __getitem__(self, idx):
        res = super().__getitem__(idx)
        if isinstance(idx, slice):
            for item in res:
                self._mark(item)
        else:
            self._mark(res)
        return res


class _TrackedBlock(dict):
    def __init__(self, blk, fid, cov_blocks):
        super().__init__(blk)
        self._fid = fid
        self._cov = cov_blocks

    def _mark(self):
        loc = super().get("location")
        if loc:
            self._cov.setdefault(self._fid, set()).add(loc)

    def __getitem__(self, key):
        if key == "text":
            self._mark()
        return super().__getitem__(key)

    def get(self, key, default=None):
        if key == "text":
            self._mark()
        return super().get(key, default)


def _wrap_data(raw_data):
    cov_rows, cov_blocks = {}, {}
    wrapped = {}
    for fid, doc in (raw_data or {}).items():
        if not isinstance(doc, dict):
            wrapped[fid] = doc
            continue
        nd = dict(doc)
        if isinstance(doc.get("tables"), list):
            ntables = []
            for t in doc["tables"]:
                if isinstance(t, dict) and isinstance(t.get("rows"), list):
                    nt = dict(t)
                    nt["rows"] = _TrackedRowList(t["rows"], fid, t.get("location", ""), cov_rows)
                    ntables.append(nt)
                else:
                    ntables.append(t)
            nd["tables"] = ntables
        if isinstance(doc.get("blocks"), list):
            nd["blocks"] = [
                _TrackedBlock(b, fid, cov_blocks) if isinstance(b, dict) else b
                for b in doc["blocks"]
            ]
        if isinstance(doc.get("parsed_items"), list):
            nd["parsed_items"] = _TrackedParsedList(doc["parsed_items"], fid, cov_rows, cov_blocks)
        wrapped[fid] = nd
    return wrapped, cov_rows, cov_blocks


def _export_coverage(cov_rows, cov_blocks):
    return {
        "rows": {fid: {loc: sorted(nums) for loc, nums in lmap.items()} for fid, lmap in cov_rows.items()},
        "blocks": {fid: sorted(locs) for fid, locs in cov_blocks.items()},
    }
'''

_HELPER_NS: dict[str, Any] = {"re": re}
exec(compile(_HELPERS_SRC, "<sandbox_helpers>", "exec"), _HELPER_NS, _HELPER_NS)
exec(compile(_TRACKER_SRC, "<sandbox_tracker>", "exec"), _HELPER_NS, _HELPER_NS)
_HELPER_FUNCS: dict[str, Any] = {k: v for k, v in _HELPER_NS.items() if callable(v) and not k.startswith("_")}
_wrap_data_local = _HELPER_NS["_wrap_data"]
_export_coverage_local = _HELPER_NS["_export_coverage"]


def _exec_in_memory(code: str, data: dict[str, Any]) -> dict[str, Any]:
    buf = io.StringIO()
    builtins_copy = dict(SAFE_BUILTINS)
    builtins_copy["__import__"] = _safe_import
    wrapped_data, cov_rows, cov_blocks = _wrap_data_local(data)
    env: dict[str, Any] = {
        "__builtins__": builtins_copy,
        "DATA": wrapped_data,
        "Decimal": decimal.Decimal,
        **ALLOWED_MODULES,
        **_HELPER_FUNCS,
    }
    try:
        with contextlib.redirect_stdout(buf):
            exec(compile(code, "<agent_sandbox>", "exec"), env, env)
        out: dict[str, Any] = {
            "ok": True,
            "stdout": buf.getvalue()[:8000],
            "coverage": _export_coverage_local(cov_rows, cov_blocks),
        }
        if "result" in env:
            try:
                out["result"] = json.loads(json.dumps(env["result"], ensure_ascii=False, default=str))
            except Exception:
                out["result"] = str(env["result"])[:4000]
        return out
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "stdout": buf.getvalue()[:2000]}


_SUBPROCESS_RUNNER = r"""
import collections, contextlib, decimal, io, json, math, re, statistics, sys
payload = json.loads(sys.stdin.read())
ALLOWED = {
    "math": math, "re": re, "json": json,
    "statistics": statistics, "collections": collections, "decimal": decimal,
}
SAFE_B = {
    "abs": abs, "all": all, "any": any, "bool": bool, "dict": dict,
    "enumerate": enumerate, "filter": filter, "float": float, "frozenset": frozenset,
    "int": int, "isinstance": isinstance, "len": len, "list": list, "map": map,
    "max": max, "min": min, "pow": pow, "print": print, "range": range,
    "reversed": reversed, "round": round, "set": set, "sorted": sorted,
    "str": str, "sum": sum, "tuple": tuple, "zip": zip,
    "ValueError": ValueError, "KeyError": KeyError, "TypeError": TypeError,
    "ZeroDivisionError": ZeroDivisionError, "IndexError": IndexError, "Exception": Exception,
}
def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level != 0 or name not in ALLOWED:
        raise ImportError(f"Модуль '{name}' запрещён. Разрешены: {', '.join(sorted(ALLOWED))}.")
    return ALLOWED[name]
SAFE_B["__import__"] = _safe_import
buf = io.StringIO()
_h_ns = {"re": re}
exec(compile(payload["helpers"], "<sandbox_helpers>", "exec"), _h_ns, _h_ns)
exec(compile(payload["tracker"], "<sandbox_tracker>", "exec"), _h_ns, _h_ns)
wrapped_data, cov_rows, cov_blocks = _h_ns["_wrap_data"](payload["data"])
env = {
    "__builtins__": SAFE_B,
    "DATA": wrapped_data,
    "Decimal": decimal.Decimal,
    **ALLOWED,
    **{k: v for k, v in _h_ns.items() if callable(v) and not k.startswith("_")},
}
try:
    with contextlib.redirect_stdout(buf):
        exec(compile(payload["code"], "<agent_sandbox>", "exec"), env, env)
    out = {
        "ok": True,
        "stdout": buf.getvalue()[:8000],
        "coverage": _h_ns["_export_coverage"](cov_rows, cov_blocks),
    }
    if "result" in env:
        try:
            out["result"] = json.loads(json.dumps(env["result"], ensure_ascii=False, default=str))
        except Exception:
            out["result"] = str(env["result"])[:4000]
except Exception as e:
    out = {"ok": False, "error": f"{type(e).__name__}: {e}", "stdout": buf.getvalue()[:2000]}
sys.stdout.write(json.dumps(out, ensure_ascii=False))
"""


def run_analysis_code(code: str, data: dict[str, Any], timeout: float = 10.0) -> dict[str, Any]:
    """Выполняет проверенный Python-код в изолированном процессе (или потоке в frozen .exe)."""
    err = check_ast(code)
    if err:
        return {"ok": False, "error": err}

    # В обычном Python-окружении запускаем в изолированном subprocess (-I) с жёстким таймаутом
    if not getattr(sys, "frozen", False):
        payload = json.dumps(
            {"code": code, "data": data, "helpers": _HELPERS_SRC, "tracker": _TRACKER_SRC},
            ensure_ascii=False,
        ).encode("utf-8")
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-X", "utf8", "-c", _SUBPROCESS_RUNNER],
                input=payload,
                capture_output=True,
                timeout=timeout,
                creationflags=flags,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"Превышен таймаут выполнения ({timeout} сек)."}
        except OSError as exc:
            return {"ok": False, "error": f"Не удалось запустить песочницу: {exc}"}
        if proc.returncode != 0:
            err_tail = proc.stderr.decode("utf-8", "replace").strip()[-400:]
            return {"ok": False, "error": f"Сбой песочницы: {err_tail or proc.returncode}"}
        try:
            return json.loads(proc.stdout.decode("utf-8"))
        except ValueError:
            return {"ok": False, "error": "Песочница вернула некорректный вывод."}

    # В собранном PyInstaller .exe нет отдельного python.exe — выполняем в ограниченном потоке
    outcome: dict[str, Any] = {}

    def _run():
        outcome.update(_exec_in_memory(code, data))

    th = threading.Thread(target=_run, daemon=True)
    th.start()
    th.join(timeout)
    if th.is_alive():
        return {"ok": False, "error": f"Превышен таймаут выполнения ({timeout} сек)."}
    return outcome
