#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""extract_models.py — 扫描 knowledge_base/models/M*.md，解析为紧凑 JSON。
用法: python3 mvp/scripts/extract_models.py
产出: mvp/data/models.json (紧凑元数据) + mvp/data/models_full.json (完整内容)
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
MODELS_DIR = os.path.join(ROOT, "knowledge_base", "models")
DATA_DIR = os.path.join(HERE, "..", "data")

# 11 张元框架卡（按编号，源自 _ONTOLOGY.md）
META_NUMS = {1, 31, 34, 51, 53, 108, 120, 126, 127, 135, 138}

# 章节标题 → 规范字段（关键词匹配，按优先级）
SECTION_MAP = [
    ("framework", re.compile(r"核心框架|核心原理|核心机制|原理|框架")),
    ("insights", re.compile(r"关键洞见|核心洞见|洞见|关键洞察")),
    ("cases", re.compile(r"实战案例|经典案例|案例|经典实验|实验|案例研究")),
    ("checklist", re.compile(r"检查清单|心法|实践心法|实践清单|实践|清单")),
    ("relations", re.compile(r"关联模型|跨模型链接|跨模型|关联|链接")),
    ("scenarios", re.compile(r"应用场景|场景|应用")),
]

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
INLINE_RE_TMPL = r"\*\*{field}[：:]\*\*\s*(.+)"


def parse_num_from_filename(fn):
    m = re.search(r"M(\d+)", fn, re.I)
    return int(m.group(1)) if m else None


def parse_inline(text, field):
    m = re.search(INLINE_RE_TMPL.format(field=re.escape(field)), text, re.I)
    return m.group(1).strip() if m else None


def count_stars(s):
    return len(re.findall(r"⭐", s or ""))


def parse_tags(s):
    return [t[1:] for t in re.findall(r"#[^\s#]+", s or "")]


def split_sections(md):
    lines = md.splitlines()
    sections = []
    cur = None
    title_line = None
    for line in lines:
        m = HEADING_RE.match(line)
        if m:
            if title_line is None:
                title_line = m.group(2).strip()
                cur = None
                continue
            if cur:
                sections.append(cur)
            cur = {"title": m.group(2).strip(), "body": []}
        elif cur is not None:
            cur["body"].append(line)
    if cur:
        sections.append(cur)
    for s in sections:
        s["text"] = "\n".join(s["body"]).strip()
    return title_line, sections


def map_sections(sections):
    out = {k: "" for k, _ in SECTION_MAP}
    for s in sections:
        for key, rx in SECTION_MAP:
            if rx.search(s["title"]) and not out[key]:
                out[key] = s["text"]
                break
    return out


def extract_relation_nums(relations_text, full_text):
    refs = set()
    src = relations_text or full_text or ""
    for m in re.finditer(r"M0*(\d+)", src, re.I):
        n = int(m.group(1))
        refs.add(n)
    return sorted(refs)


def clean_name(title_line):
    if not title_line:
        return ""
    return re.sub(r"^M\d+\s*[.、:：]?\s*", "", title_line, flags=re.I).strip()


def parse_card(fn, md):
    num = parse_num_from_filename(fn)
    mfid = re.search(r"M\d+", fn, re.I)
    cid = mfid.group(0).upper() if mfid else fn
    title_line, sections = split_sections(md)
    name = clean_name(title_line)
    source = parse_inline(md, "来源")
    weight_str = parse_inline(md, "权重")
    tag_str = parse_inline(md, "标签") or parse_inline(md, "类型")
    oneliner = parse_inline(md, "一句话")
    if not oneliner:
        for s in sections:
            if re.search(r"一句话", s["title"]):
                for ln in s["text"].splitlines():
                    if ln.strip():
                        oneliner = ln.strip()
                        break
                break
    mapped = map_sections(sections)
    rel_nums = extract_relation_nums(mapped["relations"], md)
    is_meta = num in META_NUMS
    compact = {
        "id": cid, "num": num, "name": name,
        "source": source or "",
        "weight": count_stars(weight_str),
        "tags": parse_tags(tag_str),
        "oneliner": (oneliner or "")[:300],
        "isMeta": is_meta,
    }
    full = {
        "id": cid, "num": num, "name": name,
        "oneliner": compact["oneliner"],
        "framework": mapped["framework"],
        "insights": mapped["insights"],
        "cases": mapped["cases"],
        "checklist": mapped["checklist"],
        "relations": mapped["relations"],
        "relationNums": rel_nums,
    }
    return compact, full


def main():
    files = sorted(
        [f for f in os.listdir(MODELS_DIR) if re.match(r"^M\d+.*\.md$", f, re.I)],
        key=lambda f: parse_num_from_filename(f) or 0,
    )
    compact_list = []
    full_map = {}
    num_to_id = {}
    missing = []
    seen_ids = set()
    dup_skipped = []
    for f in files:
        with open(os.path.join(MODELS_DIR, f), encoding="utf-8") as fh:
            md = fh.read()
        compact, full = parse_card(f, md)
        if compact["id"] in seen_ids:
            dup_skipped.append(compact["id"])
            continue
        seen_ids.add(compact["id"])
        compact_list.append(compact)
        full_map[compact["id"]] = full
        num_to_id[compact["num"]] = compact["id"]
        if not compact["oneliner"]:
            missing.append(compact["id"])
    for cid, full in full_map.items():
        full["relationsResolved"] = [num_to_id[n] for n in full["relationNums"] if n in num_to_id]

    os.makedirs(DATA_DIR, exist_ok=True)
    with open(os.path.join(DATA_DIR, "models.json"), "w", encoding="utf-8") as fh:
        json.dump(compact_list, fh, ensure_ascii=False, indent=2)
    with open(os.path.join(DATA_DIR, "models_full.json"), "w", encoding="utf-8") as fh:
        json.dump(full_map, fh, ensure_ascii=False, indent=2)

    meta = [c for c in compact_list if c["isMeta"]]
    print("=== 抽取完成 ===")
    print("总卡片数:", len(compact_list))
    print("元框架卡:", len(meta), "→", " | ".join(f'{m["id"]} {m["name"]}' for m in meta))
    print("缺一句话的卡:", len(missing), ", ".join(missing[:10]) + (" ..." if len(missing) > 10 else ""))
    if dup_skipped:
        print("去重跳过(重复编号):", ", ".join(dup_skipped))
    print("产出: mvp/data/models.json + mvp/data/models_full.json")


if __name__ == "__main__":
    main()
