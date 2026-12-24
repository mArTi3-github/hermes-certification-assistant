#!/usr/bin/env python3
"""Собирает product_images.list по инвентарю стенда.

Вход — файл с секциями:
  ### PS      id<TAB>Config.Image<TAB>image sha256   (по строке на запущенный контейнер)
  ### IMAGES  repository:tag<TAB>short image id

Выход — repo:tag по одному на каждый запущенный контейнер: образы без контейнеров
и <none> отбрасываются. Предупреждения (алиас имени, неразрешённое имя) — в stderr
с префиксом '#', чтобы не попасть в сам список.
"""
import sys


def load(path):
    ps, imgs, sec = [], [], None
    for line in open(path, encoding="utf-8", errors="replace"):
        line = line.rstrip("\n")
        if line.startswith("### PS"):
            sec = "ps"
            continue
        if line.startswith("### IMAGES"):
            sec = "imgs"
            continue
        if not line.strip() or sec is None:
            continue
        f = line.split("\t")
        if sec == "ps" and len(f) >= 3:
            ps.append(f[:3])
        elif sec == "imgs" and len(f) >= 2:
            imgs.append(f[:2])
    return ps, imgs


def main(inv_path):
    ps, imgs = load(inv_path)
    by_id = {}
    for repo, short in imgs:
        if "<none>" in repo:
            continue
        by_id.setdefault(short, []).append(repo)
    out, problems = [], []
    for cid, cfg_image, image_sha in ps:
        short = image_sha.split(":", 1)[1][:12] if ":" in image_sha else image_sha[:12]
        tags = by_id.get(short, [])
        exact = [t for t in tags if t == cfg_image]
        if exact:
            name = exact[0]
        elif tags:
            name = tags[0]
            if name != cfg_image:
                problems.append(f"alias: container {cid} '{cfg_image}' -> '{name}'")
        else:
            problems.append(f"MISSING: container {cid} '{cfg_image}' (id {short}) не найден в docker images")
            continue
        if name not in out:
            out.append(name)
    print("\n".join(out))
    for p in problems:
        print("# " + p, file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1])
